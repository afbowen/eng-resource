# Standalone web UI review

Implementation revision `cfb5c55` on `feat/resource-ui`, based on main
`345be0b`. The original independently reviewed implementation `96a715b`
has the same code. See [the design decision](../adr/0005-local-web-inspection.md)
and [launch and verification instructions](../web.md).

## Portable verification

- **Passed** on unprivileged x86-64 Ubuntu 24.04 with Python 3.12.3,
  Node 24.14.0, npm 11.9.0, and Chromium 145. `npm --prefix frontend ci`
  and `npm --prefix frontend run build` installed the locked frontend and
  passed the TypeScript and production build.
- **Passed** all 53 tests with the optional Chromium test enabled.
  The browser launched through the local CLI and real Unix SDK path.
  It expanded the computer, opened simulated inventory, observed a
  reservation and a job from a different enrolled test principal, followed
  completion through polling, and showed unknown availability after
  disconnect. The job used a controlled runner fixture.
- **Passed** two successive wheel builds and a clean-venv install.
  The wheel held exactly the HTML, CSS and JavaScript referenced by the UI.
  The installed entry point launched and served those files in Chromium.

## Live Pi visibility

- **Passed** with the web process running on VPS loopback and connected
  through the existing restricted Pi SSH profile. The maintainer accepted
  the initial visual review. Chromium showed `pi4-syneng` online.
- **Passed**, for the submitting identity, the administrator-approved
  inspection change through the
  daemon's revision-checked configuration API. The persisted configuration
  diff contained one `resource.inspect` rule, scoped to the existing
  `pi-synthetic` execution principal and the registered
  `synthetic-python` slot. The previous configuration was saved in private
  administrator state. Rollback uses the current revision to remove just that
  rule.
- **Passed** inventory list and detail through the submitting identity. The
  slot was labeled simulated, and project audit remained readable.
  Host-wide audit, an unrelated project, and configuration administration
  remained denied.
- **Passed** with an authorized bounded synthetic Python job submitted
  through the existing execution identity. Chromium displayed the slot as
  available, reserved with its hold ID, and available again after release.
  Jobs showed the succeeded result and exit code 0. The SDK confirmed
  the exact synthetic output and released lease. Visible hold IDs and
  direct job results in this check were scoped to the submitting identity.
- **Passed** a separate Chromium check with the dedicated read-only Pi
  observer profile. It showed the available synthetic slot and the succeeded
  job through project audit. Direct reads of the submitting identity's job
  and lease and host-wide audit were denied.
- **Pending** physical resource visualization until hardware is available
  and qualified. The live Pi check used the synthetic slot. The P3 and
  physical resource observations require separate verification.

## Independent review

An independent reviewer approved `96a715b` with no blocking findings.
The reviewer reran the five focused tests and the Chromium acceptance test,
checked the diff for whitespace errors, and verified the wheel asset
allowlist. The final revision addresses findings on SSH request concurrency,
recovery-required job classification and refetching job details on state
changes.
