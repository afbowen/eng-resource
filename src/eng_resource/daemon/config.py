"""Validate host-owned inventory, identities and policy as one revision."""

from dataclasses import dataclass
from hashlib import sha256
from pathlib import PurePosixPath

from ..models import Intent, LeaseMode, OperatingMode, ResourceKind
from ..protocol import array, bad, choice, encode, fields, flag, identifier, name, resource_ref, string, unique, whole

MAX_TTL = 86400
MAX_BUNDLE = 64
ACTIONS = {"resource.inspect", "lease.acquire", "lease.renew", "job.submit"}
BINDINGS = {
    "usb": ({"vendor_id", "product_id"}, {"serial", "usb_path"}),
    "camera": (set(), {"device", "vendor_id", "product_id", "serial", "usb_path"}),
    "serial": ({"device"}, set()),
    "can": ({"interface"}, {"bus"}),
    "power_controller": ({"endpoint"}, {"channel"}),
    "instrument": ({"endpoint"}, set()),
    "development_directory": ({"path"}, set()),
    "test_dataset": ({"path"}, {"version"}),
    "simulated": (set(), {"fixture"}),
}


def names(value, label):
    return unique([name(item, label) for item in array(value, label, 1, 256)], label)


def choices(value, options, label):
    return unique([choice(item, options, label) for item in array(value, label, 1, 32)], label)


@dataclass(frozen=True)
class Config:
    document: dict
    resources: dict
    resource_names: dict
    projects: dict
    actors: dict

    @property
    def rules(self):
        return self.document["rules"]


def parse_config(document, daemon_uid):
    fields(document, ("schema_version", "host_name", "projects", "actors", "resources", "rules"))
    whole(document["schema_version"], "config schema version", 1, 1)
    host_name = name(document["host_name"], "host name")
    projects = _index((_project(item) for item in array(document["projects"], "projects", 1, 256)), "name")
    actors = _index((_actor(item, daemon_uid, projects) for item in array(document["actors"], "actors", 1, 256)), "uid")
    principal_ids = unique([actor["principal_id"] for actor in actors.values()], "principal ID")
    resources = _index((_resource(item, projects) for item in array(document["resources"], "resources", 0, 256)), "resource_id")
    resource_names = _index(resources.values(), "name")
    if any(resource_names[ref]["resource_id"] != ref for ref in resources.keys() & resource_names.keys()):
        raise bad("A resource name cannot match another resource's ID.")
    _validate_dependencies(resources)
    rules = _index((_rule(item, projects, principal_ids, resources) for item in array(document["rules"], "rules", 0, 256)), "rule_id")
    canonical = {
        "schema_version": 1, "host_name": host_name, "projects": list(projects.values()),
        "actors": list(actors.values()), "resources": list(resources.values()), "rules": list(rules.values()),
    }
    return Config(canonical, resources, resource_names, projects, actors)


def _index(values, key):
    result = {}
    for value in values:
        if value[key] in result:
            raise bad(f"Duplicate {key} in configuration.")
        result[value[key]] = value
    return result


def _project(value):
    fields(value, ("name", "phase"), ("mode",))
    return {
        "name": name(value["name"], "project name"), "phase": name(value["phase"], "project phase"),
        "mode": choice(value.get("mode", "normal"), OperatingMode, "project mode"),
    }


def _actor(value, daemon_uid, projects):
    fields(value, ("principal_id", "uid", "kind", "projects", "roles"))
    scope = names(value["projects"], "actor project")
    if not set(scope) <= projects.keys():
        raise bad("Actor references an unknown project.")
    kind = choice(value["kind"], ("human", "automation"), "actor kind")
    if kind == "automation" and len(scope) != 1:
        raise bad("An automation actor must be assigned exactly one project.")
    roles = names(value["roles"], "role")
    if kind == "automation" and set(roles) & {"config_admin", "mode_admin", "recovery", "maintenance"}:
        raise bad("Operating and recovery roles require a human actor.")
    uid = daemon_uid if value["uid"] == "daemon" else whole(value["uid"], "UID", 0, 2**32 - 2)
    return {"principal_id": identifier(value["principal_id"], "principal ID"), "uid": uid,
            "kind": kind, "projects": scope, "roles": roles}


