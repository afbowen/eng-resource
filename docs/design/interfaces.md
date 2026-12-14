# CLI, SDK and wire contract

The CLI is `erm`, the foreground daemon is `ermd`, and the Python package is
`eng_resource`. Examples describe milestone interfaces. Commands for inspection
filter results to the authenticated principal. CLI JSON uses stdout exclusively
for the response, with diagnostics on stderr. The SDK returns typed records or
raises a typed `ResourceError` carrying the same error, even for remote requests.

| Operation | Proposed CLI | SDK method | First milestone |
| --- | --- | --- | --- |
| Describe service | `erm host status` | `host_status()` | V0.1A |
| Browse or inspect | `erm resource list`, `erm resource show RESOURCE` | `list_resources()`, `get_resource(ref)` | V0.1A |
| Reserve a set | `erm lease acquire --claim sim-camera:capture:exclusive --intent test_execute --ttl 60` | `acquire(claims, intent, ttl_seconds, operation_id)` | V0.1A |
| Inspect or renew | `erm lease show LEASE`, `erm lease renew LEASE --revision 1 --ttl 60` | `get_lease(id)`, `renew(id, revision, ttl_seconds, operation_id)` | V0.1A |
| Release or recover | `erm lease release LEASE --revision 2`, `erm recovery resolve LEASE --revision REV --evidence-file FILE` | `release(id, revision, operation_id)`, `resolve_recovery(id, revision, evidence, operation_id)` | V0.1A |
| Manage host settings | `erm admin apply --config FILE --revision REV`, `erm admin mode set inspection_only --revision REV` | `apply_config(config, revision)`, `set_mode(mode, revision)` | V0.1A |
| Read permitted audit history | `erm audit list --after CURSOR` | `list_audit(after=cursor)` | V0.1A |
| Target an enrolled host | `erm --host camera-lab --ssh-profiles FILE resource list` | `Client.for_host("camera-lab", FILE)` | SSH transport |
| Request or review approval | `erm approval request --operation-file FILE`, `erm approval show APPROVAL`, `erm approval decide APPROVAL --approve --reason TEXT` | `request_approval(operation)`, `get_approval(id)`, `decide_approval(id, decision, reason)` | Deferred |
| Submit or monitor synthetic Python | `erm job submit --source FILE --timeout 30`, `erm job status JOB` | `submit_synthetic(source, timeout_seconds=30, operation_id=...)`, `get_job(id)` | Synthetic profile |
| Validate a registered P3 and fetch one capture | `erm job p3-submit RESOURCE`, `erm job artifact JOB --output NEW.npz` | `submit_p3(ref, operation_id=...)`, `get_p3_job(id)`, `get_p3_artifact(id)` | P3 candidate |
| Submit a job with hardware or workspace claims | `erm job submit --spec-file FILE --require-enforcement`, `erm job artifacts JOB` | `submit_job(spec, operation_id)`, `list_artifacts(id)` | Planned |
| Interrupt an active job | `erm job stop JOB --approval APPROVAL` | `stop_job(id, approval_id, operation_id)` | V0.1C |

Specify global options `--socket`, `--project` and `--json` before a subcommand.
A write accepts `--operation-id` after its subcommand. The default target is
local. A project option selects a project assigned to the authenticated
principal. The service can infer an actor's single assigned project. A
repeatable `--claim` adds to the same atomic lease. `--require-enforcement`
rejects a cooperative acquisition without creating a claim.
Inventory, lease and audit list methods use bounded pages and opaque cursors.
The audit `resume_cursor` continues from the last delivered event, including
when the page reaches the end of available history.
Inventory detail is filtered even when a caller knows a resource ID. Public
operation IDs and a lease's `purpose` can link a test to its reservation.

## Wire and retry semantics

