# Architecture

**Status** — Approved as the design baseline. First usable release target `v0.2.0`.

An unprivileged daemon on each resource host owns that host's inventory, policy,
leases, approvals, jobs and audit history. A workstation, Pi or headless server
can be both a client and a resource host. A resource has exactly one authoritative
host. All resources needed for an atomic reservation must belong to that host.
Where equipment is reachable from several hosts, the operator chooses one
authority and restricts alternate access before making an enforcement claim.

```mermaid
flowchart LR
    User[Developer, Codex or test] --> Client[CLI or Python SDK]
    Client --> Unix[Local Unix socket]
    Client --> SSH[Restricted SSH bridge]
    SSH --> Unix
    Unix --> Daemon[Host daemon and policy]
    Daemon --> DB[(Host-local SQLite)]
    Daemon --> Adapter[Trusted resource adapters]
    Daemon --> Runner[Isolated job runner]
    Adapter --> Resource[Host resources]
    Runner --> Resource
```

The SSH bridge and job runner enter in V0.1B and V0.1C respectively. The daemon
serves the same versioned requests over either transport. Host-managed identity,
policy and operating mode apply to both. The transport supplies authenticated
identity and carries messages. It has no authority to choose the project or
grant permission. Clients can target several configured hosts and present a
combined view with per-host freshness and errors. An unreachable host has unknown
availability. Aliases in client configuration never change resource identity.

| Layer | Responsibilities |
| --- | --- |
| Shared models and protocol | Typed requests, results, errors, identifiers and versioned codecs, shared by the SDK, CLI and daemon. |
| Transport | Bounded JSON framing, timeouts, Unix peer authentication and the SSH stdio bridge. No shell interpolation. |
| Daemon service | Validate input, resolve the host-bound principal, evaluate policy, coordinate persistence, and dispatch trusted operations. |
| Policy | Deterministic decisions over principal, project, action, resource set, mode and limits. No device I/O or code execution. |
| Registry and leases | Stable inventory, observations, atomic reservation of resource sets, owner tracking, expiry and recovery. |
| Adapters | Host-installed observation, identity checks and resource-specific cleanup or mediation. Adapters expose typed operations and evidence. |
| Runner | Validate a host-side job profile, establish isolation before starting any client code, supervise jobs and prove cleanup to the daemon. |

## Standalone browser client

The optional [web UI](../web.md) uses the same public SDK and host identities as
the CLI. See [ADR 0005](../adr/0005-local-web-inspection.md) for loopback access,
read-only inspection and project audit-based job discovery.

## Persistence and operations

- Use Python 3.10+ and the standard library for V0.1A. This allows the SDK to run
  in existing Python 3.10 test environments. Target Linux x86-64 and ARM64,
  including a headless Raspberry Pi. Use a foreground daemon for development and
  testing. The single-user instance defaults to an XDG runtime socket and XDG
  state directory. A shared host uses explicitly provisioned socket and state
  paths. A later operator can put it under a supervisor using documented setup.
- Use one host-local SQLite database on a local filesystem with rollback
  journaling and full synchronous commits initially. Use short write
  transactions, with `BEGIN IMMEDIATE` before reading mutable authorization and
  conflict state for a write. A state change, audit event and deduplication
  record commit together. Bound busy waits and return a retryable error if
  needed. Stage slow probes and runner work outside the transaction, and check
  the relevant versions when committing their results. [SQLite transactions](https://www.sqlite.org/lang_transaction.html)
- Use host-owned, schema-versioned JSON for inventory and policy. Validate a
  complete revision before applying it. Record the applied revision and mode in
  the DB. Refuse changes that would discard a live hold or recovery record.
  Import policy and inventory through an authorized administrative path.
- Keep protected state and configuration separate from client workspaces and job
  mounts. Startup obtains a host-local singleton lock before binding the Unix
  socket, migrates supported schema versions transactionally, and reconciles
  persisted holds before admitting work. Startup fails closed on incompatible or
  unreadable state. Backups preserve the host ID. A restored or cloned DB cannot
  serve as a second live authority. After restore, require a recovery review
  for resources whose state may have changed since the snapshot.

Cross-host atomic transactions, a central scheduler and replicated lease state
are deferred. In V0.3 SynEng could consume the same inventory IDs, SDK and audit
cursors, map external work IDs to job correlation IDs, and orchestrate requests
across hosts. Host policy and lease authority stay on the resource host. SynEng
is outside this branch and has no runtime role in `v0.2.0`.

## Remote development workspaces

Model a workspace as a registered `development_directory` resource with a host
binding and separate capabilities for staging, editing and build or execution.
V0.1A stores the inventory entry and coordinates claims. The future interface
can synchronize a bounded snapshot through the authenticated transport, stage it
against an expected revision, and export only authorized files or artifacts.
Host-side policy can assign a writable workspace to one project and mount a
staged source snapshot read-only for builds. A snapshot can have a stable input
digest and be included in the same reservation as required runners, devices, and
datasets. Editing, build, and execution use host-registered scopes. A development
workspace workflow requires neither an unrestricted SSH shell nor SynEng.

## Proposed repository layout

```text
pyproject.toml
src/eng_resource/
  models.py             Typed public models and enums
  protocol.py           Versioned message codecs
  client.py             Public SDK
  cli.py                CLI
  transport/            Unix socket and future SSH bridge
  daemon/               Service, persistence, inventory and lease handling
  policy/               Policy evaluation and approval binding
  adapters/             Simulated resources and trusted adapters by resource kind
  runner/               Managed job profiles, execution and cleanup
schemas/                Checked-in public wire schemas and compatibility examples
examples/               Simulated inventory, policy and integration examples
tests/
  unit/                 Models, rules and state transitions
  integration/          Foreground daemon, clients and simulated faults
  isolation/            Linux isolation tests by supported profile
  hardware/             Explicitly selected physical acceptance runs
docs/
  design/               Architecture, lifecycle, threat model and interface design
  adr/                  Proposed and accepted architecture decisions
  roadmap.md            Living requirements and acceptance criteria
  operations.md         Installation, recovery, backup and uninstallation
```

Create implementation directories when their milestones need them.

## Architecture decisions

- [ADR 0001 — Host authority, persistence and transport](../adr/0001-host-authority.md)
- [ADR 0002 — Job isolation and hardware access](../adr/0002-job-isolation.md)
- [ADR 0003 — V0.1A cooperative recovery and access contracts](../adr/0003-cooperative-recovery.md)
- [ADR 0004 — Bounded synthetic Python execution](../adr/0004-synthetic-python-profile.md)
- [Resource, permission and lifecycle model](model.md)
- [Threat model and enforcement boundaries](threat-model.md)
- [SDK, CLI and wire API](interfaces.md)
- [Milestones and acceptance criteria](../roadmap.md)
