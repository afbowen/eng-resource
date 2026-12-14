"""Collect authorized browser data through the public SDK."""

from collections import deque
from dataclasses import asdict
from datetime import datetime, timezone
from threading import Event, Lock, Thread

from ..client import Client
from ..protocol import MAX_PAGE, ResourceError

AUDIT_PAGES_PER_POLL = 4
RECENT_EVENTS = 50
RECENT_JOBS = 50
INSPECTION_ACTIONS = {"host.status", "resource.list", "resource.show", "lease.list",
                      "lease.show", "job.status", "audit.list"}
JOB_STATES = {
    "job.submit": "starting",
    "job.start": "running",
    "job.recovery": "recovery_required",
    "job.finish": None,
}
CURRENT_JOB_STATES = {"starting", "running"}
ACCESS_ERRORS = {"UNAUTHENTICATED", "POLICY_DENIED", "INVALID_REQUEST"}


def _now():
    return datetime.now(timezone.utc).isoformat()


def _error(error):
    return {"code": error.code, "message": str(error)}


class Monitor:
    def __init__(self, label: str, transport: str, client: Client, interval: int):
        self.client = client
        self.request_lock = Lock()
        self.interval = interval
        self.stopped = Event()
        self.worker = Thread(target=self._poll, name=f"erm-web:{label}", daemon=True)
        self.view = {
            "label": label, "transport": transport, "connectivity": "unknown",
            "host": None, "checked_at": None, "last_seen": None, "connection_error": None,
            "resources": [], "resource_error": None, "events": [], "jobs": [],
            "audit_error": None, "audit_syncing": False,
        }
        self.scope = None
        self._reset_audit()

    def _reset_audit(self):
        self.cursor = None
        self.events = deque(maxlen=RECENT_EVENTS)
        self.jobs = {}

    def _poll(self):
        while not self.stopped.is_set():
            self.refresh()
            self.stopped.wait(self.interval)

    def _read(self, call, *args, **kwargs):
        try:
            with self.request_lock:
                return call(*args, **kwargs)
        except (KeyError, TypeError, ValueError) as error:
            raise ResourceError("INVALID_RESPONSE", "The daemon returned an incompatible inspection record.") from error

    def _resources(self):
        cursor = None
        records = []
        while True:
            page = self._read(self.client.list_resources, after=cursor, limit=MAX_PAGE)
            records.extend(asdict(resource) for resource in page.items)
            if page.next_cursor is None:
                return sorted(records, key=lambda resource: resource["name"])
            if page.next_cursor == cursor:
                raise ResourceError("INVALID_RESPONSE", "The resource cursor did not advance.")
            cursor = page.next_cursor

    def refresh(self):
        try:
            host = self._read(self.client.host_status)
        except ResourceError as error:
            view = self.view
            if error.code in ACCESS_ERRORS:
                self._reset_audit()
                self.scope = None
                view = view | {"host": None, "resources": [], "events": [], "jobs": [], "last_seen": None}
            self.view = view | {
                "connectivity": "offline" if error.code == "SERVICE_UNAVAILABLE" else "unknown",
                "checked_at": _now(), "connection_error": _error(error),
            }
            return

        scope = (host.host_id, host.project)
        if self.scope != scope:
            self._reset_audit()
            self.scope = scope
        resource_error = audit_error = None
        audit_syncing = False
        try:
            resources = self._resources()
        except ResourceError as error:
            resources, resource_error = [], _error(error)
        try:
            audit_syncing = self._read_audit()
        except ResourceError as error:
            if error.code in ACCESS_ERRORS:
                self._reset_audit()
            audit_error = _error(error)

        self.view = self.view | {
            "host": asdict(host), "connectivity": "online", "last_seen": _now(),
            "checked_at": _now(), "connection_error": None,
            "resources": resources, "resource_error": resource_error,
            "events": list(reversed(self.events)), "jobs": list(reversed(self.jobs.values())),
            "audit_error": audit_error, "audit_syncing": audit_syncing,
        }

    def _read_audit(self):
        for _ in range(AUDIT_PAGES_PER_POLL):
            page = self._read(self.client.list_audit, after=self.cursor, limit=MAX_PAGE)
            if not page.resume_cursor or (page.next_cursor and page.resume_cursor == self.cursor):
                raise ResourceError("INVALID_RESPONSE", "The audit cursor did not advance.")
            for event in page.items:
                if event.action not in INSPECTION_ACTIONS:
                    self.events.append(asdict(event))
                self._record_job(event)
            self.cursor = page.resume_cursor
            if page.next_cursor is None:
                return False
        return True

    def _record_job(self, event):
        job_id = event.details.get("job_id")
        if (event.action not in JOB_STATES or event.outcome != "allow" or event.reason == "REPLAY"
                or not isinstance(job_id, str)):
            return
        state = JOB_STATES[event.action]
        if event.action == "job.finish":
            state = event.details.get("state")
            if state not in ("succeeded", "failed"):
                state = "unknown"
        self.jobs.pop(job_id, None)
        self.jobs[job_id] = {
            "job_id": job_id, "lease_id": event.details.get("lease_id"), "state": state,
            "project": event.project, "principal_id": event.principal_id,
            "updated_at": event.time, "outcome": event.details.get("outcome"),
        }
        # Keep current executions and a bounded window of recent results.
        completed = [key for key, job in self.jobs.items() if job["state"] not in CURRENT_JOB_STATES]
        for key in completed[:-RECENT_JOBS]:
            del self.jobs[key]

    def job_details(self, job_id):
        view = self.view
        if view["connectivity"] != "online":
            raise ResourceError("SERVICE_UNAVAILABLE", "The computer is currently unreachable.")
        if not any(job["job_id"] == job_id for job in view["jobs"]):
            raise ResourceError("JOB_NOT_FOUND", "This job is outside the visible audit window.")
        job = self._read(self.client.get_job, job_id)
        result = job.result
        return {
            "state": job.state, "source_sha256": job.source_sha256, "lease_id": job.lease_id,
            "result": {"outcome": result.outcome, "exit_status": result.exit_status,
                       "elapsed_ms": result.elapsed_ms} if result else None,
        }
