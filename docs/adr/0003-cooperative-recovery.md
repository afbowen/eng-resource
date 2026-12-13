# ADR 0003 — V0.1A cooperative recovery and access contracts

**Status** — Accepted for V0.1A.

Clock expiry and daemon restart can invalidate the daemon's authorization for a
lease while a cooperative client still has a file open or a worker running.
Automatically releasing these holds would maximize availability and allow
uncertain use to overlap a new test. Keeping every expired simulated hold for
manual recovery would make offline fault testing unnecessarily cumbersome.

Use elapsed Linux boot time and retain every uncertain claim through recovery.
Automatic cleanup is available only for explicitly configured simulated
capabilities. Normal release of selected directory, dataset, or simulation
capabilities can require a participant's completion attestation. A stale hold
with possible outstanding work or a configured physical binding requires
operator recovery. Require the expected lease revision for renewal, release
and resolution. A retired lease ID cannot act on a successor. A host restart
keeps the original hold even when processes are believed to have exited.

`enforcement` reports `cooperative` for the host, resources, and claims. A
request with `require_enforcement` fails without reserving anything. A future
runner or broker must enforce access at the resource boundary before reporting
an enforced profile. Binding generations identify inventory bindings. Lease
revisions order mutations. Runtime fencing after reassignment needs an
independent grant checked by the broker or revoked by the runner.

V0.1A packages a dependency-free Python runtime. Setuptools and wheel are build
dependencies. The engineering standards checkout currently contains an
introductory README. Review the packaging, deployment and interface choices
against detailed standards when those become available.