Use newline-delimited UTF-8 JSON with a 1 MiB limit per frame including its LF.
Use one request and one response per connection. The SSH transport sends exactly
one frame, closes input and accepts a reply only after stdout and diagnostics
close and the SSH process exits successfully. An unsuccessful SSH session can
leave a submitted mutation's outcome unknown. The SDK never resends a request
automatically. Use the same operation ID and payload to resolve an ambiguous
mutation. See the [wire schema](../../schemas/wire-v1.schema.json) and
[configuration schema](../../schemas/config-v1.schema.json). A request
contains `schema_version`, `request_id`, `method`, optional `project` and
validated `params`. Mutations require a top-level `operation_id`. Responses include
`schema_version`, `request_id`, and exactly one of `result` or `error`, with the
serving `host_id` when known. The error carries a stable `code`, a human-readable
`message`, `retryable`, and code-specific `details`. `host.status` advertises
supported schema versions and service capabilities. Reject unknown request
fields, unsupported versions, malformed frames and oversized bodies. Clients
ignore additive result fields. A breaking contract requires a new major schema
version. CLI release and DB schema versions evolve independently.

```json
{
  "schema_version": 1,
  "request_id": "req-17",
  "operation_id": "dcfddd53-dda6-49d2-894b-7f8a45c5d868",
  "method": "lease.acquire",
  "project": "thermal-capture",
  "params": {
    "intent": "test_execute",
    "ttl_seconds": 60,
    "claims": [{"resource": "sim-camera", "capability": "capture", "mode": "shared"}]
  }
}
```

```json
{
  "schema_version": 1,
  "request_id": "req-17",
  "host_id": "f34c805e-c657-425b-90d5-ecdbe62e83e0",
  "error": {
    "code": "RESOURCE_CONFLICT",
    "message": "The requested camera is already reserved in exclusive mode.",
    "retryable": false,
    "details": {
      "conflicts": [
        {
          "resource_id": "ca9f32ca-7788-4264-8ef5-599bdf4e546e",
          "requested_mode": "shared",
          "blocking_mode": "exclusive"
        }
      ]
    }
  }
}
```

CLI exit codes are `0` for success, `2` for input or protocol errors,
`3` for authorization/approval outcomes, `4` for resource state, conflicts and
revision mismatches, and `5` for transport or service failure. Examples include
`POLICY_DENIED`, `APPROVAL_UNSUPPORTED`, `APPROVAL_REQUIRED`, `APPROVAL_STALE`,
`LEASE_STALE`, `REVISION_MISMATCH`, `RESOURCE_QUARANTINED`,
`ENFORCEMENT_UNAVAILABLE`, `UNSUPPORTED_VERSION`, `OPERATION_ID_REUSED` and
retryable `SERVICE_BUSY`. Conflicts disclose only authorized details. `retryable`
indicates whether immediate retry after a transient service failure is safe.
After a policy or resource-state change, callers can initiate a new operation.

The daemon binds a mutation to `(host_id, principal_id, project, operation_id)`
and a digest of the method and canonical JSON parameters. On a lost reply,
retry using the same operation ID, method and parameters. The server returns
the stored successful result while the requester remains authorized to see it.
A different payload with that committed ID fails. A replay can describe a historical success. Fetch current
status before relying on a lease. Managed job admission uses current state.
Preserve mutation deduplication records in V0.1 and review retention before
introducing expiry. Use expected revisions for updates to avoid delayed writes
overwriting newer decisions.

## Local developer and existing test script

Use a simulated inventory in V0.1A. These examples assume `sim-camera` exposes
`capture`, and its policy permits the local actor in `thermal-capture` to reserve
it for a test. `--ttl` is in seconds. The output of acquisition supplies the
lease ID and revision. Use `lease show` to inspect its current state.

```sh
ermd --socket "$demo/erm.sock" --state-dir "$demo/state" --config "$demo/config.json"
# In a second terminal
erm --socket "$demo/erm.sock" --project thermal-capture --json resource list
erm --socket "$demo/erm.sock" --project thermal-capture --json lease acquire \
  --claim sim-camera:capture:exclusive --intent test_execute --ttl 60
# Set LEASE to the returned lease ID.
erm --socket "$demo/erm.sock" --project thermal-capture --json lease renew "$LEASE" --revision 1 --ttl 60
erm --socket "$demo/erm.sock" --project thermal-capture --json lease release "$LEASE" --revision 2
```

