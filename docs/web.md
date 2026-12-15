# Standalone web UI

The web UI is a personal, read-only client for eng-resource on Linux. It uses the
same Unix socket or enrolled SSH transport as the CLI. Build the frontend on the
machine where you package the application. Headless installs can skip the build.

## Build and launch

From the UI checkout, use Node 24, npm and Python 3.10 or later.

```sh
npm --prefix frontend ci
npm --prefix frontend run build
python3 -m venv .venv
.venv/bin/python -m pip install .
```

To inspect a local daemon, run `.venv/bin/erm-web`. It uses the default Unix
socket when no targets are supplied. For the simulated inventory, start the
[foreground demo daemon](operations.md#try-the-simulated-inventory) and run:

```sh
.venv/bin/erm-web --socket "$demo/erm.sock" --project thermal-capture
```

To inspect the enrolled Pi from the VPS, set `profiles` to the SSH profile
file for the [dedicated read-only observer](operations.md#read-only-pi-observer).
The following command labels the enrolled `pi-observer` alias as
`pi4-syneng` in the browser.

```sh
.venv/bin/erm-web --ssh-profiles "$profiles" --host pi4-syneng=pi-observer --project pi-synthetic
```

Use the separate execution identity for authorized synthetic submissions.
The observer sees job activity through project audit. The submitting
identity can retrieve direct job results through the CLI or SDK.

Repeat `--host [LABEL=]ALIAS` for additional enrolled computers. Combine it
with `--socket` to include a local daemon. With no `--project`, each daemon
can infer the project for an identity assigned to just one. The browser
displays the UI label and the daemon's reported name when they differ.

Open the full URL printed by `erm-web`, including the session fragment.
The listener uses `127.0.0.1:8765` by default. For a browser on your own
computer, forward the VPS port using your regular VPS login and open the
printed URL locally. Change `--port` and the matching forward if needed.

```sh
ssh -N -L 127.0.0.1:8765:127.0.0.1:8765 your-vps
```

Keep the launch URL private. Its per-process token grants access to the
launcher's visible inspection data. The browser keeps it in tab session
storage. Use Ctrl-C to stop the foreground process and invalidate the token.

## What the views show

- **Overview** groups resource and job activity under each configured computer.
  Online means the SDK received host status. Offline means the SDK could not
  reach the service over its configured transport. Unknown covers unchecked or
  unconfirmed status. A disconnected computer may show last recorded details
  with unknown availability.
- **Resources** shows daemon-reported availability, capabilities and visible
  reservation hold IDs. Daemon policy can disclose a reserved state while
  withholding the hold ID. Simulated resources are labeled on the list
  and in details. The UI treats other resource kinds as reported by the
  daemon, with observation source and presence visible in details.
- **Jobs** uses authorized project audit lifecycle events to discover active
  and recent work. Starting and running jobs count as current executions.
  A recovery-required result remains visible in recent jobs. Select a job to see its ID, project, submitter, lease and
  latest recorded state. The submitting identity can also see confirmed job
  status, exit status and elapsed time. A different identity with permission
  to read that project's audit can follow the job there.
- **Audit** shows recent project activity and omits routine inspection polls.
  The daemon controls which project's audit is visible.

The application polls each host every 10 seconds by default. Use `--interval`
to change this interval. The browser refreshes the current snapshot every two
seconds. Initial audit catch-up is paged, and the UI marks it while in progress.

The Pi observer has project audit access and a principal-specific
`resource.inspect` grant on the `synthetic-python` slot. An online host with
an empty resource list has no inventory visible to that actor. The host
administrator can revoke inventory visibility by removing that principal's
scoped rule from the current configuration and applying the change with its
current revision.

Physical resource visualization is pending hardware availability and
qualification. The registered synthetic slot exercises inventory, holds and
job state through the real Pi daemon. The P3 and its physical observations
require separate hardware verification.

## Private HTTPS observer pilot

Install the optional `google-login` extra using the pinned
[dependency list](../requirements-google-login.lock). Place one loopback
`erm-web` process behind an approved private HTTPS ingress which preserves
the external Host and Origin. Supply one approved observer SSH profile and
an explicit project as for local inspection, plus
`--google-auth-config /absolute/private/login.json`.

The credential file must be readable by the service identity only.

```json
{
  "origin": "https://resources.example.net",
  "client_id": "example.apps.googleusercontent.com",
  "client_secret": "synthetic-example",
  "allowed_subjects": ["example-subject"]
}
```

Register `https://resources.example.net/auth/google/callback` on the separate
Google web client. To identify an operator's subject, start with an empty
allowlist. The verified Google account sees its subject on the denied sign-in
page and has no inspection access. Add only approved subjects and restart
the process. Removing a subject and restarting revokes access. Sign out
invalidates that browser session. All authorized viewers use the same
restricted observer view. The resource daemon still controls project,
resource, job, and lease visibility.

See [ADR 0006](adr/0006-private-observer-browser.md) for the trust boundary.

## Verify locally

Run the [offline suite](../README.md) with no frontend dependencies. To exercise
the CLI and browser together, build assets above, then install the optional
test driver locally:

```sh
.venv/bin/python -m pip install playwright==1.58.0
.venv/bin/playwright install chromium
ERM_WEB_BROWSER=1 PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -p 'test_web_browser.py' -v
```

The browser test uses a temporary Unix socket, simulated inventory and a
controlled synthetic runner fixture. It exercises a job submitted by a second
enrolled identity and does not touch a deployed host or physical hardware.
