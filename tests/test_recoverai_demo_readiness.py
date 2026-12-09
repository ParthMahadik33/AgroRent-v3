"""
Automated validation test suite for RecoverAI Demo Readiness Blocker Removal Pass:
1. Gemini provider auto-selection with valid key
2. No accidental fallback to legacy static stub (defaults to contextual_stub)
3. Preserving legacy static stub strictly on explicit "stub" configuration
4. Webhook secret validation and intentional fallback to RAZORPAY_KEY_SECRET
5. Webhook signature never bypassed for real events
6. Visual and data distinction between simulated and real recoveries
7. Safe demo reset (removes only demo-seeded records, strictly preserves organic records)
8. Repeated reset and seed idempotency
9. Twilio failure handling (WhatsApp failure does not crash orchestrator)
10. Recovery idempotency remains intact
"""

import hmac
import hashlib
import json
import os
import tempfile
import unittest
from unittest.mock import patch, MagicMock

import backend.database as database
from app import create_app
from backend.database import (
    init_db,
    get_db,
    create_payment_attempt,
    PaymentAttemptStatus,
    RecoveryStatus,
    seed_demo_recovery_cases,
    reset_demo_recovery_cases,
    get_payment_attempt_by_id,
    record_recovery_diagnosis,
)
from backend.features.recoverai.ai_diagnosis import (
    get_llm_provider,
    GeminiLLMProvider,
    ContextualStubLLMProvider,
    StubLLMProvider,
)
from backend.features.recoverai.orchestrator import process_recovery_attempt
from backend.features.recoverai.actions import execute_nudge
from backend.features.whatsapp.notifications import send_whatsapp


