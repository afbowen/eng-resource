# Resource, permission and lifecycle model

The type table includes entities from later milestones. Durable entities use opaque UUIDs. The global
resource reference is `(host_id, resource_id)`. Names are user-facing aliases
scoped by host and resolved to IDs before policy checks. IDs survive restarts
and renames. They are never reassigned to unrelated equipment. Each confirmed
binding has a generation that changes when hardware, a backing path, or another
security-relevant binding changes.

| Type | Essential fields and meaning |
| --- | --- |
| `Host` | `host_id`, `name`, `mode`, `mode_revision`, service capabilities and supported schemas. |
| `Resource` | `resource_id`, `host_id`, `name`, `kind`, `owner_ref` for the steward, allowed project visibility, capability definitions, supported lease modes, sharing limit, conflicts/dependencies, configuration revision, binding generation, administrative state and last observation. Current lease owners are derived. |
| `ResourceBinding` | Trusted selector resolved on the host and never supplied by the client. Examples include USB topology plus device attributes, host-owned directory roots, or a configured CAN bus identity. Ambiguous or unverified matches block admission. |
| `Observation` | Presence and operational state, observation time, binding generation and safe diagnostic fields. A stale observation is `unknown` for admission decisions that require it. |
| `Principal` | Host-assigned `principal_id`, verified credential mapping, project scope, role grants, optional human identity linkage for approvers. Display names and session labels are informational. |
| `PolicyRule` | Rule ID, revision, selectors for role/project/mode/action/resource and capability, effect, and limits on TTL, concurrency, profile or operation parameters. |
| `Lease` | `lease_id`, owner principal and project, purpose, intent, ordered claim set with IDs, sharing modes and binding generations, state, lease revision, host boot ID, heartbeat deadline, hard deadline, and linked approval/job/recovery references. |
| `ApprovalRequest` | `approval_id`, requester and project, canonical operation digest and reviewable summary, target IDs and revisions, expiry, reviewer and decision, optional consumed operation ID. |
| `ApprovalSession` | Later milestone. `session_id`, reviewer, actor/project/host binding, permitted operation templates and parameter bounds, resource and policy revisions, expiry, usage limits and revocation state. |
| `Job` | `job_id`, owner and project, resolved profile revision and input reference, lease ID, persistent runner handle, state, exit result and bounded artifact references. |
| `AuditEvent` | Host-local sequence and event ID, time, actor/project, action and target IDs, request and correlation IDs, policy reason/revision, outcome and safe transition details. |

## Resource kinds and admission

A resource name cannot equal a different resource's ID. A name equal to its own
ID resolves to the same resource.

Configuration supports discriminated kinds `usb`, `serial`, `can`, `camera`,
`power_controller`, `instrument`, `development_directory`, `test_dataset` and
`simulated`. Each kind validates only the selectors and capabilities understood
by its adapter. For example, managed mounts resolve from a host-controlled root,
and a USB bus address is an observation, not a durable identity. V0.1A supports
registry metadata for these kinds and simulated observations and cleanup.
Physical kinds can carry time-bounded operator-reported observations. The daemon
does not open a device or inspect a host path to produce those observations.

Administrative state is `enabled`, `disabled`, or `retired`. Presence is
`present`, `absent`, or `unknown`. Operational state is `ready`, `degraded`,
`faulted`, or `unknown`. Quarantine is a persistent admission hold with a
reason, evidence and affected conflict domains. Availability is computed for a
particular requested operation from these states, observation freshness,
policy, and current holds. A resource being present or enabled alone does not
make it available. Only explicitly allowed capabilities can run in `degraded`.
Retirement leaves a tombstone. Disabling or changing a binding does not clear
existing holds. Removal, ambiguity, or replacement of an in-use binding blocks
new operations and triggers reconciliation for the affected claims.

- `exclusive` conflicts with any claim in the same conflict domain. `shared`
  admits only explicitly compatible capabilities, up to the configured limit.
  A default configuration permits only exclusive use. Immutable dataset reads
  and brokered frame subscriptions are good shared capabilities. Shared mode
  does not imply read-only behavior.
- A claim covers a resource ID, capability and lease mode. Expand claims to
  host-registered dependencies and conflict domains before checking policy and
  availability. Aliases for the same device or controlled bus use the same
  blocking domain. Unknown overlap is configured conservatively. One transaction
  validates and acquires the entire set or acquires nothing. No implicit
  preemption, waiting queue, or in-place upgrades in the initial release.
- A broker can hold exclusive raw access and publish a distinct logical resource
  for shared subscriptions. The logical resource is available only while the
  broker's exact parent lease is healthy. Dependent uses pin that relationship.
  Planned broker shutdown must drain those uses or follow the authorized
  interruption workflow. An unexpected broker failure marks dependents impaired
  and preserves affected holds through recovery.

## Permissions

Every request has a typed operation and an intent. Lease acquisition permits a
bounded claim. A managed job or adapter call also requires authorization for
its specific action and purpose. An operation whose behavior cannot be limited
to its requested intent must use a broader intent or be rejected.

| Intent | Examples |
| --- | --- |
| `inspect` | Read authorized inventory, status and completed artifacts. A direct device query that opens or changes the device uses `hardware_interact`. |
| `develop` | Access an assigned checkout or run tooling with a registered input/output scope. |
| `hardware_interact` | Open assigned USB/serial hardware or use an adapter capability that reads or commands live equipment. |
| `test_execute` | Run an approved test profile, with a lease for every dependency and separate permission for any hardware capabilities it uses. |
| `deploy` | Change a live system or firmware using an explicitly defined deployment operation. Unprofiled deployment is prohibited in `v0.2.0`. |

