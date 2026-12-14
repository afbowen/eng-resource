import base64
import json
import os
import sqlite3
import subprocess
import sys
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import patch
from uuid import uuid4

from eng_resource import OperatingMode, ResourceError, SyntheticResult
from eng_resource.daemon.config import parse_config
from eng_resource.daemon.server import _Server
from eng_resource.daemon.service import Service
from eng_resource.daemon.store import Store
from eng_resource.protocol import frame
from eng_resource.runner import BOOTSTRAP, STARTED, _launch, _run
from eng_resource.synthetic import MAX_OUTPUT, MAX_SOURCE, NANOSECONDS, RUNNER_REPLY_LIMIT, boot_time_ns, input_bytes
from support import ROOT, Fixture, SimulatedClock


class FixtureRunner:
    def __init__(self):
        self.calls = []
        self.result = SyntheticResult("completed", 0, b"passed\n", b"", False, False, 12)

    def run(self, job):
        self.calls.append(job["job_id"])
        if self.result is None:
            raise ConnectionError("Fixture lost its worker")
        return self.result


class SyntheticJobTests(unittest.TestCase):
    def setUp(self):
        config = json.loads((ROOT / "examples/pi-synthetic.json").read_text())
        self.fixture = Fixture(config)
        self.addCleanup(self.fixture.close)
        self.runner = FixtureRunner()
        self.service = self.fixture.service
        self.service.runner = self.runner
        self.operator = self.fixture.client(uid=12345)

    def test_same_operation_starts_once_and_returns_correlated_audited_result(self):
        operation = uuid4()
        source = b"print('example')\n"
        job = self.operator.submit_synthetic(source, operation_id=operation)
        self.assertEqual(job.state, "starting")
        self.assertEqual(self.operator.submit_synthetic(source, operation_id=operation), job)
        with self.assertRaises(ResourceError) as changed:
            self.operator.submit_synthetic(b"pass", operation_id=operation)
        self.assertEqual(changed.exception.code, "OPERATION_ID_REUSED")
        with self.assertRaises(ResourceError) as overlap:
            self.operator.submit_synthetic(source)
        self.assertIn(overlap.exception.code, {"RESOURCE_CONFLICT", "POLICY_LIMIT"})
        lease = self.operator.get_lease(job.lease_id)
        with self.assertRaises(ResourceError) as release:
            self.operator.release(lease.lease_id, lease.revision)
        self.assertEqual(release.exception.code, "JOB_MANAGED_LEASE")
        work = self.service.reconcile(take_job=True)
        self.assertEqual(self.operator.get_job(job.job_id).state, "running")
        self.assertIsNone(self.service.reconcile(take_job=True))
        self.service.run_job(work)
        result = self.operator.get_job(job.job_id)
        self.assertEqual((result.state, result.result.stdout), ("succeeded", b"passed\n"))
        self.assertEqual(self.operator.get_lease(job.lease_id).state.value, "released")
        self.assertEqual(self.operator.submit_synthetic(source, operation_id=operation), job)
        self.assertEqual(self.runner.calls, [job.job_id])
        audit = self.operator.list_audit().items
        self.assertTrue(any(event.action == "job.finish" and event.details["job_id"] == job.job_id for event in audit))
        self.assertTrue(all("passed" not in str(event.details) for event in audit))

    def test_standing_grant_is_limited_by_identity_profile_and_operating_mode(self):
        def rejected(client, code):
            with self.assertRaises(ResourceError) as error:
                client.submit_synthetic(b"pass\n")
            self.assertEqual(error.exception.code, code)

        rejected(self.fixture.admin, "POLICY_DENIED")
        job = self.operator.submit_synthetic(b"pass\n")
        with self.assertRaises(ResourceError) as invisible:
            self.fixture.admin.get_job(job.job_id)
        self.assertEqual(invisible.exception.code, "JOB_NOT_FOUND")
        self.fixture.admin.set_mode(OperatingMode.INSPECTION_ONLY, 1)
        rejected(self.operator, "POLICY_DENIED")
        self.service.runner = None
        rejected(self.operator, "ENFORCEMENT_UNAVAILABLE")

    def test_runner_loss_and_daemon_restart_retain_the_lease_until_recovery(self):
        for restart in (False, True):
            with self.subTest(restart=restart):
                job = self.operator.submit_synthetic(b"pass")
                dispatch = self.service.reconcile(take_job=True)
                if restart:
                    replacement = Service(self.fixture.store, self.fixture.clock, self.fixture.admin.transport.uid, self.runner)
                    replacement.reconcile(startup=True)
                    self.assertIsNone(replacement.reconcile(take_job=True))
                else:
                    self.runner.result = None
                    self.service.run_job(dispatch)
                self.assertEqual(self.operator.get_job(job.job_id).state, "recovery_required")
                hold = self.operator.get_lease(job.lease_id)
                self.assertEqual(hold.state.value, "quarantined")
                with self.assertRaises(ResourceError):
                    self.operator.submit_synthetic(b"pass")
                self.fixture.admin.resolve_recovery(hold.lease_id, hold.revision, "Fixture worker is stopped.")
                self.assertEqual(self.operator.get_lease(hold.lease_id).state.value, "released")
        self.assertEqual(len(self.runner.calls), 1)

    def test_delayed_dispatch_never_reaches_the_runner(self):
        job = self.operator.submit_synthetic(b"pass", timeout_seconds=1)
        dispatch = self.service.reconcile(take_job=True)
        self.fixture.clock.advance(6)
        self.service.run_job(dispatch)
        self.assertEqual(self.runner.calls, [])
        self.assertEqual(self.operator.get_job(job.job_id).state, "recovery_required")
        self.assertEqual(self.operator.get_lease(job.lease_id).state.value, "quarantined")

    def test_schema_one_state_is_preserved_by_job_schema_migration(self):
        status = self.fixture.admin.host_status()
        with sqlite3.connect(self.fixture.store.path) as db:
            db.execute("DROP TABLE job_artifacts")
            db.execute("DROP TABLE jobs")
            db.execute("PRAGMA user_version = 1")
        self.fixture.store.initialize(None, self.fixture.clock.now())
        self.assertEqual(self.fixture.admin.host_status(), status)
        self.assertEqual(self.operator.submit_synthetic(b"pass").state, "starting")

    def test_schema_two_synthetic_results_survive_p3_migration(self):
        submitted = self.operator.submit_synthetic(b"pass")
        self.service.run_job(self.service.reconcile(take_job=True))
        completed = self.operator.get_job(submitted.job_id)
        with sqlite3.connect(self.fixture.store.path) as db:
            db.execute("DROP TABLE job_artifacts")
            db.execute("ALTER TABLE jobs DROP COLUMN spec")
            db.execute("ALTER TABLE jobs DROP COLUMN profile")
            db.execute("ALTER TABLE jobs RENAME COLUMN input_sha256 TO source_sha256")
            db.execute("PRAGMA user_version = 2")
        self.fixture.store.initialize(None, self.fixture.clock.now())
        self.assertEqual(self.operator.get_job(submitted.job_id), completed)

    def test_exact_source_and_result_budgets(self):
        maximum = base64.b64encode(b"#" * MAX_SOURCE).decode()
        self.assertEqual(len(input_bytes(maximum)), MAX_SOURCE)
        for source in (b"#" * (MAX_SOURCE + 1), b"# coding: latin-1", b"\xef\xbb\xbfpass", b"\xff\xfe"):
            with self.subTest(source=source[:16]), self.assertRaises(ResourceError):
                input_bytes(base64.b64encode(source).decode())
        with self.assertRaises(ResourceError):
            self.operator.submit_synthetic(b"pass", timeout_seconds=True)
        result = SyntheticResult("completed", 0, b"\xff" * MAX_OUTPUT, b"\x1b" * MAX_OUTPUT, False, False, 1)
        wire = {"job_id": str(uuid4()), "source_sha256": "f" * 64, "result": result.to_wire()}
        self.assertLessEqual(len(frame(wire)), RUNNER_REPLY_LIMIT)
        self.assertEqual(SyntheticResult.from_wire(wire["result"]), result)


