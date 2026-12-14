"""Command-line client for the engineering resource daemon."""

import argparse
import base64
import json
import os
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile

from . import p3
from .client import Client
from .models import Intent, OperatingMode
from .protocol import MAX_FRAME, VERSION, ResourceError, bad, decode
from .synthetic import DEFAULT_TIMEOUT, MAX_SOURCE

EXIT_CODES = {
    "INVALID_REQUEST": 2, "UNSUPPORTED_VERSION": 2, "METHOD_UNAVAILABLE": 2, "OPERATION_ID_REUSED": 2,
    "POLICY_DENIED": 3, "POLICY_LIMIT": 3, "UNAUTHENTICATED": 3, "APPROVAL_UNSUPPORTED": 3,
    "ENFORCEMENT_UNAVAILABLE": 4, "RESOURCE_CONFLICT": 4, "RESOURCE_QUARANTINED": 4,
    "RESOURCE_UNAVAILABLE": 4, "RESOURCE_NOT_FOUND": 4, "CAPABILITY_UNAVAILABLE": 4,
    "LEASE_NOT_FOUND": 4, "LEASE_STALE": 4, "REVISION_MISMATCH": 4, "RECOVERY_NOT_PENDING": 4,
    "CONFIG_CONFLICT": 4, "RECOVERY_EVIDENCE_REQUIRED": 4,
    "JOB_NOT_FOUND": 4, "JOB_MANAGED_LEASE": 4, "ARTIFACT_NOT_FOUND": 4,
}


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise bad(message)


def _command(parent, label, method, *, mutation=False):
    parser = parent.add_parser(label)
    parser.set_defaults(method=method, mutation=mutation)
    if mutation:
        parser.add_argument("--operation-id", default=argparse.SUPPRESS)
    return parser


def _pages(parser):
    parser.add_argument("--after", default=argparse.SUPPRESS)
    parser.add_argument("--limit", type=int, default=argparse.SUPPRESS)


def _parser():
    parser = _Parser(prog="erm", description="Engineering resource control")
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--socket", type=Path)
    target.add_argument("--host")
    parser.add_argument("--ssh-profiles", type=Path)
    parser.add_argument("--project")
    parser.add_argument("--json", action="store_true")
    group = parser.add_subparsers(required=True)

    host = group.add_parser("host").add_subparsers(required=True)
    _command(host, "status", "host.status")

    resource = group.add_parser("resource").add_subparsers(required=True)
    _pages(_command(resource, "list", "resource.list"))
    _command(resource, "show", "resource.show").add_argument("resource")

    lease = group.add_parser("lease").add_subparsers(required=True)
    _pages(_command(lease, "list", "lease.list"))
    _command(lease, "show", "lease.show").add_argument("lease_id")
    acquire = _command(lease, "acquire", "lease.acquire", mutation=True)
    acquire.add_argument("--claim", action="append", dest="claims", required=True, metavar="RESOURCE:CAPABILITY:MODE")
    acquire.add_argument("--intent", choices=[value.value for value in Intent], required=True)
    acquire.add_argument("--ttl", dest="ttl_seconds", type=int, required=True)
    acquire.add_argument("--purpose", default=argparse.SUPPRESS)
    acquire.add_argument("--require-enforcement", action="store_true")
    renew = _command(lease, "renew", "lease.renew", mutation=True)
    renew.add_argument("lease_id")
    renew.add_argument("--revision", type=int, required=True)
    renew.add_argument("--ttl", dest="ttl_seconds", type=int, required=True)
    release = _command(lease, "release", "lease.release", mutation=True)
    release.add_argument("lease_id")
    release.add_argument("--revision", type=int, required=True)
    release.add_argument("--evidence", default=argparse.SUPPRESS)

    recovery = group.add_parser("recovery").add_subparsers(required=True)
    resolve = _command(recovery, "resolve", "recovery.resolve", mutation=True)
    resolve.add_argument("lease_id")
    resolve.add_argument("--revision", type=int, required=True)
    resolve.add_argument("--evidence-file", type=Path, required=True)

    admin = group.add_parser("admin").add_subparsers(required=True)
    apply = _command(admin, "apply", "admin.apply", mutation=True)
    apply.add_argument("--revision", type=int, required=True)
    apply.add_argument("--config", type=Path, required=True)
    mode = admin.add_parser("mode").add_subparsers(required=True)
    set_mode = _command(mode, "set", "admin.mode.set", mutation=True)
    set_mode.add_argument("mode", choices=[value.value for value in OperatingMode])
    set_mode.add_argument("--revision", type=int, required=True)

    audit = group.add_parser("audit").add_subparsers(required=True)
    log = _command(audit, "list", "audit.list")
    _pages(log)
    log.add_argument("--host-wide", action="store_const", dest="scope", const="host", default=argparse.SUPPRESS)

    job = group.add_parser("job").add_subparsers(required=True)
    submit = _command(job, "submit", "job.submit", mutation=True)
    submit.add_argument("--source", dest="source_file", type=Path, required=True)
    submit.add_argument("--timeout", dest="timeout_seconds", type=int, default=DEFAULT_TIMEOUT)
    _command(job, "status", "job.status").add_argument("job_id")
    _command(job, "p3-submit", "job.p3-submit", mutation=True).add_argument("resource")
    artifact = _command(job, "artifact", "job.artifact")
    artifact.add_argument("job_id")
    artifact.add_argument("--output", type=Path, required=True)
    return parser


