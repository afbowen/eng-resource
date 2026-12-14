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
| Pi real isolation and VPS-to-Pi test | The administrator installed the candidate wheel and started the private service on ARM64. The first local submission reached the runner, which exited without confirming cleanup. The daemon quarantined its lease. A matched transient probe showed CPU and task limits but no memory controls. A read-only administrator connection found `CONFIG_MEMCG=y`, `cgroup_disable=memory` in the running boot arguments, and no root `memory` controller on kernel `6.18.65+rpt-rpi-v8`. The checked boot repair requires administrator approval and a reboot. The existing legacy tunnel and health check remained available during diagnosis. Actual runner isolation, cleanup and VPS-to-Pi execution await [qualification](../synthetic-operations.md). |

The original push was refused because the VPS SSH key is read-only. The
maintainer later provisioned a fine-grained GitHub credential and the branches
were published. The [runner PR](https://github.com/afbowen/eng-resource/pull/3)
records the independent review for the exact candidate revision.

While target qualification was blocked, a clean export of thermal-capture's
`036fd139cd71c58f3bec4340d08aba8a1e7f591d` shared-camera branch passed 221
offline tests with all three hardware tests deselected. The temporary build
used uv 0.9.25, the checked-in lockfile and CPython 3.12.3. SynEng integration
and thermal hardware access depend on the verified Pi execution milestone.
