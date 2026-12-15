"""Verify Google sign-in configuration and token state without external calls."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from eng_resource.web import google_login
from eng_resource.web.google_login import GoogleConfig, GoogleLogin, LoginError

CLIENT = "fixture.apps.googleusercontent.com"
ORIGIN = "https://browser.example.net"
SUBJECT = "operator"


class GoogleLoginTest(unittest.TestCase):
    def test_private_file_and_exact_origin(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "login.json"
            data = {"origin": ORIGIN, "client_id": CLIENT, "client_secret": "synthetic", "allowed_subjects": [SUBJECT]}
            path.write_text(json.dumps(data))
            path.chmod(0o644)
            with self.assertRaises(ValueError):
                GoogleConfig.load(path, operator_limit=1)
            path.chmod(0o600)
            config = GoogleConfig.load(path, operator_limit=1)
            self.assertEqual(config.allowed_subjects, frozenset({SUBJECT}))
            self.assertNotIn("synthetic", repr(config))
            for invalid in (
                {**data, "origin": ORIGIN + "/"},
                {**data, "origin": ORIGIN + "?"},
                {**data, "origin": "https://browser.example.net@other.example.net"},
                {**data, "allowed_subjects": [SUBJECT, "other-user"]},
            ):
                path.write_text(json.dumps(invalid))
                with self.assertRaises(ValueError):
                    GoogleConfig.load(path, operator_limit=1)
            alias = path.with_name("alias")
            alias.symlink_to(path)
            with self.assertRaises(ValueError):
                GoogleConfig.load(alias, operator_limit=1)

    def test_wrong_nonce_audience_replay_and_expiry(self):
        login = GoogleLogin(GoogleConfig(ORIGIN, CLIENT, "synthetic", frozenset({SUBJECT})))
        with patch.object(google_login.time, "monotonic", return_value=42) as clock:
            for changes in {"aud": "foreign"}, {"nonce": "wrong"}, {"azp": "another-client"}, {}:
                handle, url = login.begin("")
                parameters = parse_qs(urlsplit(url).query)
                claims = {"aud": CLIENT, "nonce": parameters["nonce"][0], "sub": SUBJECT}
                login._exchange = Mock(return_value={**claims, **changes})
                state = parameters["state"][0]
                if changes:
                    with self.assertRaises(LoginError):
                        login.complete(handle, state, "synthetic")
                    with self.assertRaises(LoginError):
                        login.complete(handle, state, "synthetic")
                    login._exchange.assert_called_once()
                else:
                    token = login.complete(handle, state, "synthetic")
                    self.assertEqual(login.session(token).subject, SUBJECT)
                    clock.return_value += google_login.SESSION_SECONDS
                    self.assertIsNone(login.session(token))
            handle, url = login.begin("")
            state = parse_qs(urlsplit(url).query)["state"][0]
            clock.return_value += google_login.LOGIN_SECONDS
            login._exchange.reset_mock()
            with self.assertRaises(LoginError):
                login.complete(handle, state, "synthetic")
            login._exchange.assert_not_called()


if __name__ == "__main__":
    unittest.main()