class SyntheticCaptureTests(unittest.TestCase):
    def launch(self, script, timeout=3):
        def command(runtime, source, policy, status_fd, dispatch_before_ns):
            return [sys.executable, "-c", script, str(status_fd)]
        with patch("eng_resource.runner._command", side_effect=command), patch("eng_resource.runner._filter"):
            deadline = boot_time_ns() + timeout * NANOSECONDS
            return _launch((None, None, None, None), b"pass", deadline, deadline)

    def test_output_caps_and_exact_exit_are_verified_independently_of_launcher(self):
        for count, outcome in [(MAX_OUTPUT, "completed"), (MAX_OUTPUT + 1, "output_limit")]:
            script = (
                "import os, sys\n"
                f"sys.stdout.buffer.write({STARTED!r} + b'x' * {count}); sys.stdout.buffer.flush()\n"
                "os.write(int(sys.argv[1]), b'{\"child-pid\":12}\\n{\"exit-code\":7}\\n')\n"
                "sys.exit(7)"
            )
            sample = self.launch(script)
            self.assertEqual(sample[:3], (outcome, 7 if outcome == "completed" else None, b"x" * MAX_OUTPUT))
            self.assertEqual(sample[-1], (outcome == "output_limit", False))

    def test_setup_failure_does_not_echo_launcher_output_and_timeout_reaps_process(self):
        startup_failure = "import sys; sys.stderr.write('private fixture diagnostic'); sys.exit(7)"
        self.assertEqual(self.launch(startup_failure), ("sandbox_error", None, b"", b"", (False, False)))
        stalled = f"import sys, time; sys.stdout.buffer.write({STARTED!r}); sys.stdout.flush(); time.sleep(8)"
        self.assertEqual(self.launch(stalled, timeout=1)[:2], ("timed_out", None))

    def test_cleanup_uncertainty_prevents_a_terminal_result(self):
        with patch("eng_resource.runner._manifest", side_effect=RuntimeError), \
                patch("eng_resource.runner._members", return_value={-1}), \
                patch("eng_resource.runner.CLEANUP_SECONDS", 0):
            with self.assertRaisesRegex(RuntimeError, "cleanup was not confirmed"):
                _run(b"pass", 3, boot_time_ns() + NANOSECONDS, Path("/unused"), Path("/unused"))

    def test_runner_and_bootstrap_decline_an_expired_dispatch(self):
        expired = boot_time_ns() - 1
        with patch("eng_resource.runner._manifest") as manifest, \
                patch("eng_resource.runner._members", return_value={os.getpid()}):
            result = _run(b"pass", 3, expired, Path("/unused"), Path("/unused"))
        manifest.assert_not_called()
        self.assertEqual(result.outcome, "sandbox_error")
        bootstrap = subprocess.run([sys.executable, "-c", BOOTSTRAP, str(expired)], capture_output=True, timeout=3)
        self.assertEqual(bootstrap.returncode, 1)
        self.assertEqual((bootstrap.stdout, bootstrap.stderr), (b"", b""))


