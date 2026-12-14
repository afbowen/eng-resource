"""Dispatch authenticated operations and commit state and audit together."""

import base64
import binascii
import json
import sqlite3
from hashlib import sha256
from uuid import uuid4

from .. import p3
from ..policy import denied, evaluate
from ..protocol import MAX_FRAME, MAX_PAGE, VERSION, ResourceError, bad, check_request, choice, encode, fields, identifier, resource_ref, string, whole
from . import inventory, jobs, leases
from .config import parse_config


class Context:
    def __init__(self, db, now, uid, request, daemon_uid, *, runner_enabled=False, p3_enabled=False):
        self.db, self.now, self.uid = db, now, uid
        self.request = request
        self.daemon_uid = daemon_uid
        self.runner_enabled = runner_enabled
        self.p3_enabled = p3_enabled
        self.project = None
        self.audit_details = {}
        self.reload()
        self.actor = self.config.actors.get(uid)

    def reload(self):
        self.host = self.db.execute("SELECT * FROM host WHERE singleton = 1").fetchone()
        if self.host is None:
            raise sqlite3.DatabaseError("Host identity is missing")
        try:
            self.config = parse_config(json.loads(self.host["config"]), self.daemon_uid)
        except (ValueError, ResourceError) as error:
            raise sqlite3.DatabaseError("Invalid persisted configuration") from error
        self.meta = {row["resource_id"]: row for row in self.db.execute("SELECT * FROM resources")}
        if self.config.resources.keys() != self.meta.keys():
            raise sqlite3.DatabaseError("The persisted inventory and binding records disagree")

    def event(self, action, outcome, reason, details, *, principal_id, project, correlate=True):
        self.db.execute("""INSERT INTO audit (event_id, time, principal_id, project, action, outcome, reason,
                           request_id, operation_id, config_revision, mode_revision, details)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""", (
            str(uuid4()), self.now.time(), principal_id, project, action, outcome, reason,
            self.request.get("request_id") if correlate else None,
            self.request.get("operation_id") if correlate else None,
            self.host["config_revision"], self.host["mode_revision"], encode(details),
        ))

    def decision(self, outcome, reason, extra=None):
        details = dict(self.audit_details)
        if extra:
            details.update(extra)
        self.event(self.request["method"], outcome, reason, details,
                   principal_id=self.actor["principal_id"] if self.actor else None, project=self.project)


def _host_status(ctx, params):
    fields(params)
    host = ctx.host
    capabilities = ["local_unix", "resource_registry", "resource_dependencies", "atomic_bundles",
                    "cooperative_leases", "lease_recovery", "host_audit"]
    if ctx.runner_enabled:
        capabilities.append("synthetic_python_jobs")
    if ctx.p3_enabled:
        capabilities.append("p3_validation")
    return {key: host[key] for key in ("host_id", "mode", "mode_revision", "config_revision")} | {
        "name": ctx.config.document["host_name"], "schema_versions": [VERSION],
        "capabilities": capabilities,
        "project": ctx.project, "project_phase": ctx.config.projects[ctx.project]["phase"] if ctx.project else None,
        "enforcement": "cooperative",
    }


def _inspect(ctx, resource):
    return evaluate(ctx.config, ctx.host["mode"], ctx.actor, ctx.project, "resource.inspect", resource, intent="inspect")


def _show_resource(ctx, params):
    fields(params, ("resource",))
    ref = resource_ref(params["resource"])
    resource = ctx.config.resources.get(ref) or ctx.config.resource_names.get(ref)
    if resource is None or ctx.project not in resource["projects"]:
        raise ResourceError("RESOURCE_NOT_FOUND", "No visible resource matches this reference.")
    try:
        decision = _inspect(ctx, resource)
    except ResourceError as error:
        raise ResourceError("RESOURCE_NOT_FOUND", "No visible resource matches this reference.") from error
    ctx.audit_details.update(resource_ids=[resource["resource_id"]], rule_ids=list(decision.rule_ids))
    return inventory.view(ctx, resource)


def _cursor(value, stream, position_type):
    try:
        raw = base64.b64decode(string(value, "cursor", 512), altchars=b"-_", validate=True)
        kind, position = json.loads(raw)
        if kind == stream and type(position) is position_type:
            if position_type is int:
                return whole(position, "audit cursor", 0, 2**63 - 1)
            return identifier(position, "cursor position")
    except (ValueError, UnicodeError, binascii.Error):
        pass
    raise bad("Invalid cursor for this list.")


def _pagination(params, stream, position_type):
    default = 0 if position_type is int else ""
    after = _cursor(params["after"], stream, position_type) if "after" in params else default
    return after, whole(params.get("limit", 50), "page size", 1, MAX_PAGE)


