"""Start an authenticated, loopback-only inspection UI."""

import argparse
import json
import re
import secrets
import sys
from http import HTTPStatus
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import import_module
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from ..client import Client
from ..protocol import ResourceError, identifier, name
from .google_login import (
    CALLBACK, LOGIN, LOGIN_COOKIE, LOGIN_SECONDS, LOGOUT, SESSION_COOKIE, SESSION_SECONDS,
    SIGN_IN, SIGN_OUT, SIGNED_IN, GoogleConfig, GoogleLogin, UnknownSubject,
)
from .monitor import Monitor

STATIC = Path(__file__).with_name("static")
LOOPBACK_HOST = re.compile(r"(?:localhost|127\.0\.0\.1)(?::[0-9]{1,5})?", re.ASCII | re.IGNORECASE)
ASSETS = {"/assets/index.js", "/assets/index.css"}
CONTENT_TYPES = {".html": "text/html", ".css": "text/css", ".js": "text/javascript"}


class BrowserServer(ThreadingHTTPServer):
    def __init__(self, port, monitors, token, static=STATIC, *, google=None):
        if (token is None) == (google is None):
            raise ValueError("Choose exactly one browser sign-in mode.")
        super().__init__(("127.0.0.1", port), BrowserHandler)
        self.monitors = monitors
        self.token = token
        self.static = static
        self.google = google

    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(10)
        return connection, address


class BrowserHandler(BaseHTTPRequestHandler):
    server: BrowserServer

    def log_message(self, *_):
        # The console prints the launch URL. Request paths can contain private identifiers.
        return

    def _send(self, status, body, content_type, headers=(), *, referrer_policy="no-referrer"):
        self.send_response(status)
        self.send_header("Content-Type", f"{content_type}; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", referrer_policy)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; script-src 'self'; style-src 'self'; "
                         "connect-src 'self'; img-src 'self' data:; base-uri 'none'; "
                         "frame-ancestors 'none'; form-action 'self'")
        for key, value in headers:
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status, value):
        self._send(status, json.dumps(value, ensure_ascii=True).encode("ascii"), "application/json")

    def _request_url(self):
        hosts = self.headers.get_all("Host", [])
        google = self.server.google
        host_allowed = hosts == [google.config.host] if google else len(hosts) == 1 and LOOPBACK_HOST.fullmatch(hosts[0])
        if not host_allowed:
            self._json(HTTPStatus.FORBIDDEN, {"message": "Open the UI using the configured browser address."})
            return None
        try:
            url = urlsplit(self.path)
            if url.scheme or url.netloc:
                raise ValueError
        except ValueError:
            self._json(HTTPStatus.BAD_REQUEST, {"message": "Invalid request URL."})
            return None
        if google:
            origins = self.headers.get_all("Origin", [])
            callback = self.command == "GET" and url.path == CALLBACK
            if origins not in ([], [google.config.origin]) or (not callback and "cross-site" in self.headers.get_all("Sec-Fetch-Site", [])):
                self._json(HTTPStatus.FORBIDDEN, {"message": "The browser origin is not permitted."})
                return None
        return url

    def do_GET(self):
        url = self._request_url()
        if url is None:
            return
        google = self.server.google
        if google and self._private_page(google, url):
            return
        if url.path.startswith("/api/"):
            self._api(url)
            return
        if url.path == "/" or url.path in ASSETS:
            file = self.server.static / ("index.html" if url.path == "/" else url.path[1:])
            try:
                body = file.read_bytes()
            except FileNotFoundError:
                pass
            else:
                self._send(HTTPStatus.OK, body, CONTENT_TYPES[file.suffix])
                return
        self._json(HTTPStatus.NOT_FOUND, {"message": "No page matches this URL."})

    def _cookie(self, name):
        headers = self.headers.get_all("Cookie", [])
        if len(headers) != 1:
            return ""
        try:
            cookie = SimpleCookie(headers[0]).get(name)
        except CookieError:
            return ""
        return cookie.value if cookie else ""

    @staticmethod
    def _secure_cookie(name, value, max_age):
        cookie = SimpleCookie()
        cookie[name] = value
        cookie[name].update({"max-age": max_age, "path": "/", "secure": True, "httponly": True, "samesite": "Lax"})
        return "Set-Cookie", cookie[name].OutputString()

    def _private_page(self, google, url):
        if url.path == LOGIN:
            handle, location = google.begin(self._cookie(LOGIN_COOKIE))
            self._send(303, b"", "text/html", [
                ("Location", location), self._secure_cookie(LOGIN_COOKIE, handle, LOGIN_SECONDS),
            ])
        elif url.path == CALLBACK:
            try:
                query = parse_qs(url.query, max_num_fields=12)
                (state,) = query["state"]
                (code,) = query["code"]
                token = google.complete(self._cookie(LOGIN_COOKIE), state, code)
            except UnknownSubject as error:
                self._send(403, f"<p>Account not authorized. Google subject <code>{error.subject}</code></p>".encode(), "text/html")
            except (KeyError, ValueError):
                self._send(400, b"<p>Sign-in failed. <a href='/'>Start again</a>.</p>", "text/html")
            else:
                self._send(200, SIGNED_IN.encode(), "text/html", [
                    self._secure_cookie(SESSION_COOKIE, token, SESSION_SECONDS),
                    self._secure_cookie(LOGIN_COOKIE, "", 0),
                ])
        elif url.path == LOGOUT:
            self._send(200, SIGN_OUT.encode(), "text/html", referrer_policy="same-origin")
        elif url.path == "/" and not google.session(self._cookie(SESSION_COOKIE)):
            self._send(200, SIGN_IN.encode(), "text/html")
        else:
            return False
        return True

    def _api(self, url):
        google = self.server.google
        if google:
            authenticated = google.session(self._cookie(SESSION_COOKIE)) is not None
        else:
            expected = f"Bearer {self.server.token}".encode("ascii")
            provided = self.headers.get("Authorization", "").encode("latin-1")
            authenticated = secrets.compare_digest(provided, expected)
        if not authenticated:
            message = "Open the UI URL and sign in." if google else "Open the session URL printed by erm-web."
            self._json(HTTPStatus.UNAUTHORIZED, {"message": message})
            return
        if url.path == "/api/snapshot":
            self._json(HTTPStatus.OK, {"hosts": [monitor.view for monitor in self.server.monitors.values()]})
            return
        if url.path == "/api/job":
            self._job(url.query)
            return
        self._json(HTTPStatus.NOT_FOUND, {"message": "No inspection endpoint matches this URL."})

    def _job(self, query):
        try:
            parameters = parse_qs(query, max_num_fields=2, strict_parsing=True)
            (label,) = parameters["host"]
            (job_id,) = parameters["id"]
            identifier(job_id, "job ID")
        except (KeyError, ValueError, ResourceError):
            self._json(HTTPStatus.BAD_REQUEST, {"message": "Select a computer and job ID."})
            return
        monitor = self.server.monitors.get(label)
        if monitor is None:
            self._json(HTTPStatus.NOT_FOUND, {"message": "This computer is not configured."})
            return
        try:
            details = monitor.job_details(job_id)
        except ResourceError as error:
            status = HTTPStatus.NOT_FOUND if error.code == "JOB_NOT_FOUND" else HTTPStatus.SERVICE_UNAVAILABLE
            self._json(status, {"code": error.code, "message": str(error)})
        else:
            self._json(HTTPStatus.OK, details)

    def _read_only(self):
        self._json(HTTPStatus.METHOD_NOT_ALLOWED, {"message": "This UI supports read-only inspection."})

    def do_POST(self):
        google = self.server.google
        if not google:
            self._read_only()
            return
        url = self._request_url()
        if url is None:
            return
        if url.path != LOGOUT:
            self._read_only()
            return
        if self.headers.get_all("Origin", []) != [google.config.origin]:
            self._json(HTTPStatus.FORBIDDEN, {"message": "Same-origin logout required."})
            return
        google.logout(self._cookie(SESSION_COOKIE))
        self._send(303, b"", "text/html", [("Location", "/"), self._secure_cookie(SESSION_COOKIE, "", 0)])

    do_PUT = do_PATCH = do_DELETE = _read_only


