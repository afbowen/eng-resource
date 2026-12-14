# Operations

## Enrolled SSH hosts

The SSH transport uses the daemon's existing authorization and Unix identity.
Use a protected local profile file with one explicit alias per target:

```json
{
  "pi-test": {
    "hostname": "127.0.0.1",
    "port": 2222,
    "user": "erm-pi-test",
    "identity_file": "/home/operator/.ssh/erm-pi-test",
    "known_hosts_file": "/home/operator/.config/eng-resource/pi-known-hosts"
  }
}
```

The loopback endpoint in this example represents an administrator-provisioned
reverse tunnel. The trusted known-hosts file must pin the enrolled target key
under the actual host and port (for example, `[127.0.0.1]:2222`). The client
does not read OpenSSH configuration files, use an agent, accept a new host key,
prompt for credentials, or offer port or agent forwarding. The fixed remote
command is `erm-v1`. The default exchange deadline is 15 seconds. The bridge
caps upload and output waits and the client caps SSH diagnostics at 8 KiB.

```sh
erm --host pi-test --ssh-profiles "$profiles" --project pi-synthetic --json host status
```

The host administrator installs the wheel in an administrator-owned runtime and
enrolls a distinct unprivileged UID for each remote principal. The daemon's
actor mapping must allow only the intended project. Grant that UID access to
the protected daemon socket, not to daemon state. Use a protected SSH account
configuration and centrally managed authorized keys. Apply a forced command,
disable PTY, forwarding, agent use, user startup, arbitrary commands and
subsystems for that identity, and validate the effective configuration. The
login environment and executable paths must be administrator-controlled. A
separate tunnel identity retains its existing policy.

For a dedicated bridge account, the fixed command invokes the installed
interpreter with `-I -m eng_resource.ssh_bridge --socket /run/eng-resource/erm.sock
--admission-dir /run/eng-resource-ssh`. If integrating an existing dispatcher,
preserve its reviewed command policy and pass the original command to the
bridge. The bridge exact-matches `SSH_ORIGINAL_COMMAND`. Provision two regular
lock files named `0.lock` and `1.lock` in the root-owned admission directory.
Grant the bridge identities read access to those files and directory traversal.
The directory, its ancestors and both lock files must be protected from writes
by those identities. Locks bound authenticated bridge work after SSH startup.
The administrator still controls connection and authentication limits in SSH.

Qualification uses the normal CLI against a disposable SSH endpoint first.
Compare inventory and audit identity with the Unix path. Confirm host-key
mismatch, wrong key, PTY/forwarding rejection, refusal of alternate commands
and subsystems, bounded overlap and recovery after a lost connection. Before
live enrollment, preserve the legacy dispatcher and record the rollback.
To undo enrollment, restore the administrator-approved dispatcher/configuration
and remove only the added keys, account access and bridge lock configuration.
The tunnel, unrelated identities and daemon data remain separately managed.

## Read-only Pi observer

Use a distinct enrolled Unix actor and dedicated loopback-only SSH key for
the UI. On the qualified Pi, `erm-pi-view` uses the same forced bridge and
pinned host key as other enrolled clients. It belongs only to
`pi-synthetic`, has only the project `audit` role, and has a
principal-specific `resource.inspect` grant with intent `inspect` on
`synthetic-python`. It has no mutation grants or administrative roles.
A UI session uses that observer's profile from administrator-approved
storage. Keep its key and the UI session URL private.

The normal resource view exposes the live availability of the synthetic
slot. Project audit exposes the reservation and job lifecycle, including
job and lease identifiers. Direct job results and lease details remain
owner-scoped. Use the resource's availability and project audit for the
observer dashboard. Hardware entries depend on separate host enrollment
and qualification. The Pi currently exposes only the synthetic slot.

After enrollment, verify the resource and audit reads through the existing
tunnel. Exercise a separate authorized synthetic job and confirm the
observer sees the slot reserved and available again, along with the audit
lifecycle. Check that host-wide audit, another project, mutations, and
another actor's direct lease and job reads are denied. Check that the
existing HIL and synthetic SSH policies and firewall are unchanged.

For Ansible provisioning, keep the observer UID, principal mapping and
inspection rule separate from the automation actor. Reuse the restricted
bridge configuration with a dedicated account, centrally managed key and
loopback-only key source. Apply the policy with its current config
revision and validate effective SSH settings before reload. To revoke
access, withdraw the observer key and remove its actor and inspection
rule from the current daemon configuration. Retain its historical
principal and the other enrollments.

## Local daemon

Requirements are Linux, Python 3.10 or later, and an unprivileged account.
The runtime uses the Python standard library. The package build uses
setuptools 59 or later and wheel. All workflows here use a foreground daemon.

## Install into a venv

