"""Local transport and default user-instance paths."""

import os
import socket
from pathlib import Path
from typing import Protocol

from .protocol import ResourceError, frame, socket_frame


def default_socket():
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if runtime:
        return Path(runtime) / "eng-resource" / "erm.sock"
    return Path(f"/tmp/eng-resource-{os.getuid()}") / "erm.sock"


def default_state():
    state = os.environ.get("XDG_STATE_HOME")
    return (Path(state) if state else Path.home() / ".local" / "state") / "eng-resource"


class Transport(Protocol):
    def exchange(self, request: dict) -> dict: ...


class UnixTransport:
    def __init__(self, path=None, timeout=5.0):
        self.path = path if path is not None else default_socket()
        self.timeout = timeout

    def exchange(self, request):
        data = frame(request)
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
                connection.settimeout(self.timeout)
                connection.connect(os.fspath(self.path))
                connection.sendall(data)
                return socket_frame(connection, self.timeout)
        except ResourceError as error:
            raise ResourceError("INVALID_RESPONSE", "The daemon returned an invalid protocol frame.") from error
        except (EOFError, OSError) as error:
            raise ResourceError("SERVICE_UNAVAILABLE", "Could not complete the request to the Unix daemon.", retryable=True) from error
