"""Google authorization-code sign-in for the optional private browser origin."""

import hashlib
import json
import os
import re
import secrets
import stat
import threading
import time
from base64 import urlsafe_b64encode
from dataclasses import dataclass, field
from functools import partial
from urllib.parse import urlencode, urlsplit

CALLBACK = "/auth/google/callback"
LOGIN = "/auth/google"
LOGOUT = "/auth/logout"
LOGIN_COOKIE = "__Host-google-flow"
SESSION_COOKIE = "__Host-browser-session"
LOGIN_SECONDS = 300
SESSION_SECONDS = 3600
MAX_ENTRIES = 128
SUBJECT = re.compile(r"[A-Za-z0-9_-]{1,255}")
RANDOM_TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
DNS_NAME = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?")
SIGN_IN = """<!doctype html><meta charset="utf-8"><title>Sign in</title>
<h1>Sign in</h1><p><a href="/auth/google">Continue with Google</a></p>"""
SIGN_OUT = """<!doctype html><meta charset="utf-8"><title>Sign out</title>
<h1>Sign out</h1><form action="/auth/logout" method="post"><button>Sign out</button></form>"""
SIGNED_IN = """<!doctype html><meta charset="utf-8"><title>Signed in</title>
<h1>Signed in</h1><p><a href="/">Open the application</a></p>"""


class LoginError(ValueError):
    """Login failed before an application session could be issued."""


class UnknownSubject(LoginError):
    def __init__(self, subject):
        super().__init__("This Google account has no application access.")
        self.subject = subject


@dataclass(frozen=True)
class GoogleConfig:
    origin: str
    client_id: str
    client_secret: str = field(repr=False)
    allowed_subjects: frozenset[str]

    @property
    def host(self):
        return urlsplit(self.origin).netloc

    @classmethod
    def load(cls, path, *, operator_limit):
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077:
                    raise ValueError
                raw = stream.read(16385)
            if len(raw) > 16384:
                raise ValueError
            data = json.loads(raw)
            if not isinstance(data, dict) or set(data) != {
                "origin", "client_id", "client_secret", "allowed_subjects",
            }:
                raise ValueError
            origin, client_id, secret, subjects = (
                data["origin"], data["client_id"], data["client_secret"], data["allowed_subjects"],
            )
            if not all(isinstance(value, str) for value in (origin, client_id, secret)):
                raise ValueError
            host = urlsplit(origin).netloc
            if origin != "https://" + host or len(host) > 253 or not DNS_NAME.fullmatch(host):
                raise ValueError
            if not re.fullmatch(r"[A-Za-z0-9_-]+\.apps\.googleusercontent\.com", client_id):
                raise ValueError
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,512}", secret):
                raise ValueError
            if (not isinstance(subjects, list) or len(subjects) > operator_limit
                    or any(not isinstance(subject, str) or not SUBJECT.fullmatch(subject) for subject in subjects)
                    or len(set(subjects)) != len(subjects)):
                raise ValueError
        except (OSError, TypeError, ValueError):
            raise ValueError("Use a private Google sign-in JSON file with an exact HTTPS DNS origin and named subjects.") from None
        return cls(origin, client_id, secret, frozenset(subjects))


@dataclass(frozen=True)
class BrowserSession:
    subject: str
    csrf: str
    expires_at: float


@dataclass(frozen=True)
class LoginAttempt:
    state: str
    nonce: str
    verifier: str
    expires_at: float


class GoogleLogin:
    def __init__(self, config):
        self.config = config
        self.redirect = config.origin + CALLBACK
        self._attempts: dict[str, LoginAttempt] = {}
        self._sessions: dict[str, BrowserSession] = {}
        self._lock = threading.Lock()

    def begin(self, previous):
        handle = secrets.token_urlsafe(32)
        attempt = LoginAttempt(
            secrets.token_urlsafe(32), secrets.token_urlsafe(32),
            secrets.token_urlsafe(32), time.monotonic() + LOGIN_SECONDS,
        )
        with self._lock:
            self._attempts.pop(previous, None)
            self._store(self._attempts, handle, attempt)
        digest = hashlib.sha256(attempt.verifier.encode("ascii")).digest()
        query = urlencode({
            "client_id": self.config.client_id, "redirect_uri": self.redirect, "response_type": "code",
            "scope": "openid email", "state": attempt.state, "nonce": attempt.nonce,
            "code_challenge": urlsafe_b64encode(digest).decode("ascii").rstrip("="),
            "code_challenge_method": "S256",
        })
        return handle, "https://accounts.google.com/o/oauth2/v2/auth?" + query

    def complete(self, handle, state, code):
        if not (RANDOM_TOKEN.fullmatch(handle) and RANDOM_TOKEN.fullmatch(state) and 0 < len(code) <= 2048):
            raise LoginError("Invalid or expired sign-in attempt.")
        with self._lock:
            attempt = self._attempts.get(handle)
            if attempt is None or attempt.expires_at <= time.monotonic() or not secrets.compare_digest(state, attempt.state):
                raise LoginError("Invalid or expired sign-in attempt.")
            del self._attempts[handle]
        claims = self._exchange(code, attempt.verifier)
        subject = claims.get("sub")
        if (claims.get("aud") != self.config.client_id
                or claims.get("azp", self.config.client_id) != self.config.client_id
                or claims.get("nonce") != attempt.nonce
                or not isinstance(subject, str) or not SUBJECT.fullmatch(subject)):
            raise LoginError("Google returned an invalid account assertion.")
        if subject not in self.config.allowed_subjects:
            raise UnknownSubject(subject)
        token = secrets.token_urlsafe(32)
        session = BrowserSession(subject, secrets.token_urlsafe(32), time.monotonic() + SESSION_SECONDS)
        with self._lock:
            self._store(self._sessions, token, session)
        return token

    def session(self, token):
        with self._lock:
            session = self._sessions.get(token)
            if session and session.expires_at > time.monotonic() and session.subject in self.config.allowed_subjects:
                return session
            self._sessions.pop(token, None)
            return None

    def logout(self, token):
        with self._lock:
            self._sessions.pop(token, None)

    @staticmethod
    def _store(entries, key, value):
        now = time.monotonic()
        for expired in [name for name, item in entries.items() if item.expires_at <= now]:
            del entries[expired]
        if len(entries) >= MAX_ENTRIES:
            del entries[next(iter(entries))]
        entries[key] = value

    def _exchange(self, code, verifier):
        import requests
        from google.auth.exceptions import GoogleAuthError
        from google.auth.transport.requests import Request
        from google.oauth2.id_token import verify_oauth2_token

        try:
            with requests.Session() as browser:
                browser.trust_env = False
                response = browser.post("https://oauth2.googleapis.com/token", data={
                    "code": code, "code_verifier": verifier, "client_id": self.config.client_id,
                    "client_secret": self.config.client_secret, "redirect_uri": self.redirect,
                    "grant_type": "authorization_code",
                }, timeout=(3, 5), allow_redirects=False)
                if response.status_code != 200:
                    raise ValueError
                token = response.json()["id_token"]
                if not isinstance(token, str) or len(token) > 16384:
                    raise ValueError
                request = partial(Request(session=browser), timeout=5, allow_redirects=False)
                return verify_oauth2_token(token, request, audience=self.config.client_id)
        except (GoogleAuthError, KeyError, TypeError, ValueError, requests.RequestException):
            raise LoginError("Google sign-in failed. Start a new sign-in attempt.") from None