From the repository root, use a dedicated environment.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install .
```

For an offline install, build a wheel on a machine with the build dependencies
already available. Set `wheelhouse` to a local directory and use it as the
wheel output and install source.

```sh
wheelhouse=$(mktemp -d)
python3 -m pip wheel --no-index --no-deps --no-build-isolation --wheel-dir "$wheelhouse" .
.venv/bin/python -m pip install --no-index --find-links "$wheelhouse" eng-resource
```

## Try the simulated inventory

Use a new state directory for the demo. The protected bootstrap configuration
maps the daemon's UID to a trusted local demonstration actor. The actor can
reserve the simulated camera and its dataset in one call.

```sh
demo=$(mktemp -d)
install -m 0600 examples/simulated.json "$demo/config.json"
printf '%s\n' "$demo"
.venv/bin/ermd --socket "$demo/erm.sock" --state-dir "$demo/state" --config "$demo/config.json"
```

In another terminal, set `demo` to the printed directory, then run a CLI query
and the Python example. The example acquires and releases a two-resource bundle.

```sh
.venv/bin/erm --socket "$demo/erm.sock" --project thermal-capture --json host status
.venv/bin/erm --socket "$demo/erm.sock" --project thermal-capture resource list
.venv/bin/python examples/reserve.py --socket "$demo/erm.sock"
.venv/bin/erm --socket "$demo/erm.sock" --project thermal-capture audit list
```

The default socket is `$XDG_RUNTIME_DIR/eng-resource/erm.sock` when that runtime
directory is set, and otherwise `/tmp/eng-resource-UID/erm.sock`. The default
state location is `$XDG_STATE_HOME/eng-resource` or
`~/.local/state/eng-resource`. A persistent instance uses the same state and
socket on restart. A typical Codex workspace can invoke the CLI with the
project and trusted socket path, or import `eng_resource.Client` directly.

## Host configuration

- Bootstrap reads a protected JSON file on first use. The active configuration
  is persisted in SQLite. Apply changes with `erm admin apply --config FILE
  --revision REV`, using the `config_revision` from `erm host status`. Apply
  a full configuration. An invalid or conflicting revision leaves the active
  state intact. Set the host mode with `erm admin mode set MODE --revision REV`
  using `mode_revision` from host status.
- The demo trusts everyone who can act as its Unix UID. A shared host requires
  a dedicated service identity, distinct UID mappings for clients, directory
  traversal and socket access for the intended group, and protected state and
  configuration. V0.1A neither creates accounts nor adjusts groups. It
  supports `--socket-mode 0660` when the operator has provisioned a suitable
  socket directory and group. Verify file and directory ownership before use.
  The socket has no TCP listener.
- `actors` binds Unix UIDs to immutable principal IDs, projects, and roles.
  `projects` supplies an operator-managed phase and optional mode. Rules match
  combinations of project, principal, role, resource, capability, phase, intent,
  action, host/project mode and shared/exclusive mode. The fixed administrative
  roles are `config_admin`, `mode_admin`, `recovery`, `audit`, and `audit_global`.
  The `maintenance` role admits an actor to maintenance-mode rules. Project
  administration can use `admin apply` to change a phase or project mode.
- Bindings are metadata. The host resolves conflicts for exact registered
  selectors and explicit `conflict_groups`. Use a common group for selectors
  that can reach the same physical bus, device, power domain, or overlapping
  directory. Dependencies name stable resource IDs and required capabilities
  and modes. The host checks all dependencies before admitting any claim.
- Simulated resources start ready by default. Other kinds start unknown unless
  an operator supplies `presence`, `state`, a unique `report_id`, and
  `max_age_seconds`. Reapplying unchanged reports does not refresh them. Stamp a
  new report after rechecking the binding. The registry can carry this report
  without communicating with the equipment.

See the [configuration schema](../schemas/config-v1.schema.json) and
[simulated configuration](../examples/simulated.json). The daemon additionally
validates cross-references, cycles, recovery rules, and live-claim conflicts.

## Recovery and state retention

Use `erm lease show LEASE` to inspect the reason and revision. A quarantined
lease holds its entire bundle. Verify that all participating activity and
outstanding access have ended and that the affected environment can be
reassigned. Record the result in a short UTF-8 evidence file. An actor with the
recovery role in the corresponding project can resolve the hold.

```sh
.venv/bin/erm --socket "$demo/erm.sock" --project thermal-capture recovery resolve \
  "$LEASE" --revision "$REVISION" --evidence-file "$EVIDENCE"
```

The operator's recorded evidence is the basis for reassignment of a quarantine
in V0.1A. Cooperative leases cannot close another process's files or device
descriptors. For explicitly automatic simulated capabilities, expiry and
restart can release the hold. A normal, configured `owner_attested` release
requires evidence that the activity has stopped. An unattended or uncertain
hold still needs operator recovery.

To preserve history, save `state.sqlite3` from a cleanly stopped daemon, or
use a SQLite backup while the service is running. Preserve one live authority
per host ID. Start a restored database only after ensuring the original
authority is stopped and reviewing usage that may have changed since backup.
Use `audit list --host-wide` with an authorized account to export host history
page by page. Keep credentials and equipment data out of audit evidence text.

## Uninstall

Finish or recover existing holds while the daemon is available. Stop the
foreground daemon with Ctrl-C in its terminal once the clients have stopped.
Uninstall the CLI, daemon entry point and SDK from the dedicated venv.

```sh
.venv/bin/python -m pip uninstall eng-resource
```

The configuration and state database are retained. Preserve or remove them
separately according to the operator's audit and backup requirements. A clean
shutdown removes the socket. A restarted instance can clear an abandoned
socket after verifying that it has no listener.
