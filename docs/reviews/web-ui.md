# Standalone web UI review

Implementation revision `96a715b` on `feat/resource-ui`, based on main
`7b3338c`. See [the design decision](../adr/0005-local-web-inspection.md)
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

- **Passed** a read-only check from the VPS through the existing enrolled
  SSH profile. The installed UI displayed `pi4-syneng` as online and
  opened a real job from its project audit.
- **Blocked** Pi inventory acceptance. The daemon returned zero visible
  inventory records for the enrolled identity. Seeing Pi inventory depends
  on the administrator's existing resource inspection policy.
- **Unverified** attribution of the visible historical job to the other
  Codex agent and observation of a newly submitted live job. The local
  Chromium test verifies automatic discovery from a separate test
  principal. There was no job submission or installed host qualification
  in the live visibility check.

## Independent review

An independent reviewer approved `96a715b` with no blocking findings.
The reviewer reran the five focused tests and the Chromium acceptance test,
checked the diff for whitespace errors, and verified the wheel asset
allowlist. The final revision addresses findings on SSH request concurrency,
recovery-required job classification and refetching job details on state
changes.
