"""One synthetic Python run in an administrator-configured systemd service."""

import argparse
import ctypes
import errno
import os
import pwd
import re
import selectors
import socket
import stat
import subprocess
import sys
import time
from contextlib import ExitStack, contextmanager
from hashlib import sha256
from pathlib import Path

from .protocol import ResourceError, array, bad, decode, fields, frame, identifier, socket_frame, whole
from .runner_transport import peer_uid
from .synthetic import (
    MAX_OUTPUT, NANOSECONDS, RUNNER_REPLY_LIMIT, RUNNER_REQUEST_LIMIT, SyntheticResult, boot_time_ns, submission,
)

LAUNCHER = Path("/usr/bin/bwrap")
STARTED = b"\x00erm-python-started\n"
STATUS_LIMIT = 4096
CLEANUP_SECONDS = 2
BOOTSTRAP = """import sys, types
from time import CLOCK_BOOTTIME, clock_gettime_ns
if clock_gettime_ns(CLOCK_BOOTTIME) >= int(sys.argv[1]):
    raise SystemExit(1)
sys.stdout.buffer.write(b'\\x00erm-python-started\\n')
sys.stdout.buffer.flush()
path = '/test/main.py'
sys.argv = [path]
main = types.ModuleType('__main__')
main.__file__ = path
sys.modules['__main__'] = main
with open(path, 'rb') as source:
    code = compile(source.read(), path, 'exec')
exec(code, main.__dict__)
"""
DENIED_SYSCALLS = ("unshare", "setns", "mount", "umount2", "ptrace", "bpf", "perf_event_open", "userfaultfd")
LIBRARY = re.compile(r"/(?:usr/)?lib(?:64)?/(?:[a-zA-Z0-9_-]+/)?(?:lib|ld-)[a-zA-Z0-9_.+-]+\.so(?:\.[0-9]+)*")


def _trusted(path, kind):
    resolved = path.resolve(strict=True)
    if not path.is_absolute() or ".." in path.parts:
        raise RuntimeError("Expected an absolute administrator-managed path.")
    for part in (resolved, *resolved.parents):
        info = part.stat()
        if info.st_uid != 0 or info.st_mode & 0o022:
            raise RuntimeError("A runtime input is writable outside the administrator identity.")
    if not kind(resolved.stat().st_mode):
        raise RuntimeError("A runtime input has an unexpected filesystem type.")
    return resolved


def _verify_digest(path, expected):
    if not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected):
        raise bad("Expected a pinned lowercase SHA-256 digest.")
    digest = sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(65536), b""):
            digest.update(chunk)
    if digest.hexdigest() != expected:
        raise RuntimeError("The installed runtime digest changed.")


def _manifest(path):
    with _trusted(path, stat.S_ISREG).open("rb") as source:
        data = source.read(16385)
    if len(data) > 16384:
        raise bad("The synthetic runtime manifest is too large.")
    doc = fields(decode(data), ("python", "python_sha256", "bubblewrap_sha256", "mounts", "seccomp_sha256"))
    launcher = _trusted(LAUNCHER, stat.S_ISREG)
    if launcher.stat().st_mode & (stat.S_ISUID | stat.S_ISGID):
        raise RuntimeError("The launcher must run without setuid or setgid.")
    _verify_digest(launcher, doc["bubblewrap_sha256"])
    python = doc["python"]
    if not isinstance(python, str) or not re.fullmatch(r"/usr/bin/python3\.(?:1[1-9]|[2-9][0-9])", python):
        raise bad("Select a reviewed system CPython executable with version 3.11 or later.")
    interpreter = _trusted(Path(python), stat.S_ISREG)
    _verify_digest(interpreter, doc["python_sha256"])
    stdlib = "/usr/lib/" + Path(python).name
    mounts = array(doc["mounts"], "runtime mount list", 1, 48)
    if stdlib not in mounts or any(not isinstance(path, str) or path != stdlib and not LIBRARY.fullmatch(path)
                                   for path in mounts) or len(set(mounts)) != len(mounts):
        raise bad("The runtime mounts must be the selected standard library and explicit loader/library files.")
    resolved = [(str(interpreter), python)]
    for path in mounts:
        kind = stat.S_ISDIR if path == stdlib else stat.S_ISREG
        resolved.append((str(_trusted(Path(path), kind)), path))
    seccomp = _trusted(Path("/usr/lib") / sys.implementation._multiarch / "libseccomp.so.2", stat.S_ISREG)
    _verify_digest(seccomp, doc["seccomp_sha256"])
    return str(launcher), python, resolved, str(seccomp)


