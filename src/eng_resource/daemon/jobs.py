"""Durable admission and recovery for one synthetic job per host."""

import base64
import json
from hashlib import sha256
from uuid import uuid4

from .. import p3
from ..protocol import ResourceError, encode, fields, identifier, resource_ref
from ..synthetic import NANOSECONDS, PROFILE, submission
from . import leases

DISPATCH_RESERVE_SECONDS = 20


def _view(row):
    view = {key: row[key] for key in ("job_id", "lease_id", "state", "profile")}
    view["result"] = json.loads(row["result"]) if row["result"] is not None else None
    digest_field = "source_sha256" if row["profile"] == PROFILE else "spec_sha256"
    view[digest_field] = row["input_sha256"]
    return view


def submit(ctx, params):
    source, timeout = submission(params)
    resource = ctx.config.resource_names.get(PROFILE)
    if (not ctx.runner_enabled or resource is None or resource["kind"] != "simulated"
            or resource["binding"] != {"fixture": PROFILE} or resource["dependencies"]):
        raise ResourceError("ENFORCEMENT_UNAVAILABLE", "The host has no configured synthetic Python execution profile.")
    return _submit(ctx, resource, "run", PROFILE, timeout, sha256(source).hexdigest(), source=params["source_b64"])


def submit_p3(ctx, params):
    fields(params, ("resource",))
    if not ctx.p3_enabled:
        raise ResourceError("ENFORCEMENT_UNAVAILABLE", "The host has no qualified P3 worker.")
    ref = resource_ref(params["resource"])
    resource = ctx.config.resources.get(ref) or ctx.config.resource_names.get(ref)
    if resource is None or ctx.project not in resource["projects"] or resource["kind"] != "usb":
        raise ResourceError("RESOURCE_NOT_FOUND", "No enrolled P3 matches this resource.")
    binding = p3.selector(resource["binding"])
    connection = p3.attachment(binding)
    if connection is None:
        raise ResourceError("RESOURCE_UNAVAILABLE", "The enrolled P3 is absent.")
    spec = {"resource_id": resource["resource_id"], "binding": binding, "attachment": connection,
            "binding_generation": ctx.meta[resource["resource_id"]]["generation"]}
    return _submit(ctx, resource, "capture", p3.PROFILE, p3.TIMEOUT, p3.digest(spec), spec=encode(spec))


def _submit(ctx, resource, capability, profile, timeout, digest, *, source=None, spec=None):
    hold = leases.acquire(ctx, {"claims": [{"resource": resource["resource_id"], "capability": capability,
                                          "mode": "exclusive"}],
                                "intent": "test_execute", "ttl_seconds": timeout + 25, "purpose": profile},
                          action="job.submit")
    job_id = str(uuid4())
    ctx.db.execute("""INSERT INTO jobs (job_id, lease_id, state, input_sha256, source_b64, timeout_seconds, profile, spec)
                      VALUES (?, ?, 'starting', ?, ?, ?, ?, ?)""",
                   (job_id, hold["lease_id"], digest, source, timeout, profile, spec))
    ctx.audit_details["job_id"] = job_id
    return _view(ctx.db.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone())


def status(ctx, params):
    return _view(_owned_job(ctx, params))


def artifact(ctx, params):
    job = _owned_job(ctx, params)
    row = ctx.db.execute("SELECT data FROM job_artifacts WHERE job_id = ?", (job["job_id"],)).fetchone()
    if row is None:
        raise ResourceError("ARTIFACT_NOT_FOUND", "No retained artifact exists for this job.")
    raw = row["data"]
    recorded = json.loads(job["result"])["artifact"]
    error = ResourceError("STORAGE_FAILURE", "The P3 artifact does not match its committed metadata.")
    try:
        actual = p3.artifact(raw)
    except ResourceError as invalid:
        raise error from invalid
    if recorded != actual:
        raise error
    return recorded | {"data_b64": base64.b64encode(raw).decode("ascii")}


def _owned_job(ctx, params):
    fields(params, ("job_id",))
    job_id = identifier(params["job_id"], "job ID")
    row = ctx.db.execute("""SELECT jobs.* FROM jobs JOIN leases USING (lease_id)
                            WHERE job_id = ? AND project = ? AND principal_id = ?""",
                         (job_id, ctx.project, ctx.actor["principal_id"])).fetchone()
    if row is None:
        raise ResourceError("JOB_NOT_FOUND", "No visible job matches this ID.")
    ctx.audit_details.update(job_id=job_id, lease_id=row["lease_id"])
    return row


def _event(ctx, row, action, reason, details=None):
    ctx.event(action, "allow", reason, {"job_id": row["job_id"], "lease_id": row["lease_id"], **(details or {})},
              principal_id=row["principal_id"], project=row["project"], correlate=False)


