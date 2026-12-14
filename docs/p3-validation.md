# Managed Thermal Master P3 validation

Status: candidate implementation. The physical Pi profile requires camera enrollment and target qualification before release.

Use the existing restricted eng-resource transport, durable job admission,
exclusive lease and recovery workflow. Add one fixed P3 capture profile
for a separately enrolled `thermal-capture` project and one registered USB
resource. Keep the synthetic worker and its grant separate. The project
client selects a registered resource and supplies an operation UUID. The
worker accepts only the existing fixed capture routine with HIGH requested
and one bounded frame. There is no upload or interpreter entry point on this
worker. A reviewed thermal-capture release supplies acquisition and the native
NPZ format.

Read readiness from the authorized local USB topology. At dispatch, verify
the enrolled binding generation and live kernel attachment. The job pins
its sysfs object, device-node identity and USB address. Use a dedicated non-login worker with
one selected device node, a closed cgroup device policy and no network.
Validate port, VID/PID and the enrolled standard USB serial when present
on the opened USB handle before any vendor transfer or interface claim.
Keep that handle through cleanup. The optional no-serial enrollment
requires the administrator to approve the specific physical attachment
as the device identity. Never reopen or adopt a replacement during the job.
Failed identity checks and ineligible configuration prevent capture.

Retain the lease until the worker reports successful handle closure and
driver restoration and the daemon verifies that its cgroup drained. Quarantine on disconnect, changed binding or uncertain
cleanup. Save one bounded native NPZ and return its digest and length.
Provide a separate authenticated job artifact read with the same owner
and project checks as job status. Capture and transfer have separate
bounded budgets. Treat captured data as project-owned.

## Sequence and acceptance

1. Reuse the existing raw-preserving snapshot and add a small managed
   thermal-capture handle entry point with explicit cleanup evidence.
   Verify fake USB and archive round trips offline.
2. Admit the one P3 operation through the daemon. Verify exclusive holds,
   conflict and replay, rejection of unassigned bindings and cross-project
   artifact reads, and fail-closed worker or cleanup failures offline.
3. On the dedicated Pi, qualify the worker independently of the synthetic
   service. Verify device-node denial and lack of USB access for synthetic
   code. Ask the owner to connect only the intended P3 for enrollment, then
   capture and retrieve one frame through the VPS, validate its raw bytes,
   radiometric values and metadata, observe cleanup, and run again.
   Controlled unplug testing needs a separately approved procedure.

An arbitrary Python runner with a broad USB mount would give uploaded code
device-level capabilities. A separate SSH or scheduler path would duplicate
identity, leases, audit and recovery. This profile uses a fixed worker so
the camera protocol stays with thermal-capture.


## Pi provisioning sequence

1. Stage reviewed eng-resource and thermal-capture wheels and the platform
   wheels pinned by thermal-capture's lockfile in a private wheelhouse. Verify
   the source revisions and file checksums. Install the fixed worker in a
   distinct root-owned `/opt/eng-resource/p3-venv`. The platform libusb is
   the Pi's administrator-maintained Debian package. Use the normal project
   CLI and tests in a separate developer environment.
2. Enroll a separate non-login `eng-resource-p3` worker and a separate
   restricted SSH principal for the `thermal-capture` project. Preserve the
   production tunnel and synthetic identity. Use the
   [restricted bridge procedure](operations.md#enrolled-ssh-hosts) for the
   new principal. This project's credential has a resource-scoped job grant
   and does not have daemon, worker, deployment or SSH administration access.
3. When the maintainer connects the camera, record the approved Linux port
   and standard USB serial if exposed. Review the existing local camera
   owners and udev policy. Apply
   [the P3 udev example](../deploy/qualification/70-eng-resource-p3.rules.example)
   using the exact approved port and serial, or document the expressly
   authorized port-only identity. No other USB group or node is required.
   The root-managed alias must resolve to the authorized USBFS node.
4. Add the project, actor, resource and rules from
   [the inventory example](../examples/pi-p3.json) to the existing host
   configuration, retaining existing IDs and grants. Replace the example
   UID and binding. Record the daemon-visible resource's binding generation.
   Install root-owned `/etc/eng-resource/p3-enrollment.json`, readable only
   by root and the P3 worker group. Its object contains `resource_id`,
   `binding` and `binding_generation` copied from the approved inventory.
   Retain the original registry and database backup for recovery.
5. Verify and install the P3 socket and service template. Enable the
   [daemon drop-in](../deploy/systemd/p3-enabled.conf) only after the new
   socket and worker are qualified. The daemon can serve the existing
   synthetic profile when the optional P3 socket is unavailable. Use the
   same state directory to retain leases.
   The additive schema migration requires a compatible pre-upgrade database
   for rollback to older daemon code. Record every new file, owner, mode,
   checksum and activated unit for Ansible.

Disable P3 admission and confirm the capture cgroup is empty before reverting
its worker and scoped enrollment. Keep uncertain leases quarantined until
recovery evidence establishes closure and the affected camera state.

## Operator checks

Use the enrolled project profile from the VPS. Persist an operation UUID before
submitting and retain the printed job and lease IDs.

```sh
erm --host pi-p3 --ssh-profiles "$profiles" --project thermal-capture --json resource show thermal-master-p3
erm --host pi-p3 --ssh-profiles "$profiles" --project thermal-capture --json job p3-submit thermal-master-p3 --operation-id "$operation"
erm --host pi-p3 --ssh-profiles "$profiles" --project thermal-capture --json job status "$job"
erm --host pi-p3 --ssh-profiles "$profiles" --project thermal-capture job artifact "$job" --output capture.npz
thermal inspect capture.npz
```

Check the exact wire size, native 192 by 256 raw-count matrix, firmware, and
matching artifact size and digest. Record distinct checks for worker device
denial, lease overlap, cleanup, reopen, and synthetic isolation. A valid P3
frame does not establish calibrated temperature accuracy.
