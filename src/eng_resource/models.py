"""Public typed SDK models for the V1 control plane."""

from dataclasses import dataclass
from enum import Enum
from typing import Generic, TypeVar


class Intent(str, Enum):
    INSPECT = "inspect"
    DEVELOP = "develop"
    HARDWARE_INTERACT = "hardware_interact"
    TEST_EXECUTE = "test_execute"
    DEPLOY = "deploy"


class LeaseMode(str, Enum):
    SHARED = "shared"
    EXCLUSIVE = "exclusive"


class LeaseState(str, Enum):
    ACTIVE = "active"
    STALE = "stale"
    RELEASING = "releasing"
    QUARANTINED = "quarantined"
    RELEASED = "released"


class OperatingMode(str, Enum):
    NORMAL = "normal"
    INSPECTION_ONLY = "inspection_only"
    MAINTENANCE = "maintenance"


class ResourceKind(str, Enum):
    USB = "usb"
    SERIAL = "serial"
    CAN = "can"
    CAMERA = "camera"
    POWER_CONTROLLER = "power_controller"
    INSTRUMENT = "instrument"
    DEVELOPMENT_DIRECTORY = "development_directory"
    TEST_DATASET = "test_dataset"
    SIMULATED = "simulated"


class Enforcement(str, Enum):
    COOPERATIVE = "cooperative"


@dataclass(frozen=True)
class Claim:
    resource: str
    capability: str
    mode: LeaseMode

    def to_wire(self):
        return {"resource": self.resource, "capability": self.capability, "mode": self.mode.value}


@dataclass(frozen=True)
class LeaseClaim:
    resource_id: str
    capability: str
    mode: LeaseMode
    binding_generation: int
    enforcement: Enforcement


@dataclass(frozen=True)
class Lease:
    lease_id: str
    host_id: str
    principal_id: str
    project: str
    intent: Intent
    purpose: str | None
    state: LeaseState
    revision: int
    claims: tuple[LeaseClaim, ...]
    heartbeat_deadline: str
    hard_deadline: str
    reason: str | None
    enforcement: Enforcement

    @classmethod
    def from_wire(cls, value):
        return cls(
            lease_id=value["lease_id"], host_id=value["host_id"], principal_id=value["principal_id"],
            project=value["project"], intent=Intent(value["intent"]), purpose=value["purpose"],
            state=LeaseState(value["state"]), revision=value["revision"],
            claims=tuple(LeaseClaim(
                entry["resource_id"], entry["capability"], LeaseMode(entry["mode"]),
                entry["binding_generation"], Enforcement(entry["enforcement"]),
            ) for entry in value["claims"]), heartbeat_deadline=value["heartbeat_deadline"],
            hard_deadline=value["hard_deadline"], reason=value["reason"],
            enforcement=Enforcement(value["enforcement"]),
        )


@dataclass(frozen=True)
class Capability:
    name: str
    intents: tuple[Intent, ...]
    modes: tuple[LeaseMode, ...]
    share_limit: int


@dataclass(frozen=True)
class Resource:
    resource_id: str
    host_id: str
    name: str
    kind: ResourceKind
    steward: str
    capabilities: tuple[Capability, ...]
    administrative_state: str
    presence: str
    operational_state: str
    observed_at: str | None
    observation_source: str
    availability: str
    binding_generation: int
    config_revision: int
    holds: tuple[str, ...]
    enforcement: Enforcement

    @classmethod
    def from_wire(cls, value):
        return cls(
            value["resource_id"], value["host_id"], value["name"], ResourceKind(value["kind"]),
            value["steward"], tuple(Capability(
                entry["name"], tuple(Intent(intent) for intent in entry["intents"]),
                tuple(LeaseMode(mode) for mode in entry["modes"]), entry["share_limit"],
            ) for entry in value["capabilities"]), value["administrative_state"], value["presence"],
            value["operational_state"], value["observed_at"], value["observation_source"],
            value["availability"], value["binding_generation"], value["config_revision"],
            tuple(value["holds"]), Enforcement(value["enforcement"]),
        )


@dataclass(frozen=True)
class HostStatus:
    host_id: str
    name: str
    schema_versions: tuple[int, ...]
    capabilities: tuple[str, ...]
    mode: OperatingMode
    mode_revision: int
    config_revision: int
    project: str | None
    project_phase: str | None
    enforcement: Enforcement

    @classmethod
    def from_wire(cls, value):
        return cls(
            value["host_id"], value["name"], tuple(value["schema_versions"]),
            tuple(value["capabilities"]), OperatingMode(value["mode"]), value["mode_revision"],
            value["config_revision"], value["project"], value["project_phase"],
            Enforcement(value["enforcement"]),
        )


@dataclass(frozen=True)
class AuditEvent:
    sequence: int
    event_id: str
    time: str
    principal_id: str | None
    project: str | None
    action: str
    outcome: str
    reason: str
    request_id: str | None
    operation_id: str | None
    config_revision: int
    mode_revision: int
    details: dict[str, object]

    @classmethod
    def from_wire(cls, value):
        return cls(**{key: value[key] for key in cls.__dataclass_fields__})


@dataclass(frozen=True)
class ConfigRevision:
    config_revision: int


@dataclass(frozen=True)
class ModeRevision:
    mode: OperatingMode
    mode_revision: int


Record = TypeVar("Record")


@dataclass(frozen=True)
class Page(Generic[Record]):
    items: tuple[Record, ...]
    next_cursor: str | None
    resume_cursor: str | None = None