def _page(items, limit, stream, key):
    room = MAX_FRAME - 4096
    for index, item in enumerate(items[:limit]):
        room -= len(encode(item)) + 1
        if room < 0:
            limit = index
            break
    following = None
    if len(items) > limit:
        if limit == 0:
            raise ResourceError("SERVICE_FAILURE", "A record exceeds the response size limit.")
        following = _encode_cursor(stream, items[limit - 1][key])
    return {"items": items[:limit], "next_cursor": following}


def _encode_cursor(stream, position):
    return base64.urlsafe_b64encode(encode([stream, position]).encode()).decode()


def _list_resources(ctx, params):
    fields(params, (), ("after", "limit"))
    stream = f"resource/{ctx.project}"
    after, limit = _pagination(params, stream, str)
    items = []
    for resource_id in sorted(ctx.config.resources):
        if resource_id <= after:
            continue
        resource = ctx.config.resources[resource_id]
        try:
            _inspect(ctx, resource)
        except ResourceError:
            continue
        items.append(inventory.view(ctx, resource))
        if len(items) > limit:
            break
    ctx.audit_details["visible_count"] = min(len(items), limit)
    return _page(items, limit, stream, "resource_id")


def _list_leases(ctx, params):
    fields(params, (), ("after", "limit"))
    stream = f"lease/{ctx.project}"
    after, limit = _pagination(params, stream, str)
    rows = ctx.db.execute("""SELECT * FROM leases WHERE project = ? AND principal_id = ? AND lease_id > ?
                            ORDER BY lease_id LIMIT ?""", (ctx.project, ctx.actor["principal_id"], after, limit + 1))
    return _page([leases.lease_view(ctx, row) for row in rows], limit, stream, "lease_id")


def _apply_config(ctx, params):
    fields(params, ("revision", "config"))
    leases.expect_revision(params["revision"], ctx.host["config_revision"])
    result = inventory.apply(ctx, parse_config(params["config"], ctx.daemon_uid))
    ctx.audit_details.update(result)
    ctx.reload()
    leases.reap(ctx)
    return result


def _set_mode(ctx, params):
    fields(params, ("revision", "mode"))
    leases.expect_revision(params["revision"], ctx.host["mode_revision"])
    mode = choice(params["mode"], ("normal", "inspection_only", "maintenance"), "host mode")
    revision = ctx.host["mode_revision"] + 1
    ctx.db.execute("UPDATE host SET mode = ?, mode_revision = ? WHERE singleton = 1", (mode, revision))
    ctx.audit_details.update(previous_mode=ctx.host["mode"], mode=mode, mode_revision=revision)
    return {"mode": mode, "mode_revision": revision}


def _list_audit(ctx, params):
    fields(params, (), ("after", "limit", "scope"))
    scope = choice(params.get("scope", "project"), ("project", "host"), "audit scope")
    if scope == "host" and "audit_global" not in ctx.actor["roles"]:
        raise denied("This actor cannot read host-wide audit history.")
    if scope == "project" and ctx.project is None:
        raise bad("Select a project to read its audit history.")
    stream = "audit/host" if scope == "host" else f"audit/project/{ctx.project}"
    after, limit = _pagination(params, stream, int)
    if scope == "host":
        rows = ctx.db.execute("SELECT * FROM audit WHERE sequence > ? ORDER BY sequence LIMIT ?", (after, limit + 1))
    else:
        rows = ctx.db.execute("SELECT * FROM audit WHERE project = ? AND sequence > ? ORDER BY sequence LIMIT ?",
                              (ctx.project, after, limit + 1))
    items = [dict(row) | {"details": json.loads(row["details"])} for row in rows]
    page = _page(items, limit, stream, "sequence")
    position = page["items"][-1]["sequence"] if page["items"] else after
    return page | {"resume_cursor": _encode_cursor(stream, position)}


# Handler, mutation, required host role, project needed.
METHODS = {
    "host.status": (_host_status, False, None, False),
    "resource.list": (_list_resources, False, None, True),
    "resource.show": (_show_resource, False, None, True),
    "lease.acquire": (leases.acquire, True, None, True),
    "lease.list": (_list_leases, False, None, True),
    "lease.show": (leases.show, False, None, True),
    "lease.renew": (leases.renew, True, None, True),
    "lease.release": (leases.release, True, None, True),
    "recovery.resolve": (leases.resolve, True, "recovery", True),
    "admin.apply": (_apply_config, True, "config_admin", False),
    "admin.mode.set": (_set_mode, True, "mode_admin", False),
    "audit.list": (_list_audit, False, "audit", False),
    "job.submit": (jobs.submit, True, None, True),
    "job.status": (jobs.status, False, None, True),
    "job.p3-submit": (jobs.submit_p3, True, None, True),
    "job.artifact": (jobs.artifact, False, None, True),
}


def response(request_id, *, host_id=None, result=None, error=None):
    envelope = {"schema_version": VERSION, "request_id": request_id}
    if host_id is not None:
        envelope["host_id"] = host_id
    if error is not None:
        return envelope | {"error": error.as_dict()}
    return envelope | {"result": result}


