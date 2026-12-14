# Threat model and enforcement boundaries

Protect physical equipment and its operating state, workspaces and datasets,
project credentials, control-plane state, and the ability of a running test to
finish without competing use. Assume concurrent and occasionally faulty clients,
untrusted job code, compromised project credentials, interrupted connections,
and surviving or detached subprocesses. Trust host administrators, the kernel,
the host-managed daemon and installed adapters, the SSH server, and the selected
runner controls. A compromised administrator, kernel or device firmware falls
outside the shared-host trust boundary.

| Threat or failure | Proposed control and residual risk |
| --- | --- |
| A client supplies another identity, project or role | Derive identity from Unix socket `SO_PEERCRED` and a host-owned mapping. Deny unauthorized project selection, fields and actions. PID, environment, working directory and project files convey no authority. Processes sharing a Unix UID share that local identity. Multi-user enforcement requires distinct identities and daemon-owned configuration and storage. |
| A remote key opens a shell or tunnels to another service | Pin the server host key. Provision a distinct unprivileged bridge account per mapped identity with centrally managed keys, a forced launcher and forwarding, agent forwarding, PTY, user startup, tunnel and subsystem access disabled. The launcher accepts only the fixed protocol request, ignores client configuration and uses a constant daemon socket. The bridge presents its kernel identity to the socket. |
| Approval reuse, changing the payload after review, or policy races | Bind grants to normalized operation and target revisions. Recheck identity, role, expiry, mode, policy and conflicts at use. Commit authorization, single-use consumption, audit and mutation together. An approval authorizes an attempt and cannot displace a hold. |
| Concurrent test gains partial or conflicting access | Resolve aliases and expanded claims under one transaction. Keep affected claims held through stopping and quarantine. Bound requests and apply per-principal limits to reduce starvation and resource exhaustion. |
| Disconnect, daemon crash, restarted process or replaced device | Persist intents before external work. Reconcile each held claim and its binding. Retain the hold while state is uncertain. In managed profiles track the whole process group through a dedicated cgroup and durable runner identity. |
| An old holder retains access after reassignment | V0.1A rejects stale control-plane mutations and retains uncertain claims until recovery. Future brokers check a grant tied to the live lease and a per-binding assignment generation, including on long-lived connections. Future raw-device profiles must withdraw access and verify that existing handles are gone before releasing the hold. A cooperative reservation cannot revoke OS-level access. |
| A job reads host files, accesses other hardware or reaches the control plane | Use a distinct unprivileged job identity, private mount/PID/network namespaces, clean environment, no inherited control sockets or extra file descriptors, explicit read-only and writable mounts, dropped capabilities and `no_new_privs`. Deny broad device-tree or host network mounts. Limit system calls and CPU, memory, PIDs, runtime and artifact volume under a validated profile. |
| Device/path identity changes during setup | Resolve against trusted selectors and stable roots with safe descriptor-based path handling where needed. Verify assigned mount/device identity under setup and detect changes while running. Never expand access on enumeration or hotplug. A new identity requires a new validated binding and admission. |
| Another host, local user, or unmanaged tool bypasses reservation | V0.1A and V0.1B provide cooperative locking. The V0.1C isolation claim applies to verified managed profiles on suitably provisioned hosts. An operator must control other device nodes, upstream networks, accounts and alternate access paths before claiming protection from those callers. |
| Audit disclosure, alteration, or disk failure | Audit allow, deny, conflict, approvals, mode changes, acquisitions, releases, job and recovery events. Keep an append-only application interface and DB access limited to the service identity. Redact forbidden identity and resource details and omit credentials, raw data and unrestricted command output. Fail closed for new admissions and approval changes when durable recording fails. Preserve holds and keep existing safety cleanup available. Local host administrators can edit storage. |

References for the credential and transport boundaries. [Linux Unix sockets](https://www.man7.org/linux/man-pages/man7/unix.7.html), [OpenSSH authorized keys restrictions](https://man.openbsd.org/sshd.8#AUTHORIZED_KEYS_FILE_FORMAT), [OpenSSH server configuration](https://man.openbsd.org/sshd_config.5)

## What a lease conveys

The API reports `cooperative` for an ordinary reservation and `os_enforced`
only for a verified binding of a specific resource and operation to an isolated
runner profile. Report this per binding, along with the profile and any
unavailable controls. A broker-controlled capability also specifies which
operations the broker mediates. `require_enforcement` is an admission
constraint and fails when the full request cannot be enforced. A single-user
foreground daemon is intended for development and simulations, with its owner
trusted to control that instance.

- **USB, serial and camera.** Constrain device-node access and expose only the
  verified assigned binding to a job. Review driver and interface behavior,
  permission to open, pre-opened descriptors and hotplug. A raw USB handle can
  allow operations beyond a semantic read. For a read-only camera consumer,
  expose the broker's frame interface and keep the USB node out of the job.
- **CAN.** SocketCAN is a network interface. Scope access with a dedicated
  network namespace where supported and verified, or expose a trusted broker.
  An interface assignment alone permits traffic on the attached bus and does
  not implement receive-only or per-command policy. Broker narrowly authorized
  CAN capabilities when needed. Use dedicated bench access for early tests.
- **Power, instruments and files.** Model controller and downstream equipment
  dependencies. Gate actuation through a reviewed adapter or profile. Keep
  managed paths to registered mounts and artifact roots. Disallow arbitrary
  host paths and mounts that expose credentials or the daemon sockets.

Linux primitives used in the proposed profiles. [cgroup v2 device control](https://www.kernel.org/doc/html/latest/admin-guide/cgroup-v2.html#device-controller), [SocketCAN](https://www.kernel.org/doc/html/latest/networking/can.html), [Network namespaces](https://man7.org/linux/man-pages/man7/network_namespaces.7.html)

Remote workspace staging is a future entry point for untrusted paths and files.
A staged snapshot must resolve within a registered root and reject traversal,
unsafe links, and over-budget input before publishing a new revision. Build and
execution consume admitted input revisions within the runner's verified access
profile. A sync credential alone conveys no shell or job execution permission.

## Interruption and recovery

An operator with the interruption role requests a stop against the specific
job and lease. A separate human approval names the target, authorization window,
and allowed stop procedure, including whether forced termination is permitted.
Lease expiry, another acquisition request, and changes to host mode cannot
authorize a stop. A job can have an explicitly authorized runtime limit and
shutdown procedure in its admission profile. An independent emergency stop is
under human or equipment safety control.

The runner records the stop intent, prevents further managed operations and
new dependent users, and invokes the profile's graceful safe-stop path. The
runner may signal a job or use a trusted adapter as prescribed. It waits for
bounded acknowledgement and verifies device safety conditions. If authorized
and safe under the procedure, it can escalate process termination, then verify
that the cgroup is empty and access has been withdrawn. Device and downstream
safety checks still apply. Where shutdown fails, an independent trusted action
may be needed even after process exit. Leave resources quarantined when evidence
is inadequate. Operator recovery records the checks performed, result, actor
and time. There is no general-purpose `--force` release. [Linux cgroup v2](https://www.kernel.org/doc/html/latest/admin-guide/cgroup-v2.html)
