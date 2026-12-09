"""
Smoke tests verifying app entrypoint import, blueprint registration,
template/static wiring, and core routes after repository restructure.
"""

import unittest

from app import app, create_app


class TestAppSmoke(unittest.TestCase):
    def setUp(self):
        self.app = create_app()
        self.app.config["TESTING"] = True
        self.client = self.app.test_client()

    def test_root_app_importable_and_blueprints_registered(self):
        expected_blueprints = {
            "auth",
            "listings",
            "rentals",
            "payments",
            "dashboard",
            "mechanics",
            "notifications",
            "whatsapp",
            "recoverai",
        }
        self.assertIsNotNone(app)
        self.assertTrue(expected_blueprints.issubset(set(self.app.blueprints.keys())))

    def test_health_endpoint(self):
        res = self.client.get("/health")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.get_json(), {"status": "ok"})

    def test_home_page_renders(self):
        res = self.client.get("/")
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"AgroRent", res.data)

    def test_signin_page_renders(self):
        res = self.client.get("/signin")
        self.assertEqual(res.status_code, 200)

    def test_browse_pages_accessible(self):
        # Public browse page: mechanics directory
        mech_res = self.client.get("/mechanics")
        self.assertEqual(mech_res.status_code, 200)

        # Authenticated equipment browse page: /renting
        anon_res = self.client.get("/renting")
        self.assertEqual(anon_res.status_code, 302)

        with self.client.session_transaction() as sess:
            sess["user_id"] = 1
            sess["user_name"] = "Test Farmer"
            sess["user_email"] = "farmer@test.local"

        rent_res = self.client.get("/renting")
        self.assertEqual(rent_res.status_code, 200)


if __name__ == "__main__":
    unittest.main()
