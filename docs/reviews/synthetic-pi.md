# Synthetic Pi review and verification record

The existing foundation is the prerequisite for `feat/restricted-ssh-bridge`.
`feat/synthetic-pi-runner` depends on the SSH branch for the normal VPS entry
point. Review each change against its prerequisite while stacked. After each
prerequisite merges, update the dependent PR and rerun its checks against
current `main`. The maintainer approved the existing daemon as sole admission
authority and the first synthetic profile under a limited standing grant.
See [ADR 0004](../adr/0004-synthetic-python-profile.md).

## Migrated findings

Source was the uncommitted VPS draft `~/git/syneng-hil-worker/docs/review-disposition.md`
(SHA-256 `18f59d00ad1f3078e0a77a57cc523be1782d485995b13b3ffbdbc9e4ba67fd`).
The original deployment evidence was read from `docs/deployment.md`
(SHA-256 `2951a0d16fa2d31e4d12fa2005dba8f8000e14c0448e8221c643c99aabe8aa77`).
The original workspace remains available for review.

| Finding | Implementation and remaining evidence |
| --- | --- |
| M1. Bound requests, replies, diagnostics and untrusted result data. | A single framed daemon request travels over restricted SSH. Each receiving path has size and time limits. Raw result bytes use base64 in the public envelope and bytes in the SDK. Portable tests verify excess and partial frames, trailing data, invalid inputs, output overflow at exit and exact decoded limits. A host-side report file and its canonicalization are deferred. |
| M2. Bound admission, execution and cleanup independently of the client. | The bridge uses two root-managed locks. The daemon persists one exclusive synthetic-slot hold. The runner has bounded socket admission and independent service limits. Portable tests cover replay, conflicts, timeout, restart and missing cleanup. Live overlap, bursts, dropped SSH, group OOM, stalled supervisor and cgroup recovery still require installed-path observation. SSH process startup precedes the bridge limit. |
| M3. Verify narrowly scoped execution and repeatability. | The runner validates exact UTF-8 bytes and digest, pins the packaged launcher, interpreter and seccomp library with a reviewed runtime mount list, clears the environment and requires a bootstrap marker and launcher exit status. The deployed namespace, mounts, file descriptors, syscall policy, repeat runs and recovery must be observed on a qualified host. Kernel and timing behavior vary by environment. |

## Verification status

| Check | Result and evidence boundary |
| --- | --- |
| Foundation `94a9d4e`, `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src python3 -m unittest discover -s tests -q` | Passed, 27 offline tests on VPS x86-64 with Python 3.12.3. |
| SSH branch `db7cc90`, same suite | Passed, 32 tests. A disposable loopback OpenSSH 9.6p1 server with `StrictModes yes`, temporary keys, and a fixture forced relay to a real Unix daemon passed inventory parity, alternate-command rejection, wrong-key rejection and wrong-host-key rejection. The first fixture attempt was refused by StrictModes under `/tmp`. Moving the temporary credentials into a private directory beneath the development account resolved it with StrictModes still enabled. Administrator-owned admission files and the installed SSH configuration remain unqualified. |
| Runner branch, same suite | 42 tests passed, including CLI retrieval over a real Unix socket with a fixture runner, policy, durable replay, schema migration, recovery, bounded output and timeout. The added contention case used real advisory locks with fixture ownership. |
| Installed candidate `146b1cce51e1c579a38c5ae5c73b444c81f6c566` | Offline wheel build from a clean source export with pip 24.0, setuptools 68.1.2 and wheel 0.42.0. Wheel SHA-256 `84ff2e5c37d72abdf9048454e6c85b98157846cab0ff59bbee0841aee26591a1`. Fresh temporary venv install, `pip check`, all four console entry points, SDK/CLI/daemon parity and refusal to submit when the runner is absent passed. |
| Remote job lifecycle fixture | Passed through real loopback OpenSSH and a real daemon. Normal `erm` submission, same-operation replay, status/result, lease release and one audited launch were observed. The fixture runner returned a canned result without executing the submitted source. |
| Unit syntax and native policy | `systemd-analyze verify` passed on systemd 255 using a temporary copy with the local Python executable path substituted. The installed libseccomp 2.5.5 exported native BPF on x86-64. Neither check installed policy or started a runner. |
| VPS real isolation | Blocked. `unshare --user --map-root-user /usr/bin/true` failed writing the UID map under existing policy. Bubblewrap was absent and the VPS package candidate was 0.9.0. The managed command runner separately failed during UID-map setup. The earlier HIL review also recorded a managed runner loopback `RTM_NEWADDR` failure. The exact AppArmor denial and a compatible launcher/service path remain to be qualified. |
| Pi memory controller and recovery | The verified `0a94003f46990a862905e81e847ead5bf24f6d18` wheel was installed on ARM64. The first private job entered recovery with a quarantined lease because the root cgroup lacked the memory controller. After the approved, backed-up boot argument change and reboot, the controller was present. With the private runner socket stopped, the administrator verified that no runner cgroup remained populated, recorded the evidence and released the old lease. A matched transient service passed the runner's effective cgroup check including CPU, memory, swap, group OOM and PIDs. Legacy SSH policy, firewall configuration and worker identity matched the pre-reboot captures. Legacy `hostname` and `health` checks passed. |
| Pi launcher | The stock Debian 13 Bubblewrap `0.12.0-1~deb13u1` returned `sandbox_error` before Python and released its lease. In a matched transient service, the runtime manifest validated and `strace` captured `openat2` returning `ENOSYS`. The call worked outside the service. systemd `257.13-1~deb13u1` blocks the syscall under `RestrictSUIDSGID=yes`. The authenticated Debian source was rebuilt with its patch and hardening and upstream fallback enabled. The worker selected it through two service-local read-only mounts. Checksums matched for the stock launcher, stock manifest and worker unit. |
| Pi private runner | Smoke, output overflow at 65,536 bytes, forked timeout, and live namespace observation passed. The payload ran as the unprivileged worker with no capabilities, `NoNewPrivs`, seccomp, only descriptors 0–2, an exact mount allowlist and only loopback. It could reach none of the fixture-owned IPv4, IPv6 or Unix listeners and was denied nested user namespace creation and SUID mode changes. A failed script returned exit 1 with its lease released. The task ceiling denied additional forks. Group OOM, supervisor exit and supervisor stall quarantined the lease until administrator-observed cleanup. A new job ran after recovery. |
| Pi restricted SSH and VPS smoke | The Pi's global SSH accepted extra display-related environment variables. The first enrollment preflight rolled back before reload. The final test-account rule explicitly accepts only `LANG` and `LC_*`. The enrolled bridge denied alternate commands, subsystem, PTY, forwarding, wrong user key, wrong host key and an unassigned project. The bridge rejected a third concurrent request and recovered after the held channels closed. Dropping the client response retained the lease. Retrying the same operation UUID returned the original job with one audited dispatch, and a second operation was refused by the outstanding lease limit while the first ran. The VPS used the packaged `erm` client and reviewed smoke fixture. The Pi returned exact stdout, exit 0, audited submit/start/finish and a released lease. No runner cgroup remained populated. The legacy tunnel, policy snapshots and worker identity passed their repeat checks. |


