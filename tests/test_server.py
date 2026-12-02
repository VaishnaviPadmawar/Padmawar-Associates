import http.cookiejar
import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

os.environ.setdefault("ADMIN_PASSWORD", "test-only-password")
import server


class WebsiteIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp_dir = tempfile.TemporaryDirectory()
        server.DATA_DIR = Path(cls.temp_dir.name)
        server.DATABASE = Path(cls.temp_dir.name) / "test.sqlite3"
        server.ADMIN_PASSWORD = "test-only-password"
        server.initialize_database()
        cls.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.WebsiteHandler)
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.base_url = f"http://127.0.0.1:{cls.httpd.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join()
        cls.temp_dir.cleanup()

    def setUp(self):
        with server.database_connection() as connection:
            connection.execute("DELETE FROM enquiries")
            connection.execute("DELETE FROM admin_sessions")
        with server.RATE_LIMIT_LOCK:
            server.RATE_LIMIT_BUCKETS.clear()
        self.cookie_jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.cookie_jar))

    def request(self, path, method="GET", payload=None, origin=None):
        body = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {}
        if payload is not None:
            headers["Content-Type"] = "application/json"
        if origin:
            headers["Origin"] = origin
        request = urllib.request.Request(
            self.base_url + path,
            data=body,
            headers=headers,
            method=method,
        )
        try:
            response = self.opener.open(request)
        except urllib.error.HTTPError as error:
            response = error
        return response.status, response.headers, response.read()

    def json_request(self, path, method="GET", payload=None, origin=None):
        status, headers, body = self.request(path, method, payload, origin)
        return status, headers, json.loads(body) if body else {}

    def valid_lead(self, **overrides):
        return {
            "name": "Alex Example",
            "email": "alex@example.com",
            "message": "Planning a home in Degloor.",
            **overrides,
        }

    def sign_in(self):
        status, headers, payload = self.json_request(
            "/api/admin/login",
            "POST",
            {"password": "test-only-password"},
            self.base_url,
        )
        self.assertEqual(status, 200)
        self.assertIn("HttpOnly", headers.get("Set-Cookie", ""))
        self.assertIn("SameSite=Strict", headers.get("Set-Cookie", ""))
        return payload

    def test_site_and_admin_pages_are_served(self):
        status, headers, body = self.request("/")
        self.assertEqual(status, 200)
        self.assertIn(b"Padmawar Associates", body)
        self.assertEqual(headers.get("X-Content-Type-Options"), "nosniff")
        self.assertIn("frame-src https://www.google.com/maps/", headers.get("Content-Security-Policy", ""))
        self.assertIn(b"near+Biradar+Gas+Agency", body)
        self.assertIn(b"output=embed", body)

        status, _, body = self.request("/admin")
        self.assertEqual(status, 200)
        self.assertIn(b"Enquiry dashboard", body)
        self.assertEqual(self.request("/server.py")[0], 404)

    def test_enquiry_is_validated_and_persisted(self):
        status, _, payload = self.json_request("/api/leads", "POST", self.valid_lead())
        self.assertEqual(status, 201)
        self.assertEqual(len(payload["id"]), 32)

        with server.database_connection() as connection:
            row = connection.execute(
                "SELECT name, email, message, status FROM enquiries WHERE id = ?",
                (payload["id"],),
            ).fetchone()
        self.assertEqual(tuple(row), ("Alex Example", "alex@example.com", "Planning a home in Degloor.", "new"))

        status, _, payload = self.json_request(
            "/api/leads",
            "POST",
            self.valid_lead(email="not-an-email"),
        )
        self.assertEqual(status, 400)
        self.assertIn("email", payload["error"])

    def test_admin_authentication_status_update_export_and_logout(self):
        status, _, payload = self.json_request("/api/admin/leads")
        self.assertEqual(status, 401)
        self.assertIn("sign in", payload["error"])

        self.json_request("/api/leads", "POST", self.valid_lead())
        self.sign_in()
        status, _, payload = self.json_request("/api/admin/leads")
        self.assertEqual(status, 200)
        self.assertEqual(len(payload["leads"]), 1)
        lead_id = payload["leads"][0]["id"]

        status, _, payload = self.json_request(
            f"/api/admin/leads/{lead_id}",
            "PATCH",
            {"status": "contacted"},
            self.base_url,
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["status"], "contacted")

        status, headers, body = self.request("/api/admin/export.csv")
        self.assertEqual(status, 200)
        self.assertIn("text/csv", headers.get("Content-Type", ""))
        self.assertIn(b"Alex Example", body)

        status, _, _ = self.json_request(
            "/api/admin/logout",
            "POST",
            {},
            self.base_url,
        )
        self.assertEqual(status, 200)
        self.assertEqual(self.json_request("/api/admin/leads")[0], 401)

    def test_admin_login_rejects_cross_origin_and_wrong_password(self):
        status, _, payload = self.json_request("/api/admin/session")
        self.assertEqual(status, 200)
        self.assertFalse(payload["authenticated"])

        status, _, _ = self.json_request(
            "/api/admin/login",
            "POST",
            {"password": "test-only-password"},
            "https://attacker.example",
        )
        self.assertEqual(status, 403)
        status, _, payload = self.json_request(
            "/api/admin/login",
            "POST",
            {"password": "incorrect"},
            self.base_url,
        )
        self.assertEqual(status, 401)
        self.assertIn("Incorrect", payload["error"])

    def test_csv_export_escapes_formula_like_user_content(self):
        self.json_request(
            "/api/leads",
            "POST",
            self.valid_lead(message='=HYPERLINK("https://example.invalid")'),
        )
        self.sign_in()
        status, _, body = self.request("/api/admin/export.csv")
        self.assertEqual(status, 200)
        self.assertIn(b"'=HYPERLINK", body)

    def test_public_submission_rate_limit(self):
        for attempt in range(5):
            status, _, _ = self.json_request(
                "/api/leads",
                "POST",
                self.valid_lead(name=f"Visitor {attempt}"),
            )
            self.assertEqual(status, 201)
        status, _, payload = self.json_request("/api/leads", "POST", self.valid_lead())
        self.assertEqual(status, 429)
        self.assertIn("wait", payload["error"])


if __name__ == "__main__":
    unittest.main()
