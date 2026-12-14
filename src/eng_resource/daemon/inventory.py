"""Resource views and host-managed registry revisions."""

from .. import p3
from ..protocol import ResourceError, encode
from .config import domains


def observation(ctx, resource, meta):
    binding = resource["binding"]
    if (ctx.p3_enabled and resource["kind"] == "usb" and binding.get("vendor_id") == "3474"
            and binding.get("product_id") == "45a2" and "usb_path" in binding
            and p3.USB_PORT.fullmatch(binding["usb_path"])):
        up = p3.present(binding)
        return ("present", "ready", ctx.now.time(), "host_usb") if up else (
            "absent", "unknown", ctx.now.time(), "host_usb")
    state = resource["observation"]
    age_limit = state.get("max_age_seconds")
    stale = age_limit is not None and (
        ctx.now.boot_id != meta["observation_boot"]
        or ctx.now.elapsed >= meta["observed_elapsed"] + age_limit
    )
    source = "simulated" if resource["kind"] == "simulated" else "operator_reported"
    if stale or state["presence"] == "unknown":
        return "unknown", "unknown", meta["observed_time"] if stale else None, source if stale else "unknown"
    return state["presence"], state["state"], meta["observed_time"], source


def inventory_ready(ctx, resource, cap, meta):
    presence, state, _, _ = observation(ctx, resource, meta)
    return (resource["administrative_state"] == "enabled" and presence == "present"
            and (state == "ready" or (state == "degraded" and cap["allow_degraded"])))


def overlapping_holds(ctx, keys):
    placeholders = ",".join("?" for _ in keys)
    return ctx.db.execute(f"""SELECT DISTINCT h.lease_id, h.resource_id, h.capability, h.mode,
                             l.principal_id, l.project, l.state
                             FROM holds h JOIN leases l USING (lease_id)
                             WHERE h.domain IN ({placeholders}) ORDER BY h.lease_id, h.resource_id""", keys).fetchall()


def view(ctx, resource):
    meta = ctx.meta[resource["resource_id"]]
    presence, state, observed_at, source = observation(ctx, resource, meta)
    holds = overlapping_holds(ctx, domains(resource))
    if any(hold["state"] != "active" for hold in holds):
        availability = "quarantined"
    elif not any(inventory_ready(ctx, resource, cap, meta) for cap in resource["capabilities"]):
        availability = "unavailable"
    else:
        availability = "reserved" if holds else "available"
    own_holds = {hold["lease_id"] for hold in holds if hold["project"] == ctx.project and (
        hold["principal_id"] == ctx.actor["principal_id"] or "recovery" in ctx.actor["roles"]
    )}
    return {
        "host_id": ctx.host["host_id"], "resource_id": resource["resource_id"],
        "name": resource["name"], "kind": resource["kind"],
        "steward": resource["steward"], "administrative_state": resource["administrative_state"],
        "capabilities": [{key: cap[key] for key in ("name", "intents", "modes", "share_limit")} for cap in resource["capabilities"]],
        "presence": presence, "operational_state": state, "observed_at": observed_at,
        "observation_source": source, "availability": availability, "holds": sorted(own_holds),
        "binding_generation": meta["generation"], "config_revision": ctx.host["config_revision"],
        "enforcement": "cooperative",
    }


def apply(ctx, new_config):
    old_config = ctx.config
    if old_config.resources.keys() - new_config.resources.keys():
        raise ResourceError("CONFIG_CONFLICT", "Keep removed inventory as a retired resource to preserve identity.")
    for project in old_config.projects.keys() - new_config.projects.keys():
        if ctx.db.execute("SELECT 1 FROM leases WHERE project = ? AND state != 'released' LIMIT 1", (project,)).fetchone():
            raise ResourceError("CONFIG_CONFLICT", "A project with unresolved leases must stay configured.")
    for uid, actor in new_config.actors.items():
        principal_id = actor["principal_id"]
        prior = ctx.db.execute("SELECT * FROM principals WHERE uid = ? OR principal_id = ?", (uid, principal_id)).fetchall()
        if any(row["uid"] != uid or row["principal_id"] != principal_id for row in prior):
            raise ResourceError("CONFIG_CONFLICT", "A historical UID or principal ID cannot be assigned a new identity.")
        if not prior:
            ctx.db.execute("INSERT INTO principals VALUES (?, ?)", (principal_id, uid))
    for resource_id, resource in new_config.resources.items():
        old = old_config.resources.get(resource_id)
        generation = 1
        binding_changed = False
        if old is not None:
            if old["administrative_state"] == "retired" and resource["administrative_state"] != "retired":
                raise ResourceError("CONFIG_CONFLICT", "A retired resource cannot be reactivated.")
            binding_changed = any(old[key] != resource[key] for key in ("kind", "binding"))
            held_fields = ("binding", "kind", "conflict_groups", "dependencies", "capabilities")
            if any(old[key] != resource[key] for key in held_fields):
                if overlapping_holds(ctx, sorted(set(domains(old) + domains(resource)))):
                    raise ResourceError("CONFIG_CONFLICT", "A resource with unresolved holds cannot change its binding or claim rules.")
            generation = ctx.meta[resource_id]["generation"] + int(binding_changed)
        if old is not None and not binding_changed and old["observation"] == resource["observation"]:
            continue
        report_id = resource["observation"].get("report_id")
        if report_id is not None and ctx.db.execute("SELECT 1 FROM observation_reports WHERE resource_id = ? AND report_id = ?",
                                                    (resource_id, report_id)).fetchone():
            raise ResourceError("CONFIG_CONFLICT", "A new observation must use a report ID unused for that resource.")
        ctx.db.execute("""INSERT INTO resources VALUES (?, ?, ?, ?, ?)
                       ON CONFLICT(resource_id) DO UPDATE SET generation=excluded.generation,
                       observation_boot=excluded.observation_boot, observed_elapsed=excluded.observed_elapsed,
                       observed_time=excluded.observed_time""", (
            resource_id, generation, ctx.now.boot_id, ctx.now.elapsed, ctx.now.time(),
        ))
        if report_id is not None:
            ctx.db.execute("INSERT INTO observation_reports VALUES (?, ?)", (resource_id, report_id))
    revision = ctx.host["config_revision"] + 1
    ctx.db.execute("UPDATE host SET config = ?, config_revision = ? WHERE singleton = 1",
                   (encode(new_config.document), revision))
    return {"config_revision": revision}
