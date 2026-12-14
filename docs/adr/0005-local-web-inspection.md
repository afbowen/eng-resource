# ADR 0005 — Local read-only web inspection

## Context

Operators need a browser view of registered hosts, resource availability,
reservations and jobs. The V1 Unix and restricted SSH transports already
provide authenticated inspection. The service owns policy and inventory.
There is no job list, and job status is scoped to the submitting principal.

## Decision

Ship an optional frontend built with React, TypeScript, Vite and Lucide, the
same stack used by SynEng. Keep the two projects independently buildable.
Use SynEng's separation of typed API calls from view components and compatible
font and status conventions. Keep this app's assets and styling local.

The `erm-web` entry point runs a small Python standard-library HTTP server on
IPv4 loopback. The operator configures Unix and enrolled SSH targets at
launch. The server polls using the public SDK under the launcher's existing
identities. The browser gets a small display snapshot and may request details
for jobs already visible in it. There is no arbitrary protocol proxy. The
launch URL supplies a per-process bearer token in its fragment. The browser
saves it for the tab and removes it from the address bar. The server checks
the request host and token, and serves assets and data from one origin.

Discover jobs and their last recorded lifecycle state from project audit using
the SDK resume cursor. Fetch confirmed job details on selection when permitted.
Display audit-derived information when ownership prevents reading job status.
Resource availability and visible holds come directly from the inventory view.
Hosts falling out of contact retain their last snapshot with unknown freshness.

## Alternatives and consequences

Reading the database or extending host policy would bypass existing authority
and couple the browser to deployment details. Adding a job-list protocol
method would require coordination and a daemon rollout. Audit-based discovery
works on the existing daemon and inherits its project visibility. Audit
permission is needed for automatic job discovery, and a large history can take
several polls to catch up.

Building the frontend before packaging keeps Node and browser dependencies
out of headless installs and runtime hosts. The web process is a personal
inspection tool. A shared service would need its own browser authentication
and per-user identity mapping.
