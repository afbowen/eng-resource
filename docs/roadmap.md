# Requirements and release roadmap

- **Foundation branch** `feat/initial-resource-manager`
- **First usable release** `v0.2.0`
- **Current gate** V0.1A implementation review before V0.1B

Develop milestones on dedicated branches. Record dependencies on unmerged
prerequisites in the PR and update against current `main` before merging.
Each gate reviews implementation, evidence and changes to the accepted design.
V0.3 is a future SynEng integration
milestone outside this branch. The design review uses repository documents and
read-only source inspection. Deployment, host permissions, system service
installation, physical hardware and changes to existing projects require later
scope authorization.

## Living requirements

Record changes in this table and connect them to affected design decisions,
test cases and gate evidence. Interface compatibility, operational safety and
authorization changes require explicit review at the affected milestone.

| ID | Requirement | Gate |
| --- | --- | --- |
| ER-01 | Standalone Linux daemon, typed SDK and CLI. Test x86-64 and ARM64, including headless Pi use. | V0.1A foundation, V0.2 platform evidence |
| ER-02 | Host-scoped stable IDs, configurable resource kinds and capabilities, ownership, state and availability. | V0.1A |
| ER-03 | Atomic single-host reservation sets, exclusive and compatible shared modes, leases, renewals, conflicts, and safe recovery across daemon restart. | V0.1A |
| ER-04 | Trusted project identity and policy, human-controlled mode, and distinct inspection, development, hardware, test and deployment intents. | V0.1A local, V0.1B remote |
| ER-05 | Versioned machine-readable requests, results and errors, plus durable audit evidence for decisions and state changes. | V0.1A base, V0.1C job audit |
| ER-06 | Authenticated remote operation with a restricted SSH path. The first synthetic profile uses a recorded standing grant. General approval workflows are deferred. | V0.1B and synthetic job qualification |
| ER-07 | Supervised unprivileged jobs, verified isolation for advertised profiles, and explicitly authorized controlled interruption. | V0.1C |
| ER-08 | Codex and existing test integration, installation/uninstallation documentation and offline/test evidence. | V0.1A local workflow, V0.2 release |
| ER-09 | P3 acceptance followed by Autonomy Tower concurrency validation. | V0.2 |
| ER-10 | Extension points for future external orchestration and SynEng. | V0.2 contract review, V0.3 integration outside this branch |
| ER-11 | Remote development workspace scopes for code synchronization, edits, builds and execution. | V0.1A registry and policy shape, remote functionality after V0.1A |
| ER-12 | Human operation grants or bounded sessions with expiry and revocation. | V0.1A approval-required decisions. General review flows are deferred. |
| ER-13 | Reassignment fencing for stale holders. | V0.1A revision checks and conservative recovery, OS and broker enforcement from V0.1C |
| ER-14 | Low-overhead Python test and Codex entry points without reliance on SynEng or a collection of execution prefixes. | V0.1A local CLI/SDK, V0.2 workflow validation |

## Approved design baseline

- Review [architecture](design/architecture.md), [data model and lifecycles](design/model.md),
  [threat model](design/threat-model.md) and [interfaces](design/interfaces.md).
- Single-host atomicity, distinct automation identities, and conservative
  recovery define the V0.1A baseline. Runner and device enforcement decisions
  remain conditional on V0.1C evidence.
- Confirm exact bench topology and safety procedures at the applicable hardware
  acceptance gate.

## V0.1A — Local control plane

Deliver a foreground `ermd`, protected Unix socket, typed SDK and CLI, config
validation and registry, SQLite transactions and audit, project policy and modes,
and cooperative leases over simulated resources. Document single-user demo and
shared-host trust assumptions. Provide local Codex and Python examples that can
run without changes to existing workspaces. Provide versioned wire schemas and
a local venv install/uninstall guide.

Acceptance evidence

- Install in a clean Linux venv, use CLI and SDK against the same daemon,
  obtain equivalent structured results and errors, then follow the uninstall
  instructions. Exercise on x86-64 and ARM64 or record any platform verification
  still required for the release gate.
- Seed simulated inventories representing all required kinds. Verify that stable
  IDs, health, ownership, availability and binding generation survive restart
  or change only as designed. Invalid reload preserves the active revision.
- Race independent clients for one exclusive resource and overlapping bundles.
  Exactly one conflicting operation succeeds. The losing bundle holds nothing.
  Compatible shared claims coexist up to policy limits. Exclusive and
  incompatible shared claims are denied, including aliases and dependencies.