def _effective_cgroup():
    if os.geteuid() == 0 or os.getuid() != os.geteuid():
        raise RuntimeError("The synthetic runner requires a dedicated unprivileged identity.")
    status = dict(line.split(":", 1) for line in Path("/proc/self/status").read_text().splitlines())
    if not int(status["NoNewPrivs"]) or int(status["CapEff"], 16):
        raise RuntimeError("The synthetic runner requires NoNewPrivileges and no effective capabilities.")
    record = Path("/proc/self/cgroup").read_text().strip()
    if not record.startswith("0::/") or "\n" in record or record == "0::/" or ".." in Path(record[3:]).parts:
        raise RuntimeError("The synthetic runner requires a dedicated cgroup v2 service.")
    group = Path("/sys/fs/cgroup") / record[4:]
    quota, period = (group / "cpu.max").read_text().split()
    if (not quota.isdigit() or not 0 < int(quota) <= int(period)
            or not 0 < int((group / "memory.max").read_text()) <= 256 * 1024**2
            or int((group / "memory.swap.max").read_text()) != 0
            or not 1 < int((group / "pids.max").read_text()) <= 32
            or int((group / "memory.oom.group").read_text()) != 1
            or (group / "cgroup.subtree_control").read_text().strip()
            or os.access(group / "cgroup.procs", os.W_OK)
            or _members(group) != {os.getpid()}):
        raise RuntimeError("The service's effective cgroup controls do not match the synthetic profile.")
    return group


def _members(group):
    return {int(pid) for pid in (group / "cgroup.procs").read_text().split()}


@contextmanager
def _memfile(label):
    with os.fdopen(os.memfd_create(label, os.MFD_CLOEXEC), "w+b", buffering=0) as file:
        yield file


def _filter(library, output):
    seccomp = ctypes.CDLL(library)
    seccomp.seccomp_init.argtypes = (ctypes.c_uint32,)
    seccomp.seccomp_init.restype = ctypes.c_void_p
    seccomp.seccomp_release.argtypes = (ctypes.c_void_p,)
    seccomp.seccomp_syscall_resolve_name.argtypes = (ctypes.c_char_p,)
    seccomp.seccomp_rule_add.argtypes = (ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int, ctypes.c_uint)
    seccomp.seccomp_export_bpf.argtypes = (ctypes.c_void_p, ctypes.c_int)
    rules = seccomp.seccomp_init(0x7FFF0000)  # SCMP_ACT_ALLOW
    if not rules:
        raise RuntimeError("Could not initialize the native seccomp policy.")
    try:
        for syscall in DENIED_SYSCALLS:
            number = seccomp.seccomp_syscall_resolve_name(syscall.encode("ascii"))
            if number < 0 or seccomp.seccomp_rule_add(rules, 0x00050000 | errno.EPERM, number, 0) != 0:
                raise RuntimeError("Could not apply a required seccomp rule.")
        if seccomp.seccomp_export_bpf(rules, output.fileno()) != 0:
            raise RuntimeError("Could not export the required seccomp policy.")
        output.seek(0)
    finally:
        seccomp.seccomp_release(rules)


