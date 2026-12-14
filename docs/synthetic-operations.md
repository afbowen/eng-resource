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

For Ansible provisioning, manage the boot argument as one token on the
existing command line. Apply it only when the target lacks the memory
controller and matches the affected Raspberry Pi boot configuration. Save
the pre-change file, reboot only when the file changes, reconnect through
the existing route, and assert that the live controller is available.
Treat the private runner and its runtime directories as separate
provisioning inputs. Keep raw evidence and the boot backup in administrator
storage.

### Select a compatible launcher

A manifest check can succeed while Bubblewrap fails to start. Debian 13
builds Bubblewrap 0.12.0 with `assume_kernel=5.10.0`, which requires
`openat2`. systemd blocks that syscall under `RestrictSUIDSGID=yes`. A
private job reports `sandbox_error` if the launcher stops before the
Python start marker. Trace `openat2` in a fixed launcher probe in a
transient service with matching controls to confirm this failure.
[Debian build notes](https://bugs.debian.org/cgi-bin/bugreport.cgi?bug=1145655)
[systemd execution options](https://freedesktop.org/software/systemd/man/latest/systemd.exec.html#RestrictSUIDSGID=)

On this Pi, qualification used the verified Debian
`0.12.0-1~deb13u1` source and downstream patch, with the upstream
fallback enabled by Meson's empty `assume_kernel` option. Build with the
Debian package hardening flags (`DEB_BUILD_MAINT_OPTIONS=hardening=+pie,+bindnow`)
and libcap and SELinux support. Record the authenticated source hashes,
compiler and development package versions, options and build output. The
[review record](reviews/synthetic-pi.md) pins the artifact that ran on the Pi.
Requalify any rebuilt binary or manifest before enabling remote jobs.

The system launcher remains the package-owned `/usr/bin/bwrap`. Mount the
root-owned, non-set-ID qualification binary and its root-owned manifest
read-only inside the worker service. The manifest is identical to the
target-derived manifest except for the SHA-256 of the alternative binary.
Stage the binary on an executable filesystem in a root-controlled directory
and keep `RestrictSUIDSGID=yes`. The temporary qualification used a systemd
drop-in for `eng-resource-synthetic@.service` under `/run/systemd/system`:

```ini
[Service]
BindReadOnlyPaths=/opt/eng-resource/qualification/launcher/bwrap:/usr/bin/bwrap
BindReadOnlyPaths=/opt/eng-resource/qualification/launcher/manifest.json:/etc/eng-resource/synthetic-python.json
```

The paths above are examples. Give the manifest mode 0640 and the same
worker group as the regular manifest. Record the added files and digest,
validate the unit with `systemd-analyze verify`, reload the manager and
verify the private and remote paths. For Ansible, order the artifact and
manifest before the worker drop-in and manage the dedicated worker
configuration separately from packaged files. Roll back by stopping
private admission and removing only the worker drop-in before reloading
the manager. A reboot clears the temporary drop-in and the transient daemon.

## Persist a qualified Pi installation

Complete private qualification and the restricted SSH checks before enabling
boot startup. Keep the enrolled daemon account, worker account, state directory,
daemon socket, and SSH restrictions from the qualification installation.

1. Place the approved launcher and its matching runtime manifest in
   `/opt/eng-resource/qualification/launcher`. Keep that directory and the
   executable root-owned, with no group or other writes. Use mode 0755 for
   the binary and root ownership, worker group, and mode 0640 for the
   manifest. Render the manifest with `pi-config.py runtime` and pin the
   SHA-256 of the actual worker launcher. Keep the stock launcher and
   manifest in place.
2. For a rebuild, download the Debian release archives named in
   [the build script](../deploy/qualification/build-pi-bubblewrap.sh). Use
   Debian 13 ARM64 with GCC 14.2.0, binutils 2.44, Meson 1.7.0, Ninja 1.12.1,
   and development packages matching the target libcap 2.75 and libselinux
   3.8.1. Run the script as an unprivileged user with the archive directory
   and a new output directory. Keep the source checksums, compiler output
   and resulting executable digest with the deployment. A rebuilt digest
   needs qualification before use.
3. Install [the daemon unit](../deploy/systemd/eng-resource-pi.service) as
   `/etc/systemd/system/eng-resource-pi.service` and the
   [launcher settings](../deploy/systemd/synthetic-launcher.conf) as
   `/etc/systemd/system/eng-resource-synthetic@.service.d/50-qualification-launcher.conf`.
   Install [the tmpfiles config](../deploy/eng-resource-ssh.conf) as
   `/etc/tmpfiles.d/eng-resource-ssh.conf`. Keep backups of replaced files,
   the transient daemon command and any runtime-only launcher drop-in.
4. Verify the new units with `systemd-analyze verify`. Schedule the cutover
   while the synthetic lease is idle and all worker cgroups are empty.
   Stop the transient daemon, retain the same protected state directory,
   and remove the superseded runtime-only launcher drop-in. Run
   `systemd-tmpfiles --create /etc/tmpfiles.d/eng-resource-ssh.conf`,
   `systemctl daemon-reload`, and
   `systemctl enable --now eng-resource-pi.service`. The daemon unit pulls
   in the existing worker socket. Verify that the private path and normal VPS
   smoke still pass and that the legacy SSH and health commands still work.
   After a scheduled reboot, repeat those checks and confirm the packaged
   launcher is still intact.

For rollback, disable and stop only the new daemon unit, restore the saved
tmpfiles config and launcher selection, reload the manager, and use the saved
transient command with the existing database. Stop admission and confirm the
worker cgroups are empty before switching the launcher or daemon. Keep the
boot controller setting and existing SSH enrollment separate from this
rollback. Ansible can manage the directory, verified files and drop-in,
reload on changes, and enable the daemon once live qualification passes.

## Verify synthetic execution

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