class TestRecoverAIDemoReadiness(unittest.TestCase):
    def setUp(self):
        # Create an isolated temporary database for each test
        self.temp_file = tempfile.NamedTemporaryFile(suffix='.db', delete=False)
        self.temp_file.close()
        self.orig_db = database.DATABASE
        database.DATABASE = self.temp_file.name
        init_db()

        self.app = create_app()
        self.app.config['TESTING'] = True
        self.client = self.app.test_client()

        # Seed minimal user, listing, and rental
        conn = get_db()
        cursor = conn.cursor()
        cursor.execute(
            "INSERT OR IGNORE INTO users (id, name, email, phone, password) VALUES (1, 'Kisan Demo', 'kisan@demo.com', '+919876543210', 'demo_hash')"
        )
        cursor.execute("""
            INSERT OR IGNORE INTO listings (
                id, user_id, owner_name, phone, contact_method, category,
                equipment_name, brand, condition, state, district,
                village_city, pincode, service_radius, pricing_type,
                price, available_from, transport_included, title, description
            ) VALUES (1, 1, 'Owner Demo', '+919123456789', 'phone', 'Tractor',
                      'Mahindra 575 DI', 'Mahindra', 'Good', 'Maharashtra', 'Pune',
                      'Baramati', '413102', '50km', 'daily',
                      2500.0, '2026-09-01', 'no', 'Demo Tractor', 'Tractor for demo testing')
        """)
        cursor.execute("""
            INSERT OR REPLACE INTO rentals (
                id, user_id, listing_id, start_date, end_date, days,
                total_amount, status, renter_address, location_of_use
            ) VALUES (1, 1, 1, '2026-09-01', '2026-09-03', 2, 5000.0, 'Pending', 'Demo Field', 'Baramati')
        """)
        conn.commit()
        conn.close()

    def tearDown(self):
        if os.path.exists(self.temp_file.name):
            try:
                os.remove(self.temp_file.name)
            except OSError:
                pass
        database.DATABASE = self.orig_db

    # =========================================================================
    # 1. P0: LLM PROVIDER SELECTION & SAFE FALLBACK
    # =========================================================================

    def test_gemini_provider_auto_selection_when_key_present(self):
        """When GEMINI_API_KEY is present and provider is empty, GeminiLLMProvider is selected."""
        with patch.dict(os.environ, {'GEMINI_API_KEY': 'test-gemini-key', 'RECOVERAI_LLM_PROVIDER': ''}):
            provider = get_llm_provider()
            self.assertIsInstance(provider, GeminiLLMProvider)
            self.assertEqual(provider.name, 'gemini')

    def test_no_accidental_fallback_to_static_stub_when_offline(self):
        """When no provider or keys are configured, must select ContextualStubLLMProvider, NOT legacy StubLLMProvider."""
        with patch.dict(os.environ, {
            'RECOVERAI_LLM_PROVIDER': '',
            'GEMINI_API_KEY': '',
            'GROQ_API_KEY': '',
            'OPENAI_API_KEY': ''
        }, clear=True):
            provider = get_llm_provider()
            self.assertIsInstance(provider, ContextualStubLLMProvider)
            self.assertNotIsInstance(provider, StubLLMProvider)
            self.assertEqual(provider.name, 'contextual_stub')

    def test_legacy_static_stub_only_used_when_explicitly_requested(self):
        """Legacy static StubLLMProvider is only returned when strictly requested as 'stub' for tests."""
        with patch.dict(os.environ, {'RECOVERAI_LLM_PROVIDER': 'stub'}):
            provider = get_llm_provider()
            self.assertIsInstance(provider, StubLLMProvider)
            self.assertEqual(provider.name, 'stub')

    def test_missing_gemini_key_falls_back_to_contextual_stub_not_static_stub(self):
        """If gemini is requested but key is missing, fallback is safe ContextualStubLLMProvider, not static stub."""
        with patch.dict(os.environ, {'RECOVERAI_LLM_PROVIDER': 'gemini', 'GEMINI_API_KEY': ''}):
            provider = get_llm_provider()
            self.assertIsInstance(provider, ContextualStubLLMProvider)
            self.assertNotIsInstance(provider, StubLLMProvider)

    # =========================================================================
    # 2. P0: WEBHOOK SECRET VALIDATION & FALLBACK
    # =========================================================================

    def test_webhook_verifies_with_dedicated_webhook_secret(self):
        """Webhook verifies HMAC-SHA256 signature when RAZORPAY_WEBHOOK_SECRET is set."""
        payload = json.dumps({
            'event': 'payment.failed',
            'payload': {
                'payment': {
                    'entity': {
                        'id': 'pay_demo_fail_01',
                        'amount': 500000,
                        'currency': 'INR',
                        'status': 'failed',
                        'order_id': 'order_demo_wh_01',
                        'error_code': 'BAD_REQUEST_ERROR',
                        'error_description': 'Card expired'
                    }
                }
            }
        })
        secret = "test_dedicated_whsec_12345"
        sig = hmac.new(secret.encode('utf-8'), payload.encode('utf-8'), hashlib.sha256).hexdigest()

        with patch('backend.features.payments.routes.RAZORPAY_WEBHOOK_SECRET', secret), \
             patch('backend.features.payments.routes.RAZORPAY_KEY_SECRET', 'fallback_key_secret'):
            res = self.client.post(
                '/api/recovery/webhook',
                data=payload,
                headers={'Content-Type': 'application/json', 'X-Razorpay-Signature': sig}
            )
            self.assertEqual(res.status_code, 200)
            data = res.get_json()
            self.assertTrue(data.get('success'))

    def test_webhook_falls_back_to_key_secret_when_webhook_secret_empty(self):
        """When RAZORPAY_WEBHOOK_SECRET is None/empty, falls back intentionally to RAZORPAY_KEY_SECRET."""
        payload = json.dumps({
            'event': 'payment.failed',
            'payload': {
                'payment': {
                    'entity': {
                        'id': 'pay_demo_fail_02',
                        'amount': 500000,
                        'currency': 'INR',
                        'status': 'failed',
                        'order_id': 'order_demo_wh_02',
                        'error_code': 'GATEWAY_ERROR',
                        'error_description': 'Bank gateway timeout'
                    }
                }
            }
        })
        key_secret = "test_fallback_key_secret_67890"
        sig = hmac.new(key_secret.encode('utf-8'), payload.encode('utf-8'), hashlib.sha256).hexdigest()

        with patch('backend.features.payments.routes.RAZORPAY_WEBHOOK_SECRET', None), \
             patch('backend.features.payments.routes.RAZORPAY_KEY_SECRET', key_secret):
            res = self.client.post(
                '/api/recovery/webhook',
                data=payload,
                headers={'Content-Type': 'application/json', 'X-Razorpay-Signature': sig}
            )
            self.assertEqual(res.status_code, 200)
            data = res.get_json()
            self.assertTrue(data.get('success'))

    def test_webhook_rejects_missing_or_forged_signature(self):
        """Webhooks with missing or invalid signature are strictly rejected with HTTP 400."""
        payload = json.dumps({'event': 'payment.captured'})
        with patch('backend.features.payments.routes.RAZORPAY_WEBHOOK_SECRET', 'secret123'):
            # Missing signature header
            res1 = self.client.post('/api/recovery/webhook', data=payload, headers={'Content-Type': 'application/json'})
            self.assertEqual(res1.status_code, 400)

            # Forged/invalid signature header
            res2 = self.client.post(
                '/api/recovery/webhook',
                data=payload,
                headers={'Content-Type': 'application/json', 'X-Razorpay-Signature': 'bogus_signature'}
            )
            self.assertEqual(res2.status_code, 400)

    # =========================================================================
    # 3. P1: SIMULATED VS REAL RECOVERY CLARITY
    # =========================================================================

    def test_simulated_and_real_recovery_data_distinction(self):
        """Database and API clearly separate simulated recovery from real Razorpay recovery."""
        # Create a real recovery
        real_id = create_payment_attempt(
            rental_id=1,
            amount=3000.0,
            status=PaymentAttemptStatus.PAID,
            recovery_status=RecoveryStatus.RECOVERED,
            is_simulated=0,
            is_demo=0
        )

        # Create a simulated recovery
        sim_id = create_payment_attempt(
            rental_id=1,
            amount=4000.0,
            status=PaymentAttemptStatus.FAILED,
            recovery_status=RecoveryStatus.RECOVERED,
            is_simulated=1,
            is_demo=1
        )

        with self.client.session_transaction() as sess:
            sess['user_id'] = 1  # merchant authorized

        res = self.client.get('/api/recoverai/cases')
        self.assertEqual(res.status_code, 200)
        cases = res.get_json()['cases']

        real_case = next((c for c in cases if c['attempt_id'] == real_id), None)
        sim_case = next((c for c in cases if c['attempt_id'] == sim_id), None)

        self.assertIsNotNone(real_case)
        self.assertIsNotNone(sim_case)
        self.assertEqual(real_case['is_simulated'], 0)
        self.assertEqual(sim_case['is_simulated'], 1)

        # Ensure metrics separate real recovered revenue from simulated
        met_res = self.client.get('/api/recoverai/metrics')
        self.assertEqual(met_res.status_code, 200)
        metrics = met_res.get_json()['metrics']
        self.assertEqual(metrics['revenue_recovered'], 3000.0)
        self.assertEqual(metrics['revenue_simulated_recovered'], 4000.0)
        self.assertEqual(metrics['cases_recovered'], 1)
        self.assertEqual(metrics['cases_simulated_recovered'], 1)

    # =========================================================================
    # 4. P1: SAFE DEMO RESET & IDEMPOTENCY
    # =========================================================================

    def test_safe_demo_reset_preserves_organic_records(self):
        """reset_demo_recovery_cases() deletes ONLY demo records, preserving all organic records."""
        # 1. Create an organic (non-demo) payment attempt
        organic_id = create_payment_attempt(
            rental_id=1,
            amount=8500.0,
            status=PaymentAttemptStatus.FAILED,
            failure_code='BAD_REQUEST_ERROR',
            failure_reason='Card expired',
            is_demo=0
        )

        # 2. Seed demo dataset (5 cases with is_demo=1)
        seeded_ids = seed_demo_recovery_cases()
        self.assertEqual(len(seeded_ids), 5)

        # Verify initial database state: 6 attempts total
        conn = get_db()
        total_before = conn.execute("SELECT COUNT(*) FROM payment_attempts").fetchone()[0]
        self.assertEqual(total_before, 6)
        conn.close()

        # 3. Call reset_demo_recovery_cases()
        deleted_count = reset_demo_recovery_cases()
        self.assertEqual(deleted_count, 5)

        # 4. Verify that organic record is 100% preserved
        organic_attempt = get_payment_attempt_by_id(organic_id)
        self.assertIsNotNone(organic_attempt)
        self.assertEqual(organic_attempt['amount'], 8500.0)
        self.assertEqual(organic_attempt['is_demo'], 0)

        # 5. Verify demo records are gone
        for did in seeded_ids:
            self.assertIsNone(get_payment_attempt_by_id(did))

    def test_repeated_reset_and_seed_idempotency(self):
        """Reset is safe and idempotent when called multiple times or interleaved with seeding."""
        # Initial reset on empty demo table returns 0
        self.assertEqual(reset_demo_recovery_cases(), 0)

        # Seed 5 cases
        seeded1 = seed_demo_recovery_cases()
        self.assertEqual(len(seeded1), 5)

        # Calling reset removes the 5 seeded cases
        self.assertEqual(reset_demo_recovery_cases(), 5)

        # Calling reset a second time is completely safe and returns 0
        self.assertEqual(reset_demo_recovery_cases(), 0)

        # Seeding again cleanly creates exactly 5 cases without orphaned records
        seeded2 = seed_demo_recovery_cases()
        self.assertEqual(len(seeded2), 5)

        # Clean up
        self.assertEqual(reset_demo_recovery_cases(), 5)

    def test_reset_demo_api_endpoint(self):
        """POST /api/recoverai/demo/reset endpoint returns 200 and performs clean reset."""
        with self.client.session_transaction() as sess:
            sess['user_id'] = 1

        seed_demo_recovery_cases()

        res = self.client.post('/api/recoverai/demo/reset')
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data.get('success'))
        self.assertEqual(data.get('deleted_count'), 5)

    # =========================================================================
    # 5. P1: TWILIO FAILURE BEHAVIOR
    # =========================================================================

    def test_send_whatsapp_graceful_on_exception(self):
        """send_whatsapp() catches API/network errors and returns False gracefully without crashing."""
        with patch('backend.features.whatsapp.notifications._get_twilio_client') as mock_get_client:
            mock_client = MagicMock()
            mock_client.messages.create.side_effect = Exception("Twilio Quota Exceeded (HTTP 429)")
            mock_get_client.return_value = mock_client
            success = send_whatsapp("+919876543210", "Test notification")
            self.assertFalse(success)

    def test_execute_nudge_does_not_crash_when_twilio_fails(self):
        """execute_nudge() records delivery failure without raising an unhandled exception."""
        from backend.features.recoverai.schemas import RecoveryContext, RecoveryDecision, RiskLevel, FailureCategory, RecoveryAction
        attempt_id = create_payment_attempt(
            rental_id=1,
            amount=5000.0,
            status=PaymentAttemptStatus.FAILED,
            recovery_status=RecoveryStatus.PENDING
        )
        ctx = RecoveryContext.from_attempt_id(attempt_id)
        pol_dec = RecoveryDecision(
            eligible=True,
            decision=RecoveryAction.NUDGE_CUSTOMER,
            reason="Customer actionable insufficient funds",
            failure_category=FailureCategory.CUSTOMER_ACTIONABLE,
            risk_level=RiskLevel.LOW,
            expected_recovery_value=5000.0,
            estimated_recovery_cost=1.5,
            estimated_recovery_probability=0.5,
        )

        # Mock sender to simulate delivery failure (returns False)
        mock_sender = MagicMock(return_value=False)
        result = execute_nudge(
            ctx=ctx,
            policy_decision=pol_dec,
            whatsapp_sender=mock_sender
        )

        self.assertFalse(result['success'])
        self.assertIn('FAILED', result['delivery_status'])

        # Verify attempt recovery status was marked ACTIONED, not crashed
        updated = get_payment_attempt_by_id(attempt_id)
        self.assertEqual(updated['recovery_status'], RecoveryStatus.ACTIONED)

    # =========================================================================
    # 6. IDEMPOTENCY PRESERVATION
    # =========================================================================

    def test_orchestrator_idempotency_preserved(self):
        """Recovery orchestrator skips processing if attempt is already actioned or recovered."""
        attempt_id = create_payment_attempt(
            rental_id=1,
            amount=1500.0,
            status=PaymentAttemptStatus.FAILED,
            failure_code='BAD_REQUEST_ERROR',
            failure_reason='Bank timeout'
        )

        with patch('backend.features.recoverai.orchestrator.get_llm_provider', return_value=ContextualStubLLMProvider()):
            # First run processes attempt
            res1 = process_recovery_attempt(attempt_id)
            self.assertFalse(res1.is_idempotent_skip)

            # Second run immediately skips with idempotency flag
            res2 = process_recovery_attempt(attempt_id)
            self.assertTrue(res2.is_idempotent_skip)
            self.assertEqual(res2.status, 'SKIPPED')


if __name__ == '__main__':
    unittest.main()
