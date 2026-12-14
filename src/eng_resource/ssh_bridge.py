"""Forced command that relays a single request under the SSH Unix identity."""

import argparse
import fcntl
import os
import select
import stat
import sys
import time
from contextlib import contextmanager
from pathlib import Path

from .daemon.service import response
from .protocol import MAX_FRAME, ResourceError, check_request, frame
from .ssh import COMMAND, decode_frame
from .transport import UnixTransport


@contextmanager
def _admission(directory):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC
    parent = os.open(directory, flags | os.O_DIRECTORY)
    try:
        info = os.fstat(parent)
        if info.st_uid != 0 or info.st_mode & 0o022:
            raise PermissionError("Unprotected bridge lock directory")
        for slot in ("0.lock", "1.lock"):
            fd = os.open(slot, flags | os.O_NONBLOCK, dir_fd=parent)
            try:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
                    raise PermissionError("Unprotected bridge lock")
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    continue
                yield
                return
            finally:
                os.close(fd)
    finally:
        os.close(parent)
    raise BlockingIOError("Bridge admission full")


def _ready(readers, writers, deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0 or not any(select.select(readers, writers, [], remaining)[:2]):
        raise TimeoutError


def _relay(input_fd, output_fd, transport, timeout=4):
    deadline = time.monotonic() + timeout
    data = bytearray()
    while len(data) <= MAX_FRAME:
        _ready([input_fd], [], deadline)
        block = os.read(input_fd, min(65536, MAX_FRAME - len(data) + 1))
        if not block:
            break
        data.extend(block)
    try:
        request = check_request(decode_frame(data))
    except ResourceError as error:
        message = str(error) if error.code == "UNSUPPORTED_VERSION" else "Invalid bridge request frame or envelope."
        _write(output_fd, response(None, error=ResourceError(error.code, message)), timeout)
        return
    _write(output_fd, transport.exchange(request), timeout)


def _write(output_fd, reply, timeout):
    payload = memoryview(frame(reply))
    os.set_blocking(output_fd, False)
    deadline = time.monotonic() + timeout
    while payload:
        _ready([], [output_fd], deadline)
        try:
            payload = payload[os.write(output_fd, payload[:65536]):]
        except BlockingIOError:
            continue


def main(argv=None):
    parser = argparse.ArgumentParser(prog="erm-ssh-bridge")
    parser.add_argument("--socket", type=Path, required=True)
    parser.add_argument("--admission-dir", type=Path, required=True)
    args = parser.parse_args(argv)
    if os.environ.get("SSH_ORIGINAL_COMMAND") != COMMAND or os.isatty(0) or os.isatty(1):
        return 2
    if not args.socket.is_absolute() or not args.admission_dir.is_absolute():
        return 2
    try:
        with _admission(args.admission_dir):
            _relay(0, 1, UnixTransport(args.socket, timeout=4))
    except BlockingIOError:
        try:
            _write(1, response(None, error=ResourceError("SERVICE_BUSY", "The bridge is at its admission limit.",
                                                        retryable=True)), 1)
        except OSError:
            return 1
        return 0
    except (ResourceError, OSError, ValueError):
        print("Restricted eng-resource bridge could not complete the request.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
