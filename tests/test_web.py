import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from threading import Event, Thread
from unittest.mock import patch
from uuid import uuid4

from eng_resource import Client, ResourceError
from eng_resource.web.monitor import Monitor
from eng_resource.web.server import BrowserServer
from support import INTENT, ROOT, Fixture, camera
from test_synthetic import FixtureRunner


def job_fixture(admin_uid=None):
    config = json.loads((ROOT / "examples/pi-synthetic.json").read_text())
    config["actors"][0]["roles"].append("developer")
    if admin_uid is not None:
        config["actors"][0]["uid"] = admin_uid
    config["rules"].append({
        "rule_id": "fixture-inspection", "effect": "allow", "actions": ["resource.inspect"],
        "projects": ["pi-synthetic"], "roles": ["developer"],
    })
    fixture = Fixture(config)
    fixture.service.runner = FixtureRunner()
    return fixture


class MonitorTests(unittest.TestCase):
    def test_inventory_and_reservations_refresh_and_go_stale(self):
        fixture = Fixture()
        self.addCleanup(fixture.close)
        client = fixture.admin
        monitor = Monitor("lab", "unix", client, 10)

        def resource():
            return next(item for item in monitor.view["resources"] if item["name"] == "sim-camera")

        monitor.refresh()
        self.assertEqual(monitor.view["connectivity"], "online")
        self.assertEqual(resource()["availability"], "available")
        self.assertEqual(resource()["observation_source"], "simulated")
        reservation = client.acquire([camera()], INTENT, 30)
        monitor.refresh()
        self.assertEqual(resource()["availability"], "reserved")
        self.assertEqual(resource()["holds"], (reservation.lease_id,))
        self.assertIn("lease.acquire", {event["action"] for event in monitor.view["events"]})

        with patch.object(client, "host_status", side_effect=ResourceError("SERVICE_UNAVAILABLE", "Offline")):
            monitor.refresh()
        self.assertEqual(monitor.view["connectivity"], "offline")
        self.assertEqual(monitor.view["connection_error"]["message"], "Offline")
        self.assertEqual(resource()["availability"], "reserved")
        self.assertIsNotNone(monitor.view["last_seen"])

        client.release(reservation.lease_id, reservation.revision)
        monitor.refresh()
        self.assertEqual(monitor.view["connectivity"], "online")
        self.assertEqual(resource()["availability"], "available")
        self.assertIsNone(monitor.view["connection_error"])

    def test_audit_discovers_another_principals_job_across_pages(self):
        fixture = job_fixture()
        self.addCleanup(fixture.close)
        submitter = fixture.client(uid=12345)
        observer = Monitor("lab", "unix", fixture.admin, 10)
        owner = Monitor("lab", "ssh", submitter, 10)
        observer.refresh()
        operation = uuid4()
        job = submitter.submit_synthetic(b"pass", operation_id=operation)
        work = fixture.service.reconcile(take_job=True)

        with patch("eng_resource.web.monitor.MAX_PAGE", 3), patch("eng_resource.web.monitor.AUDIT_PAGES_PER_POLL", 1):
            observer.refresh()
            self.assertTrue(observer.view["audit_syncing"])
            for _ in range(12):
                if not observer.view["audit_syncing"]:
                    break
                observer.refresh()
        self.assertFalse(observer.view["audit_syncing"])
        self.assertEqual([(row["job_id"], row["state"]) for row in observer.view["jobs"]], [(job.job_id, "running")])
        with self.assertRaisesRegex(ResourceError, "No visible job"):
            observer.job_details(job.job_id)

        fixture.service.run_job(work)
        submitter.submit_synthetic(b"pass", operation_id=operation)
        observer.refresh()
        owner.refresh()
        self.assertEqual(observer.view["jobs"][0]["state"], "succeeded")
        details = owner.job_details(job.job_id)
        self.assertEqual(details["result"], {"outcome": "completed", "exit_status": 0, "elapsed_ms": 12})
        self.assertNotIn("stdout", details["result"])
        with patch.object(fixture.admin, "list_audit", side_effect=ResourceError("POLICY_DENIED", "No audit access")):
            observer.refresh()
        self.assertEqual(observer.view["jobs"], [])
        self.assertEqual(observer.view["audit_error"]["code"], "POLICY_DENIED")
        self.assertEqual(len(observer.view["resources"]), 1)


    def test_recovered_jobs_count_toward_the_recent_job_window(self):
        fixture = job_fixture()
        self.addCleanup(fixture.close)
        submitter = fixture.client(uid=12345)
        observer = Monitor("lab", "unix", fixture.admin, 10)

        fixture.service.runner.result = None
        abandoned = submitter.submit_synthetic(b"pass")
        fixture.service.run_job(fixture.service.reconcile(take_job=True))
        hold = submitter.get_lease(abandoned.lease_id)
        fixture.admin.resolve_recovery(hold.lease_id, hold.revision, "Fixture worker stopped.")
        self.assertEqual(submitter.get_job(abandoned.job_id).state, "recovery_required")
        pending = submitter.submit_synthetic(b"pass")

        with patch("eng_resource.web.monitor.RECENT_JOBS", 1):
            observer.refresh()
            self.assertEqual([job["state"] for job in observer.view["jobs"]], ["starting", "recovery_required"])
            fixture.service.runner.result = FixtureRunner().result
            fixture.service.run_job(fixture.service.reconcile(take_job=True))
            observer.refresh()
        self.assertEqual([job["job_id"] for job in observer.view["jobs"]], [pending.job_id])

    def test_job_details_share_the_same_sdk_request_slot_as_polling(self):
        fixture = job_fixture()
        self.addCleanup(fixture.close)
        client = fixture.client(uid=12345)
        job = client.submit_synthetic(b"pass")
        monitor = Monitor("lab", "ssh", client, 10)
        monitor.refresh()
        polling = Event()
        release_poll = Event()
        detail_waiting = Event()
        detail_read = Event()
        host_status = client.host_status
        get_job = client.get_job

        def slow_status():
            polling.set()
            if not release_poll.wait(3):
                raise TimeoutError("The poll was not released.")
            return host_status()

        def read_details():
            detail_waiting.set()
            return monitor.job_details(job.job_id)

        def record_job_read(job_id):
            detail_read.set()
            return get_job(job_id)

        with patch.object(client, "host_status", side_effect=slow_status), \
                patch.object(client, "get_job", side_effect=record_job_read), ThreadPoolExecutor(2) as executor:
            poll = executor.submit(monitor.refresh)
            try:
                self.assertTrue(polling.wait(2))
                detail = executor.submit(read_details)
                self.assertTrue(detail_waiting.wait(2))
                self.assertFalse(detail_read.wait(0.1))
            finally:
                release_poll.set()
            poll.result(timeout=3)
            self.assertEqual(detail.result(timeout=3)["state"], "starting")


