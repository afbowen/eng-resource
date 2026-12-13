"""Atomic bundle admission and conservative lease recovery."""

import json
from uuid import uuid4

from ..models import Intent
from ..policy import denied, evaluate
from ..protocol import ResourceError, array, bad, choice, encode, fields, flag, identifier, string, whole
from .config import MAX_BUNDLE, MAX_TTL, capability, domains, parse_claim
from .inventory import inventory_ready, overlapping_holds


def lease_row(ctx, lease_id, *, recovery=False):
    row = ctx.db.execute("SELECT * FROM leases WHERE lease_id = ? AND project = ?", (lease_id, ctx.project)).fetchone()
    if row is None or (not recovery and row["principal_id"] != ctx.actor["principal_id"]):
        raise ResourceError("LEASE_NOT_FOUND", "No visible lease matches this ID.")
    return row


def lease_view(ctx, row):
    result = {key: row[key] for key in ("lease_id", "principal_id", "project", "intent", "purpose", "state", "revision", "reason")}
    result.update(host_id=ctx.host["host_id"], enforcement="cooperative",
                  heartbeat_deadline=row["heartbeat_time"], hard_deadline=row["hard_time"])
    result["claims"] = [{**claim, "enforcement": "cooperative"} for claim in json.loads(row["claims"])]
    return result


def expect_revision(value, current):
    if whole(value, "revision", 1) != current:
        raise ResourceError("REVISION_MISMATCH", "The item changed. Fetch its current revision before retrying.",
                            details={"current_revision": current})


def _bundle(ctx, requested):
    resolved = {}

    def add(claim, dependency=False):
        ref = claim["resource"]
        resource = ctx.config.resources.get(ref) or ctx.config.resource_names.get(ref)
        if resource is None or ctx.project not in resource["projects"]:
            if dependency:
                raise denied("A required dependency is outside the authorized project scope.")
            raise ResourceError("RESOURCE_NOT_FOUND", "No visible resource matches this reference.")
        resource_id = resource["resource_id"]
        existing = resolved.get(resource_id)
        if existing is not None:
            if existing["capability"] != claim["capability"]:
                raise bad("The bundle requests incompatible capabilities of the same resource.")
            if claim["mode"] == "exclusive":
                existing["mode"] = "exclusive"
            return
        if len(resolved) >= MAX_BUNDLE:
            raise bad(f"The expanded bundle is limited to {MAX_BUNDLE} resources.")
        resolved[resource_id] = {
            "resource_id": resource_id, "capability": claim["capability"], "mode": claim["mode"],
            "binding_generation": ctx.meta[resource_id]["generation"],
        }
        for required in resource["dependencies"]:
            add(required, dependency=True)

    for entry in requested:
        add(parse_claim(entry))
    return [resolved[key] for key in sorted(resolved)]


def _authorize(ctx, claims, action, intent):
    decisions = []
    errors = []
    capabilities = []
    for claim in claims:
        resource = ctx.config.resources[claim["resource_id"]]
        try:
            decisions.append(evaluate(ctx.config, ctx.host["mode"], ctx.actor, ctx.project, action, resource,
                                      intent=intent, capability=claim["capability"], lease_mode=claim["mode"]))
        except ResourceError as error:
            errors.append(error)
    if errors:
        raise next((error for error in errors if error.code == "POLICY_DENIED"), errors[0])
    for claim in claims:
        resource = ctx.config.resources[claim["resource_id"]]
        cap = capability(resource, claim["capability"])
        if cap is None or claim["mode"] not in cap["modes"] or intent not in cap["intents"]:
            raise ResourceError("CAPABILITY_UNAVAILABLE", "A resource does not offer the requested capability, mode, and intent.")
        if not inventory_ready(ctx, resource, cap, ctx.meta[claim["resource_id"]]):
            raise ResourceError("RESOURCE_UNAVAILABLE", "A required resource is disabled, absent, or lacks a ready observation.")
        capabilities.append(cap)
    ctx.audit_details["rule_ids"] = sorted({rule for decision in decisions for rule in decision.rule_ids})
    return decisions, capabilities


def _conflict(ctx, claim, cap):
    resource = ctx.config.resources[claim["resource_id"]]
    holds = overlapping_holds(ctx, domains(resource))
    if any(hold["state"] != "active" for hold in holds):
        raise ResourceError("RESOURCE_QUARANTINED", "A required resource is held for recovery.")
    incompatible = next((hold for hold in holds if claim["mode"] == "exclusive" or (
        hold["mode"] == "exclusive" or hold["resource_id"] != claim["resource_id"]
        or hold["capability"] != claim["capability"]
    )), None)
    if incompatible is not None or len({hold["lease_id"] for hold in holds}) >= cap["share_limit"]:
        details = {"requested_mode": claim["mode"]}
        try:
            evaluate(ctx.config, ctx.host["mode"], ctx.actor, ctx.project, "resource.inspect", resource, intent="inspect")
        except ResourceError:
            pass
        else:
            details["resource_id"] = claim["resource_id"]
            details["blocking_mode"] = incompatible["mode"] if incompatible else "shared"
        raise ResourceError("RESOURCE_CONFLICT", "A required resource has an incompatible hold or has reached its share limit.",
                            details={"conflicts": [details]})


