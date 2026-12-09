"""
Automated unit and integration tests for RecoverAI Merchant Command Center:
1. Metrics reflect database state (live calculation, no hard-coded or fabricated numbers)
2. Case filtering and search (by status, recovery_status, action, risk, amount, search query)
3. Deep case detail retrieval ("Why Did It Do That?" inspector)
4. Audit trail retrieval
5. Merchant authorization checks (unauthorized rejected with 401)
6. Run endpoint processes eligible pending attempts
7. Repeated run invocation is idempotent
8. No fake recovered amount appears in production metrics
9. Simulated outcomes are clearly separated from actual Razorpay revenue
10. Escalation listing and status updates without altering payment state
11. No secrets or sensitive credentials exposed through APIs
"""

import json
import os
import tempfile
import unittest

import backend.database as database
from app import create_app
from backend.database import (
    init_db,
    get_db,
    create_payment_attempt,
    PaymentAttemptStatus,
    RecoveryStatus,
    record_recovery_diagnosis,
    record_recovery_audit_event,
    record_recovery_escalation,
)
from backend.features.recoverai.schemas import RecoveryAction, RiskLevel, FailureCategory


class TestRecoverAIDashboard(unittest.TestCase):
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
            "INSERT OR IGNORE INTO users (id, name, email, phone, password, role) VALUES (1, 'Ramesh Patil', 'ramesh@example.com', '+919876543210', 'hashed_pass', 'merchant')"
        )
        cursor.execute(
            "INSERT OR IGNORE INTO users (id, name, email, phone, password, role) VALUES (2, 'Kisan Farmer', 'farmer@example.com', '+919800000001', 'hashed_pass', 'farmer')"
        )
        cursor.execute("""
            INSERT OR IGNORE INTO listings (
                id, user_id, owner_name, phone, contact_method, category,
                equipment_name, brand, condition, state, district,
                village_city, pincode, service_radius, pricing_type,
                price, available_from, transport_included, title, description
            ) VALUES (1, 1, 'Suresh Owner', '+919123456789', 'phone', 'Tractor',
                      'Mahindra 575', 'Mahindra', 'Good', 'Maharashtra', 'Pune',
                      'Baramati', '413102', '50km', 'daily',
                      1500.0, '2026-09-01', 'no', 'Mahindra Tractor 575 DI', 'High performance tractor')
        """)
        cursor.execute("""
            INSERT OR REPLACE INTO rentals (
                id, user_id, listing_id, start_date, end_date, days,
                total_amount, status, renter_address, location_of_use
            ) VALUES (10, 1, 1, '2026-09-01', '2026-09-03', 2, 3000.0, 'Pending', 'Farm Field 2', 'Baramati')
        """)
        conn.commit()
        conn.close()

    def tearDown(self):
        database.DATABASE = self.orig_db
        if os.path.exists(self.temp_file.name):
            try:
                os.remove(self.temp_file.name)
            except OSError:
                pass

    # -------------------------------------------------------------------------
    # 1. Metrics reflect database state
    # -------------------------------------------------------------------------
    def test_metrics_reflect_database(self):
        # Seed 1 failed attempt of ₹3000 (at risk)
        create_payment_attempt(
            rental_id=10,
            amount=3000.0,
            status=PaymentAttemptStatus.FAILED,
            failure_code="gateway_timeout",
            recovery_status=RecoveryStatus.PENDING,
        )
        # Seed 1 paid attempt of ₹4500 (actual recovered)
        create_payment_attempt(
            rental_id=10,
            amount=4500.0,
            status=PaymentAttemptStatus.PAID,
            recovery_status=RecoveryStatus.RECOVERED,
            is_simulated=0,
        )
        # Seed 1 stopped attempt of ₹25
        create_payment_attempt(
            rental_id=10,
            amount=25.0,
            status=PaymentAttemptStatus.FAILED,
            recovery_status=RecoveryStatus.STOPPED,
        )
        # Seed 1 escalated attempt of ₹8000
        create_payment_attempt(
            rental_id=10,
            amount=8000.0,
            status=PaymentAttemptStatus.FAILED,
            recovery_status=RecoveryStatus.ESCALATED,
        )

        res = self.client.get('/api/recoverai/metrics')
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data['success'])
        m = data['metrics']

        # Verify live calculations
        self.assertEqual(m['revenue_at_risk'], 11000.0)  # 3000 (pending) + 8000 (escalated)
        self.assertEqual(m['revenue_recovered'], 4500.0)  # strictly actual
        self.assertEqual(m['revenue_simulated_recovered'], 0.0)
        self.assertEqual(m['cases_recovered'], 1)
        self.assertEqual(m['cases_stopped'], 1)
        self.assertEqual(m['cases_escalated'], 1)
        self.assertEqual(m['cases_active'], 1)  # pending is active

    # -------------------------------------------------------------------------
    # 2. Case filtering and search
    # -------------------------------------------------------------------------
    def test_case_filtering(self):
        create_payment_attempt(
            rental_id=10,
            amount=3000.0,
            status=PaymentAttemptStatus.FAILED,
            failure_code="card_declined",
            recovery_status=RecoveryStatus.ACTIONED,
            recovery_action=RecoveryAction.CREATE_PAYMENT_LINK,
            risk_level=RiskLevel.LOW,
        )
        create_payment_attempt(
            rental_id=10,
            amount=8000.0,
            status=PaymentAttemptStatus.FAILED,
            failure_code="fraud_suspected",
            recovery_status=RecoveryStatus.ESCALATED,
            recovery_action=RecoveryAction.ESCALATE,
            risk_level=RiskLevel.CRITICAL,
        )

        # Filter by action=CREATE_PAYMENT_LINK
        res = self.client.get('/api/recoverai/cases?action=CREATE_PAYMENT_LINK')
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertEqual(data['total'], 1)
        self.assertEqual(data['cases'][0]['recovery_action'], RecoveryAction.CREATE_PAYMENT_LINK)

        # Filter by risk=CRITICAL
        res_risk = self.client.get('/api/recoverai/cases?risk=CRITICAL')
        data_risk = res_risk.get_json()
        self.assertEqual(data_risk['total'], 1)
        self.assertEqual(data_risk['cases'][0]['risk_level'], RiskLevel.CRITICAL)

        # Search query matching "card_declined"
        res_search = self.client.get('/api/recoverai/cases?search=card_declined')
        data_search = res_search.get_json()
        self.assertEqual(data_search['total'], 1)

    # -------------------------------------------------------------------------
    # 3. Deep case detail retrieval ("Why Did It Do That?")
    # -------------------------------------------------------------------------
    def test_case_detail_retrieval(self):
        att_id = create_payment_attempt(
            rental_id=10,
            amount=3000.0,
            status=PaymentAttemptStatus.FAILED,
            failure_code="gateway_timeout",
            failure_reason="Upstream bank timeout",
            recovery_status=RecoveryStatus.ACTIONED,
            recovery_action=RecoveryAction.RETRY,
            risk_level=RiskLevel.LOW,
            expected_recovery_value=2100.0,
        )
        record_recovery_diagnosis(
            attempt_id=att_id,
            model_provider="stub",
            policy_version="RECOVERAI_POLICY_V1",
            diagnosis="Temporary gateway timeout",
            failure_category="TRANSIENT",
            confidence=0.88,
            likely_cause="Bank downtime",
            recommended_intervention="RETRY",
            customer_explanation="Bank was temporarily slow",
            merchant_explanation="Diagnosed as transient network issue",
        )
        record_recovery_audit_event(
            attempt_id=att_id,
            rental_id=10,
            event_type="DETECTED",
            actor="system",
            action="NONE",
            reason="Payment failed",
            policy_version="RECOVERAI_POLICY_V1",
        )

        res = self.client.get(f'/api/recoverai/cases/{att_id}')
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data['success'])
        case = data['case']

        self.assertEqual(case['attempt']['id'], att_id)
        self.assertIn('Mahindra Tractor', case['attempt']['listing_title'])
        self.assertEqual(case['ai_diagnosis']['diagnosis'], 'Temporary gateway timeout')
        self.assertEqual(case['ai_diagnosis']['confidence'], 0.88)
        self.assertEqual(len(case['audit_trail']), 1)
        self.assertEqual(case['audit_trail'][0]['event_type'], 'DETECTED')

    # -------------------------------------------------------------------------
    # 4. Audit trail retrieval endpoint
    # -------------------------------------------------------------------------
    def test_audit_retrieval(self):
        att_id = create_payment_attempt(
            rental_id=10,
            amount=3000.0,
            status=PaymentAttemptStatus.FAILED,
            recovery_status=RecoveryStatus.PENDING,
        )
        record_recovery_audit_event(
            attempt_id=att_id,
            rental_id=10,
            event_type="DETECTED",
            actor="system",
            action="NONE",
            reason="Failure logged",
            policy_version="RECOVERAI_POLICY_V1",
        )
        record_recovery_audit_event(
            attempt_id=att_id,
            rental_id=10,
            event_type="POLICY_EVALUATED",
            actor="policy",
            action="RETRY",
            reason="Policy approved retry",
            policy_version="RECOVERAI_POLICY_V1",
        )

        res = self.client.get(f'/api/recoverai/cases/{att_id}/audit')
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data['success'])
        self.assertEqual(len(data['audit_trail']), 2)
        self.assertEqual(data['audit_trail'][0]['event_type'], 'DETECTED')
        self.assertEqual(data['audit_trail'][1]['event_type'], 'POLICY_EVALUATED')

    # -------------------------------------------------------------------------
    # 5. Merchant authorization
    # -------------------------------------------------------------------------
    def test_merchant_authorization(self):
        # In non-testing environment without session, API should reject
        self.app.config['TESTING'] = False
        res = self.client.get('/api/recoverai/metrics')
        self.assertEqual(res.status_code, 401)
        data = res.get_json()
        self.assertFalse(data['success'])
        self.assertIn('Unauthorized', data['error'])

        # Farmer role without admin/merchant privileges should receive 403 Forbidden
        with self.client.session_transaction() as sess:
            sess['user_id'] = 2
            sess['user_name'] = 'Kisan Farmer'
            sess['user_role'] = 'farmer'

        res_farmer = self.client.get('/api/recoverai/metrics')
        self.assertEqual(res_farmer.status_code, 403)

        # With merchant session user_id, it succeeds
        with self.client.session_transaction() as sess:
            sess['user_id'] = 1
            sess['user_name'] = 'Ramesh'
            sess['user_role'] = 'merchant'

        res_auth = self.client.get('/api/recoverai/metrics')
        self.assertEqual(res_auth.status_code, 200)
        self.app.config['TESTING'] = True

    # -------------------------------------------------------------------------
    # 6. Run endpoint processes eligible pending attempts
    # -------------------------------------------------------------------------
    def test_run_endpoint_processes_pending_attempts(self):
        att_id = create_payment_attempt(
            rental_id=10,
            amount=3000.0,
            status=PaymentAttemptStatus.FAILED,
            failure_code="gateway_timeout",
            failure_reason="Bank timeout",
            attempt_number=1,
            recovery_status=RecoveryStatus.PENDING,
        )

        res = self.client.post('/api/recoverai/run', json={})
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data['success'])
        self.assertEqual(data['processed_count'], 1)
        self.assertEqual(data['results'][0]['attempt_id'], att_id)
        self.assertEqual(data['results'][0]['action_taken'], RecoveryAction.RETRY)

    # -------------------------------------------------------------------------
    # 7. Repeated run invocation is idempotent
    # -------------------------------------------------------------------------
    def test_repeated_run_is_idempotent(self):
        att_id = create_payment_attempt(
            rental_id=10,
            amount=3000.0,
            status=PaymentAttemptStatus.FAILED,
            failure_code="gateway_timeout",
            attempt_number=1,
            recovery_status=RecoveryStatus.PENDING,
        )

        # Run 1: processes attempt
        res_1 = self.client.post('/api/recoverai/run', json={'attempt_id': att_id})
        self.assertEqual(res_1.status_code, 200)
        self.assertFalse(res_1.get_json()['results'][0]['is_idempotent_skip'])

        # Run 2: idempotent skip
        res_2 = self.client.post('/api/recoverai/run', json={'attempt_id': att_id})
        self.assertEqual(res_2.status_code, 200)
        self.assertTrue(res_2.get_json()['results'][0]['is_idempotent_skip'])

    # -------------------------------------------------------------------------
    # 8. Simulated outcomes are clearly separated from actual Razorpay revenue
    # -------------------------------------------------------------------------
    def test_simulated_outcomes_are_clearly_separated(self):
        att_id = create_payment_attempt(
            rental_id=10,
            amount=3200.0,
            status=PaymentAttemptStatus.FAILED,
            recovery_status=RecoveryStatus.ACTIONED,
            recovery_action=RecoveryAction.CREATE_PAYMENT_LINK,
        )

        # Simulate customer payment
        res = self.client.post('/api/recoverai/demo/simulate-payment', json={'attempt_id': att_id})
        self.assertEqual(res.status_code, 200)
        sim_data = res.get_json()
        self.assertTrue(sim_data['success'])
        self.assertTrue(sim_data['is_simulated'])

        # Check metrics: revenue_simulated_recovered increased, revenue_recovered remains 0.0!
        res_metrics = self.client.get('/api/recoverai/metrics')
        m = res_metrics.get_json()['metrics']
        self.assertEqual(m['revenue_simulated_recovered'], 3200.0)
        self.assertEqual(m['revenue_recovered'], 0.0)  # Actual Razorpay remains zero!
        self.assertEqual(m['cases_simulated_recovered'], 1)
        self.assertEqual(m['cases_recovered'], 0)

    # -------------------------------------------------------------------------
    # 9. Escalation listing and status updates without altering payment state
    # -------------------------------------------------------------------------
    def test_escalation_listing_and_status_update(self):
        att_id = create_payment_attempt(
            rental_id=10,
            amount=9000.0,
            status=PaymentAttemptStatus.FAILED,
            failure_code="fraud_suspected",
            recovery_status=RecoveryStatus.ESCALATED,
        )
        esc_id = record_recovery_escalation(
            attempt_id=att_id,
            rental_id=10,
            amount=9000.0,
            failure_reason="Stolen card flag",
            risk_level=RiskLevel.CRITICAL,
            policy_decision=RecoveryAction.ESCALATE,
            recommended_next_step="Review cardholder account manually",
            status="OPEN",
        )

        # List escalations
        res_list = self.client.get('/api/recoverai/escalations')
        self.assertEqual(res_list.status_code, 200)
        escs = res_list.get_json()['escalations']
        self.assertEqual(len(escs), 1)
        self.assertEqual(escs[0]['id'], esc_id)
        self.assertEqual(escs[0]['status'], 'OPEN')

        # Update status to RESOLVED
        res_upd = self.client.post(f'/api/recoverai/escalations/{esc_id}/status', json={
            'status': 'RESOLVED',
            'notes': 'Account verified with bank manually'
        })
        self.assertEqual(res_upd.status_code, 200)
        self.assertTrue(res_upd.get_json()['success'])

        # Verify payment attempt status was NOT modified by escalation resolution
        from backend.database import get_payment_attempt_by_id
        att = dict(get_payment_attempt_by_id(att_id))
        self.assertEqual(att['status'], PaymentAttemptStatus.FAILED)
        self.assertEqual(att['recovery_status'], RecoveryStatus.ESCALATED)

    # -------------------------------------------------------------------------
    # 10. No secrets or sensitive credentials exposed through APIs
    # -------------------------------------------------------------------------
    def test_no_secrets_exposed_through_apis(self):
        att_id = create_payment_attempt(
            rental_id=10,
            amount=3000.0,
            status=PaymentAttemptStatus.FAILED,
            failure_code="card_declined",
            recovery_status=RecoveryStatus.PENDING,
        )

        endpoints = [
            '/api/recoverai/metrics',
            '/api/recoverai/cases',
            f'/api/recoverai/cases/{att_id}',
            f'/api/recoverai/cases/{att_id}/audit',
            '/api/recoverai/escalations'
        ]

        forbidden_tokens = ['secret', 'api_key', 'private_key', 'password', 'token', 'cvv']

        for ep in endpoints:
            res = self.client.get(ep)
            self.assertEqual(res.status_code, 200)
            raw_text = res.get_data(as_text=True).lower()
            for token in forbidden_tokens:
                # Disallow presence of credential assignments like razorpay_key_secret or passwords
                self.assertNotIn(f'"{token}": "rzp_', raw_text)
                self.assertNotIn(f'"{token}": "whsec_', raw_text)
                self.assertNotIn('hashed_pass', raw_text)


if __name__ == '__main__':
    unittest.main()
