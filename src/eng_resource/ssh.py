"""Restricted OpenSSH transport for the existing daemon protocol."""

import os
import re
import selectors
import stat
import subprocess
import time
from ipaddress import ip_address
from pathlib import Path

from .protocol import MAX_FRAME, ResourceError, bad, decode, fields, frame, name, whole

COMMAND = "erm-v1"
MAX_DIAGNOSTICS = 8192
MAX_PROFILE = 16384
SSH_OPTIONS = (
    "-F", "/dev/null", "-T", "-oBatchMode=yes", "-oIdentitiesOnly=yes", "-oIdentityAgent=none",
    "-oPreferredAuthentications=publickey", "-oClearAllForwardings=yes", "-oControlPath=none",
    "-oGlobalKnownHostsFile=/dev/null", "-oStrictHostKeyChecking=yes", "-oUpdateHostKeys=no",
    "-oVerifyHostKeyDNS=no", "-oConnectTimeout=4",
)


def decode_frame(data):
    if len(data) > MAX_FRAME or not data.endswith(b"\n") or data.count(b"\n") != 1:
        raise bad("Expected one complete protocol frame.")
    return decode(data[:-1])


def _path(value, label):
    if (not isinstance(value, str) or not value or not Path(value).is_absolute()
            or any(ord(char) < 32 or 127 <= ord(char) < 160 or 0xD800 <= ord(char) <= 0xDFFF for char in value)
            or any(char in value for char in '\0\r\n\t%"\\$`')):
        raise bad(f"{label} must be an absolute path without SSH substitutions or control characters.")
    return value


def _endpoint(value):
    if isinstance(value, str):
        try:
            if "%" not in value:
                return str(ip_address(value))
        except ValueError:
            pass
        if re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9.-]{0,251}[a-zA-Z0-9.])?", value, re.ASCII):
            return value
    raise bad("SSH hostname must be a DNS name or IP address.")


def _ssh_command(alias, profile_path):
    name(alias, "host alias")
    try:
        fd = os.open(profile_path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
        with os.fdopen(fd, "rb") as source:
            if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
                raise bad("The SSH host profile must be a regular file.")
            data = source.read(MAX_PROFILE + 1)
    except (OSError, ValueError) as error:
        raise bad("Could not read the SSH host profile file.") from error
    if len(data) > MAX_PROFILE:
        raise bad("The SSH host profile file is too large.")
    profiles = decode(data)
    if not isinstance(profiles, dict) or alias not in profiles:
        raise bad("No SSH host profile matches the selected alias.")
    profile = profiles[alias]
    fields(profile, ("hostname", "user", "identity_file", "known_hosts_file"), ("port",))
    host = _endpoint(profile["hostname"])
    user = name(profile["user"], "SSH Unix user")
    port = whole(profile.get("port", 22), "SSH port", 1, 65535)
    identity = _path(profile["identity_file"], "SSH identity file")
    known_hosts = _path(profile["known_hosts_file"], "SSH known-hosts file")
    return ["/usr/bin/ssh", *SSH_OPTIONS, "-i", identity,
            "-o", f'UserKnownHostsFile="{known_hosts}"', "-l", user, "-p", str(port), "--", host, COMMAND]


def _pipes(process, request, deadline):
    pending = memoryview(request)
    output = bytearray()
    diagnostics = bytearray()
    with selectors.DefaultSelector() as selector:
        for stream, mask in ((process.stdin, selectors.EVENT_WRITE), (process.stdout, selectors.EVENT_READ),
                             (process.stderr, selectors.EVENT_READ)):
            os.set_blocking(stream.fileno(), False)
            selector.register(stream, mask)
        while selector.get_map():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError
            for key, mask in selector.select(remaining):
                stream = key.fileobj
                if mask == selectors.EVENT_WRITE:
                    try:
                        pending = pending[os.write(key.fd, pending[:65536]):]
                    except BrokenPipeError:
                        pending = memoryview(b"")
                    except BlockingIOError:
                        continue
                    if pending:
                        continue
                else:
                    buffer, maximum = ((output, MAX_FRAME) if stream is process.stdout
                                       else (diagnostics, MAX_DIAGNOSTICS))
                    try:
                        block = os.read(key.fd, min(65536, maximum - len(buffer) + 1))
                    except BlockingIOError:
                        continue
                    if block:
                        buffer.extend(block)
                        if len(buffer) > maximum:
                            raise ResourceError("INVALID_RESPONSE", "The SSH reply or diagnostic stream exceeded its limit.")
                        continue
                selector.unregister(stream)
                stream.close()
    remaining = deadline - time.monotonic()
    return output, process.wait(timeout=max(0, remaining))


class SSHTransport:
    """Use one authenticated SSH session for each daemon request."""

    def __init__(self, alias, profile_path, timeout=15.0):
        if type(timeout) not in (int, float) or not 0 < timeout <= 60:
            raise bad("SSH exchange timeout must be between zero and 60 seconds.")
        self.command = _ssh_command(alias, profile_path)
        self.timeout = timeout

    def exchange(self, request):
        payload = frame(request)
        deadline = time.monotonic() + self.timeout
        try:
            with subprocess.Popen(self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  env={"LANG": "C", "PATH": "/usr/bin:/bin"}) as process:
                try:
                    reply, status = _pipes(process, payload, deadline)
                finally:
                    if process.poll() is None:
                        process.kill()
        except (OSError, subprocess.TimeoutExpired) as error:
            raise ResourceError("SERVICE_UNAVAILABLE", "SSH exchange failed or timed out. Check the enrolled host, key and bridge.",
                                retryable=True) from error
        if status != 0:
            raise ResourceError("SERVICE_UNAVAILABLE", "SSH or the restricted bridge exited unsuccessfully. Check enrollment and host trust.",
                                retryable=True)
        try:
            return decode_frame(reply)
        except ResourceError as error:
            raise ResourceError("INVALID_RESPONSE", "SSH returned an incomplete or invalid daemon frame.") from error