def acquire(ctx, params, *, action="lease.acquire"):
    fields(params, ("claims", "intent", "ttl_seconds"), ("purpose", "require_enforcement"))
    requested = array(params["claims"], "claims", 1, MAX_BUNDLE)
    intent = choice(params["intent"], Intent, "intent")
    ttl = whole(params["ttl_seconds"], "TTL seconds", 1, MAX_TTL)
    purpose = string(params["purpose"], "purpose", 256) if "purpose" in params else None
    if flag(params.get("require_enforcement", False), "require_enforcement"):
        raise ResourceError("ENFORCEMENT_UNAVAILABLE", "V0.1A provides cooperative reservations.")
    claims = _bundle(ctx, requested)
    decisions, capabilities = _authorize(ctx, claims, action, intent)
    if ttl > min(item.max_ttl_seconds for item in decisions):
        raise ResourceError("POLICY_LIMIT", "Requested TTL exceeds the host policy limit.")
    active = ctx.db.execute("SELECT count(*) FROM leases WHERE principal_id = ? AND project = ? AND state != 'released'",
                            (ctx.actor["principal_id"], ctx.project)).fetchone()[0]
    if active >= min(item.max_active_leases for item in decisions):
        raise ResourceError("POLICY_LIMIT", "The actor has reached the outstanding lease limit.")
    for claim, cap in zip(claims, capabilities):
        _conflict(ctx, claim, cap)
    hard = min(item.max_lease_seconds for item in decisions)
    if action == "job.submit" and hard < ttl:
        raise ResourceError("POLICY_LIMIT", "The authorized hold does not cover execution and cleanup.")
    expires = min(ttl, hard)
    lease_id = str(uuid4())
    ctx.db.execute("""INSERT INTO leases VALUES (?, ?, ?, ?, ?, 'active', 1, ?, ?, ?, ?, ?, ?, NULL, ?)""", (
        lease_id, ctx.actor["principal_id"], ctx.project, intent, purpose, ctx.now.boot_id, ctx.now.elapsed,
        ctx.now.elapsed + expires, ctx.now.elapsed + hard, ctx.now.time(expires), ctx.now.time(hard), encode(claims),
    ))
    for claim in claims:
        ctx.db.executemany("INSERT INTO holds VALUES (?, ?, ?, ?, ?)", (
            (domain, lease_id, claim["resource_id"], claim["capability"], claim["mode"])
            for domain in domains(ctx.config.resources[claim["resource_id"]])
        ))
    ctx.audit_details.update(lease_id=lease_id, resource_ids=[claim["resource_id"] for claim in claims])
    return lease_view(ctx, lease_row(ctx, lease_id))


def show(ctx, params):
    fields(params, ("lease_id",))
    return lease_view(ctx, lease_row(ctx, identifier(params["lease_id"], "lease ID"), recovery="recovery" in ctx.actor["roles"]))


def _active(ctx, params):
    row = lease_row(ctx, identifier(params["lease_id"], "lease ID"))
    ctx.audit_details["lease_id"] = row["lease_id"]
    if row["state"] != "active":
        raise ResourceError("LEASE_STALE", "This lease is no longer active.", details={"state": row["state"], "reason": row["reason"]})
    if _job_state(ctx, row) is not None:
        raise ResourceError("JOB_MANAGED_LEASE", "The host runner owns this job lease.")
    expect_revision(params["revision"], row["revision"])
    return row


def renew(ctx, params):
    fields(params, ("lease_id", "revision", "ttl_seconds"))
    row = _active(ctx, params)
    ttl = whole(params["ttl_seconds"], "TTL seconds", 1, MAX_TTL)
    claims = json.loads(row["claims"])
    acquisition, _ = _authorize(ctx, claims, "lease.acquire", row["intent"])
    renewal, _ = _authorize(ctx, claims, "lease.renew", row["intent"])
    decisions = acquisition + renewal
    ctx.audit_details["rule_ids"] = sorted({rule for entry in decisions for rule in entry.rule_ids})
    if ttl > min(item.max_ttl_seconds for item in decisions):
        raise ResourceError("POLICY_LIMIT", "Requested TTL exceeds the host policy limit.")
    hard = min(row["hard_elapsed"], row["started_elapsed"] + min(item.max_lease_seconds for item in decisions))
    expires = min(ctx.now.elapsed + ttl, hard)
    if expires <= ctx.now.elapsed:
        raise ResourceError("POLICY_LIMIT", "This lease has reached its maximum authorized duration.")
    ctx.db.execute("""UPDATE leases SET revision = revision + 1, heartbeat_elapsed = ?, heartbeat_time = ?,
                      hard_elapsed = ?, hard_time = ? WHERE lease_id = ?""", (
        expires, ctx.now.time(expires - ctx.now.elapsed), hard, ctx.now.time(hard - ctx.now.elapsed), row["lease_id"],
    ))
    return lease_view(ctx, lease_row(ctx, row["lease_id"]))


