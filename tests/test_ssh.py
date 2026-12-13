import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from eng_resource import Client
from eng_resource.protocol import MAX_FRAME, ResourceError, decode_frame, frame
from eng_resource.ssh import MAX_DIAGNOSTICS, SSHTransport
from eng_resource.ssh_bridge import _admission, _relay
from support import ADMIN_UID, Fixture, wire


class SSHTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="erm-ssh-test-")
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.profiles = self.directory / "profiles.json"
        self.profile = {"hostname": "::1", "port": 2222, "user": "fixture-user",
                        "identity_file": str(self.directory / "identity"),
                        "known_hosts_file": str(self.directory / "known hosts")}
        self.profiles.write_text(json.dumps({"fixture": self.profile}))

    def transport(self, script, *, timeout=3):
        transport = SSHTransport("fixture", self.profiles, timeout)
        transport.command = [sys.executable, "-c", script]
        return transport

    def test_fixed_openssh_arguments_and_host_trust(self):
        command = SSHTransport("fixture", self.profiles).command
        self.assertEqual(command[-3:], ["--", "::1", "erm-v1"])
        self.assertIn("UserKnownHostsFile=\"" + self.profile["known_hosts_file"] + "\"", command)
        self.assertIn("-oStrictHostKeyChecking=yes", command)
        self.assertIn("-oClearAllForwardings=yes", command)
        self.assertIn("-oIdentityAgent=none", command)
        for field, value in [("hostname", "-oProxyCommand=example"), ("user", "someone other"),
                             ("identity_file", "/tmp/%d"), ("known_hosts_file", "relative")]:
            with self.subTest(field=field):
                self.profiles.write_text(json.dumps({"fixture": self.profile | {field: value}}))
                with self.assertRaises(ResourceError):
                    SSHTransport("fixture", self.profiles)

    def test_exchange_drains_both_streams_and_checks_request_correlation(self):
        script = """import json, sys
sys.stderr.buffer.write(b'x' * 8192)
request = json.load(sys.stdin)
print(json.dumps({'schema_version': 1, 'request_id': request['request_id'], 'result': {'matched': True}}))
"""
        reply = Client(self.transport(script)).request("host.status", {})
        self.assertEqual(reply["result"], {"matched": True})
        malformed = "import sys; sys.stdin.read(); print('{}')"
        with self.assertRaisesRegex(ResourceError, "invalid response envelope"):
            Client(self.transport(malformed)).request("host.status", {})

    def test_rejects_excess_partial_trailing_and_unsuccessful_exchanges(self):
        candidates = (
            (f"sys.stderr.buffer.write(b'x' * {MAX_DIAGNOSTICS + 1})", "INVALID_RESPONSE"),
            (f"sys.stdout.buffer.write(b'x' * {MAX_FRAME + 1})", "INVALID_RESPONSE"),
            ("sys.stdout.write('{}')", "INVALID_RESPONSE"),
            ("print('{}'); print('{}')", "INVALID_RESPONSE"),
            ("print('{}'); sys.exit(1)", "SERVICE_UNAVAILABLE"),
        )
        for script, code in candidates:
            with self.subTest(script=script), self.assertRaises(ResourceError) as error:
                self.transport("import sys; sys.stdin.read(); " + script).exchange(wire("host.status"))
            self.assertEqual(error.exception.code, code)
        with self.assertRaises(ResourceError) as error:
            self.transport("import time; time.sleep(8)", timeout=0.1).exchange(wire("host.status"))
        self.assertEqual(error.exception.code, "SERVICE_UNAVAILABLE")

    def test_relay_uses_daemon_validation_and_rejects_trailing_bytes_before_forwarding(self):
        fixture = Fixture()
        self.addCleanup(fixture.close)
        transport = fixture.client(ADMIN_UID).transport
        payload = wire("host.status", operation_id=str(uuid4()))
        with tempfile.TemporaryFile() as source, tempfile.TemporaryFile() as output:
            source.write(frame(payload))
            source.seek(0)
            _relay(source.fileno(), output.fileno(), transport)
            output.seek(0)
            self.assertEqual(decode_frame(output.read())["error"]["code"], "INVALID_REQUEST")
        with tempfile.TemporaryFile() as source, tempfile.TemporaryFile() as output:
            source.write(frame(wire("host.status")) + b"x")
            source.seek(0)
            _relay(source.fileno(), output.fileno(), transport)
            output.seek(0)
            self.assertEqual(decode_frame(output.read())["error"]["code"], "INVALID_REQUEST")

    def test_relay_reports_typed_protocol_errors_without_dispatching(self):
        class NoDispatch:
            def exchange(self, request):
                raise AssertionError("The bridge forwarded a rejected envelope.")

        for changes, code in [
            ({"schema_version": 2}, "UNSUPPORTED_VERSION"),
            ({"project": "INVALID"}, "INVALID_REQUEST"),
            ({"operation_id": "not-a-uuid"}, "INVALID_REQUEST"),
        ]:
            with self.subTest(changes=changes), tempfile.TemporaryFile() as source, tempfile.TemporaryFile() as output:
                source.write(frame(wire("host.status") | changes))
                source.seek(0)
                _relay(source.fileno(), output.fileno(), NoDispatch())
                output.seek(0)
                reply = decode_frame(output.read())
                self.assertIsNone(reply["request_id"])
                self.assertEqual(reply["error"]["code"], code)
                self.assertFalse(reply["error"]["retryable"])

    def test_invalid_local_profiles_and_timeouts_are_typed(self):
        os.mkfifo(self.directory / "fifo")
        with self.assertRaisesRegex(ResourceError, "regular file"):
            SSHTransport("fixture", self.directory / "fifo")
        self.profiles.write_text(json.dumps({"fixture": self.profile | {"identity_file": "/tmp/" + chr(0xD800)}}))
        with self.assertRaises(ResourceError):
            SSHTransport("fixture", self.profiles)
        for timeout in (10**1000, float("nan"), float("inf")):
            with self.subTest(timeout_type=type(timeout)), self.assertRaises(ResourceError):
                SSHTransport("fixture", self.profiles, timeout=timeout)

    def test_bridge_refuses_alternative_command_before_opening_sockets_or_locks(self):
        result = subprocess.run(
            [sys.executable, "-m", "eng_resource.ssh_bridge", "--socket", "/missing.sock", "--admission-dir", "/missing"],
            env=os.environ | {"SSH_ORIGINAL_COMMAND": "erm-v1 extra"}, capture_output=True, timeout=2,
        )
        self.assertEqual((result.returncode, result.stdout, result.stderr), (2, b"", b""))

    def test_admission_refuses_third_session_and_recovers_after_release(self):
        for name in ("0.lock", "1.lock"):
            (self.directory / name).touch(mode=0o440)
        inspect = os.fstat

        def fixture_stat(fd):
            return SimpleNamespace(st_uid=0, st_mode=inspect(fd).st_mode)

        with patch("eng_resource.ssh_bridge.os.fstat", side_effect=fixture_stat):
            with _admission(self.directory), _admission(self.directory):
                with self.assertRaises(BlockingIOError), _admission(self.directory):
                    self.fail("A third bridge took an occupied admission slot.")
            with _admission(self.directory):
                pass
