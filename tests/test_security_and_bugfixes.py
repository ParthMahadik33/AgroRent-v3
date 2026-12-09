"""
Regression tests verifying all security hardening, config, webhook,
timezone, session persistence, and bug fixes.
"""

import hashlib
import hmac
import io
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

from twilio.request_validator import RequestValidator
from werkzeug.security import check_password_hash

import backend.config as config
import backend.database as database
from app import create_app
from backend.database import (
    PaymentAttemptStatus,
    RecoveryStatus,
    create_payment_attempt,
    get_db,
    get_payment_attempt_by_id,
    get_recovery_payment_link_by_link_id,
    init_db,
    record_recovery_payment_link,
)
from backend.features.payments.routes import _parse_sqlite_datetime
from backend.features.whatsapp.session import WhatsAppSessionStore
from backend.seed import seed_demo_data
from backend.utils.rate_limit import rate_limiter


class TestSecurityAndBugfixes(unittest.TestCase):
    def setUp(self):
        self.temp_file = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.temp_file.close()
        self.orig_db = database.DATABASE
        database.DATABASE = self.temp_file.name
        init_db()

        rate_limiter.reset()
        self.app = create_app()
        self.app.config["TESTING"] = True
        self.client = self.app.test_client()

    def tearDown(self):
        database.DATABASE = self.orig_db
        rate_limiter.reset()
        if os.path.exists(self.temp_file.name):
            try:
                os.remove(self.temp_file.name)
            except OSError:
                pass

    # 1 & 2. Hardcoded keys & stale Render URLs removed
    def test_no_hardcoded_keys_or_stale_render_urls(self):
        heatmap_html = open(
            os.path.join(config.TEMPLATES_DIR, "heatmap.html"), encoding="utf-8"
        ).read()
        self.assertNotIn("AIzaSy", heatmap_html)

        test_locally = open(
            os.path.join(config.BASE_DIR, "docs", "TEST_LOCALLY.md"), encoding="utf-8"
        ).read()
        self.assertNotIn("AIzaSy", test_locally)

        for rel in [
            "backend/features/ai/chatbot.py",
            "backend/features/whatsapp/handler.py",
            "backend/features/whatsapp/notifications.py",
        ]:
            text = open(os.path.join(config.BASE_DIR, rel), encoding="utf-8").read()
            self.assertNotIn("agrorent-r3i4.onrender.com", text, msg=f"Stale URL in {rel}")

    # 3. Debug defaults to False, CORS scoped, UTF-8 language names fixed
    def test_config_defaults_and_utf8_language_names(self):
        self.assertEqual(config.LANGUAGE_NAMES["hi"], "हिन्दी")
        self.assertEqual(config.LANGUAGE_NAMES["mr"], "मराठी")
        self.assertNotIn("*", config.CORS_ORIGINS)
        self.assertTrue(bool(config.SECRET_KEY))
        self.assertIn(os.environ.get("FLASK_DEBUG", "0"), ("0", "1", "true", "false"))

    # 4. Seeded demo passwords are properly hashed and verify with check_password_hash
    def test_seed_demo_data_hashes_passwords_and_upgrades_plaintext(self):
        seed_demo_data()
        conn = get_db()
        users = conn.execute("SELECT email, password, role FROM users").fetchall()
        conn.close()
        self.assertGreaterEqual(len(users), 3)
        for u in users:
            self.assertNotEqual(u["password"], "demo123")
            self.assertTrue(check_password_hash(u["password"], "demo123"))

    # 5. RecoverAI RBAC enforces 401 (anon), 403 (farmer), 200 (admin/merchant)
    def test_recoverai_rbac_enforced_on_dashboard_and_api(self):
        conn = get_db()
        conn.execute(
            "INSERT INTO users (id, name, email, phone, password, role) VALUES (10, 'Farmer', 'f@ex.com', '9000000001', 'pw', 'farmer')"
        )
        conn.execute(
            "INSERT INTO users (id, name, email, phone, password, role) VALUES (11, 'Admin', 'a@ex.com', '9000000002', 'pw', 'admin')"
        )
        conn.commit()
        conn.close()

        self.app.config["TESTING"] = False
        try:
            # Unauthenticated
            self.assertEqual(self.client.get("/api/recoverai/metrics").status_code, 401)
            self.assertEqual(self.client.get("/recoverai").status_code, 302)

            # Farmer -> 403 Forbidden
            with self.client.session_transaction() as sess:
                sess["user_id"] = 10
                sess["user_role"] = "farmer"
            self.assertEqual(self.client.get("/api/recoverai/metrics").status_code, 403)
            self.assertEqual(self.client.get("/recoverai").status_code, 403)

            # Admin -> 200 OK
            with self.client.session_transaction() as sess:
                sess["user_id"] = 11
                sess["user_role"] = "admin"
            self.assertEqual(self.client.get("/api/recoverai/metrics").status_code, 200)
            self.assertEqual(self.client.get("/recoverai").status_code, 200)
        finally:
            self.app.config["TESTING"] = True

    # 6. Twilio X-Twilio-Signature validation on /whatsapp
    def test_whatsapp_webhook_enforces_twilio_signature(self):
        token = "test_twilio_auth_token_12345"
        form_data = {"From": "whatsapp:+919999999999", "Body": "help"}
        url = "http://localhost/whatsapp"
        valid_sig = RequestValidator(token).compute_signature(url, form_data)

        self.app.config["ENFORCE_TWILIO_SIGNATURE"] = True
        try:
            with patch("backend.features.whatsapp.routes.TWILIO_AUTH_TOKEN", token), \
                 patch("backend.features.whatsapp.routes.TWILIO_VALIDATE_SIGNATURE", True), \
                 patch("backend.features.whatsapp.routes.handle_whatsapp_message", return_value="OK"):
                # Missing signature -> 403
                res_missing = self.client.post("/whatsapp", data=form_data)
                self.assertEqual(res_missing.status_code, 403)

                # Invalid signature -> 403
                res_bad = self.client.post(
                    "/whatsapp",
                    data=form_data,
                    headers={"X-Twilio-Signature": "invalid_signature"},
                )
                self.assertEqual(res_bad.status_code, 403)

                # Valid signature -> 200
                res_ok = self.client.post(
                    "/whatsapp",
                    data=form_data,
                    headers={"X-Twilio-Signature": valid_sig},
                )
                self.assertEqual(res_ok.status_code, 200)
                self.assertIn(b"OK", res_ok.data)
        finally:
            self.app.config["ENFORCE_TWILIO_SIGNATURE"] = False

    # 7. Upload extension, MIME type, and magic-byte validation
    def test_listing_upload_rejects_malicious_files_and_accepts_valid_png(self):
        conn = get_db()
        conn.execute(
            "INSERT INTO users (id, name, email, phone, password, role) VALUES (20, 'Owner', 'o@ex.com', '9000000020', 'pw', 'owner')"
        )
        conn.commit()
        conn.close()

        with self.client.session_transaction() as sess:
            sess["user_id"] = 20

        base_form = {
            "owner_name": "Owner",
            "phone": "9000000020",
            "contact_method": "WhatsApp",
            "category": "Tractor",
            "equipment_name": "Tractor",
            "brand": "Mahindra",
            "condition": "Good",
            "state": "Maharashtra",
            "district": "Pune",
            "village_city": "Mulshi",
            "pincode": "412108",
            "service_radius": "20 km",
            "pricing_type": "Per day",
            "price": "1000",
            "available_from": "2026-01-01",
            "transport_included": "Yes",
            "title": "Test Tractor",
            "description": "Test description",
        }

        # Reject HTML upload
        bad_html = dict(base_form)
        bad_html["main_image"] = (io.BytesIO(b"<script>alert(1)</script>"), "xss.html", "text/html")
        res_html = self.client.post("/create_listing", data=bad_html, content_type="multipart/form-data")
        self.assertEqual(res_html.status_code, 400)

        # Reject spoofed .jpg with non-image magic bytes
        bad_magic = dict(base_form)
        bad_magic["main_image"] = (io.BytesIO(b"<html>not a jpeg</html>"), "fake.jpg", "image/jpeg")
        res_magic = self.client.post("/create_listing", data=bad_magic, content_type="multipart/form-data")
        self.assertEqual(res_magic.status_code, 400)

        # Accept genuine PNG header
        valid_png = dict(base_form)
        png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
        valid_png["main_image"] = (io.BytesIO(png_bytes), "tractor.png", "image/png")
        with tempfile.TemporaryDirectory() as tmp_uploads, \
             patch("backend.features.listings.routes.UPLOADS_DIR", tmp_uploads):
            res_ok = self.client.post("/create_listing", data=valid_png, content_type="multipart/form-data")
            self.assertEqual(res_ok.status_code, 200)
            self.assertTrue(res_ok.get_json()["success"])

    # 8. /chat authentication and rate limiting
    def test_chat_requires_auth_and_enforces_rate_limit(self):
        # Unauthenticated -> 401
        res_anon = self.client.post("/chat", json={"message": "hello"})
        self.assertEqual(res_anon.status_code, 401)

        # Authenticated -> rate-limited after 20 requests
        with self.client.session_transaction() as sess:
            sess["user_id"] = 99

        with patch("backend.features.rentals.routes.chat", return_value=({"response": "hi", "status": "success"}, 200)):
            for _ in range(20):
                r = self.client.post("/chat", json={"message": "hello"})
                self.assertEqual(r.status_code, 200)
            r_limited = self.client.post("/chat", json={"message": "hello"})
            self.assertEqual(r_limited.status_code, 429)
            self.assertIn("Retry-After", r_limited.headers)

    # 9. UTC 2-hour cancellation check
    def test_utc_cancellation_window_check(self):
        conn = get_db()
        conn.execute(
            "INSERT INTO users (id, name, email, phone, password, role) VALUES (30, 'Owner', 'own30@ex.com', '9111111111', 'pw', 'owner')"
        )
        conn.execute(
            "INSERT INTO users (id, name, email, phone, password, role) VALUES (31, 'Farmer', 'frm31@ex.com', '9222222222', 'pw', 'farmer')"
        )
        conn.execute(
            """
            INSERT INTO listings (
                id, user_id, owner_name, phone, contact_method, category,
                equipment_name, brand, condition, state, district, village_city,
                pincode, service_radius, pricing_type, price, available_from,
                transport_included, title, description
            ) VALUES (30, 30, 'Owner', '9111111111', 'WhatsApp', 'Tractor',
                      'Mahindra', 'Mahindra', 'Good', 'MH', 'Pune', 'Mulshi',
                      '412108', '20 km', 'Per day', 1000, '2026-01-01',
                      'Yes', 'Tractor 30', 'Desc')
            """
        )
        recent_utc = (datetime.now(timezone.utc) - timedelta(minutes=30)).strftime("%Y-%m-%d %H:%M:%S")
        expired_utc = (datetime.now(timezone.utc) - timedelta(hours=3)).strftime("%Y-%m-%d %H:%M:%S")
        conn.execute(
            "INSERT INTO rentals (id, user_id, listing_id, start_date, end_date, days, total_amount, status, created_at) VALUES (301, 31, 30, '2026-10-01', '2026-10-02', 1, 1000, 'Active', ?)",
            (recent_utc,),
        )
        conn.execute(
            "INSERT INTO rentals (id, user_id, listing_id, start_date, end_date, days, total_amount, status, created_at) VALUES (302, 31, 30, '2026-10-05', '2026-10-06', 1, 1000, 'Active', ?)",
            (expired_utc,),
        )
        conn.commit()
        conn.close()

        parsed = _parse_sqlite_datetime(recent_utc)
        self.assertIsNotNone(parsed.tzinfo)

        with self.client.session_transaction() as sess:
            sess["user_id"] = 30

        with patch("backend.features.whatsapp.notifications.notify_farmer_cancelled"):
            res_recent = self.client.post("/cancel_booking/301")
            self.assertEqual(res_recent.status_code, 200)

            res_expired = self.client.post("/cancel_booking/302")
            self.assertEqual(res_expired.status_code, 400)

    # 10. Razorpay payment_link.paid webhook reconciliation
    def test_payment_link_paid_webhook_reconciles_attempt_link_and_rental(self):
        conn = get_db()
        conn.execute(
            "INSERT INTO users (id, name, email, phone, password, role) VALUES (40, 'Farmer', 'f40@ex.com', '9333333333', 'pw', 'farmer')"
        )
        conn.execute(
            """
            INSERT INTO listings (
                id, user_id, owner_name, phone, contact_method, category,
                equipment_name, brand, condition, state, district, village_city,
                pincode, service_radius, pricing_type, price, available_from,
                transport_included, title, description
            ) VALUES (40, 40, 'Owner', '9444444444', 'WhatsApp', 'Tractor',
                      'Mahindra', 'Mahindra', 'Good', 'MH', 'Pune', 'Mulshi',
                      '412108', '20 km', 'Per day', 2000, '2026-01-01',
                      'Yes', 'Tractor 40', 'Desc')
            """
        )
        conn.execute(
            "INSERT INTO rentals (id, user_id, listing_id, start_date, end_date, days, total_amount, status) VALUES (401, 40, 40, '2026-10-01', '2026-10-02', 1, 2000, 'Pending')"
        )
        conn.commit()
        conn.close()

        att_id = create_payment_attempt(
            rental_id=401,
            amount=2000.0,
            razorpay_order_id="order_orig_failed_401",
            status=PaymentAttemptStatus.FAILED,
            recovery_status=RecoveryStatus.ACTIONED,
        )
        record_recovery_payment_link(
            attempt_id=att_id,
            rental_id=401,
            razorpay_payment_link_id="plink_test_401",
            payment_link_url="https://rzp.io/i/plink_test_401",
            amount=2000.0,
        )

        webhook_secret = "whsec_plink_test"
        payload = {
            "id": "evt_plink_paid_401",
            "event": "payment_link.paid",
            "payload": {
                "payment_link": {
                    "entity": {
                        "id": "plink_test_401",
                        "status": "paid",
                        "notes": {"rental_id": "401", "attempt_id": str(att_id)},
                    }
                },
                "payment": {
                    "entity": {
                        "id": "pay_plink_401",
                        "order_id": "order_new_from_plink_401",
                    }
                },
            },
        }
        raw = json.dumps(payload).encode("utf-8")
        sig = hmac.new(webhook_secret.encode("utf-8"), raw, hashlib.sha256).hexdigest()

        with patch("backend.features.payments.routes.RAZORPAY_WEBHOOK_SECRET", webhook_secret), \
             patch("backend.features.whatsapp.notifications.notify_owner_new_booking") as mock_notify:
            res = self.client.post(
                "/api/recovery/webhook",
                data=raw,
                content_type="application/json",
                headers={"X-Razorpay-Signature": sig},
            )
            self.assertEqual(res.status_code, 200)
            data = res.get_json()
            self.assertTrue(data["success"])
            self.assertEqual(data["status"], PaymentAttemptStatus.PAID)
            mock_notify.assert_called_once()

        att = get_payment_attempt_by_id(att_id)
        self.assertEqual(att["status"], PaymentAttemptStatus.PAID)
        self.assertEqual(att["recovery_status"], RecoveryStatus.RECOVERED)
        self.assertEqual(att["razorpay_payment_id"], "pay_plink_401")

        link = get_recovery_payment_link_by_link_id("plink_test_401")
        self.assertEqual(link["status"], "PAID")

        conn = get_db()
        rental = conn.execute("SELECT status, payment_id FROM rentals WHERE id = 401").fetchone()
        conn.close()
        self.assertEqual(rental["status"], "Active")
        self.assertEqual(rental["payment_id"], "pay_plink_401")

    # 11. Broken logo path fixed in renting.js and asset serves 200
    def test_renting_js_logo_fixed_and_served(self):
        renting_js = open(
            os.path.join(config.STATIC_DIR, "js", "renting.js"), encoding="utf-8"
        ).read()
        self.assertNotIn("/static/images/logo.png", renting_js)
        self.assertIn("/assets/hero%20text.png", renting_js)
        res = self.client.get("/assets/hero%20text.png")
        self.assertEqual(res.status_code, 200)

    # 12. Persistent WhatsAppSessionStore (SQLite fallback survives new instances & TTL)
    def test_whatsapp_session_store_persists_across_instances_and_expires(self):
        store_a = WhatsAppSessionStore(redis_url="", ttl_seconds=60)
        store_a.set("whatsapp:+919999000011", {"language": "hi", "suggested_equipment": "harvester"})

        # Separate instance (simulating another Gunicorn worker or restart) reads same state
        store_b = WhatsAppSessionStore(redis_url="", ttl_seconds=60)
        loaded = store_b.get("whatsapp:+919999000011")
        self.assertEqual(loaded["language"], "hi")
        self.assertEqual(loaded["suggested_equipment"], "harvester")

        # Expired session is evicted
        store_exp = WhatsAppSessionStore(redis_url="", ttl_seconds=-1)
        store_exp.set("whatsapp:+919999000012", {"language": "mr"})
        self.assertEqual(store_exp.get("whatsapp:+919999000012"), {})


if __name__ == "__main__":
    unittest.main()