def _transition(ctx, row, state, reason, *, actor, evidence=None):
    details = {"lease_id": row["lease_id"], "previous_state": row["state"], "state": state,
               "resource_ids": [claim["resource_id"] for claim in json.loads(row["claims"])]}
    if evidence is not None:
        details["evidence"] = evidence
    ctx.db.execute("UPDATE leases SET state = ?, reason = ?, revision = revision + 1 WHERE lease_id = ?",
                   (state, reason, row["lease_id"]))
    if state == "released":
        ctx.db.execute("DELETE FROM holds WHERE lease_id = ?", (row["lease_id"],))
    ctx.event("lease.transition", "allow", reason, details, principal_id=actor, project=row["project"])
    return ctx.db.execute("SELECT * FROM leases WHERE lease_id = ?", (row["lease_id"],)).fetchone()


def _recovery_types(ctx, row):
    return {capability(ctx.config.resources[claim["resource_id"]], claim["capability"])["recovery"]
            for claim in json.loads(row["claims"])}


def _job_state(ctx, row):
    job = ctx.db.execute("SELECT state FROM jobs WHERE lease_id = ?", (row["lease_id"],)).fetchone()
    return job["state"] if job is not None else None


def release(ctx, params):
    fields(params, ("lease_id", "revision"), ("evidence",))
    row = _active(ctx, params)
    actor = ctx.actor["principal_id"]
    recovery = _recovery_types(ctx, row)
    evidence = string(params["evidence"], "release evidence", 512) if "evidence" in params else None
    if "owner_attested" in recovery and "operator" not in recovery and evidence is None:
        raise ResourceError("RECOVERY_EVIDENCE_REQUIRED", "Confirm that the activity has ended and describe the cleanup.")
    row = _transition(ctx, row, "releasing", "OWNER_RELEASE_REQUESTED", actor=actor, evidence=evidence)
    if "operator" in recovery:
        final = _transition(ctx, row, "quarantined", "RECOVERY_REQUIRED", actor=actor)
    else:
        final = _transition(ctx, row, "released", "OWNER_RELEASED", actor=actor)
    return lease_view(ctx, final)


def resolve(ctx, params):
    fields(params, ("lease_id", "revision", "evidence"))
    row = lease_row(ctx, identifier(params["lease_id"], "lease ID"), recovery=True)
    ctx.audit_details["lease_id"] = row["lease_id"]
    expect_revision(params["revision"], row["revision"])
    if row["state"] != "quarantined":
        raise ResourceError("RECOVERY_NOT_PENDING", "Only a quarantined lease can be resolved.")
    if _job_state(ctx, row) in {"starting", "running"}:
        raise ResourceError("JOB_MANAGED_LEASE", "The runner has not relinquished its job lease.")
    evidence = string(params["evidence"], "recovery evidence", 512)
    return lease_view(ctx, _transition(ctx, row, "released", "OPERATOR_RECOVERY", actor=ctx.actor["principal_id"], evidence=evidence))


def reap(ctx, *, startup=False):
    for row in ctx.db.execute("SELECT * FROM leases WHERE state IN ('active', 'stale', 'releasing')").fetchall():
        if row["state"] == "active":
            if row["boot_id"] != ctx.now.boot_id:
                reason = "HOST_REBOOT"
            elif startup:
                reason = "DAEMON_RESTART"
            elif ctx.now.elapsed >= row["heartbeat_elapsed"]:
                reason = "HEARTBEAT_EXPIRED"
            elif _observation_uncertain(ctx, row):
                reason = "OBSERVATION_UNCERTAIN"
            else:
                continue
            row = _transition(ctx, row, "stale", reason, actor=None)
        if _job_state(ctx, row) is None and _recovery_types(ctx, row) == {"automatic"}:
            _transition(ctx, row, "released", "SIMULATION_RECOVERED", actor=None)
        else:
            _transition(ctx, row, "quarantined", row["reason"] or "RECOVERY_REQUIRED", actor=None)


def _observation_uncertain(ctx, row):
    for claim in json.loads(row["claims"]):
        resource_id = claim["resource_id"]
        resource = ctx.config.resources[resource_id]
        cap = capability(resource, claim["capability"])
        meta = ctx.meta[resource_id]
        if claim["binding_generation"] != meta["generation"] or not inventory_ready(ctx, resource, cap, meta):
            return True
    return False
