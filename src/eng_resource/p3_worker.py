"""Fixed P3 capture service. It never accepts executable client input."""

import argparse
import base64
import os
import pwd
import socket
import stat
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from . import p3
from .protocol import decode, fields, frame, identifier, socket_frame, whole
from .runner import _effective_cgroup, _trusted
from .runner_transport import peer_uid
from .synthetic import NANOSECONDS, boot_time_ns


def capture(binding, expected_attachment, deadline):
    from thermal_capture.backends.p3 import P3Camera
    from thermal_capture.snapshot import save_snapshot

    if p3.attachment(binding, node=p3.USB_NODE) != expected_attachment:
        raise RuntimeError("The enrolled P3 attachment changed before opening.")
    fd = os.open(p3.USB_NODE, os.O_RDWR | os.O_CLOEXEC | os.O_NOFOLLOW)
    try:
        location = p3.verify_port(fd, binding, expected_attachment["node"])
        if (location[:2] != (expected_attachment["bus"], expected_attachment["address"])
                or p3.attachment(binding, node=p3.USB_NODE) != expected_attachment):
            raise RuntimeError("The opened P3 differs from the admitted attachment.")
        if boot_time_ns() >= deadline:
            raise RuntimeError("The P3 dispatch window ended before device initialization.")
        with P3Camera.open_usb_fd(fd, expected_usb_serial=binding.get("serial"),
                                   verified_location=location) as camera:
            captured = camera.read(timeout=10)
        if p3.verify_port(fd, binding, expected_attachment["node"]) != location or p3.attachment(binding, node=p3.USB_NODE) != expected_attachment:
            raise RuntimeError("The enrolled USB handle changed during capture.")
    finally:
        os.close(fd)
    with TemporaryDirectory(prefix="erm-p3-") as directory:
        path = Path(directory) / "capture.npz"
        save_snapshot(captured, path)
        with path.open("rb") as stream:
            raw = stream.read(p3.MAX_ARTIFACT + 1)
    p3.artifact(raw)
    return raw


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--daemon-user", required=True)
    parser.add_argument("--enrollment", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        with socket.socket(fileno=os.dup(0)) as connection:
            uid = peer_uid(connection)
            if uid in (0, os.getuid()) or uid != pwd.getpwnam(args.daemon_user).pw_uid:
                raise PermissionError("Unexpected P3 runner peer.")
            cgroup = _effective_cgroup()
            if cgroup.parent != p3.WORKER_SLICE or not p3.WORKER_UNIT.fullmatch(cgroup.name):
                raise RuntimeError("Unexpected systemd P3 worker cgroup.")
            enrollment_file = _trusted(args.enrollment, stat.S_ISREG)
            with enrollment_file.open("rb") as source:
                data = source.read(4097)
            if len(data) > 4096:
                raise RuntimeError("The P3 enrollment is too large.")
            enrollment = fields(decode(data), ("resource_id", "binding", "binding_generation"))
            identifier(enrollment["resource_id"], "P3 resource ID")
            p3.selector(enrollment["binding"])
            whole(enrollment["binding_generation"], "P3 binding generation", 1, 2**63 - 1)
            request = fields(socket_frame(connection, 4, 4096), ("job_id", "spec", "dispatch_before_ns"))
            job_id = identifier(request["job_id"], "P3 job ID")
            spec = fields(request["spec"], (*enrollment, "attachment"))
            expected = fields(spec["attachment"], ("bus", "address", "sysfs_device", "sysfs_inode", "node"))
            if p3.digest({key: spec[key] for key in enrollment}) != p3.digest(enrollment):
                raise RuntimeError("The P3 job does not match the independently enrolled USB binding.")
            deadline = whole(request["dispatch_before_ns"], "dispatch deadline", 1, 2**63 - 1)
            started = boot_time_ns()
            if started >= deadline:
                raise RuntimeError("The admitted P3 dispatch window expired.")
            raw = capture(enrollment["binding"], expected, deadline)
            if boot_time_ns() >= started + p3.TIMEOUT * NANOSECONDS:
                raise RuntimeError("The P3 capture exceeded its execution budget.")
            connection.settimeout(4)
            connection.sendall(frame({"job_id": job_id, "spec_sha256": p3.digest(spec),
                                      "worker_unit": cgroup.name,
                                      "artifact_b64": base64.b64encode(raw).decode("ascii")}))
        return 0
    except Exception:
        print("P3 worker could not confirm the capture and cleanup.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
