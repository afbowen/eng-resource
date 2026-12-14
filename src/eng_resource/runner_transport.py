"""Private authenticated channel to the systemd-activated synthetic runner."""

import socket
import stat
import struct
from pathlib import Path

from . import p3
from .protocol import MAX_FRAME, bad, fields, frame, socket_frame
from .synthetic import RUNNER_REPLY_LIMIT, SyntheticResult, boot_time_ns

PEERCRED = struct.Struct("3i")


def peer_uid(connection):
    return PEERCRED.unpack(connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, PEERCRED.size))[1]


def protected_socket(path):
    path = Path(path)
    if not path.is_absolute() or path.parent.resolve() != path.parent:
        raise RuntimeError("The runner socket requires an absolute, protected directory.")
    for parent in path.parents:
        info = parent.stat()
        if info.st_uid != 0 or info.st_mode & 0o022:
            raise RuntimeError("The runner socket path is not administrator-controlled.")
    info = path.lstat()
    if not stat.S_ISSOCK(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o007:
        raise RuntimeError("The runner socket must be private and owned by root.")
    return path


class UnixSyntheticRunner:
    def __init__(self, path):
        self.path = protected_socket(path)

    def run(self, job):
        request = {key: job[key] for key in ("job_id", "source_sha256", "source_b64", "timeout_seconds", "dispatch_before_ns")}
        reply = _exchange(self.path, request, job["timeout_seconds"] + 12, RUNNER_REPLY_LIMIT)
        fields(reply, ("job_id", "source_sha256", "result"))
        if reply["job_id"] != job["job_id"] or reply["source_sha256"] != job["source_sha256"]:
            raise bad("The synthetic runner reply does not match the admitted job.")
        return SyntheticResult.from_wire(reply["result"])


class UnixP3Runner:
    def __init__(self, path):
        self.path = Path(path)

    def ready(self):
        try:
            protected_socket(self.path)
        except (OSError, RuntimeError):
            return False
        return True

    def run(self, job):
        request = {key: job[key] for key in ("job_id", "spec", "dispatch_before_ns")}
        reply = _exchange(self.path, request, p3.TIMEOUT + 12, MAX_FRAME)
        fields(reply, ("job_id", "spec_sha256", "worker_unit", "artifact_b64"))
        if reply["job_id"] != job["job_id"] or reply["spec_sha256"] != job["input_sha256"]:
            raise bad("The P3 runner reply does not match the admitted job.")
        result = p3.decode_artifact(reply["artifact_b64"])
        p3.wait_for_worker_drain(reply["worker_unit"])
        return result


def _exchange(path, request, timeout, reply_limit):
    if boot_time_ns() >= request["dispatch_before_ns"]:
        raise RuntimeError("The admitted dispatch window expired before contacting the runner.")
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.settimeout(4)
            connection.connect(str(protected_socket(path)))
            if peer_uid(connection) != 0:
                raise RuntimeError("The runner listener has an unexpected identity.")
            connection.sendall(frame(request))
            connection.shutdown(socket.SHUT_WR)
            return socket_frame(connection, timeout, reply_limit)
    except EOFError as error:
        raise RuntimeError("The runner disconnected before confirming cleanup.") from error