class BrowserServerTests(unittest.TestCase):
    def test_only_authenticated_loopback_reads_can_reach_the_sdk(self):
        monitor = Monitor("lab", "unix", Client.local("/unused"), 10)
        with BrowserServer(0, {"lab": monitor}, "test-session") as server:
            self.assertEqual(server.server_address[0], "127.0.0.1")
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()

            def request(method, path, headers=None):
                connection = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
                try:
                    connection.request(method, path, headers=headers or {})
                    response = connection.getresponse()
                    return response.status, json.loads(response.read())
                finally:
                    connection.close()

            try:
                auth = {"Authorization": "Bearer test-session"}
                self.assertEqual(request("GET", "/api/snapshot")[0], 401)
                self.assertEqual(request("GET", "/api/snapshot", auth | {"Host": "unrelated.invalid"})[0], 403)
                status, data = request("GET", "/api/snapshot", auth)
                self.assertEqual((status, data["hosts"][0]["connectivity"]), (200, "unknown"))
                self.assertEqual(request("POST", "/api/snapshot", auth)[0], 405)
                self.assertEqual(request("GET", "/api/request?method=job.submit", auth)[0], 404)
                self.assertEqual(request("GET", "/api/job?host=lab&id=bad", auth)[0], 400)
                self.assertEqual(request("GET", "/assets/../server.py", auth)[0], 404)
            finally:
                server.shutdown()
                thread.join(timeout=5)