- Deny forged identity/project, unrecognized fields, wrong-owner heartbeat or
  release, privileged requests and requests blocked by mode or policy. Verify
  appropriate redaction and approval-required behavior when review is unavailable.
- Inject client exits, daemon crashes before and after commit, duplicated calls,
  expired leases, busy writes, persistent-state failure, clock movement, and
  simulated boot changes. A lost response can be recovered without duplicate
  acquisition. Surviving or unknown use retains claims until justified recovery.
- Show audit events for acquisition, release, denied operations, conflicts and
  recovery. Verify response codes, exit status and request correlation.

Pause for V0.1A review before V0.1B.

### V0.1A traceability and verification

| Requirements | Implemented evidence |
| --- | --- |
| ER-01, ER-05, ER-08, ER-14 | [Operations](operations.md), [typed SDK example](../examples/reserve.py), [wire schema](../schemas/wire-v1.schema.json) and the real Unix/CLI parity tests in [test_daemon.py](../tests/test_daemon.py). |
| ER-02, ER-11 | [Configuration schema](../schemas/config-v1.schema.json) and tests for all inventory kinds, report freshness, stable IDs, and configuration revisions in [test_service.py](../tests/test_service.py). Remote workspace operations remain design interfaces. |
| ER-03, ER-13 | Tests for concurrent exclusive/shared claims, transitive dependency conflicts, revision fencing, delayed retries and quarantine in [test_service.py](../tests/test_service.py). Abrupt worker and daemon termination and transaction crash windows in [test_daemon.py](../tests/test_daemon.py). |
| ER-04, ER-12 | Policy and phase tests for prohibition precedence, authorization, approval-required decisions, and mode changes in [test_service.py](../tests/test_service.py). Operation and session grants remain in the later milestone design. |
| ER-05 | Transaction failure and rollback, request replay, redacted audit, and pagination/resume tests in [test_service.py](../tests/test_service.py). |
| ER-06, ER-07, ER-09, ER-10 | Later milestone acceptance. V0.1A reports cooperative enforcement and rejects requests that require verified access. |

All 27 offline tests passed on x86-64 Linux with Python 3.10. An offline wheel
build and a clean venv install exercised the installed daemon, CLI and SDK.
Uninstall removed the package and entry points and retained the SQLite state.
ARM64/Raspberry Pi runtime verification remains open for release acceptance.
The default tests create Unix sockets in private temporary directories and use
simulated resources. Restricted execution environments may require an approved
run that allows local Unix sockets.

## V0.1B — Restricted SSH transport

The next usable increment authenticates an enrolled Unix principal over
restricted SSH and relays the same protocol to the daemon. This branch depends
on `feat/initial-resource-manager` for the daemon, local client and policy.
The maintainer approved a standing grant limited to a synthetic Pi profile.
General operation review and session management are deferred. Existing
`require_approval` rules continue to fail closed until an approval workflow
is implemented.

Use an isolated loopback or test environment for transport verification before
any authorized remote rollout. Record host-specific qualification separately
from portable tests.

Acceptance evidence

- Exercise one host through local and SSH clients and observe the same policy
  decisions, stable IDs and audit order. Fail on host-key mismatch, unknown
  credentials, unauthorized project, alternate command or subsystem, and
  attempts to obtain a PTY or forwarding using the bridge credentials.
- Disconnect during an operation and exercise idempotent retry. Confirm all
  grants, denials and conflicts can be correlated to authenticated actors;
  disconnected remote clients cannot make hardware safe to reassign.

Pause for V0.1B review before V0.1C.

## V0.1C — Managed jobs and verified isolation

The first increment is the synthetic-only [ADR 0004](adr/0004-synthetic-python-profile.md)
profile. It depends on `feat/restricted-ssh-bridge` for the VPS entry point.
Verify portable admission, result and recovery first, then the
[installed VPS or lab service and ARM64 Pi path](synthetic-operations.md).
Only then add assigned development workspaces and a separately reviewed P3
profile. The broader managed-job criteria below still apply when those
capabilities are implemented.

Prototype and select the runner. Ship a reviewed profile for isolated arbitrary
code inside assigned development/dataset directories and scoped device access
for the profiles that pass verification. Keep unverified profiles unavailable
when enforcement is required. Include job status, artifacts, cleanup evidence,
and explicit interruption approval. Use fixtures such as virtual CAN, pseudo
terminals, controlled device nodes and generated data. Supported host images
and their isolation features must be documented.

Acceptance evidence

