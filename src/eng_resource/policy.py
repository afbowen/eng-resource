"""Pure host policy evaluation for authenticated requests."""

from dataclasses import dataclass

from .protocol import ResourceError


@dataclass(frozen=True)
class Decision:
    rule_ids: tuple[str, ...]
    max_ttl_seconds: int
    max_lease_seconds: int
    max_active_leases: int


def denied(message="Host policy does not allow this operation.", *, rules=()):
    return ResourceError("POLICY_DENIED", message, details={"rule_ids": sorted(set(rules))} if rules else {})


def evaluate(config, host_mode, actor, project, action, resource, *, intent, capability=None, lease_mode=None):
    if project not in resource["projects"]:
        raise denied()
    project_policy = config.projects[project]
    modes = {host_mode, project_policy["mode"]}
    if action != "resource.inspect":
        if intent == "inspect":
            raise denied("Inspection permits metadata operations only.")
        if "inspection_only" in modes:
            raise denied("The operating mode admits inspection and cleanup only.")
        if "maintenance" in modes and "maintenance" not in actor["roles"]:
            raise denied("The maintenance mode requires the maintenance role.")
        if intent == "deploy":
            raise denied("Deployment operations are unavailable in V0.1A.")
    selectors = {
        "projects": project, "principals": actor["principal_id"], "resources": resource["resource_id"],
        "capabilities": capability, "intents": intent, "phases": project_policy["phase"],
        "modes": host_mode, "project_modes": project_policy["mode"], "lease_modes": lease_mode,
    }
    matches = [rule for rule in config.rules if (
        action in rule["actions"]
        and ("roles" not in rule or set(rule["roles"]).intersection(actor["roles"]))
        and all(key not in rule or value in rule[key] for key, value in selectors.items())
    )]
    prohibited = [rule["rule_id"] for rule in matches if rule["effect"] == "deny"]
    if prohibited:
        raise denied(rules=prohibited)
    approval = [rule["rule_id"] for rule in matches if rule["effect"] == "require_approval"]
    if approval:
        raise ResourceError("APPROVAL_UNSUPPORTED", "Host policy requires human approval and approval workflows are unavailable.",
                            details={"rule_ids": sorted(approval)})
    if not matches:
        raise denied()
    return Decision(
        tuple(sorted(rule["rule_id"] for rule in matches)),
        min((rule["max_ttl_seconds"] for rule in matches if "max_ttl_seconds" in rule), default=300),
        min((rule["max_lease_seconds"] for rule in matches if "max_lease_seconds" in rule), default=3600),
        min((rule["max_active_leases"] for rule in matches if "max_active_leases" in rule), default=16),
    )
