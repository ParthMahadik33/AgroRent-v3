"""
Automated unit tests for RecoverAI Deterministic Recovery Policy Engine:
1. Transient failure -> RETRY
2. Customer actionable (insufficient funds / drop-off) -> NUDGE_CUSTOMER
3. Customer actionable (card expired / declined) -> CREATE_PAYMENT_LINK
4. Low-value uneconomic payment -> STOP
5. High-value uncertain case -> ESCALATE
6. Fraud / dispute -> STOP or ESCALATE (never retry)
7. Customer opted out -> STOP
8. Retry limit exceeded -> STOP (or ESCALATE if high value)
9. Already paid -> STOP / no-op
10. Rental cancelled -> STOP
11. Economic calculation (expected_recovery_value = amount * prob)
12. Identical input produces strictly identical output (determinism)
13. Policy version included (RECOVERAI_POLICY_V1)
14. Rules evaluated audit trail included
15. from_attempt_id context builder and apply_decision_to_attempt persistence
"""

import os
import tempfile
import unittest

import backend.database as database
from backend.database import init_db, get_db, create_payment_attempt, get_payment_attempt_by_id
from backend.features.recoverai import (
    POLICY_VERSION,
    RecoveryAction,
    FailureCategory,
    RiskLevel,
    PolicyConfig,
    RecoveryContext,
    RecoveryDecision,
    classify_failure,
    calculate_recovery_economics,
    evaluate_recovery,
    apply_decision_to_attempt,
)