def _parser():
    parser = argparse.ArgumentParser(description="Serve the read-only Engineering Resource web UI on loopback.")
    parser.add_argument("--socket", type=Path, help="Include a local daemon at this Unix socket.")
    parser.add_argument("--host", action="append", default=[], metavar="[LABEL=]ALIAS",
                        help="Include an enrolled SSH host. Repeat for each host.")
    parser.add_argument("--ssh-profiles", type=Path, help="Existing eng-resource SSH profile JSON file.")
    parser.add_argument("--project", help="Select an authorized project. Defaults to daemon inference.")
    parser.add_argument("--port", type=int, default=8765, help="Loopback port (default 8765).")
    parser.add_argument("--interval", type=int, default=10, help="Seconds between host polls (default 10).")
    parser.add_argument("--google-auth-config", type=Path, help="Optional private Google sign-in JSON file.")
    return parser


def _monitors(args):
    monitors = {}
    if args.socket is not None or not args.host:
        monitors["local"] = Monitor("local", "unix", Client.local(args.socket, project=args.project), args.interval)
    aliases = set()
    for target in args.host:
        label, separator, alias = target.partition("=")
        label = name(label, "computer label")
        if label in monitors:
            raise ValueError(f"Duplicate computer label {label}.")
        alias = alias if separator else label
        if alias in aliases:
            raise ValueError(f"Duplicate SSH alias {alias}.")
        aliases.add(alias)
        client = Client.for_host(alias, args.ssh_profiles, project=args.project)
        monitors[label] = Monitor(label, "ssh", client, args.interval)
    return monitors


def main(argv=None):
    parser = _parser()
    args = parser.parse_args(argv)
    if args.host and not args.ssh_profiles:
        parser.error("--host requires --ssh-profiles")
    if not 0 <= args.port <= 65535:
        parser.error("--port must be from 0 to 65535")
    if not 2 <= args.interval <= 3600:
        parser.error("--interval must be from 2 to 3600 seconds")
    if not (STATIC / "index.html").is_file():
        parser.error("Browser assets are missing. Build the optional frontend as described in docs/web.md.")
    google = None
    try:
        if args.google_auth_config:
            if args.socket or len(args.host) != 1 or not args.project:
                parser.error("Private sign-in requires one approved observer SSH profile and an explicit project.")
            import_module("google.oauth2.id_token")
            import_module("google.auth.transport.requests")
            google = GoogleLogin(GoogleConfig.load(args.google_auth_config, operator_limit=1))
        token = None if google else secrets.token_urlsafe(32)
        monitors = _monitors(args)
        server = BrowserServer(args.port, monitors, token, google=google)
    except ModuleNotFoundError:
        print("erm-web: Install the optional Google sign-in dependencies: pip install 'eng-resource[google-login]'.", file=sys.stderr)
        return 1
    except (ResourceError, OSError, ValueError) as error:
        print(f"erm-web: {error}", file=sys.stderr)
        return 1
    with server:
        for monitor in monitors.values():
            monitor.worker.start()
        url = f"{google.config.origin}/ and sign in." if google else f"http://127.0.0.1:{server.server_port}/#access={token}"
        print(f"Open {url}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            for monitor in monitors.values():
                monitor.stopped.set()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