- Acquire all declared claims and persist job intent before launching unprivileged
  code. Test that authorized read/write mounts and assigned fixtures work. Deny
  unassigned paths, nodes and interfaces, alternate namespaces, inherited
  privileged descriptors and access to control-plane credentials or sockets.
  Include a verified device-scope test for every profile that reports enforcement.
- Test malformed specifications, mutated approved inputs, path alias/substitution,
  binding changes and unsupported controls. Failed setup admits no job code.
- Keep a test's hold after client disconnect. Exercise failed launch, daemon exit
  in the launch window, daemon restart while children survive, worker PID reuse,
  and failed cleanup. Verify descendants and resource state before clearing
  holds. Restart does not silently rerun the test.
- Show that interruption without exact approval fails while the test continues.
  With approval, exercise graceful stop and the configured response to timeout
  or failed safety checks. Confirm the conflicting reservation is denied through
  stopping and only succeeds after recovery. Audit job start, stop, exit and
  cleanup with the corresponding approval and lease.

Pause for V0.1C review before V0.2.

## V0.2 — Existing workflows and `v0.2.0` release

Deliver Codex-facing workflow documentation with runnable CLI/SDK examples,
narrow execution-rule evaluation, and integration examples for existing Python
tests and hardware-in-the-loop orchestration. Record exact supported profiles,
host prerequisites, permission boundaries and release limitations.

1. **thermal-capture and Thermal Master P3.** The existing `thermal-capture`
   README and `docs/shared-service.md` describe a single USB owner and separate
   socket subscribers. Register the physical camera and logical frame stream as
   two resources. Give a managed acquisition process exclusive USB scope and
   allow two frame consumers via a brokered socket. The current service uses an
   owner-only socket, so test a scoped relay or a privately exposed socket under
   the selected isolation profile. Both consumers must receive frames while a
   second raw claimant is denied. Persist an existing thermal-capture snapshot
   and its validity/raw-data metadata with the test's job and audit IDs. Test
   client disconnect, broker exit, unplug and rebind. Unconfirmed cleanup keeps
   the camera held. The `p3:BBB:DDD` enumeration address can change. Use a stable
   inventory ID with a verified host binding. Treat direct `info` as hardware use
   because the existing hardware guide says it claims the device and requests
   gain. Use the P3 results to verify resource and access behavior. Temperature
   accuracy is a separate thermal-capture concern.
2. **Autonomy Tower test infrastructure.** Use the established runner documented
   in `amiga-firmware/AutonomyTowerController/README.md`, with `operational_soak.py`
   as the candidate bench workload. Begin with a simulated or virtual-CAN bench
   run before the authorized fixture run. Reserve the fixture, actual shared CAN
   bus and profile-required power/instrumentation dependencies together. During
   the run, a second project cannot start overlapping actuation, maintenance or
   deployment work. Authorized metadata or brokered telemetry and a nonconflicting
   workload can continue. Test disconnect and a reviewed stop against the live
   reservation. Verify actual fixture safety under a bench-approved procedure
   before reassigning. Collect job, lease, audit and test artifact IDs. Confirm
   the exact rig inventory and safe-state evidence with the bench owner before
   the fixture run. Firmware flashing is outside this acceptance scenario.

Release acceptance evidence

- Repeat the default suite without network, root, real hardware, or system
  service fixtures. Run separate opt-in isolation and physical checks and
  record the host architecture, kernel, profile, binding, test outcome and
  access enforcement demonstrated. Exercise x86-64 and ARM64/Pi with a
  headless workflow. Gate enforcement claims on observed results.
- Demonstrate local and authenticated remote CLI/SDK from a Codex workspace and
  a Python test. Verify the actual scope of any Codex execution rule on the
  installed client, including rejection of appended arguments, helper
  substitution and SSH configuration overrides. A host approval remains
  necessary wherever host policy requires one.
- Verify fresh install and uninstall instructions in disposable test locations.
  Document foreground startup, optional service provisioning, config/state
  locations, SSH credential removal, recovery and audit export. Uninstall
  stops admission and drains or recovers holds before removing runtime
  components. Keep operator state and backups unless separately selected for
  deletion. Document how to reverse only access and service configuration
  provisioned for this tool.
- Complete the two acceptance projects in order. Report any environment or
  profile still awaiting evidence at the milestone review before deciding
  whether `v0.2.0` can be released.

Pause for V0.2 review before tagging `v0.2.0`.

## V0.3 — Future SynEng integration

Outside this branch. Validate integration against the documented public
contract using stable host/resource IDs, typed permission results, project
correlation and audit cursors. Keep SynEng independent of the runner backend.