def _read_file(filename, limit=MAX_FRAME):
    try:
        with filename.open("rb") as source:
            data = source.read(limit + 1)
    except OSError as error:
        raise bad("Could not read the selected input file.") from error
    if len(data) > limit:
        raise bad("The selected input file is too large.")
    return data


def _params(args):
    if "claims" in args:
        claims = []
        for value in args["claims"]:
            parts = value.split(":")
            if len(parts) != 3:
                raise bad("Use RESOURCE:CAPABILITY:MODE for each claim.")
            claims.append(dict(zip(("resource", "capability", "mode"), parts)))
        args["claims"] = claims
    if "config" in args:
        args["config"] = decode(_read_file(args["config"]))
    if "source_file" in args:
        args["source_b64"] = base64.b64encode(_read_file(args.pop("source_file"), MAX_SOURCE)).decode("ascii")
    if "evidence_file" in args:
        try:
            args["evidence"] = _read_file(args.pop("evidence_file")).decode("utf-8").strip()
        except UnicodeDecodeError as error:
            raise bad("The evidence file must be UTF-8.") from error
    return args


def _save_artifact(output, result):
    metadata, raw = p3.verified_artifact(result)
    try:
        with NamedTemporaryFile(dir=output.parent) as temporary:
            temporary.write(raw)
            temporary.flush()
            os.fsync(temporary.fileno())
            os.link(temporary.name, output)
    except OSError as error:
        raise bad("Could not save the P3 artifact to a new local output file.") from error
    return metadata


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    json_output = "--json" in argv
    try:
        args = vars(_parser().parse_args(argv))
        json_output = args.pop("json")
        socket_path, host = args.pop("socket"), args.pop("host")
        profiles, project = args.pop("ssh_profiles"), args.pop("project")
        if (host is None) != (profiles is None):
            raise bad("--host and --ssh-profiles must be used together.")
        client = (Client.for_host(host, profiles, project=project) if host is not None
                  else Client.local(socket_path, project=project))
        method = args.pop("method")
        mutation = args.pop("mutation")
        operation_id = args.pop("operation_id", None)
        output = args.pop("output", None)
        reply = client.request(method, _params(args), mutation=mutation, operation_id=operation_id)
        if output is not None and "result" in reply:
            reply["result"] = _save_artifact(output, reply["result"])
    except ResourceError as error:
        reply = {"schema_version": VERSION, "request_id": None, "error": error.as_dict()}
    if json_output:
        print(json.dumps(reply, sort_keys=True))
    elif "error" in reply:
        print(f"{reply['error']['code']}: {reply['error']['message']}", file=sys.stderr)
    else:
        print(json.dumps(reply["result"], indent=2, sort_keys=True))
    if "error" in reply:
        return EXIT_CODES.get(reply["error"]["code"], 5)
    return 0


if __name__ == "__main__":
    sys.exit(main())
