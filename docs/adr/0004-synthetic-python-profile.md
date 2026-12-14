# ADR 0004 — Bounded synthetic Python execution

**Status** Approved direction, host qualification pending. Specializes
[ADR 0002](0002-job-isolation.md) for a synthetic profile and leaves hardware
runner selection subject to its existing review.

## Context

The maintainer approved remote synthetic tests on the Pi under a standing
grant. The temporary HIL workspace proposed a separate SSH protocol and a
foreground worker tied to its client. Eng-resource already supplies identity,
policy, idempotency, lease recovery and audit. SynEng integration follows
qualification of those public interfaces.

## Decision

Route the existing version-1 contract through the restricted SSH bridge. Use
one host-registered synthetic slot and a policy rule for its enrolled
automation principal. Admit source and its lease in the daemon transaction.
Launch the persisted job through a private socket to a distinct systemd
service identity. An SSH session can end independently of the worker.
Clients recover the same job ID by retrying the same mutation, then query it.
An uncertain outcome keeps the lease quarantined.

The service combines systemd resource controls with a fixed unprivileged
Bubblewrap profile. Running code inside the daemon would grant control-plane
access. A separate public HIL endpoint would duplicate identity, recovery and
audit. An OCI runtime or general scheduler would introduce additional
installation and operations before proving this one test path.

## Consequences

The first profile accepts one UTF-8 Python file and returns bounded raw
stdout and stderr alongside the supervisor's result. Projects can parse
their own structured output. File reports, workspace mounts, custom commands,
hardware capabilities, general approval UI and sessions remain deferred.
Systemd installation, the pinned runtime, the actual SSH restrictions,
containment and recovery require target-specific qualification. On an
unqualified host the default daemon starts without a runner. See the
[operator qualification procedure](../synthetic-operations.md).