def _binding(kind, binding):
    required, optional = BINDINGS[kind]
    fields(binding, required, optional)
    for key, value in binding.items():
        string(value, f"binding {key}", 512)
        if key in {"path", "device"}:
            path = PurePosixPath(value)
            if not path.is_absolute() or ".." in path.parts:
                raise bad("Configured paths must be absolute and cannot contain parent traversal.")
    if kind == "usb" or (kind == "camera" and ("device" not in binding or binding.keys() & {"serial", "usb_path"})):
        if not {"vendor_id", "product_id"} <= binding.keys() or not binding.keys() & {"serial", "usb_path"}:
            raise bad("A USB selector requires vendor/product IDs and a serial number or topology path.")
    return binding


def _capability(value, kind):
    fields(value, ("name",), ("intents", "modes", "share_limit", "recovery", "allow_degraded"))
    modes = choices(value.get("modes", ["exclusive"]), LeaseMode, "lease mode")
    if kind == "simulated":
        default_intents = ["develop", "hardware_interact", "test_execute"]
    elif kind in ("development_directory", "test_dataset"):
        default_intents = ["develop", "test_execute"]
    else:
        default_intents = ["hardware_interact", "test_execute"]
    intents = choices(value.get("intents", default_intents), Intent, "capability intent")
    if "inspect" in intents:
        raise bad("Inspection is a metadata operation and does not reserve a capability.")
    limit = whole(value.get("share_limit", 1), "share limit", 1, 256)
    if "shared" not in modes and limit != 1:
        raise bad("Only a shared capability can have a share limit above one.")
    recovery = choice(value.get("recovery", "operator"), ("operator", "owner_attested", "automatic"), "recovery policy")
    if recovery == "automatic" and kind != "simulated":
        raise bad("Automatic recovery is only available for simulated fixtures.")
    if recovery == "owner_attested" and kind not in ("simulated", "development_directory", "test_dataset"):
        raise bad("Physical equipment requires operator recovery in V0.1A.")
    return {
        "name": name(value["name"], "capability"), "intents": intents, "modes": modes, "share_limit": limit,
        "recovery": recovery, "allow_degraded": flag(value.get("allow_degraded", False), "allow_degraded"),
    }


def parse_claim(value, *, dependency=False):
    fields(value, ("resource", "capability", "mode"))
    ref = identifier(value["resource"], "dependency resource ID") if dependency else resource_ref(value["resource"])
    return {"resource": ref, "capability": name(value["capability"], "capability"),
            "mode": choice(value["mode"], LeaseMode, "lease mode")}


def _resource(value, projects):
    fields(value, ("resource_id", "name", "kind", "steward", "projects", "binding", "capabilities"),
           ("administrative_state", "observation", "conflict_groups", "dependencies"))
    kind = choice(value["kind"], ResourceKind, "resource kind")
    scope = names(value["projects"], "resource project")
    if not set(scope) <= projects.keys():
        raise bad("Resource references an unknown project.")
    raw_observation = fields(value.get("observation", {}), (), ("presence", "state", "max_age_seconds", "report_id"))
    default_presence, default_state = ("present", "ready") if kind == "simulated" else ("unknown", "unknown")
    observation = {
        "presence": choice(raw_observation.get("presence", default_presence), ("present", "absent", "unknown"), "presence"),
        "state": choice(raw_observation.get("state", default_state), ("ready", "degraded", "faulted", "unknown"), "operational state"),
    }
    if "max_age_seconds" in raw_observation:
        observation["max_age_seconds"] = whole(raw_observation["max_age_seconds"], "observation max age", 1, MAX_TTL)
    if "report_id" in raw_observation:
        observation["report_id"] = identifier(raw_observation["report_id"], "observation report ID")
    if kind != "simulated" and observation["presence"] != "unknown" and not {"max_age_seconds", "report_id"} <= observation.keys():
        raise bad("An operator-reported observation requires a report ID and bounded freshness window.")
    capabilities = _index((_capability(item, kind) for item in array(value["capabilities"], "capabilities", 1, 16)), "name")
    dependencies = [parse_claim(item, dependency=True) for item in array(value.get("dependencies", []), "dependencies", 0, MAX_BUNDLE)]
    unique([item["resource"] for item in dependencies], "dependency resource")
    groups = value.get("conflict_groups", [])
    return {
        "resource_id": identifier(value["resource_id"], "resource ID"), "name": name(value["name"], "resource name"),
        "kind": kind, "steward": string(value["steward"], "steward", 128), "projects": scope,
        "binding": _binding(kind, value["binding"]), "capabilities": list(capabilities.values()),
        "administrative_state": choice(value.get("administrative_state", "enabled"), ("enabled", "disabled", "retired"), "administrative state"),
        "observation": observation, "conflict_groups": names(groups, "conflict group") if groups != [] else [],
        "dependencies": dependencies,
    }


