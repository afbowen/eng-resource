import base64
import io
import json
import stat
import unittest
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from eng_resource import ResourceError, p3
from eng_resource.cli import _save_artifact
from eng_resource.protocol import MAX_FRAME, frame
from support import ROOT, Fixture


class CaptureFixture:
    def __init__(self):
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w") as archive:
            archive.writestr("fixture", b"synthetic archive")
        self.data = stream.getvalue()
        self.calls = []
        self.fail = False

    def run(self, job):
        self.calls.append(job["job_id"])
        if self.fail:
            raise ConnectionError("Lost worker")
        return self.data


class P3Jobs(unittest.TestCase):
    def setUp(self):
        config = json.loads((ROOT / "examples/pi-p3.json").read_text())
        self.fixture = Fixture(config)
        self.addCleanup(self.fixture.close)
        self.binding = config["resources"][0]["binding"]
        self.worker = CaptureFixture()
        self.service = self.fixture.service
        self.service.p3_runner = self.worker
        self.client = self.fixture.client(uid=12346)
        mock = patch("eng_resource.p3.present", return_value=True)
        self.present = mock.start()
        self.addCleanup(mock.stop)

    def test_replay_exclusive_hold_artifact_ownership_and_cleanup(self):
        operation = uuid4()
        job = self.client.submit_p3("thermal-master-p3", operation_id=operation)
        self.assertEqual(job["state"], "starting")
        self.assertEqual(job, self.client.submit_p3("thermal-master-p3", operation_id=operation))
        with self.assertRaises(ResourceError) as blocked:
            self.client.submit_p3("thermal-master-p3")
        self.assertEqual(blocked.exception.code, "POLICY_LIMIT")
        dispatch = self.service.reconcile(take_job=True)
        self.assertEqual(dispatch["spec"]["binding"], self.binding)
        self.assertEqual(dispatch["spec"]["binding_generation"], 1)
        self.service.run_job(dispatch)
        status = self.client.get_p3_job(job["job_id"])
        self.assertEqual(status["state"], "succeeded")
        self.assertEqual(status["result"]["artifact"], p3.artifact(self.worker.data))
        self.assertEqual(self.client.get_p3_artifact(job["job_id"]), (p3.artifact(self.worker.data), self.worker.data))
        with self.assertRaises(ResourceError) as hidden:
            self.fixture.admin.get_p3_artifact(job["job_id"])
        self.assertEqual(hidden.exception.code, "JOB_NOT_FOUND")
        self.assertEqual(self.client.get_lease(job["lease_id"]).state.value, "released")
        self.assertEqual(self.worker.calls, [job["job_id"]])

    def test_missing_worker_and_absent_binding_fail_closed(self):
        self.service.p3_runner = None
        with self.assertRaises(ResourceError) as unconfigured:
            self.client.submit_p3("thermal-master-p3")
        self.assertEqual(unconfigured.exception.code, "ENFORCEMENT_UNAVAILABLE")
        self.service.p3_runner = self.worker
        self.present.return_value = False
        self.assertEqual(self.client.get_resource("thermal-master-p3").presence, "absent")
        with self.assertRaises(ResourceError) as absent:
            self.client.submit_p3("thermal-master-p3")
        self.assertEqual(absent.exception.code, "RESOURCE_UNAVAILABLE")

    def test_lost_worker_and_disconnected_binding_do_not_release_holds(self):
        for disconnect in (True, False):
            with self.subTest(disconnect=disconnect):
                self.present.return_value = True
                job = self.client.submit_p3("thermal-master-p3")
                dispatch = self.service.reconcile(take_job=True)
                self.present.return_value = not disconnect
                self.worker.fail = not disconnect
                self.service.run_job(dispatch)
                self.assertEqual(self.client.get_p3_job(job["job_id"])["state"], "recovery_required")
                lease = self.client.get_lease(job["lease_id"])
                self.assertEqual(lease.state.value, "quarantined")
                self.fixture.admin.resolve_recovery(lease.lease_id, lease.revision, "Fixture handles are closed.")
        self.assertEqual(self.worker.calls, [job["job_id"]])


class P3BindingAndArtifact(unittest.TestCase):
    binding = {"vendor_id": "3474", "product_id": "45a2", "usb_path": "1-1.2", "serial": "fixture"}

    def test_live_discovery_uses_the_enrolled_port_and_standard_serial(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            port = root / self.binding["usb_path"]
            port.mkdir()
            for attribute, value in {"idVendor": "3474", "idProduct": "45a2", "serial": "fixture"}.items():
                (port / attribute).write_text(value + "\n")
            self.assertTrue(p3.present(self.binding, root))
            (port / "serial").write_text("different\n")
            self.assertFalse(p3.present(self.binding, root))

    def test_port_of_the_opened_descriptor_must_match(self):
        def conninfo(fd, ioctl, data, mutable):
            self.assertEqual((fd, ioctl, mutable), (3, 0x80185520, True))
            p3.CONNINFO.pack_into(data, 0, 24, 1, 6, 3, 2, 1, 2, 0, 0, 0, 0, 0)
        with patch("eng_resource.p3.os.fstat", return_value=SimpleNamespace(st_mode=stat.S_IFCHR)):
            with patch("eng_resource.p3.fcntl.ioctl", side_effect=conninfo):
                p3.verify_port(3, self.binding)
                with self.assertRaises(RuntimeError):
                    p3.verify_port(3, self.binding | {"usb_path": "1-1.3"})

    def test_worker_cgroup_drain_is_required(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            unit = "eng-resource-p3@1-2000-999.service"
            group = root / unit
            group.mkdir()
            events = group / "cgroup.events"
            events.write_text("populated 0\n")
            p3.wait_for_worker_drain(unit, root)
            events.write_text("populated 1\n")
            with patch("eng_resource.p3.time.monotonic", side_effect=[0, 0.5, 2.1]):
                with self.assertRaises(RuntimeError):
                    p3.wait_for_worker_drain(unit, root)
            with self.assertRaises(ResourceError):
                p3.wait_for_worker_drain("../eng-resource-p3@1-2000-999.service", root)

    def test_artifact_frame_limit_and_no_overwrite(self):
        data = b"PK\x03\x04" + b"x" * (p3.MAX_ARTIFACT - 4)
        metadata = p3.artifact(data)
        result = metadata | {"data_b64": base64.b64encode(data).decode("ascii")}
        self.assertLess(len(frame({"result": result})), MAX_FRAME)
        with TemporaryDirectory() as temporary:
            output = Path(temporary) / "captured.npz"
            self.assertEqual(_save_artifact(output, result), metadata)
            self.assertEqual(output.read_bytes(), data)
            self.assertEqual(output.stat().st_mode & 0o777, 0o600)
            for candidate in (result, result | {"sha256": "0" * 64}):
                with self.assertRaises(ResourceError):
                    _save_artifact(output, candidate)
            self.assertEqual(output.read_bytes(), data)
