# Qualify synthetic Python on the Pi

This procedure requires administrator installation in a privately selected
test environment. The standing grant in [AGENTS.md](../AGENTS.md) covers
synthetic job submission after qualification. Use the daemon and worker from
the same reviewed source and record their revision and wheel SHA-256.

The [administrator handoff](../deploy/qualification/ADMIN.md) lists the
copyable fresh-install, private qualification, SSH enrollment and rollback
commands. It uses the package and reviewed unit files for the selected
revision and prepares target-specific inventory and runtime inputs.

## Install inputs

1. Build the wheel with the documented [offline procedure](operations.md).
   Pin the target's system Python and distribution package revisions. The
   runner requires CPython 3.11 or later, a qualified packaged unprivileged
   Bubblewrap 0.12 candidate, libseccomp and systemd 255 or newer. Record the
   Linux kernel, arch, OpenSSH, package versions and hashes of the selected
   files. Install the reviewed wheel into the root-managed
   `/opt/eng-resource/venv` using `pip install --no-index --no-deps`.
2. Verify system accounts before using the supplied units. The foreground
   daemon runs as `eng-resource`. The active runner uses the Pi's `hil-worker`
   account with its existing IP restrictions. The enrolled SSH automation
   principal uses a separate UID. The worker must lack access to daemon
   state, the daemon socket, SSH keys, network services and physical devices.
   Confirm effective account, group and nftables policy and keep the reverse
   tunnel and existing dispatcher entries intact.
3. Prepare a protected initial inventory using
   [the example](../examples/pi-synthetic.json). Replace UID 12345 with the
   enrolled bridge account's actual UID and review the principal, resource,
   project and mode selectors. Protect the file with mode 0600 and daemon
   ownership. Provision `/run/eng-resource` with daemon ownership and a
   group restricted to the bridge, using mode 2750. Use the
   [bridge lock definitions](../deploy/eng-resource-ssh.conf) with that
   group's reviewed name. Setup for `erm-v1` is in [Operations](operations.md#enrolled-ssh-hosts).
4. Write a root-owned, non-group-writable `/etc/eng-resource/synthetic-python.json`.
   Include `python` with the exact versioned executable, `python_sha256`,
   `bubblewrap_sha256` for `/usr/bin/bwrap`, `seccomp_sha256` for the native
   distribution `libseccomp.so.2`, and `mounts` with the versioned Python
   standard-library directory, loader and individual shared library files.
   Resolve symlinks, inspect package provenance and use `sha256sum` on the
   resolved files. Resolve library dependencies for the interpreter and
   required Python extensions using the target ELF tooling and verify the
   list in private qualification. The runner uses the named paths as
   sandbox destinations. Broad runtime directories, host credentials and
   devices are outside this manifest.
5. Check the [socket](../deploy/systemd/eng-resource-synthetic.socket) and
   [service template](../deploy/systemd/eng-resource-synthetic@.service) with
   `systemd-analyze verify` on the selected host after provisioning their
   account and executable paths. Install root-owned unit files, reload the
   systemd manager and start only the synthetic socket. As the daemon user,
   start the daemon with the protected bootstrap config, socket mode 0660,
   an isolated private state path and
   `--synthetic-runner-socket /run/eng-resource-synthetic/runner.sock`.
   Run the same job submission and status checks below as the enrolled
   bridge UID, substituting `--socket /run/eng-resource/erm.sock` for
   `--host pi-test --ssh-profiles "$profiles"`. The daemon UID has an
   administrative role in the example policy.
   Qualify the private Unix path and containment before permitting the SSH
   dispatcher entry. Keep service installation and rollout as separate
   recorded operations.

## Verify the installed path

Before private qualification, check whether
`/sys/fs/cgroup/cgroup.controllers` lists `memory`. On Raspberry Pi
downstream kernels that boot with `cgroup_disable=memory`, the administrator
can enable the controller with `cgroup_enable=memory` on the single line
in the active `/boot/firmware/cmdline.txt`. Confirm the active boot partition
and the applicable downstream kernel behavior, preserve a copy of the
original file, and schedule the reboot with the owner of any existing HIL
work. After reboot, record the running boot flags and the available
controllers. Recheck the legacy tunnel before resuming qualification.
[Raspberry Pi downstream kernel discussion](https://github.com/raspberrypi/linux/issues/6980)

The Pi qualification daemon and its socket activation are started for the
current boot. After a reboot, recreate the reviewed runtime directories and
restart only the qualification units from the handoff, using the same
protected configuration and persistent state. Check the live service's
memory, swap, and group OOM controls during qualification. A job from the
prior boot can retain a quarantined lease. Follow the recovery checks below
before releasing that hold.

Submit [the smoke test](../examples/synthetic_smoke.py) from the VPS using a
caller-persisted UUID so a lost response can be resolved:

```sh
erm --host pi-test --ssh-profiles "$profiles" --project pi-synthetic --json \
  job submit --source examples/synthetic_smoke.py --timeout 30 --operation-id "$operation_id"
erm --host pi-test --ssh-profiles "$profiles" --project pi-synthetic --json job status "$job_id"
```

The submission returns `job_id` and `lease_id`. Poll status until
`succeeded`, `failed` or `recovery_required`. Success for this fixture is
`succeeded`, outcome `completed`, exit 0 and stdout containing the smoke
message. Read back the lease and audit trail, and independently observe that
the runner service cgroup empties and the next job is admitted.

For qualification, also verify the exact namespaces, UID/GID mapping, nested
namespace restriction, capabilities, seccomp, mount and descriptor allowlists.
Use fixture-owned IPv4, IPv6 and Unix listeners to establish host reachability
outside and isolation inside. Exercise synthetic timeouts, full and excessive
streams, interpreter startup failure, memory and task ceilings, supervisor
exit and stall, descendants and cleanup before a new job. Test SSH with the
actual restricted identity, alternate commands, PTY, forwarding, bounded
concurrency and client loss with operation-ID recovery. Confirm that an
unauthorized project cannot run jobs and that the legacy `health` and
`hostname` commands still behave as before.

Record exact commands, revisions, OS and package versions, account roles,
results and sanitized fixtures/artifacts. A blocked VPS or lab test remains
separate from actual ARM64 Pi evidence. Hardware exposure and physical P3
validation require a separately authorized profile.

## Roll back and recover

Remove only the approved dispatcher addition first so the host admits no
new remote jobs. Put the daemon in inspection-only mode, let active synthetic
jobs drain, then stop the new socket and service instances. Confirm their
cgroups are empty. For an uncertain dispatch, disable admission and stop
the runner socket before confirming that the service instances have stopped
and their cgroups are empty. Record that evidence before releasing the hold.
Restore the prior release selection or deactivate only the new units and credentials.
The job release upgrades the daemon database from schema 1 to 2. Back up
the database before upgrading. To disable execution while retaining the
migrated state, restart this release without `--synthetic-runner-socket`.
Recovery to an earlier daemon requires its compatible pre-upgrade database
backup. Archive the migrated database and audit evidence before restoring.
Preserve the earlier dispatcher, tunnel and firewall policy. Verify their
operation and record the final host state.
