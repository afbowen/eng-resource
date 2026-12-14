"""Private authenticated channel to the systemd-activated synthetic runner."""

import socket
import stat
import struct
from pathlib import Path

from .protocol import bad, fields, frame, socket_frame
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
        if boot_time_ns() >= request["dispatch_before_ns"]:
            raise RuntimeError("The admitted dispatch window expired before contacting the runner.")
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
                connection.settimeout(4)
                connection.connect(str(protected_socket(self.path)))
                if peer_uid(connection) != 0:
                    raise RuntimeError("The runner listener has an unexpected identity.")
                connection.sendall(frame(request))
                connection.shutdown(socket.SHUT_WR)
                reply = socket_frame(connection, job["timeout_seconds"] + 12, RUNNER_REPLY_LIMIT)
        except EOFError as error:
            raise RuntimeError("The synthetic runner disconnected before confirming cleanup.") from error
        fields(reply, ("job_id", "source_sha256", "result"))
        if reply["job_id"] != job["job_id"] or reply["source_sha256"] != job["source_sha256"]:
            raise bad("The synthetic runner reply does not match the admitted job.")
        return SyntheticResult.from_wire(reply["result"])
