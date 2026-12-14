"""Optional Chromium acceptance test for the normal CLI and browser workflow."""

import os
import re
import select
import subprocess
import sys
import unittest
from pathlib import Path
from threading import Event, Thread

from eng_resource.daemon.server import _Server
from support import ROOT
from test_synthetic import FixtureRunner
from test_web import job_fixture


class BlockingRunner(FixtureRunner):
    def __init__(self):
        super().__init__()
        self.finish = Event()

    def run(self, job):
        if not self.finish.wait(20):
            raise TimeoutError("Browser never observed the running job.")
        return super().run(job)


@unittest.skipUnless(os.environ.get("ERM_WEB_BROWSER") == "1", "Enable the optional Chromium test with ERM_WEB_BROWSER=1")
class BrowserWorkflow(unittest.TestCase):
    def test_inspect_inventory_and_observe_another_identitys_job(self):
        from playwright.sync_api import expect, sync_playwright

        fixture = job_fixture(admin_uid=os.getuid())
        self.addCleanup(fixture.close)
        runner = BlockingRunner()
        fixture.service.runner = runner
        # The Unix peer is this operator; the second enrolled identity submits separately.
        socket = Path(fixture.tmp.name) / "erm.sock"
        with _Server(str(socket), fixture.service) as daemon:
            thread = Thread(target=daemon.serve_forever, daemon=True)
            thread.start()
            try:
                with subprocess.Popen(
                    [sys.executable, "-m", "eng_resource.web.server", "--socket", str(socket),
                     "--interval", "2", "--port", "0"],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                    env=os.environ | {"PYTHONPATH": str(ROOT / "src")},
                ) as web:
                    try:
                        ready, _, _ = select.select([web.stdout], [], [], 5)
                        self.assertTrue(ready, "UI CLI did not report a launch URL")
                        launch = web.stdout.readline().strip()
                        if not launch.startswith("Open http://127.0.0.1:"):
                            self.fail(web.stderr.read())
                        with sync_playwright() as playwright:
                            browser = playwright.chromium.launch()
                            page = browser.new_page(viewport={"width": 1280, "height": 900})
                            errors = []
                            page.on("pageerror", lambda error: errors.append(str(error)))
                            page.goto(launch.removeprefix("Open "))
                            expect(page.get_by_role("heading", name="Computer overview")).to_be_visible()
                            computer = page.get_by_role("button", name=re.compile("^pi-synthetic Local Unix"))
                            expect(computer.get_by_text("online", exact=True)).to_be_visible()
                            computer.click()
                            resource = page.get_by_role("button", name=re.compile("^synthetic-python"))
                            expect(resource).not_to_be_visible()
                            computer.click()
                            expect(resource.get_by_text("available", exact=True)).to_be_visible()
                            resource.click()
                            details = page.get_by_role("dialog")
                            expect(details.get_by_text("Simulated inventory")).to_be_visible()
                            page.keyboard.press("Escape")
                            expect(details).not_to_be_visible()
                            self.assertNotIn("#access=", page.url)

                            submitter = fixture.client(uid=12345)
                            job = submitter.submit_synthetic(b"pass")
                            expect(resource.get_by_text("reserved", exact=True)).to_be_visible(timeout=12_000)
                            page.get_by_role("link", name="Jobs").click()
                            job_row = page.get_by_role("button", name=re.compile(f"Job {job.job_id[:8]}"))
                            expect(job_row.get_by_text("running", exact=True)).to_be_visible(timeout=12_000)
                            job_row.click()
                            expect(details.get_by_text(job.job_id, exact=True)).to_be_visible()
                            expect(details.get_by_text("Full job status", exact=False)).to_be_visible()

                            runner.finish.set()
                            expect(details.get_by_text("succeeded", exact=True)).to_be_visible(timeout=12_000)
                            details.get_by_role("button", name="Close details").click()
                            page.get_by_role("link", name="Audit").click()
                            expect(page.get_by_text("job.finish", exact=True)).to_be_visible()
                            page.get_by_role("link", name="Resources").click()
                            expect(resource.get_by_text("available", exact=True)).to_be_visible()

                            page.set_viewport_size({"width": 390, "height": 844})
                            self.assertTrue(page.evaluate("document.documentElement.scrollWidth === innerWidth"))
                            daemon.shutdown()
                            expect(page.get_by_text("offline", exact=True)).to_be_visible(timeout=12_000)
                            expect(resource.get_by_text("unknown", exact=True)).to_be_visible()
                            self.assertEqual(errors, [])
                    finally:
                        web.terminate()
                        web.wait(timeout=5)
            finally:
                runner.finish.set()
                if thread.is_alive():
                    daemon.shutdown()
                thread.join(timeout=5)
