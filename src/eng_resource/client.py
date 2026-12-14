"""Typed SDK for use directly from existing Python utilities."""

import base64
from os import PathLike
from typing import Iterable
from uuid import UUID, uuid4

from . import p3
from .models import AuditEvent, Claim, ConfigRevision, HostStatus, Intent, Lease, ModeRevision, OperatingMode, Page, Resource
from .protocol import VERSION, ResourceError
from .ssh import SSHTransport
from .synthetic import DEFAULT_TIMEOUT, SyntheticJob
from .transport import Transport, UnixTransport


class Client:
    def __init__(self, transport: Transport, *, project: str | None = None):
        self.transport = transport
        self.project = project

    @classmethod
    def local(cls, socket_path: str | PathLike | None = None, *, project: str | None = None, timeout: float = 5.0):
        return cls(UnixTransport(socket_path, timeout), project=project)

    @classmethod
    def for_host(cls, alias: str, profile_path: str | PathLike, *, project: str | None = None, timeout: float = 15.0):
        return cls(SSHTransport(alias, profile_path, timeout), project=project)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        # Calls open a short-lived transport connection. Exiting does not release a hold.
        return False

    def request(self, method: str, params: dict, *, mutation: bool = False, operation_id: UUID | str | None = None) -> dict:
        """Send a V1 request and return its raw envelope for machine-oriented callers."""
        request = {"schema_version": VERSION, "request_id": str(uuid4()), "method": method, "params": params}
        if self.project is not None:
            request["project"] = self.project
        if mutation:
            request["operation_id"] = str(operation_id if operation_id is not None else uuid4())
        reply = self.transport.exchange(request)
        if not isinstance(reply, dict) or type(reply.get("schema_version")) is not int or reply["schema_version"] != VERSION:
            raise ResourceError("INVALID_RESPONSE", "The daemon returned an invalid response envelope.")
        if ("result" in reply) == ("error" in reply):
            raise ResourceError("INVALID_RESPONSE", "The daemon returned an invalid response outcome.")
        if reply.get("request_id") != request["request_id"] and not (
            "request_id" in reply and reply["request_id"] is None and "error" in reply
        ):
            raise ResourceError("INVALID_RESPONSE", "The daemon response does not match the request.")
        if "error" in reply and not _valid_error(reply["error"]):
            raise ResourceError("INVALID_RESPONSE", "The daemon returned an invalid error record.")
        return reply

    def _result(self, method, params, *, mutation=False, operation_id=None):
        reply = self.request(method, params, mutation=mutation, operation_id=operation_id)
        if "error" in reply:
            error = reply["error"]
            raise ResourceError(error["code"], error["message"], retryable=error["retryable"], details=error["details"])
        return reply["result"]

    def host_status(self) -> HostStatus:
        return HostStatus.from_wire(self._result("host.status", {}))

    def get_resource(self, ref: str) -> Resource:
        return Resource.from_wire(self._result("resource.show", {"resource": ref}))

    def list_resources(self, *, after: str | None = None, limit: int = 50) -> Page[Resource]:
        return self._list("resource.list", Resource, after, limit)

    def acquire(self, claims: Iterable[Claim], intent: Intent, ttl_seconds: int, operation_id: UUID | str | None = None,
                *, purpose: str | None = None, require_enforcement: bool = False) -> Lease:
        params = {"claims": [claim.to_wire() for claim in claims], "intent": intent.value,
                  "ttl_seconds": ttl_seconds, "require_enforcement": require_enforcement}
        if purpose is not None:
            params["purpose"] = purpose
        return Lease.from_wire(self._result("lease.acquire", params, mutation=True, operation_id=operation_id))

    def get_lease(self, lease_id: str) -> Lease:
        return Lease.from_wire(self._result("lease.show", {"lease_id": lease_id}))

    def list_leases(self, *, after: str | None = None, limit: int = 50) -> Page[Lease]:
        return self._list("lease.list", Lease, after, limit)

    def renew(self, lease_id: str, revision: int, ttl_seconds: int, operation_id: UUID | str | None = None) -> Lease:
        params = {"lease_id": lease_id, "revision": revision, "ttl_seconds": ttl_seconds}
        return Lease.from_wire(self._result("lease.renew", params, mutation=True, operation_id=operation_id))

    def release(self, lease_id: str, revision: int, operation_id: UUID | str | None = None, *, evidence: str | None = None) -> Lease:
        params = {"lease_id": lease_id, "revision": revision}
        if evidence is not None:
            params["evidence"] = evidence
        return Lease.from_wire(self._result("lease.release", params, mutation=True, operation_id=operation_id))

    def resolve_recovery(self, lease_id: str, revision: int, evidence: str, operation_id: UUID | str | None = None) -> Lease:
        params = {"lease_id": lease_id, "revision": revision, "evidence": evidence}
        return Lease.from_wire(self._result("recovery.resolve", params, mutation=True, operation_id=operation_id))

    def set_mode(self, mode: OperatingMode, revision: int, operation_id: UUID | str | None = None) -> ModeRevision:
        result = self._result("admin.mode.set", {"mode": mode.value, "revision": revision}, mutation=True, operation_id=operation_id)
        return ModeRevision(OperatingMode(result["mode"]), result["mode_revision"])

    def apply_config(self, config: dict, revision: int, operation_id: UUID | str | None = None) -> ConfigRevision:
        result = self._result("admin.apply", {"config": config, "revision": revision}, mutation=True, operation_id=operation_id)
        return ConfigRevision(result["config_revision"])

    def list_audit(self, *, after: str | None = None, limit: int = 50, host_wide: bool = False) -> Page[AuditEvent]:
        return self._list("audit.list", AuditEvent, after, limit, scope="host" if host_wide else "project")

    def submit_synthetic(self, source: bytes, *, timeout_seconds: int = DEFAULT_TIMEOUT,
                         operation_id: UUID | str | None = None) -> SyntheticJob:
        params = {"source_b64": base64.b64encode(source).decode("ascii"), "timeout_seconds": timeout_seconds}
        return SyntheticJob.from_wire(self._result("job.submit", params, mutation=True, operation_id=operation_id))

    def get_job(self, job_id: str) -> SyntheticJob:
        return SyntheticJob.from_wire(self._result("job.status", {"job_id": job_id}))

    def submit_p3(self, resource: str, *, operation_id: UUID | str | None = None) -> dict:
        return self._result("job.p3-submit", {"resource": resource}, mutation=True, operation_id=operation_id)

    def get_p3_job(self, job_id: str) -> dict:
        return self._result("job.status", {"job_id": job_id})

    def get_p3_artifact(self, job_id: str) -> tuple[dict, bytes]:
        return p3.verified_artifact(self._result("job.artifact", {"job_id": job_id}))

    def _list(self, method, model, after, limit, **params):
        params["limit"] = limit
        if after is not None:
            params["after"] = after
        result = self._result(method, params)
        return Page(tuple(model.from_wire(item) for item in result["items"]), result["next_cursor"], result.get("resume_cursor"))


def _valid_error(error):
    return (isinstance(error, dict) and isinstance(error.get("code"), str)
            and isinstance(error.get("message"), str) and type(error.get("retryable")) is bool
            and isinstance(error.get("details"), dict))