class Service:
    def __init__(self, store, clock, daemon_uid, runner=None, p3_runner=None):
        self.store, self.clock, self.daemon_uid = store, clock, daemon_uid
        self.runner = runner
        self.p3_runner = p3_runner

    def _context(self, db, uid=None, request=None):
        return Context(db, self.clock.now(), uid, request or {}, self.daemon_uid,
                       runner_enabled=self.runner is not None,
                       p3_enabled=self.p3_runner is not None and self.p3_runner.ready())

    def reconcile(self, *, startup=False, take_job=False):
        with self.store.transaction() as db:
            ctx = self._context(db)
            leases.reap(ctx, startup=startup)
            jobs.abandon(ctx, startup=startup)
            if take_job and (self.runner is not None or self.p3_runner is not None):
                return jobs.take(ctx)

    def run_job(self, job):
        with self.store.transaction() as db:
            ctx = self._context(db)
            if not jobs.can_dispatch(ctx, job):
                jobs.finish(ctx, job, None)
                return
        try:
            runner = self.p3_runner if job["profile"] == p3.PROFILE else self.runner
            result = runner.run(job) if runner is not None else None
        except (OSError, ResourceError, RuntimeError):
            result = None
        with self.store.transaction() as db:
            ctx = self._context(db)
            jobs.finish(ctx, job, result)

    def handle(self, uid, payload):
        request_id = None
        host_id = None
        try:
            if isinstance(payload, dict) and "request_id" in payload:
                request_id = string(payload["request_id"], "request ID", 64)
            request = check_request(payload)
            with self.store.transaction() as db:
                ctx = self._context(db, uid, request)
                host_id = ctx.host["host_id"]
                leases.reap(ctx)
                result = self._dispatch(ctx)
            return response(request_id, host_id=host_id, **result)
        except ResourceError as error:
            return response(request_id, host_id=host_id, error=error)
        except sqlite3.OperationalError as error:
            error_name = getattr(error, "sqlite_errorname", "")
            if error_name.startswith(("SQLITE_BUSY", "SQLITE_LOCKED")) or (
                str(error) in ("database is locked", "database table is locked")
            ):
                failure = ResourceError("SERVICE_BUSY", "The daemon is busy. Retry the same operation.", retryable=True)
            else:
                failure = ResourceError("STORAGE_FAILURE", "Durable state is unavailable.")
            return response(request_id, host_id=host_id, error=failure)
        except sqlite3.DatabaseError:
            return response(request_id, host_id=host_id, error=ResourceError("STORAGE_FAILURE", "Durable state is unavailable."))

    def _dispatch(self, ctx):
        db, request = ctx.db, ctx.request
        db.execute("SAVEPOINT operation")
        try:
            result, replayed = self._run(ctx)
        except ResourceError as error:
            db.execute("ROLLBACK TO operation")
            # The context may have read state from within the rolled-back savepoint.
            ctx.reload()
            visible = {"rule_ids": error.details["rule_ids"]} if "rule_ids" in error.details else None
            ctx.decision("deny", error.code, visible)
            return {"error": error}
        finally:
            db.execute("RELEASE operation")
        if request["method"] != "audit.list":
            ctx.decision("allow", "REPLAY" if replayed else "ALLOWED")
        return {"result": result}

    def _run(self, ctx):
        request = ctx.request
        if ctx.actor is None:
            raise ResourceError("UNAUTHENTICATED", "This operating-system identity is not registered.")
        project = request.get("project")
        projects = ctx.actor["projects"]
        if project is not None and project not in projects:
            raise denied("The authenticated actor is not assigned to the selected project.")
        if project is None and len(projects) == 1:
            project = projects[0]
        ctx.project = project
        method = request["method"]
        if method not in METHODS:
            raise ResourceError("METHOD_UNAVAILABLE", "This operation is unavailable on the daemon.")
        handler, mutation, role, requires_project = METHODS[method]
        if role is not None and role not in ctx.actor["roles"]:
            raise denied("The authenticated actor lacks the required host role.")
        if requires_project and project is None:
            raise bad("Select a project for this operation.")
        if not mutation:
            if "operation_id" in request:
                raise bad("Only mutations accept an operation ID.")
            return handler(ctx, request["params"]), False
        if "operation_id" not in request:
            raise bad("A mutation requires an operation ID.")
        key = (ctx.actor["principal_id"], project or "", request["operation_id"])
        digest = sha256(encode([method, request["params"]]).encode()).hexdigest()
        replay = ctx.db.execute("SELECT digest, result FROM operations WHERE principal_id = ? AND project = ? AND operation_id = ?", key).fetchone()
        if replay:
            if replay["digest"] != digest:
                raise ResourceError("OPERATION_ID_REUSED", "This operation ID was used with a different request.")
            return json.loads(replay["result"]), True
        result = handler(ctx, request["params"])
        ctx.db.execute("INSERT INTO operations VALUES (?, ?, ?, ?, ?)", (*key, digest, encode(result)))
        return result, False