Administrative actions have separate roles for inventory/policy management,
mode changes, approval decisions, interruption and recovery. Project selection
in a request is a selector checked against the trusted principal mapping. An
automation identity belongs to one project. An explicitly multi-project human
may select only assigned projects. Lease ownership is scoped to principal and
project. Lease IDs are references and confer no permissions.

Evaluate authentication and authorization scope first, then host/project mode
constraints, matching rules and resource limits. Default to `deny`. A matching
explicit prohibition takes precedence over `require_approval`, and
`require_approval` takes precedence over `allow`. Apply all matching limits
conservatively. A grant cannot override an explicit prohibition, a mode gate,
unsafe operational state, or a conflict. Rules can require approval in V0.1A,
which returns a denial with a machine-readable explanation until V0.1B supports
reviewing requests. Host-owned project phase is a policy selector alongside
actor, resource, action, intent, capability, access mode and operating mode.
Inspection reads metadata. A reservable capability declares its permitted
intents separately from the project policy.

Proposed human-operated modes are `normal` for policy-controlled admission,
`inspection_only` for registry/status and safe cleanup, and `maintenance` for
explicit maintenance roles and profiles plus ordinary inspection. Mode changes
control new admissions, client renewals and requests to expand scope. A running
managed job retains its original scope and deadline and its host supervisor
continues recording liveness. Existing holds and the authorized cleanup and
safety procedures remain in effect. Interrupting an admitted job takes a separate
operation and approval.

## Lease lifecycle

| Transition | Trigger and effect |
| --- | --- |
| Create `active` | In one transaction, resolve the claim set, check policy/mode, consume any applicable grant, check conflicts and record ownership and deadlines. |
| `active` → `active` | An owner renews before the deadline with the current revision and policy. A bound host runner records renewal within the original admitted scope, independent of the requesting client's connection. Both respect the hard deadline. |
| `active` → `releasing` | Owner requests orderly release or a supervised job completes. Continue blocking conflicts until cleanup and required checks pass. Releasing a running job's lease directly fails. |
| `active` → `stale` | Missed deadline, uncertainty about owner/runner or loss of a trusted observation. Retain all claims, deny new use and renewal, and reconcile. No client resurrection of a stale hold. |
| `active` or `stale` → `stopping` | An authorized interruption with a current, scoped approval starts the configured shutdown procedure. Retain all claims. |
| `stale`, `releasing` or `stopping` → `quarantined` | There is insufficient evidence to reassign safely, or cleanup fails. Block the affected conflict domains and report what needs verification. |
| `stale`, `releasing`, `stopping` or `quarantined` → `released` | Verified cleanup, or authorized operator attestation under a configured recovery procedure. In one transaction, store evidence, close the hold and recompute availability. |

Use host `CLOCK_BOOTTIME` for elapsed lease and approval deadlines, paired with
the Linux boot ID. Return wall-clock timestamps for display and audit. Client
time and clock corrections do not extend a hold. On daemon restart, reconcile
before admission. A same-boot V0.1A usage-bearing hold becomes stale and retains
its claims until evidence is available. V0.1C may reattach a same-boot job only
when the persisted runner identity, profile, bindings, and runtime state can be
verified. A host reboot invalidates prior elapsed deadlines and makes unresolved
use uncertain. Host-side device state can survive either restart.

An orderly cooperative release requires the owner to have stopped the activity.
For a capability that permits participant attestation, record the owner-confirmed
completion as part of release. Require adapter evidence or authorized operator
recovery for physical or other risky capabilities, and for uncertain writable
holds. Simulated and immutable capabilities can be configured for automatic
recovery when the host can prove no outstanding use matters. Successful heartbeat,
missing PID, device reappearance, or an empty cgroup alone cannot establish safe
equipment state. An operator records the actual checks and the evidence that
establishes safety for the current binding generation.

## Approval and managed job lifecycles

An approval request moves `pending` → `approved`, `denied`, `expired` or
`cancelled`. `approved` can become `consumed`, `expired`, or `cancelled`.
Submitting or approving reserves nothing. Bind the request to the exact
normalized host, principal/project, operation, resource IDs and bindings,
effective policy/mode revisions and applicable profile, input and argument
digests. For interruption bind the running job/lease and stop procedure.
Use a separate authorized human principal for review, with same-person review
blocked where identities map to the same human. Require a reason for the
decision. On execution recheck the binding, expiry, policy and conflicts. Consume
the approval once in the transaction that commits the operation, with retries
of that same operation returning its stored outcome. A changed binding, policy
or action requires a new review. A conflict leaves an otherwise valid approval
available for a new attempt until expiry. Approval decisions and usage are
auditable.

A bounded approval session extends the same host-side checks to reviewed
operation templates. The reviewer controls the principal, project, resource
set, permitted actions and argument bounds, deadline and use limits. An
operator can revoke the session before expiry. Each operation rechecks scope,
current policy, binding and conflicts and records or consumes its usage in the
same transaction. `session_id` is a lookup reference bound to the authenticated
principal. Expiration and revocation block further operations. Existing holds
follow the authorized cleanup and interruption paths. Implementation belongs
to the approval milestones after V0.1A.

A job moves `starting` → `running` → `cleaning_up` → `succeeded`, `failed`, or
`cancelled`. A job can enter `recovery_required` from any nonterminal state when
launch, process identity or cleanup is uncertain. Job admission creates a new
job-owned lease over the full, policy-checked set in V0.1C. The daemon persists
the job, runner handle and lease in the same transaction before handing control
to the runner. Repeated launch requests for the same job ID cannot start another
job. Reconcile after a crash between committing intent and observing a running
process. Preserve holds until the runner confirms exit of the entire process
tree, access has been withdrawn, and the resource has met its profile-specific
release checks. Audit both job exit and recovery result.