class TestRecoveryPolicyEngine(unittest.TestCase):
    def setUp(self):
        # Create an isolated temporary database for each test
        self.temp_file = tempfile.NamedTemporaryFile(suffix='.db', delete=False)
        self.temp_file.close()
        self.orig_db = database.DATABASE
        database.DATABASE = self.temp_file.name
        init_db()

        self.config = PolicyConfig(
            min_amount_threshold=50.0,
            high_value_threshold=10000.0,
            max_retry_attempts=3,
            estimated_recovery_cost=10.0,
        )

    def tearDown(self):
        database.DATABASE = self.orig_db
        if os.path.exists(self.temp_file.name):
            try:
                os.remove(self.temp_file.name)
            except OSError:
                pass

    def _create_sample_db_records(self, amount=3000.0, attempt_number=1, status='FAILED', failure_code='GATEWAY_TIMEOUT'):
        conn = get_db()
        cursor = conn.cursor()
        cursor.execute("INSERT INTO users (name, email, password) VALUES ('Farmer Dev', 'dev@farm.com', 'pass')")
        user_id = cursor.lastrowid

        cursor.execute("""
            INSERT INTO listings (
                user_id, owner_name, phone, contact_method, category,
                equipment_name, brand, condition, state, district,
                village_city, pincode, service_radius, pricing_type,
                price, available_from, transport_included, title, description
            ) VALUES (?, 'Owner Dev', '9876543210', 'Call', 'Tractor',
                      'Mahindra DI', 'Mahindra', 'Good', 'Maharashtra', 'Pune',
                      'Pune', '411001', '10km', 'Per day',
                      3000.0, '2024-01-01', 'Yes', 'Title', 'Desc')
        """, (user_id,))
        listing_id = cursor.lastrowid

        cursor.execute("""
            INSERT INTO rentals (user_id, listing_id, start_date, end_date, days, total_amount, status)
            VALUES (?, ?, '2024-06-01', '2024-06-02', 1, ?, 'Pending')
        """, (user_id, listing_id, amount))
        rental_id = cursor.lastrowid

        cursor.execute("""
            INSERT INTO payment_attempts (
                rental_id, razorpay_order_id, amount, status, failure_code,
                attempt_number, recovery_status
            ) VALUES (?, 'order_test_ctx_001', ?, ?, ?, ?, 'PENDING')
        """, (rental_id, amount, status, failure_code, attempt_number))
        attempt_id = cursor.lastrowid

        conn.commit()
        conn.close()
        return attempt_id, rental_id, user_id

    def test_transient_failure_selects_retry(self):
        """Test that bank/gateway timeout with low retry count selects RETRY."""
        ctx = RecoveryContext(
            payment_attempt={'id': 1},
            amount=3500.0,
            failure_code='GATEWAY_TIMEOUT',
            failure_reason='Timeout while contacting acquiring bank',
            attempt_number=1,
            status='FAILED',
        )
        decision = evaluate_recovery(ctx, self.config)

        self.assertTrue(decision.eligible)
        self.assertEqual(decision.decision, RecoveryAction.RETRY)
        self.assertEqual(decision.failure_category, FailureCategory.TRANSIENT)
        self.assertEqual(decision.risk_level, RiskLevel.LOW)
        self.assertGreater(decision.expected_recovery_value, decision.estimated_recovery_cost)
        self.assertIn("Automated retry is economically viable", decision.reason)

    def test_insufficient_funds_selects_nudge_customer(self):
        """Test that insufficient funds or OTP issues select NUDGE_CUSTOMER."""
        ctx = RecoveryContext(
            payment_attempt={'id': 2},
            amount=2500.0,
            failure_code='INSUFFICIENT_FUNDS',
            failure_reason='Customer balance insufficient',
            attempt_number=1,
            status='FAILED',
        )
        decision = evaluate_recovery(ctx, self.config)

        self.assertTrue(decision.eligible)
        self.assertEqual(decision.decision, RecoveryAction.NUDGE_CUSTOMER)
        self.assertEqual(decision.failure_category, FailureCategory.CUSTOMER_ACTIONABLE)
        self.assertEqual(decision.risk_level, RiskLevel.LOW)
        self.assertIn("Customer nudge recommended", decision.reason)

    def test_expired_card_selects_create_payment_link(self):
        """Test that expired or declined card selects CREATE_PAYMENT_LINK."""
        ctx = RecoveryContext(
            payment_attempt={'id': 3},
            amount=2000.0,
            failure_code='EXPIRED_CARD',
            failure_reason='Card expiration date has passed',
            attempt_number=1,
            status='FAILED',
        )
        decision = evaluate_recovery(ctx, self.config)

        self.assertTrue(decision.eligible)
        self.assertEqual(decision.decision, RecoveryAction.CREATE_PAYMENT_LINK)
        self.assertEqual(decision.failure_category, FailureCategory.CUSTOMER_ACTIONABLE)
        self.assertIn("payment link", decision.reason.lower())

    def test_low_value_uneconomic_payment_stops(self):
        """Test that tiny amount below threshold or with low expected value selects STOP."""
        # 1. Below minimum threshold
        ctx_below = RecoveryContext(
            payment_attempt={'id': 4},
            amount=30.0,
            failure_code='GATEWAY_TIMEOUT',
            attempt_number=1,
            status='FAILED',
        )
        dec_below = evaluate_recovery(ctx_below, self.config)
        self.assertFalse(dec_below.eligible)
        self.assertEqual(dec_below.decision, RecoveryAction.STOP)
        self.assertIn("below minimum recovery threshold", dec_below.reason)

        # 2. Amount above min threshold, but expected value does not exceed recovery cost
        ctx_costly = RecoveryContext(
            payment_attempt={'id': 5},
            amount=60.0,
            failure_code='UNKNOWN_ERR',
            attempt_number=3, # decayed prob: 0.30 * 0.50 = 0.15 -> exp val = 9.0 <= cost 10.0
            status='FAILED',
        )
        dec_costly = evaluate_recovery(ctx_costly, self.config)
        self.assertFalse(dec_costly.eligible)
        self.assertEqual(dec_costly.decision, RecoveryAction.STOP)
        self.assertIn("economically unviable", dec_costly.reason)

    def test_high_value_uncertain_case_escalates(self):
        """Test that high-value booking (>= 10,000 INR) with uncertain or repeated failures ESCALATES."""
        ctx = RecoveryContext(
            payment_attempt={'id': 6},
            amount=15000.0,
            failure_code='TRANSACTION_UNCERTAIN',
            failure_reason='Bank returned unmapped response',
            attempt_number=2,
            status='FAILED',
        )
        decision = evaluate_recovery(ctx, self.config)

        self.assertTrue(decision.eligible)
        self.assertEqual(decision.decision, RecoveryAction.ESCALATE)
        self.assertIn("High-value transaction", decision.reason)
        self.assertIn("Escalated for manual operations review", decision.reason)

    def test_fraud_or_dispute_never_retries(self):
        """Test that fraud signal or dispute immediately halts automated recovery."""
        ctx = RecoveryContext(
            payment_attempt={'id': 7},
            amount=5000.0,
            failure_code='FRAUD_SUSPECTED',
            failure_reason='Card blacklisted by issuer',
            fraud_signals=['FRAUD_ALERT_FLAGGED'],
            attempt_number=1,
            status='FAILED',
        )
        decision = evaluate_recovery(ctx, self.config)

        self.assertFalse(decision.eligible)
        self.assertEqual(decision.risk_level, RiskLevel.CRITICAL)
        self.assertIn(decision.decision, [RecoveryAction.STOP, RecoveryAction.ESCALATE])
        self.assertIn("automated recovery prohibited", decision.reason)

    def test_customer_opt_out_stops(self):
        """Test that customer opt-out strictly triggers STOP."""
        ctx = RecoveryContext(
            payment_attempt={'id': 8},
            amount=4000.0,
            failure_code='GATEWAY_TIMEOUT',
            opt_out=True,
            attempt_number=1,
            status='FAILED',
        )
        decision = evaluate_recovery(ctx, self.config)

        self.assertFalse(decision.eligible)
        self.assertEqual(decision.decision, RecoveryAction.STOP)
        self.assertIn("opted out", decision.reason)

    def test_retry_limit_exceeded_stops(self):
        """Test that exceeding max attempts triggers hard stop."""
        ctx = RecoveryContext(
            payment_attempt={'id': 9},
            amount=2000.0,
            failure_code='GATEWAY_TIMEOUT',
            attempt_number=4, # Config max is 3
            status='FAILED',
        )
        decision = evaluate_recovery(ctx, self.config)

        self.assertFalse(decision.eligible)
        self.assertEqual(decision.decision, RecoveryAction.STOP)
        self.assertIn("Maximum recovery attempt threshold exceeded", decision.reason)

    def test_already_paid_stops(self):
        """Test that an already paid attempt is a no-op / STOP."""
        ctx = RecoveryContext(
            payment_attempt={'id': 10, 'status': 'PAID'},
            rental={'status': 'Active'},
            amount=3000.0,
            status='PAID',
        )
        decision = evaluate_recovery(ctx, self.config)

        self.assertFalse(decision.eligible)
        self.assertEqual(decision.decision, RecoveryAction.STOP)
        self.assertIn("already marked as PAID", decision.reason)

    def test_cancelled_rental_stops(self):
        """Test that a cancelled rental booking strictly halts recovery."""
        ctx = RecoveryContext(
            payment_attempt={'id': 11},
            rental={'status': 'Cancelled'},
            amount=3000.0,
            failure_code='GATEWAY_TIMEOUT',
            status='FAILED',
        )
        decision = evaluate_recovery(ctx, self.config)

        self.assertFalse(decision.eligible)
        self.assertEqual(decision.decision, RecoveryAction.STOP)
        self.assertIn("cancelled", decision.reason)

    def test_economic_calculation_and_expected_recovery(self):
        """Test exact expected_recovery_value = amount * estimated_recovery_probability."""
        amount = 5000.0
        prob, exp_val, cost, is_viable = calculate_recovery_economics(
            amount=amount,
            category=FailureCategory.TRANSIENT,
            attempt_number=1,
            config=self.config,
        )
        self.assertEqual(prob, 0.70)
        self.assertEqual(exp_val, round(5000.0 * 0.70, 2))
        self.assertEqual(cost, 10.0)
        self.assertTrue(is_viable)

        # Decayed probability on attempt 2: 0.70 * (1 - 0.25) = 0.525 -> Python banker's rounds to 0.52
        prob2, exp_val2, cost2, _ = calculate_recovery_economics(
            amount=amount,
            category=FailureCategory.TRANSIENT,
            attempt_number=2,
            config=self.config,
        )
        self.assertEqual(prob2, 0.52)
        self.assertEqual(exp_val2, round(5000.0 * 0.52, 2))

    def test_deterministic_identical_input_produces_identical_output(self):
        """Test that identical input context produces strictly identical decisions."""
        ctx = RecoveryContext(
            payment_attempt={'id': 12},
            amount=4200.0,
            failure_code='GATEWAY_ERROR',
            failure_reason='Internal bank gateway error',
            attempt_number=1,
            status='FAILED',
        )
        d1 = evaluate_recovery(ctx, self.config)
        d2 = evaluate_recovery(ctx, self.config)

        self.assertEqual(d1.to_dict(), d2.to_dict())
        self.assertEqual(d1.policy_version, POLICY_VERSION)
        self.assertEqual(d1.rules_evaluated, d2.rules_evaluated)

    def test_policy_version_and_rules_evaluated_included(self):
        """Test that policy_version and evaluated rules are always populated in decision."""
        ctx = RecoveryContext(
            payment_attempt={'id': 13},
            amount=1800.0,
            failure_code='INSUFFICIENT_FUNDS',
            attempt_number=1,
            status='FAILED',
        )
        decision = evaluate_recovery(ctx, self.config)

        self.assertEqual(decision.policy_version, "RECOVERAI_POLICY_V1")
        self.assertIsInstance(decision.rules_evaluated, list)
        self.assertGreaterEqual(len(decision.rules_evaluated), 7)
        self.assertTrue(any("CHECK_ALREADY_PAID" in r for r in decision.rules_evaluated))
        self.assertTrue(any("EVALUATE_ECONOMICS" in r for r in decision.rules_evaluated))

    def test_from_attempt_id_and_apply_decision_persistence(self):
        """Test context hydration from SQLite database and persisting decision outcome."""
        attempt_id, rental_id, user_id = self._create_sample_db_records(
            amount=4000.0,
            attempt_number=1,
            status='FAILED',
            failure_code='GATEWAY_TIMEOUT',
        )

        # 1. Hydrate context from database
        ctx = RecoveryContext.from_attempt_id(attempt_id)
        self.assertIsNotNone(ctx)
        self.assertEqual(ctx.amount, 4000.0)
        self.assertEqual(ctx.failure_code, 'GATEWAY_TIMEOUT')
        self.assertEqual(ctx.attempt_number, 1)
        self.assertIsNotNone(ctx.customer)
        self.assertEqual(ctx.customer['name'], 'Farmer Dev')

        # 2. Pure evaluation
        decision = evaluate_recovery(ctx, self.config)
        self.assertEqual(decision.decision, RecoveryAction.RETRY)

        # Before persistence, attempt in DB has not changed
        initial_attempt = get_payment_attempt_by_id(attempt_id)
        self.assertIsNone(initial_attempt['recovery_action'])

        # 3. Explicit persistence
        persisted = apply_decision_to_attempt(attempt_id, decision)
        self.assertTrue(persisted)

        updated_attempt = get_payment_attempt_by_id(attempt_id)
        self.assertEqual(updated_attempt['recovery_status'], 'ACTION_SELECTED')
        self.assertEqual(updated_attempt['recovery_action'], RecoveryAction.RETRY)
        self.assertEqual(updated_attempt['risk_level'], RiskLevel.LOW)
        self.assertEqual(updated_attempt['expected_recovery_value'], decision.expected_recovery_value)
        self.assertIn("Automated retry is economically viable", updated_attempt['recovery_reason'])


if __name__ == '__main__':
    unittest.main()