```python
from uuid import uuid4

from eng_resource import Claim, Client, Intent, LeaseMode

with Client.local(project="thermal-capture") as client:
    lease = client.acquire(
        claims=[Claim("sim-camera", "capture", LeaseMode.EXCLUSIVE)],
        intent=Intent.TEST_EXECUTE,
        ttl_seconds=60,
        operation_id=uuid4(),
    )
    # Run a bounded simulated operation and stop it before releasing the hold.
    client.release(lease.lease_id, lease.revision, operation_id=uuid4())
```

For longer cooperative tests, renew while the test is healthy and stop the
activity on lost renewal or cancellation. Keep the hold when termination or
cleanup is uncertain and follow the recovery procedure. V0.1C managed jobs
move heartbeat responsibility to the host and support a detached client.

## Synthetic Python jobs

`job.submit` accepts `source_b64` containing up to 65,536 exact UTF-8 source
bytes in canonical base64, and optional `timeout_seconds` from 1 to 60
(default 30). It requires a caller-supplied mutation ID on the wire. The CLI
and SDK can generate that ID, but callers that need to recover after an
ambiguous submission should persist it before starting the request. The
daemon checks the enrolled principal's standing grant for the registered
`synthetic-python` resource with the `run` capability. The caller supplies
neither a path on the host nor resource claims, command arguments or devices.

The result of admission is the job ID, lease ID, profile, state and input
SHA-256. The daemon submits the persisted job once and returns the original
admission on replay. The `job.start` audit event records the dispatch
reservation. The runner and the sandbox bootstrap reject a handoff that
arrives after its lease-derived host boot-time deadline.
Use `job.status` with `job_id` to get current state and
result. The job owner in its authenticated project can retrieve the result.
Normal states are `starting`, `running`, `succeeded` and `failed`. A crash or
unconfirmed cleanup yields `recovery_required` and retains the reservation
until authorized recovery. Client lease renewal and release are rejected for
a job-owned hold. The private runner validates the input again and the daemon
checks the returned ID and digest before recording completion and release.

The result object contains `outcome` (`completed`, `timed_out`,
`output_limit`, or `sandbox_error`), integer `exit_status` only for a
completed interpreter run, `elapsed_ms`, raw captured streams in
`stdout_b64` and `stderr_b64`, and per-stream truncation flags. The SDK
converts the streams to bytes. Captured data is untrusted. The launcher,
interpreter startup and cleanup checks generate the outcome. A completed
exit 0 yields `succeeded`. Other known outcomes yield `failed`. An
unconfirmed outcome has no result. Each decoded stream is capped at
65,536 bytes and the complete private runner reply at 256 KiB.

`erm job submit` and `erm job status` use the ordinary CLI exit codes for
the operation. A successful status query exits zero even if the test failed.
Check the job state and result separately. Qualification and reproducible
commands are in the [synthetic runbook](../synthetic-operations.md).

## Proposed approval and hardware job extensions

In this future workflow, a requesting agent submits a normalized operation, such as an acquisition or
job submission. A separate human inspects the approval ID, exact scope and
expiry, then approves or denies it. The requester submits the original
operation with that approval reference. Resource availability is rechecked.
In this V0.1C example, `p3-capture.operation.json` contains an object with
`method` set to `job.submit` and `params` containing `spec` and
`require_enforcement`. The file `p3-capture.job.json` holds the same `spec`.
Both resolve to the same job profile, inputs, claim set and enforcement
requirement. The job profile provides its own argv template and run limits.

```sh
# Requesting principal
erm --host camera-lab --project thermal-capture approval request \
  --operation-file p3-capture.operation.json
# Human reviewer, using their own credential
erm --host camera-lab --project thermal-capture approval show "$APPROVAL"
erm --host camera-lab --project thermal-capture approval decide "$APPROVAL" \
  --approve --reason "Bounded P3 validation run"
# Requesting principal, using the returned approval ID
erm --host camera-lab --project thermal-capture job submit \
  --spec-file p3-capture.job.json --require-enforcement --approval "$APPROVAL"
erm --host camera-lab --project thermal-capture --json job status "$JOB"
```

