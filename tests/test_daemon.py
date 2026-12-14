from concurrent.futures import ThreadPoolExecutor
import json
import os
import select
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from pathlib import Path
from uuid import uuid4

from eng_resource import Client, LeaseState, ResourceError
from eng_resource.protocol import MAX_FRAME, decode

from support import ADMIN_UID, INTENT, ROOT, Fixture, camera, example, workspace


ENV = os.environ | {"PYTHONPATH": str(ROOT / "src")}


@unittest.skipIf(os.geteuid() == 0, "The foreground daemon requires an unprivileged UID")
class DaemonTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory(prefix="erm-unix-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.socket = self.root / "run" / "erm.sock"
        self.config = self.root / "config.json"
        self.config.write_text(json.dumps(example()))
        self.config.chmod(0o600)
        self.argv = [sys.executable, "-m", "eng_resource.daemon.server", "--socket", str(self.socket),
                     "--state-dir", str(self.root / "state"), "--config", str(self.config)]
        self.client = Client.local(self.socket)

    def start(self, *, registered=True):
        daemon = subprocess.Popen(self.argv, env=ENV, cwd=ROOT, stderr=subprocess.PIPE, text=True)
        self.addCleanup(self.stop, daemon)
        for _ in range(100):
            if daemon.poll() is not None:
                self.fail(daemon.stderr.read())
            try:
                self.client.host_status()
            except ResourceError as error:
                if error.code == "UNAUTHENTICATED" and not registered:
                    return daemon
                if error.code != "SERVICE_UNAVAILABLE":
                    raise
            else:
                self.assertTrue(registered)
                return daemon
            time.sleep(0.03)
        self.fail("Daemon did not become ready")

    @staticmethod
    def stop(proc):
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
        proc.stderr.close()

    def cli(self, *words):
        proc = subprocess.run([sys.executable, "-m", "eng_resource.cli", "--socket", str(self.socket), "--json", *words],
                              cwd=ROOT, env=ENV, capture_output=True, text=True, timeout=8)
        return proc, json.loads(proc.stdout)

    def raw(self, data):
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.settimeout(5)
            connection.connect(str(self.socket))
            connection.sendall(data)
            with connection.makefile("rb") as stream:
                return json.loads(stream.readline(MAX_FRAME + 1))

    def test_cli_sdk_and_versioned_errors_over_real_unix_socket(self):
        self.start()
        proc, response = self.cli("resource", "list", "--limit", "1")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(response["result"]["items"][0]["resource_id"], self.client.list_resources(limit=1).items[0].resource_id)
        proc, reply = self.cli("lease", "acquire", "--claim", "sim-camera:capture:exclusive", "--ttl", "30", "--intent", "test_execute")
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(len(self.client.get_lease(reply["result"]["lease_id"]).claims), 2)
        proc, reply = self.cli("lease", "acquire", "--claim", "sim-dataset:read:exclusive", "--ttl", "30", "--intent", "test_execute")
        self.assertEqual(proc.returncode, 4)
        self.assertEqual(reply["error"]["code"], "RESOURCE_CONFLICT")
        invalid = self.raw(b'{"schema_version":1,"schema_version":1}\n')
        self.assertEqual(invalid["error"]["code"], "INVALID_REQUEST")
        unsupported = self.raw(b'{"schema_version":2,"request_id":"test","method":"host.status","params":{}}\n')
        self.assertEqual(unsupported["error"]["code"], "UNSUPPORTED_VERSION")
        proc, reply = self.cli("lease", "acquire", "--claim", "incomplete", "--intent", "develop", "--ttl", "20")
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(reply["error"]["code"], "INVALID_REQUEST")
        self.assertEqual(proc.stderr, "")

    def test_kernel_identity_overrides_payload(self):
        config = example()
        config["actors"][0]["uid"] = os.getuid() + 1
        self.config.write_text(json.dumps(config))
        self.start(registered=False)
        proc, reply = self.cli("host", "status")
        self.assertEqual(proc.returncode, 3)
        self.assertEqual(reply["error"]["code"], "UNAUTHENTICATED")
        forged = self.raw(b'{"schema_version":1,"request_id":"forge","method":"host.status","params":{},"uid":1000}\n')
        self.assertEqual(forged["error"]["code"], "INVALID_REQUEST")

    def test_independent_cli_processes_compete_for_one_bundle(self):
        self.start()

        def request(_):
            proc, reply = self.cli("lease", "acquire", "--claim", "sim-camera:capture:exclusive",
                                   "--claim", "sim-dataset:read:exclusive", "--ttl", "30", "--intent", "test_execute")
            return proc.returncode, reply

        with ThreadPoolExecutor(max_workers=6) as clients:
            results = list(clients.map(request, range(6)))
        self.assertEqual(sorted(code for code, _ in results), [0, 4, 4, 4, 4, 4])
        winner = next(reply["result"] for code, reply in results if code == 0)
        self.assertEqual(len(winner["claims"]), 2)
        self.assertEqual([item.lease_id for item in self.client.list_leases().items], [winner["lease_id"]])

    def test_killed_worker_and_daemon_preserve_uncertain_hold(self):
        daemon = self.start()
        child = subprocess.Popen([sys.executable, "-c", """
import signal
import sys
from eng_resource import Claim, Client, Intent, LeaseMode
claim = Claim('sim-workspace', 'edit', LeaseMode.EXCLUSIVE)
lease = Client.local(sys.argv[1]).acquire([claim], Intent.DEVELOP, 30)
print(lease.lease_id, flush=True)
signal.pause()
""", str(self.socket)], env=ENV, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(child.stdout.close)
        self.addCleanup(self.stop, child)
        self.assertTrue(select.select([child.stdout], [], [], 6)[0], "Worker did not acquire its lease")
        lease_id = child.stdout.readline().strip()
        child.kill()
        child.wait(timeout=5)
        self.assertEqual(self.client.get_lease(lease_id).state, LeaseState.ACTIVE)
        daemon.kill()
        daemon.wait(timeout=5)
        self.start()
        lost = self.client.get_lease(lease_id)
        self.assertEqual(lost.reason, "DAEMON_RESTART")
        with self.assertRaises(ResourceError) as denied:
            self.client.acquire([workspace()], INTENT, 30)
        self.assertEqual(denied.exception.code, "RESOURCE_QUARANTINED")
        self.client.resolve_recovery(lost.lease_id, lost.revision, "Fixture worker and its writes ended")
        replacement = self.client.acquire([workspace()], INTENT, 30)
        self.assertNotEqual(replacement.lease_id, lease_id)

    def test_daemon_refuses_duplicate_state_owner_and_unsafe_socket_path(self):
        self.start()
        duplicate = subprocess.run(self.argv, env=ENV, cwd=ROOT, capture_output=True, text=True, timeout=8)
        self.assertEqual(duplicate.returncode, 1)
        self.assertIn("Another daemon owns", duplicate.stderr)
        unsafe = self.root / "other" / "socket"
        unsafe.parent.mkdir(mode=0o700)
        unsafe.write_text("preserve")
        result = subprocess.run(self.argv + ["--socket", str(unsafe), "--state-dir", str(self.root / "other-state")],
                                env=ENV, cwd=ROOT, capture_output=True, text=True, timeout=8)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(unsafe.read_text(), "preserve")


class CrashTests(unittest.TestCase):
    def test_crash_before_commit_and_after_commit_before_reply(self):
        fixture = Fixture()
        self.addCleanup(fixture.close)
        arguments = [sys.executable, "-c", """
import json
import os
import sys
from pathlib import Path
from eng_resource.daemon.service import Context, Service
from eng_resource.daemon.store import Store
from support import SimulatedClock, wire

path, uid, operation_id, stage = sys.argv[1:]
service = Service(Store(Path(path)), SimulatedClock(), int(uid))
if stage == 'before':
    audit_decision = Context.decision
    def crash_after_audit(ctx, *args, **kwargs):
        audit_decision(ctx, *args, **kwargs)
        os._exit(73)
    Context.decision = crash_after_audit
response = service.handle(int(uid), wire('lease.acquire', {
    'claims': [{'resource': 'sim-camera', 'capability': 'capture', 'mode': 'exclusive'}],
    'intent': 'test_execute', 'ttl_seconds': 30, 'require_enforcement': False,
}, operation_id=operation_id))
if 'result' not in response:
    sys.exit(json.dumps(response))
os._exit(74)
""", str(fixture.store.path), str(ADMIN_UID)]
        child_env = ENV | {"PYTHONPATH": f"{ENV['PYTHONPATH']}:{ROOT / 'tests'}"}
        operation_id = uuid4()
        for stage, status, holds in (("before", 73, 0), ("after", 74, 1)):
            killed = subprocess.run(arguments + [str(operation_id), stage], cwd=ROOT, env=child_env,
                                    capture_output=True, text=True, timeout=8)
            self.assertEqual(killed.returncode, status, killed.stderr)
            with fixture.store.transaction() as db:
                self.assertEqual(db.execute("SELECT count(*) FROM leases").fetchone()[0], holds)
                self.assertEqual(db.execute("SELECT count(*) FROM operations").fetchone()[0], holds)
                self.assertEqual(db.execute("SELECT count(*) FROM audit").fetchone()[0], holds)
        replayed = fixture.admin.acquire([camera()], INTENT, 30, operation_id)
        self.assertEqual(fixture.admin.list_leases().items, (replayed,))

    def test_parser_limits_and_nonfinite_json(self):
        for data in (b'{"foo":3e999}', b'{"foo":NaN}', b'{"bad":"\xFF"}', b'{"foo":1,"foo":2}'):
            with self.subTest(data=data), self.assertRaises(ResourceError):
                decode(data)

    def test_corrupt_persisted_configuration_fails_closed(self):
        fixture = Fixture()
        self.addCleanup(fixture.close)
        with fixture.store.transaction() as db:
            db.execute("UPDATE host SET config = '{}' WHERE singleton = 1")
        with self.assertRaises(ResourceError) as result:
            fixture.admin.acquire([camera()], INTENT, 30)
        self.assertEqual(result.exception.code, "STORAGE_FAILURE")