def abandon(ctx, *, startup=False):
    rows = ctx.db.execute("""SELECT jobs.*, leases.principal_id, leases.project FROM jobs JOIN leases USING (lease_id)
                             WHERE jobs.state IN ('starting', 'running')
                             AND (? OR leases.heartbeat_elapsed <= ?)""", (startup, ctx.now.elapsed)).fetchall()
    for row in rows:
        _uncertain(ctx, row, "DAEMON_RESTART" if startup else "JOB_DEADLINE_EXPIRED")


def _uncertain(ctx, row, reason):
    ctx.db.execute("UPDATE jobs SET state = 'recovery_required', source_b64 = NULL WHERE job_id = ?", (row["job_id"],))
    lease = ctx.db.execute("SELECT * FROM leases WHERE lease_id = ?", (row["lease_id"],)).fetchone()
    if lease["state"] not in {"quarantined", "released"}:
        leases._transition(ctx, lease, "quarantined", reason, actor=None)
    _event(ctx, row, "job.recovery", reason)


def take(ctx):
    row = ctx.db.execute("""SELECT jobs.*, leases.principal_id, leases.project, leases.state AS lease_state,
                            leases.heartbeat_elapsed
                            FROM jobs JOIN leases USING (lease_id) WHERE jobs.state = 'starting' LIMIT 1""").fetchone()
    if row is None:
        return None
    dispatch_before_ns = int((row["heartbeat_elapsed"] - row["timeout_seconds"] - DISPATCH_RESERVE_SECONDS) * NANOSECONDS)
    if row["lease_state"] != "active" or ctx.now.elapsed * NANOSECONDS >= dispatch_before_ns:
        _uncertain(ctx, row, "JOB_LEASE_UNAVAILABLE")
        return None
    ctx.db.execute("UPDATE jobs SET state = 'running', source_b64 = NULL WHERE job_id = ?", (row["job_id"],))
    _event(ctx, row, "job.start", "DISPATCH_RESERVED")
    job = dict(row) | {"dispatch_before_ns": dispatch_before_ns}
    if row["profile"] == PROFILE:
        job["source_sha256"] = row["input_sha256"]
    else:
        job["spec"] = json.loads(row["spec"])
    return job


def can_dispatch(ctx, job):
    row = ctx.db.execute("""SELECT jobs.state, leases.state AS lease_state, leases.boot_id
                            FROM jobs JOIN leases USING (lease_id) WHERE job_id = ?""", (job["job_id"],)).fetchone()
    if (row is None or row["state"] != "running" or row["lease_state"] != "active"
            or row["boot_id"] != ctx.now.boot_id or ctx.now.elapsed * NANOSECONDS >= job["dispatch_before_ns"]):
        return False
    return job["profile"] == PROFILE or _current_p3_binding(ctx, job["spec"])


def _current_p3_binding(ctx, spec):
    resource = ctx.config.resources.get(spec["resource_id"])
    return (resource is not None and resource["administrative_state"] == "enabled"
            and resource["binding"] == spec["binding"]
            and ctx.meta[spec["resource_id"]]["generation"] == spec["binding_generation"]
            and p3.attachment(spec["binding"]) == spec["attachment"])


def finish(ctx, job, result):
    row = ctx.db.execute("SELECT state FROM jobs WHERE job_id = ?", (job["job_id"],)).fetchone()
    if row["state"] != "running":
        return
    if result is None:
        _uncertain(ctx, job, "RUNNER_CLEANUP_UNCONFIRMED")
        return
    lease = ctx.db.execute("SELECT * FROM leases WHERE lease_id = ?", (job["lease_id"],)).fetchone()
    if job["profile"] == p3.PROFILE:
        if (lease["state"] != "active" or lease["boot_id"] != ctx.now.boot_id
                or ctx.now.elapsed >= lease["heartbeat_elapsed"] or not _current_p3_binding(ctx, job["spec"])):
            _uncertain(ctx, job, "P3_BINDING_UNCONFIRMED")
            return
        wire = {"outcome": "completed", "artifact": p3.artifact(result)}
        ctx.db.execute("INSERT INTO job_artifacts VALUES (?, ?)", (job["job_id"], result))
        ctx.db.execute("""DELETE FROM job_artifacts WHERE rowid NOT IN
                           (SELECT rowid FROM job_artifacts ORDER BY rowid DESC LIMIT 8)""")
        state = "succeeded"
    else:
        wire = result.to_wire()
        state = "succeeded" if result.outcome == "completed" and result.exit_status == 0 else "failed"
    ctx.db.execute("UPDATE jobs SET state = ?, result = ? WHERE job_id = ?", (state, encode(wire), job["job_id"]))
    leases._transition(ctx, lease, "released", "RUNNER_CLEANUP_CONFIRMED", actor=None)
    _event(ctx, job, "job.finish", "RUNNER_CLEANUP_CONFIRMED", {"state": state, "outcome": wire["outcome"]})