## ARM64 qualification inputs

- Candidate source `0a94003f46990a862905e81e847ead5bf24f6d18`.
  Wheel SHA-256 `208d5c122204cfe735766882164fea7f236ab0989243c30eec28feb7aee10bb1`.
- ARM64 Pi running Debian 13.8, Linux `6.18.65+rpt-rpi-v8`, systemd
  `257.13-1~deb13u1` and CPython 3.13. The approved boot change added only
  `cgroup_enable=memory` to the active command line. The administrator
  retained and checksummed the previous boot file.
- Debian source archive SHA-256
  `9760d007363e3abba7c747489910f9f82d9fca53ba3bd3282e396fa3c97a3314`.
  Downstream patch archive SHA-256
  `7b54f121aebf5d4b38360ea728274c26fa471582bc3e6658379b679ecd8b5a2f`.
  Meson 1.7.0, GCC 14.2.0 and binutils 2.44 built the unprivileged launcher
  with Debian hardening, `assume_kernel=`, libcap 2.75 and libselinux
  3.8.1. Launcher SHA-256
  `4e7538ac1bf36b56f35e5cb2d7178dcc2b8edd282c9aad2b67034a8151ce7d6d`.
  The worker-local manifest SHA-256 is
  `7629bb12c0be44afd56d92aaa7367a302579148784159aecd9c93e59ec47f17e`.
- The VPS smoke used `verify-job.py --ssh-profiles … --case smoke`
  through the packaged `erm` CLI, with a pre-recorded operation UUID.
  The smoke source SHA-256 is
  `c7522b9c68e218ceec9191c47f0fe18288769d8477f48a5539783d6bfe9eba8f`.
  Host configuration, build transcripts, commands and raw verification data
  are kept in administrator-controlled evidence directories. The
  [operations procedure](../synthetic-operations.md) records the provisioning
  changes for Ansible.

## Persistent installation

The enabled daemon started from a new ARM64 Pi boot with the existing
database. systemd created the worker socket and tmpfiles recreated the bridge
locks and setgid daemon socket directory. The VPS smoke passed through the
existing tunnel, audited submission and completion, released its lease, and
left an empty runner cgroup. The legacy SSH policy, firewall, worker identity,
`hostname` and `health` checks agreed with the prior baseline.

Two clean ARM64 runs of `bash deploy/qualification/build-pi-bubblewrap.sh`
produced byte-identical binaries. The persistent worker now uses that
artifact with SHA-256
`fa9ffe34084882fea94f79c0959796ef5871ba1f48cc7c27507dfa326dbcb583`.
Its manifest SHA-256 is
`18b9e3f16e655db477fdab8e75c8e150f4a26d5938c941c255e2882f136950d6`.
The rebuilt launcher passed private smoke, overflow and forked timeout, and
a VPS smoke passed with exact output and lease release. Its selection is a
worker-only persistent drop-in. The packaged binary and original manifest
retained their checksums and `RestrictSUIDSGID=yes` is still effective.
The prior qualified launcher and manifest remain in administrator storage
for rollback.

The original push was refused because the VPS SSH key is read-only. The
maintainer later provisioned a fine-grained GitHub credential and the branches
were published. The [runner PR](https://github.com/afbowen/eng-resource/pull/3)
records the independent review for the exact candidate revision.

While target qualification was blocked, a clean export of thermal-capture's
`036fd139cd71c58f3bec4340d08aba8a1e7f591d` shared-camera branch passed 221
offline tests with all three hardware tests deselected. The temporary build
used uv 0.9.25, the checked-in lockfile and CPython 3.12.3. SynEng integration
and thermal hardware access depend on the verified Pi execution milestone.