Job specifications use a host-registered profile, registered inputs, validated
parameters and explicit claims. A development profile can run code from an
assigned input in isolation. An approval-bound job uses an immutable revision
or a verified staged snapshot of executable inputs so edits after review
cannot alter the approved code. The daemon never runs client code itself.
`job.artifacts` returns authorized artifact references and metadata. In
`v0.2.0` approved host-side outputs use registered artifact directories. Large
remote download and streaming can be added without changing the job contract.

Workspace staging and bounded approval sessions will use distinct operations.
Workspace writes can use an expected revision and supply the staged input digest
for later build or execution requests. Session requests record operation
templates, limits, expiry and revocation. A session reference is an additional
authorization input for a later scoped request. Both extension points preserve
the current typed CLI/SDK and host-side access checks.

## Codex execution rules

Use the same local CLI or SDK from project workspaces as soon as V0.1A is
available. The SSH transport supports scoped remote requests. Codex decides
whether a local process may run outside its sandbox.
The host daemon independently decides whether the authenticated principal may
perform a resource operation. [Codex rules](https://developers.openai.com/codex/rules)

For local use, record the socket and project in the workspace's workflow
instructions and invoke `erm --json` under the assigned actor. Use the normal
execution approval mechanism if the active sandbox blocks the socket. No
custom command-prefix collection is needed. Any later helper for frequent
remote calls is optional and can have one narrowly scoped entry point.

| Option | Assessment |
| --- | --- |
| Allow `ssh` or a prefix containing a host alias | Too broad. A prefix does not prove the full command line, trusted configuration or server-side scope. |
| Allow the unrestricted `erm` entry point | Too broad for escalation until global options, configuration loading and executable substitution are bounded. Keep normal confirmation where required. |
| Allow a purpose-built, fixed-path launcher with its own argument validation | Recommended candidate for V0.2. Provide specific host/operation entry points, such as listing resources for the thermal project. Use an administrator-owned executable, fixed interpreter/runtime and protected configuration, pinned host keys, a restricted SSH identity, sanitized environment, and no project-controlled executable, module or configuration inputs. Fail on unexpected arguments. |

For example, evaluate a prefix for an operator-provisioned absolute executable
such as `/opt/eng-resource/bin/erm-thermal-status`, whose only accepted operation
is remote thermal status. Verify resolution on the installed Codex version using
`codex execpolicy check` and real invocations. Because a prefix also matches
trailing arguments, verify that the launcher rejects them before opening any
connection. Check project directory, environment, SSH configuration overrides,
helper replacement and compound commands. If the path or scope cannot be proven
with the available execution controls, keep the launcher subject to prompts.
Install no Codex rules during design review. [Codex rules](https://developers.openai.com/codex/rules)


## P3 validation jobs

`job.p3-submit` accepts one enrolled USB resource name or ID and a normal
mutation UUID. The host requires the P3 worker socket, a ready enrolled
binding and an authorized exclusive `capture` claim under its `job.submit`
policy. The profile requests HIGH and captures one native frame in a fixed
worker with a 30-second execution budget. The request accepts no program,
USB path, transfer, custom gain, output destination or workspace input.

Job status has `profile: "p3-validation"`, `spec_sha256`, job and lease IDs,
and state. Successful status contains an artifact file name, type, SHA-256
and length. Use `job.artifact` for one authenticated download. The owner
and project must match the job. The wire result includes the canonical
base64 bytes, within the existing 1 MiB frame; the binary is at most 640 KiB.
The CLI verifies the digest and saves to a new path with private ownership
and mode. The SDK returns the verified metadata and bytes. The host retains
the latest eight captures and reports `ARTIFACT_NOT_FOUND` after expiry.
The capture is a native thermal-capture NPZ with original wire bytes and
radiometric counts. HIGH-gain conversion remains provisional.

An uncertain capture or cleanup requires operator recovery. A reconnect
does not change the identity of an admitted device. See the
[P3 qualification procedure](../p3-validation.md).