def _command(runtime, source, policy, status_fd, dispatch_before_ns):
    launcher, python, mounts, _ = runtime
    argv = [launcher, "--unshare-user", "--unshare-pid", "--unshare-net", "--unshare-ipc", "--unshare-uts",
            "--unshare-cgroup", "--disable-userns", "--new-session", "--die-with-parent", "--cap-drop", "ALL",
            "--clearenv", "--hostname", "erm-synthetic", "--chdir", "/tmp",
            "--setenv", "HOME", "/nonexistent", "--setenv", "TMPDIR", "/tmp", "--setenv", "LANG", "C",
            "--setenv", "LC_ALL", "C", "--setenv", "TZ", "UTC0", "--setenv", "PYTHONHASHSEED", "1",
            "--perms", "0700", "--size", str(16 * 1024**2), "--tmpfs", "/tmp",
            "--dev-bind", "/dev/null", "/dev/null", "--ro-bind-data", str(source), "/test/main.py"]
    for current, target in mounts:
        argv.extend(("--ro-bind", current, target))
    argv.extend(("--remount-ro", "/", "--seccomp", str(policy), "--json-status-fd", str(status_fd),
                 "--", python, "-P", "-s", "-S", "-B", "-u", "-X", "utf8", "-c", BOOTSTRAP, str(dispatch_before_ns)))
    return argv


def _exit_code(data, process_status):
    if not data.endswith(b"\n"):
        return None
    try:
        records = [decode(line) for line in data.splitlines()]
    except ResourceError:
        return None
    if not all(isinstance(record, dict) for record in records):
        return None
    children = [record["child-pid"] for record in records if "child-pid" in record]
    exits = [record["exit-code"] for record in records if "exit-code" in record]
    expected = process_status if process_status >= 0 else 128 - process_status
    if (len(children) == 1 and type(children[0]) is int and children[0] > 0
            and len(exits) == 1 and type(exits[0]) is int and exits[0] == expected and 0 <= expected <= 255):
        return expected
    return None


def _collect(process, status_fd, deadline_ns):
    buffers = [bytearray(), bytearray(), bytearray()]
    caps = [MAX_OUTPUT + len(STARTED), MAX_OUTPUT, STATUS_LIMIT]
    with selectors.DefaultSelector() as selector:
        for index, fd in enumerate((process.stdout.fileno(), process.stderr.fileno(), status_fd)):
            selector.register(fd, selectors.EVENT_READ, index)
        while selector.get_map():
            remaining = (deadline_ns - boot_time_ns()) / NANOSECONDS
            if remaining <= 0:
                return "timed_out", buffers, (False, False)
            for key, _ in selector.select(min(remaining, 1)):
                index = key.data
                block = os.read(key.fd, min(8192, caps[index] - len(buffers[index]) + 1))
                if not block:
                    selector.unregister(key.fd)
                    continue
                buffers[index].extend(block)
                if len(buffers[index]) > caps[index]:
                    cuts = index == 0, index == 1
                    return "output_limit" if any(cuts) else "sandbox_error", buffers, cuts
        try:
            process.wait(timeout=max(0, (deadline_ns - boot_time_ns()) / NANOSECONDS))
        except subprocess.TimeoutExpired:
            return "timed_out", buffers, (False, False)
    if boot_time_ns() >= deadline_ns:
        return "timed_out", buffers, (False, False)
    return "completed", buffers, (False, False)


