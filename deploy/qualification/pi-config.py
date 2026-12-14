"""Render Pi qualification inputs from the reviewed inventory and local runtime."""

import argparse
import hashlib
import importlib.util
import json
import re
import stat
import subprocess
import sys
from pathlib import Path

from eng_resource.daemon.config import parse_config
from eng_resource.runner import LAUNCHER, LIBRARY, _trusted


def file_hash(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def runtime_libraries(binary):
    trusted = _trusted(binary, stat.S_ISREG)
    details = subprocess.run(["/usr/bin/ldd", str(trusted)], check=True, timeout=10, text=True,
                             env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"}, capture_output=True)
    mounts = set()
    for line in details.stdout.splitlines():
        line = line.strip()
        if line.startswith("linux-vdso."):
            continue
        match = re.fullmatch(r"(?:\S+ => )?(/\S+)\s+\(0x[0-9a-f]+\)", line)
        if match is None or not LIBRARY.fullmatch(match[1]):
            raise ValueError(f"Unresolved or out-of-scope dependency for {trusted.name}: {line}")
        _trusted(Path(match[1]), stat.S_ISREG)
        mounts.add(match[1])
    return mounts


def runtime():
    # The worker uses the Debian system interpreter inside Bubblewrap, while
    # the supervisor itself runs from the root-managed venv.
    version = f"{sys.version_info.major}.{sys.version_info.minor}"
    python = Path(f"/usr/bin/python{version}")
    stdlib = Path(f"/usr/lib/python{version}")
    if sys.version_info < (3, 11) or not stdlib.is_dir():
        raise ValueError("Use the target system CPython 3.11 or newer with the Debian standard library.")
    _trusted(stdlib, stat.S_ISDIR)
    launcher = _trusted(LAUNCHER, stat.S_ISREG)
    if launcher.stat().st_mode & (stat.S_ISUID | stat.S_ISGID):
        raise ValueError("The packaged Bubblewrap launcher must be unprivileged.")
    version_line = subprocess.check_output([str(launcher), "--version"], text=True, timeout=5).strip()
    if not re.fullmatch(r"bubblewrap 0\.12\.\d+", version_line):
        raise ValueError(f"Expected the reviewed Bubblewrap 0.12 series, got {version_line!r}.")
    seccomp = _trusted(Path("/usr/lib") / sys.implementation._multiarch / "libseccomp.so.2", stat.S_ISREG)
    interpreter = _trusted(python, stat.S_ISREG)
    mounts = runtime_libraries(interpreter)
    # Include extensions used by the synthetic qualification cases. Python's
    # versioned library tree is the only directory on the mount list.
    for module in ("_socket", "array", "fcntl", "math", "resource", "select", "_posixsubprocess"):
        spec = importlib.util.find_spec(module)
        if spec is None or spec.origin is None:
            raise ValueError(f"Runtime lacks Python module {module}.")
        if spec.origin not in {"built-in", "frozen"}:
            mounts.update(runtime_libraries(Path(spec.origin)))
    if len(mounts) >= 48:
        raise ValueError("The runtime dependency list exceeds the runner's mount limit.")
    return {"python": str(python), "python_sha256": file_hash(interpreter),
            "bubblewrap_sha256": file_hash(launcher), "seccomp_sha256": file_hash(seccomp),
            "mounts": [str(stdlib), *sorted(mounts)]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    command = parser.add_subparsers(dest="command", required=True)
    inventory = command.add_parser("inventory")
    inventory.add_argument("example", type=Path)
    inventory.add_argument("--bridge-uid", type=int, required=True)
    inventory.add_argument("--daemon-uid", type=int, required=True)
    command.add_parser("runtime")
    args = parser.parse_args()
    if args.command == "runtime":
        document = runtime()
    else:
        if min(args.bridge_uid, args.daemon_uid) <= 0 or args.bridge_uid == args.daemon_uid:
            parser.error("Supply two distinct, unprivileged enrolled UIDs.")
        document = json.loads(args.example.read_text())
        automation = [actor for actor in document["actors"] if actor["kind"] == "automation"]
        if len(automation) != 1 or automation[0]["uid"] != 12345:
            parser.error("Expected the unchanged reviewed Pi inventory template.")
        automation[0]["uid"] = args.bridge_uid
        parse_config(document, args.daemon_uid)
    print(json.dumps(document, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
