"""Exercise private observer sign-in with synthetic targets and claims."""

import http.client
import io
import json
import os
import tempfile
import threading
import unittest
from contextlib import redirect_stderr
from http.cookies import SimpleCookie
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from eng_resource.web.google_login import CALLBACK, LOGIN, LOGOUT, SESSION_COOKIE, GoogleConfig, GoogleLogin
from eng_resource.web.server import BrowserServer, main

ORIGIN = "https://resources.example.net"
HOST = "resources.example.net"
CLIENT = "synthetic.apps.googleusercontent.com"


class PrivateBrowserTest(unittest.TestCase):
    def test_pilot_cli_rejects_a_second_subject_before_opening_observer_profile(self):
        try:
            import google.oauth2.id_token
        except ModuleNotFoundError:
            self.skipTest("Install the optional Google login dependencies")
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            (directory / "index.html").touch()
            config = directory / "login.json"
            config.write_text(json.dumps({
                "origin": ORIGIN, "client_id": CLIENT,
                "client_secret": "fixture", "allowed_subjects": ["alice", "bob"],
            }))
            config.chmod(0o600)
            with patch("eng_resource.web.server.STATIC", directory), redirect_stderr(io.StringIO()) as errors:
                status = main([
                    "--host", "observer", "--ssh-profiles", "no-profile.json",
                    "--project", "sample", "--google-auth-config", str(config),
                ])
            self.assertEqual(status, 1)
            self.assertIn("named subjects", errors.getvalue())

    def test_authorized_viewers_and_read_only_boundary(self):
        google = GoogleLogin(GoogleConfig(ORIGIN, CLIENT, "fixture", frozenset({"alice", "bob"})))
        with BrowserServer(0, {}, None, google=google) as server:
            worker = threading.Thread(target=server.serve_forever)
            worker.start()
            try:
                self.exercise_private_server(server.server_port, google)
            finally:
                server.shutdown()
                worker.join()

    @unittest.skipUnless(os.environ.get("ERM_WEB_BROWSER") == "1", "Enable the optional Chromium test with ERM_WEB_BROWSER=1")
    def test_private_chromium_logout_revokes_the_existing_session(self):
        from playwright.sync_api import sync_playwright

        google = GoogleLogin(GoogleConfig(ORIGIN, CLIENT, "fixture", frozenset({"alice"})))
        handle, url = google.begin("")
        parameters = parse_qs(urlsplit(url).query)
        google._exchange = Mock(return_value={"aud": CLIENT, "nonce": parameters["nonce"][0], "sub": "alice"})
        token = google.complete(handle, parameters["state"][0], "fixture")
        with BrowserServer(0, {}, None, google=google) as server, sync_playwright() as playwright:
            worker = threading.Thread(target=server.serve_forever)
            worker.start()
            try:
                chromium = playwright.chromium.launch()
                context = chromium.new_context()
                context.add_cookies([{"url": ORIGIN + "/", "name": SESSION_COOKIE, "value": token, "secure": True, "httpOnly": True}])

                def relay(route):
                    request = route.request
                    if not request.url.startswith(ORIGIN + "/"):
                        route.abort()
                        return
                    connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
                    try:
                        headers = {**request.all_headers(), "host": HOST}
                        url = urlsplit(request.url)
                        connection.request(request.method, url.path, body=request.post_data_buffer, headers=headers)
                        response = connection.getresponse()
                        route.fulfill(status=response.status, headers=dict(response.getheaders()), body=response.read())
                    finally:
                        connection.close()

                context.route("**/*", relay)
                page = context.new_page()
                page.goto(ORIGIN + LOGOUT)
                with page.expect_response(lambda response: response.request.method == "POST") as result:
                    page.get_by_role("button", name="Sign out").click()
                self.assertEqual(result.value.status, 303)
                self.assertIsNone(google.session(token))
                connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
                try:
                    connection.request("GET", "/api/snapshot", headers={"Host": HOST, "Cookie": f"{SESSION_COOKIE}={token}"})
                    self.assertEqual(connection.getresponse().status, 401)
                finally:
                    connection.close()
                chromium.close()
            finally:
                server.shutdown()
                worker.join()

    def exercise_private_server(self, port, google):
        cookies = SimpleCookie()

        def request(path, method="GET", headers=None, use_cookies=True):
            request_headers = {"Host": HOST}
            if cookies and use_cookies:
                request_headers["Cookie"] = "; ".join(f"{name}={morsel.value}" for name, morsel in cookies.items())
            request_headers.update(headers or {})
            connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            try:
                connection.request(method, path, headers=request_headers)
                response = connection.getresponse()
                response_headers = response.getheaders()
                for header, value in response_headers:
                    if header.lower() == "set-cookie":
                        cookies.load(value)
                return response.status, response_headers, response.read()
            finally:
                connection.close()

        self.assertIn(b"Continue with Google", request("/")[2])
        self.assertEqual(request("/", headers={"Host": "127.0.0.1", "X-Forwarded-Host": HOST})[0], 403)
        self.assertEqual(request("/api/snapshot", headers={"Tailscale-User-Login": "alice"})[0], 401)

        for subject in ("outsider", "alice", "bob"):
            status, headers, _ = request(LOGIN)
            self.assertEqual(status, 303)
            login = parse_qs(urlsplit(dict(headers)["Location"]).query)
            self.assertEqual(login["redirect_uri"], [ORIGIN + CALLBACK])
            google._exchange = Mock(return_value={"aud": CLIENT, "nonce": login["nonce"][0], "sub": subject})
            callback = CALLBACK + "?code=fixture&state=" + login["state"][0]
            self.assertEqual(request(callback, use_cookies=False)[0], 400)
            google._exchange.assert_not_called()
            status, headers, _ = request(callback, headers={"Sec-Fetch-Site": "cross-site"})
            if subject == "outsider":
                self.assertEqual(status, 403)
                self.assertEqual(request("/api/snapshot")[0], 401)
                continue
            self.assertEqual(status, 200)
            self.assertTrue(any("Secure" in value and "HttpOnly" in value and "SameSite=Lax" in value
                                for key, value in headers if key == "Set-Cookie" and value.startswith(SESSION_COOKIE)))
            token = cookies[SESSION_COOKIE].value
            self.assertEqual(google.session(token).subject, subject)
            self.assertEqual(request(callback)[0], 400)
            self.assertEqual(request("/api/snapshot")[0], 200)
            self.assertEqual(request("/api/job?host=other&id=00000000-0000-4000-8000-000000000001")[0], 404)
            self.assertEqual(request("/api/submit", "POST", headers={"Origin": ORIGIN})[0], 405)
            self.assertEqual(request("/api/snapshot", headers={"Origin": "https://other.example.net"})[0], 403)
            self.assertEqual(request(LOGOUT, "POST")[0], 403)
            self.assertEqual(request(LOGOUT, "POST", headers={"Origin": ORIGIN})[0], 303)
            self.assertIsNone(google.session(token))
            self.assertEqual(request("/api/snapshot")[0], 401)


if __name__ == "__main__":
    unittest.main()