def capability(resource, label):
    return next((item for item in resource["capabilities"] if item["name"] == label), None)


def domains(resource):
    domains = ["resource/" + resource["resource_id"]]
    domains.extend("group/" + group for group in resource["conflict_groups"])
    if resource["kind"] != "simulated":
        selector = resource["binding"]
        if "serial" in selector or "usb_path" in selector:
            for key in ("serial", "usb_path"):
                if key in selector:
                    domains.append("usb/" + sha256(encode([selector["vendor_id"], selector["product_id"], selector[key]]).encode()).hexdigest())
        for key in ("path", "device", "interface", "bus", "endpoint"):
            if key in selector:
                value = str(PurePosixPath(selector[key])) if key in {"path", "device"} else selector[key]
                domains.append(key + "/" + sha256(value.encode()).hexdigest())
    return sorted(set(domains))


def _validate_dependencies(resources):
    path = set()
    complete = set()

    def visit(resource_id):
        if resource_id in path:
            raise bad("Resource dependencies contain a cycle.")
        if resource_id in complete:
            return
        path.add(resource_id)
        for claim in resources[resource_id]["dependencies"]:
            target = resources.get(claim["resource"])
            requirement = capability(target, claim["capability"]) if target else None
            if requirement is None or claim["mode"] not in requirement["modes"]:
                raise bad("Dependency references an unknown resource, capability or lease mode.")
            visit(claim["resource"])
        path.remove(resource_id)
        complete.add(resource_id)

    for resource_id in resources:
        visit(resource_id)


def _rule(value, projects, principals, resources):
    fields(value, ("rule_id", "effect", "actions"), (
        "projects", "principals", "roles", "resources", "capabilities", "intents", "phases", "modes",
        "project_modes", "lease_modes", "max_ttl_seconds", "max_lease_seconds", "max_active_leases",
    ))
    result = {
        "rule_id": name(value["rule_id"], "rule ID"),
        "effect": choice(value["effect"], ("allow", "require_approval", "deny"), "rule effect"),
        "actions": choices(value["actions"], ACTIONS, "rule action"),
    }
    for key in ("projects", "roles", "capabilities", "phases"):
        if key in value:
            result[key] = names(value[key], key)
    if "projects" in result and not set(result["projects"]) <= projects.keys():
        raise bad("Rule references an unknown project.")
    for key, options in (("principals", principals), ("resources", resources)):
        if key in value:
            result[key] = choices(value[key], options, key)
    for key, options in (("intents", Intent), ("modes", OperatingMode), ("project_modes", OperatingMode), ("lease_modes", LeaseMode)):
        if key in value:
            result[key] = choices(value[key], options, key)
    for key, maximum in (("max_ttl_seconds", MAX_TTL), ("max_lease_seconds", 7 * MAX_TTL), ("max_active_leases", 256)):
        if key in value:
            result[key] = whole(value[key], key, 1, maximum)
    return result
