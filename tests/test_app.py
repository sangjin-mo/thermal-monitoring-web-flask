import tempfile
import unittest
from pathlib import Path

from app import create_app, get_db


class ThermalMonitoringSystemTestCase(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.app = create_app(
            {
                "TESTING": True,
                "SECRET_KEY": "test-key",
                "DATABASE": str(Path(self.temp_dir.name) / "test.db"),
                "ADMIN_PASSWORD": "test-password",
            }
        )
        self.client = self.app.test_client()

    def tearDown(self):
        self.temp_dir.cleanup()

    def login(self, username="admin", password="test-password"):
        self.client.get("/login")
        with self.client.session_transaction() as session:
            token = session["csrf_token"]
        return self.client.post(
            "/login",
            data={"username": username, "password": password, "csrf_token": token},
            follow_redirects=True,
        )

    def test_login_page_does_not_expose_account_information(self):
        response = self.client.get("/login")
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(b"test-accounts", response.data)
        self.assertNotIn(b"test-password", response.data)

    def test_only_one_admin_account_exists(self):
        with self.app.app_context():
            users = get_db().execute("SELECT username, role FROM users").fetchall()
            self.assertEqual(len(users), 1)
            self.assertEqual(users[0]["username"], "admin")
            self.assertEqual(users[0]["role"], "admin")

    def test_admin_can_open_dashboard_and_snapshot(self):
        response = self.login()
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Thermal Monitoring System", response.data)
        snapshot = self.client.get("/api/snapshot")
        payload = snapshot.get_json()
        self.assertEqual(snapshot.status_code, 200)
        self.assertEqual(payload["system"]["camera"], "FLIR A50 Bi-spectrum")
        self.assertEqual(payload["system"]["capture_interval_seconds"], 10)
        self.assertIn("p95_temperature", payload["cameras"][0])
        self.assertEqual(set(payload["counts"]), {"normal", "warning", "critical"})

    def test_system_information_page_is_admin_only(self):
        self.assertEqual(self.client.get("/system").status_code, 302)
        self.login()
        response = self.client.get("/system")
        self.assertIn(b"FLIR A50 Bi-spectrum", response.data)
        self.assertIn(b"Temperature Matrix", response.data)

    def test_unknown_account_and_invalid_password_are_rejected(self):
        response = self.login("member", "test-password")
        self.assertIn("아이디 또는 비밀번호".encode(), response.data)
        response = self.login("admin", "wrong-password")
        self.assertIn("아이디 또는 비밀번호".encode(), response.data)


if __name__ == "__main__":
    unittest.main()
