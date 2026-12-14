"""Foreground Linux daemon and protected Unix socket."""

import argparse
import errno
import fcntl
import logging
import os
import signal
import socket
import socketserver
import sqlite3
import stat
import struct
import sys
from contextlib import contextmanager
from pathlib import Path
from threading import BoundedSemaphore, Thread
from time import monotonic

from ..protocol import MAX_FRAME, ResourceError, decode, frame, socket_frame
from ..runner_transport import UnixP3Runner, UnixSyntheticRunner
from ..transport import default_socket, default_state
from .config import parse_config
from .service import Service, response
from .store import Clock, Store

LOG = logging.getLogger("ermd")
CLIENT_TIMEOUT = 4.0
PEER = struct.Struct("iII")


def _check_path(path, uid, forbidden, test):
    info = path.lstat()
    if info.st_uid != uid or info.st_mode & forbidden or not test(info.st_mode):
        raise RuntimeError(f"Unsafe daemon path {path}")
    return info


def _directory(path, uid, *, private):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    _check_path(path, uid, 0o077 if private else 0o022, stat.S_ISDIR)
    system_owners = {0, Path(path.anchor).stat().st_uid}
    for parent in path.parents:
        info = parent.lstat()
        sticky_system = info.st_uid in system_owners and info.st_mode & stat.S_ISVTX
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid not in system_owners | {uid}
                or (info.st_mode & 0o022 and not sticky_system)):
            raise RuntimeError(f"Untrusted ancestor directory {parent}")


@contextmanager
def _lock(path, uid):
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != uid or info.st_mode & 0o077:
            raise RuntimeError(f"Unsafe daemon lock {path}")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError(f"Another daemon owns {path}") from error
        yield
    finally:
        os.close(fd)


def _read_config(path, uid):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as source:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid not in (0, uid) or info.st_mode & 0o022:
            raise RuntimeError("Bootstrap configuration must be a protected regular file")
        raw = source.read(MAX_FRAME + 1)
        if len(raw) > MAX_FRAME:
            raise RuntimeError("Bootstrap configuration exceeds the frame limit")
        return parse_config(decode(raw), uid)


def _remove_stale_socket(path, uid):
    try:
        _check_path(path, uid, 0, stat.S_ISSOCK)
    except FileNotFoundError:
        return
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.2)
        try:
            probe.connect(str(path))
        except OSError as error:
            if error.errno != errno.ECONNREFUSED:
                raise
        else:
            raise RuntimeError(f"A listener already owns {path}")
    path.unlink()


class _Handler(socketserver.BaseRequestHandler):
    def handle(self):
        connection = self.request
        try:
            _, uid, _ = PEER.unpack(connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, PEER.size))
            payload = socket_frame(connection, CLIENT_TIMEOUT)
            result = self.server.service.handle(uid, payload)
            connection.settimeout(CLIENT_TIMEOUT)
            connection.sendall(frame(result))
        except ResourceError as error:
            self._report(error)
        except (EOFError, OSError):
            return
        except Exception:
            LOG.exception("Unexpected request failure")
            self._report(ResourceError("SERVICE_FAILURE", "The daemon could not complete the operation."))

    def _report(self, error):
        try:
            self.request.settimeout(CLIENT_TIMEOUT)
            self.request.sendall(frame(response(None, error=error)))
        except OSError:
            pass


class _Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True
    request_queue_size = 32

    def __init__(self, address, service):
        self.service = service
        self.slots = BoundedSemaphore(32)
        self.last_tick = monotonic()
        self.job_thread = None
        super().__init__(address, _Handler)

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            try:
                request.settimeout(0.1)
                error = ResourceError("SERVICE_BUSY", "The daemon is at its connection limit.", retryable=True)
                request.sendall(frame(response(None, error=error)))
            except OSError:
                pass
            finally:
                self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def service_actions(self):
        now = monotonic()
        if now - self.last_tick >= 1.0:
            self.last_tick = now
            try:
                available = self.job_thread is None or not self.job_thread.is_alive()
                job = self.service.reconcile(take_job=available)
                if job is not None:
                    self.job_thread = Thread(target=self._run_job, args=(job,), daemon=True)
                    self.job_thread.start()
            except Exception:
                LOG.exception("Lease reconciliation could not finish")

    def _run_job(self, job):
        try:
            self.service.run_job(job)
        except Exception:
            LOG.exception("Job state could not be finalized")


def run(socket_path, state_dir, config_path, socket_mode, runner_path=None, p3_path=None):
    uid = os.geteuid()
    if uid == 0:
        raise RuntimeError("Run ermd as an unprivileged user")
    socket_path, state_dir = socket_path.absolute(), state_dir.absolute()
    _directory(socket_path.parent, uid, private=False)
    _directory(state_dir, uid, private=True)
    with _lock(state_dir / "daemon.lock", uid), _lock(socket_path.with_name(socket_path.name + ".lock"), uid):
        _remove_stale_socket(socket_path, uid)
        database = state_dir / "state.sqlite3"
        try:
            _check_path(database, uid, 0o077, stat.S_ISREG)
        except FileNotFoundError:
            config = _read_config(config_path, uid) if config_path else None
        else:
            config = None
        # A previous bootstrap can have created an empty database before failing.
        if config is None and config_path and (not database.exists() or database.stat().st_size == 0):
            config = _read_config(config_path, uid)
        clock, store = Clock(), Store(database)
        store.initialize(config, clock.now())
        runner = UnixSyntheticRunner(runner_path) if runner_path else None
        p3_runner = UnixP3Runner(p3_path) if p3_path else None
        service = Service(store, clock, uid, runner, p3_runner)
        service.reconcile(startup=True)
        with _Server(str(socket_path), service) as server:
            bound = socket_path.lstat()
            try:
                os.chmod(socket_path, socket_mode)
                LOG.info("Listening on %s", socket_path)
                server.serve_forever(poll_interval=0.25)
            finally:
                try:
                    current = socket_path.lstat()
                except FileNotFoundError:
                    pass
                else:
                    if (current.st_dev, current.st_ino) == (bound.st_dev, bound.st_ino):
                        socket_path.unlink()


def _stop(signum, _frame):
    raise KeyboardInterrupt


def main(argv=None):
    parser = argparse.ArgumentParser(prog="ermd", description="Local engineering resource daemon")
    parser.add_argument("--socket", type=Path, default=default_socket())
    parser.add_argument("--state-dir", type=Path, default=default_state())
    parser.add_argument("--config", type=Path, help="protected JSON configuration for initial bootstrap")
    parser.add_argument("--socket-mode", choices=("0600", "0660"), default="0600")
    parser.add_argument("--synthetic-runner-socket", type=Path, help="administrator-owned private synthetic runner socket")
    parser.add_argument("--p3-runner-socket", type=Path, default=os.getenv("ERM_P3_RUNNER_SOCKET"),
                        help="administrator-owned private P3 worker socket")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(name)s: %(message)s")
    os.umask(0o077)
    signal.signal(signal.SIGTERM, _stop)
    try:
        run(args.socket, args.state_dir, args.config, int(args.socket_mode, 8),
            args.synthetic_runner_socket, args.p3_runner_socket)
    except KeyboardInterrupt:
        return 0
    except (OSError, RuntimeError, ResourceError, sqlite3.Error) as error:
        print(f"ermd: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
