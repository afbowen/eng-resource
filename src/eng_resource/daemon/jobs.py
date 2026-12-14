"""Durable admission and recovery for one synthetic job per host."""

import json
from hashlib import sha256
from uuid import uuid4

from ..protocol import ResourceError, encode, fields, identifier
from ..synthetic import NANOSECONDS, PROFILE, submission
from . import leases

DISPATCH_RESERVE_SECONDS = 20


def _view(row):
    return {key: row[key] for key in ("job_id", "lease_id", "source_sha256", "state")} | {
        "profile": PROFILE, "result": json.loads(row["result"]) if row["result"] is not None else None,
    }


def submit(ctx, params):
    source, timeout = submission(params)
    resource = ctx.config.resource_names.get(PROFILE)
    if (not ctx.runner_enabled or resource is None or resource["kind"] != "simulated"
            or resource["binding"] != {"fixture": PROFILE} or resource["dependencies"]):
        raise ResourceError("ENFORCEMENT_UNAVAILABLE", "The host has no configured synthetic Python execution profile.")
    hold = leases.acquire(ctx, {"claims": [{"resource": resource["resource_id"], "capability": "run", "mode": "exclusive"}],
                                "intent": "test_execute", "ttl_seconds": timeout + 25, "purpose": PROFILE},
                          action="job.submit")
    job_id = str(uuid4())
    ctx.db.execute("""INSERT INTO jobs (job_id, lease_id, state, source_sha256, source_b64, timeout_seconds)
                      VALUES (?, ?, 'starting', ?, ?, ?)""",
                   (job_id, hold["lease_id"], sha256(source).hexdigest(), params["source_b64"], timeout))
    ctx.audit_details["job_id"] = job_id
    return _view(ctx.db.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone())


def status(ctx, params):
    fields(params, ("job_id",))
    job_id = identifier(params["job_id"], "job ID")
    row = ctx.db.execute("""SELECT jobs.* FROM jobs JOIN leases USING (lease_id)
                            WHERE job_id = ? AND project = ? AND principal_id = ?""",
                         (job_id, ctx.project, ctx.actor["principal_id"])).fetchone()
    if row is None:
        raise ResourceError("JOB_NOT_FOUND", "No visible job matches this ID.")
    ctx.audit_details.update(job_id=job_id, lease_id=row["lease_id"])
    return _view(row)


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
    return dict(row) | {"dispatch_before_ns": dispatch_before_ns}


def can_dispatch(ctx, job):
    row = ctx.db.execute("""SELECT jobs.state, leases.state AS lease_state, leases.boot_id
                            FROM jobs JOIN leases USING (lease_id) WHERE job_id = ?""", (job["job_id"],)).fetchone()
    return (row is not None and row["state"] == "running" and row["lease_state"] == "active"
            and row["boot_id"] == ctx.now.boot_id and ctx.now.elapsed * NANOSECONDS < job["dispatch_before_ns"])


def finish(ctx, job, result):
    row = ctx.db.execute("SELECT state FROM jobs WHERE job_id = ?", (job["job_id"],)).fetchone()
    if row["state"] != "running":
        return
    if result is None:
        _uncertain(ctx, job, "RUNNER_CLEANUP_UNCONFIRMED")
        return
    state = "succeeded" if result.outcome == "completed" and result.exit_status == 0 else "failed"
    ctx.db.execute("UPDATE jobs SET state = ?, result = ? WHERE job_id = ?",
                   (state, encode(result.to_wire()), job["job_id"]))
    lease = ctx.db.execute("SELECT * FROM leases WHERE lease_id = ?", (job["lease_id"],)).fetchone()
    leases._transition(ctx, lease, "released", "RUNNER_CLEANUP_CONFIRMED", actor=None)
    _event(ctx, job, "job.finish", "RUNNER_CLEANUP_CONFIRMED", {"state": state, "outcome": result.outcome})