def _launch(runtime, source, deadline_ns, dispatch_before_ns):
    with ExitStack() as stack:
        staged = stack.enter_context(_memfile("erm-source"))
        policy = stack.enter_context(_memfile("erm-seccomp"))
        staged.write(source)
        staged.seek(0)
        _filter(runtime[3], policy)
        read_fd, write_fd = os.pipe2(os.O_CLOEXEC)
        stack.callback(os.close, read_fd)
        try:
            descriptors = staged.fileno(), policy.fileno(), write_fd
            if boot_time_ns() >= dispatch_before_ns:
                raise RuntimeError("The admitted dispatch window expired during launcher setup.")
            process = subprocess.Popen(_command(runtime, *descriptors, dispatch_before_ns), stdin=subprocess.DEVNULL,
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, pass_fds=descriptors,
                                       env={"LANG": "C"}, cwd="/", umask=0o077)
        finally:
            os.close(write_fd)
        try:
            outcome, buffers, cuts = _collect(process, read_fd, deadline_ns)
        finally:
            process.stdout.close()
            process.stderr.close()
            if process.poll() is None:
                process.kill()
            process.wait(timeout=CLEANUP_SECONDS)
        out, err, statuses = buffers
        if not out.startswith(STARTED):
            return "sandbox_error", None, b"", b"", (False, False)
        code = _exit_code(statuses, process.returncode) if outcome == "completed" else None
        if outcome == "completed" and code is None:
            outcome = "sandbox_error"
        return outcome, code, bytes(out[len(STARTED):][:MAX_OUTPUT]), bytes(err[:MAX_OUTPUT]), cuts


def _run(source, timeout, dispatch_before_ns, manifest, cgroup):
    started = time.monotonic()
    started_ns = boot_time_ns()
    try:
        if started_ns >= dispatch_before_ns:
            raise RuntimeError("The admitted dispatch window expired before runtime validation.")
        runtime = _manifest(manifest)
        deadline_ns = started_ns + timeout * NANOSECONDS
        if boot_time_ns() >= deadline_ns:
            raise RuntimeError("Runtime validation exceeded the execution budget.")
        outcome, code, stdout, stderr, cuts = _launch(runtime, source, deadline_ns, min(deadline_ns, dispatch_before_ns))
    except (OSError, RuntimeError, ValueError, ResourceError):
        outcome, code, stdout, stderr, cuts = "sandbox_error", None, b"", b"", (False, False)
    elapsed = int((time.monotonic() - started) * 1000)
    stop = time.monotonic() + CLEANUP_SECONDS
    while _members(cgroup) != {os.getpid()}:
        if time.monotonic() >= stop:
            raise RuntimeError("Sandbox cleanup was not confirmed.")
        time.sleep(0.02)
    return SyntheticResult(outcome, code, stdout, stderr, *cuts, elapsed)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="erm-synthetic-runner")
    parser.add_argument("--daemon-user", required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        with socket.socket(fileno=os.dup(0)) as connection:
            uid = peer_uid(connection)
            if uid == 0 or uid == os.getuid() or uid != pwd.getpwnam(args.daemon_user).pw_uid:
                raise PermissionError("Unexpected runner peer.")
            cgroup = _effective_cgroup()
            job = fields(socket_frame(connection, 4, RUNNER_REQUEST_LIMIT),
                         ("job_id", "source_sha256", "source_b64", "timeout_seconds", "dispatch_before_ns"))
            job_id = identifier(job["job_id"], "job ID")
            source, timeout = submission({key: job[key] for key in ("source_b64", "timeout_seconds")})
            digest = sha256(source).hexdigest()
            if job["source_sha256"] != digest:
                raise bad("The runner source does not match the admitted digest.")
            dispatch_before_ns = whole(job["dispatch_before_ns"], "dispatch deadline", 1, 2**63 - 1)
            result = _run(source, timeout, dispatch_before_ns, args.manifest, cgroup)
            connection.settimeout(4)
            reply = frame({"job_id": job_id, "source_sha256": digest, "result": result.to_wire()})
            if len(reply) > RUNNER_REPLY_LIMIT:
                raise RuntimeError("The runner reply exceeded its serialized bound.")
            connection.sendall(reply)
    except (OSError, EOFError, ValueError, KeyError, RuntimeError, ResourceError, subprocess.TimeoutExpired):
        print("Synthetic runner could not confirm execution and cleanup.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
