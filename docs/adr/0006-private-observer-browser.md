# ADR 0006. Private observer browser sign-in

The maintainer approved the private single-operator pilot and isolated
application changes on 2026-12-14. Add opt-in app-owned authentication to the
read-only browser UI defined in [ADR 0005](0005-local-web-inspection.md).

Bind IPv4 loopback behind a private HTTPS ingress. Require the exact
configured Host and Origin where supplied. Limit cross-site login requests to
the state-bound Google callback. Ignore proxy identity headers. Verify an
OpenID authorization code exchange with PKCE, state, nonce, Google issuer,
audience and signature. The allowlist names each authorized Google subject.
Session cookies are Secure, HttpOnly and host-only. Store short-lived sessions
in the UI process and discard them on logout or restart. Use an independent
Google web client for this UI.

Use inspection through one explicitly configured SSH observer and project.
The launcher permits a single approved subject for this pilot. The identity
model supports individual authorizations for a later multi-viewer rollout
with the same restricted backend view. Request only Google's OpenID and email
identity scopes, authorize the subject, and discard the email and access token.
The observer credential
and daemon principals remain on the server. The UI exposes read-only inspection.
Headless installs and loopback bearer-token inspection retain their existing
dependency and access contracts.

Test the isolated HTTP and authentication behavior before the private pilot.
Real Google registration, scoped network grants, reboots and Pi observer
qualification are separate deployment evidence.