class SyntheticCLITests(unittest.TestCase):
    def test_submit_and_retrieve_using_cli_over_a_real_unix_socket(self):
        config = json.loads((ROOT / "examples/pi-synthetic.json").read_text())
        config["actors"] = [config["actors"][1] | {"uid": os.getuid()}]
        with TemporaryDirectory(prefix="erm-job-cli-") as temporary:
            path = Path(temporary)
            clock, store = SimulatedClock(), Store(path / "state.sqlite3")
            store.initialize(parse_config(config, 12345), clock.now())
            service = Service(store, clock, 12345, FixtureRunner())
            socket_path = path / "erm.sock"

            def cli(*args):
                completed = subprocess.run(
                    [sys.executable, "-m", "eng_resource.cli", "--socket", str(socket_path), "--json", *args],
                    capture_output=True, timeout=5, env=os.environ | {"PYTHONPATH": str(ROOT / "src")},
                )
                self.assertEqual(completed.returncode, 0, completed.stdout)
                return json.loads(completed.stdout)["result"]

            with _Server(str(socket_path), service) as server:
                thread = Thread(target=server.serve_forever, daemon=True)
                thread.start()
                try:
                    job = cli("job", "submit", "--source", str(ROOT / "examples/synthetic_smoke.py"))
                    stop = time.monotonic() + 5
                    while time.monotonic() < stop:
                        result = cli("job", "status", job["job_id"])
                        if result["state"] == "succeeded":
                            break
                        time.sleep(0.05)
                    self.assertEqual(result["state"], "succeeded")
                    self.assertEqual(base64.b64decode(result["result"]["stdout_b64"]), b"passed\n")
                finally:
                    server.shutdown()
                    thread.join(timeout=5)
