"""
Automated unit and integration tests for RecoverAI Recovery Orchestrator & Action Execution Layer:
1. Failed payment -> RETRY flow
2. Failed payment -> CREATE_PAYMENT_LINK flow
3. Failed payment -> NUDGE_CUSTOMER flow
4. Fraud / dispute -> ESCALATE flow
5. Uneconomic payment -> STOP flow
6. Already paid -> no-op / skip
7. Retry creates a new payment attempt while original attempt remains unchanged
8. Payment link creation is idempotent (no duplicate links in Razorpay)
9. Duplicate nudge is prevented
10. Opted-out customer never receives a nudge
11. Escalation creates structured merchant review item
12. STOP causes zero external calls
13. Payment link uses trusted database amount (never untrusted LLM amount)
14. Advisory AI cannot bypass deterministic policy boundaries
15. Recovery is only marked RECOVERED after webhook resolution
16. Failed recovery action records failure in audit trail
17. Full process_recovery_attempt() flow
18. Duplicate orchestrator invocation is idempotent
"""

import json
import os
import tempfile
import unittest

import backend.database as database
from backend.database import (
    init_db,
    get_db,
    create_payment_attempt,
    get_payment_attempt_by_id,
    PaymentAttemptStatus,
    RecoveryStatus,
    get_recovery_payment_link_by_attempt_id,
    get_recovery_nudges_by_attempt_id,
    get_recovery_escalation_by_attempt_id,
)
from backend.features.recoverai import (
    POLICY_VERSION,
    RecoveryAction,
    FailureCategory,
    RiskLevel,
    PolicyConfig,
    RecoveryContext,
    RecoveryDecision,
    RecommendedIntervention,
    AIDiagnosisResult,
    StubLLMProvider,
    DiagnosisCache,
    process_recovery_attempt,
    execute_retry,
    execute_payment_link,
    execute_nudge,
    execute_escalation,
    execute_stop,
    get_audit_trail,
)


# ==============================================================================
# Mocks for Razorpay and WhatsApp
# ==============================================================================

class MockRazorpayOrder:
    def __init__(self, should_fail=False):
        self.created_orders = []
        self.should_fail = should_fail

    def create(self, data):
        if self.should_fail:
            raise RuntimeError("Razorpay gateway connectivity error")
        order_id = f"order_mock_{len(self.created_orders) + 1}"
        record = {"id": order_id, **data}
        self.created_orders.append(record)
        return record


class MockRazorpayPaymentLink:
    def __init__(self, should_fail=False):
        self.created_links = []
        self.should_fail = should_fail

    def create(self, data):
        if self.should_fail:
            raise RuntimeError("Razorpay payment link service unavailable")
        link_id = f"plink_mock_{len(self.created_links) + 1}"
        record = {
            "id": link_id,
            "short_url": f"https://rzp.io/i/{link_id}",
            **data,
        }
        self.created_links.append(record)
        return record


class MockRazorpayClient:
    def __init__(self, order_fail=False, link_fail=False):
        self.order = MockRazorpayOrder(should_fail=order_fail)
        self.payment_link = MockRazorpayPaymentLink(should_fail=link_fail)


class MockWhatsAppSender:
    def __init__(self, should_fail=False):
        self.sent_messages = []
        self.should_fail = should_fail

    def __call__(self, to_phone, message):
        if self.should_fail:
            raise RuntimeError("Twilio network timeout")
        self.sent_messages.append({"to": to_phone, "body": message})


# ==============================================================================
# Test Suite
# ==============================================================================

class TestRecoveryOrchestrator(unittest.TestCase):
    def setUp(self):
        # Create an isolated temporary database for each test
        self.temp_file = tempfile.NamedTemporaryFile(suffix='.db', delete=False)
        self.temp_file.close()
        self.orig_db = database.DATABASE
        database.DATABASE = self.temp_file.name
        init_db()

        # Seed minimal user, listing, and rental records
        conn = get_db()
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO users (id, name, email, phone, password) VALUES (?, ?, ?, ?, ?)",
            (1, "Ramesh Patil", "ramesh@example.com", "+919876543210", "hashed_pass")
        )
        cursor.execute("""
            INSERT INTO listings (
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
            INSERT INTO rentals (
                id, user_id, listing_id, start_date, end_date, days,
                total_amount, status, renter_address, location_of_use
            ) VALUES (10, 1, 1, '2026-09-01', '2026-09-03', 2, 3000.0, 'Pending', 'Farm Field 2', 'Baramati')
        """)
        conn.commit()
        conn.close()

        self.config = PolicyConfig(
            min_amount_threshold=50.0,
            high_value_threshold=10000.0,
            max_retry_attempts=3,
            estimated_recovery_cost=10.0,
            max_message_length=400,
        )

        self.mock_razorpay = MockRazorpayClient()
        self.mock_whatsapp = MockWhatsAppSender()
        self.mock_provider = StubLLMProvider()

    def tearDown(self):
        database.DATABASE = self.orig_db
        if os.path.exists(self.temp_file.name):
            try:
                os.remove(self.temp_file.name)
            except OSError:
                pass

    # -------------------------------------------------------------------------
    # 1. Failed payment -> RETRY flow
    # -------------------------------------------------------------------------
    def test_failed_payment_retry_flow(self):
        # Create attempt 1 with transient error
        att_id = create_payment_attempt(
            rental_id=10,
            amount=3000.0,
            status=PaymentAttemptStatus.FAILED,
            failure_code="gateway_timeout",
            failure_reason="Bank server timed out during handoff",
            attempt_number=1,
            recovery_status=RecoveryStatus.PENDING,
        )

        result = process_recovery_attempt(
            attempt_id=att_id,
            provider=self.mock_provider,
            config_obj=self.config,
            razorpay_client=self.mock_razorpay,
            whatsapp_sender=self.mock_whatsapp,
        )

        self.assertEqual(result.status, "SUCCESS")
        self.assertEqual(result.action_taken, RecoveryAction.RETRY)
        self.assertTrue(result.policy_decision.eligible)
        self.assertEqual(len(self.mock_razorpay.order.created_orders), 1)

        # Verify new attempt was created
        new_att_id = result.action_details["new_attempt_id"]
        new_att = dict(get_payment_attempt_by_id(new_att_id))
        self.assertEqual(new_att["rental_id"], 10)
        self.assertEqual(new_att["attempt_number"], 2)
        self.assertEqual(new_att["parent_attempt_id"], att_id)
        self.assertEqual(new_att["status"], PaymentAttemptStatus.CREATED)
        self.assertEqual(new_att["recovery_status"], RecoveryStatus.PENDING)

        # Verify original attempt is unchanged in failure info, marked ACTIONED
        old_att = dict(get_payment_attempt_by_id(att_id))
        self.assertEqual(old_att["status"], PaymentAttemptStatus.FAILED)
        self.assertEqual(old_att["failure_code"], "gateway_timeout")
        self.assertEqual(old_att["recovery_status"], RecoveryStatus.ACTIONED)
        self.assertEqual(old_att["recovery_action"], RecoveryAction.RETRY)

    # -------------------------------------------------------------------------
    # 2. Failed payment -> CREATE_PAYMENT_LINK flow
    # -------------------------------------------------------------------------
    def test_failed_payment_payment_link_flow(self):
        # Card expired failure
        att_id = create_payment_attempt(
            rental_id=10,
            amount=3000.0,
            status=PaymentAttemptStatus.FAILED,
            failure_code="card_declined",
            failure_reason="Card expired on file",
            attempt_number=1,
            recovery_status=RecoveryStatus.PENDING,
        )

        plink_provider = StubLLMProvider(response=json.dumps({
            "diagnosis": "Card declined by issuer",
            "failure_category": "CUSTOMER_ACTIONABLE",
            "confidence": 0.85,
            "likely_cause": "Card declined",
            "recommended_intervention": "PAYMENT_LINK",
            "customer_explanation": "Card was declined. Use the payment link to pay via UPI or netbanking.",
            "merchant_explanation": "Card issue diagnosed",
            "reasoning_factors": ["Card declined"],
        }))

        result = process_recovery_attempt(
            attempt_id=att_id,
            provider=plink_provider,
            config_obj=self.config,
            razorpay_client=self.mock_razorpay,
            whatsapp_sender=self.mock_whatsapp,
        )

        self.assertEqual(result.status, "SUCCESS")
        self.assertEqual(result.action_taken, RecoveryAction.CREATE_PAYMENT_LINK)
        self.assertEqual(len(self.mock_razorpay.payment_link.created_links), 1)

        # Verify database record in recovery_payment_links
        plink_row = get_recovery_payment_link_by_attempt_id(att_id)
        self.assertIsNotNone(plink_row)
        self.assertEqual(float(plink_row["amount"]), 3000.0)
        self.assertIn("rzp.io", plink_row["payment_link_url"])

        # Verify attempt recovery_status is ACTIONED
        att = dict(get_payment_attempt_by_id(att_id))
        self.assertEqual(att["recovery_status"], RecoveryStatus.ACTIONED)
        self.assertEqual(att["recovery_action"], RecoveryAction.CREATE_PAYMENT_LINK)

    # -------------------------------------------------------------------------
    # 3. Failed payment -> NUDGE_CUSTOMER flow
    # -------------------------------------------------------------------------
    def test_failed_payment_nudge_flow(self):
        # Insufficient funds error
        att_id = create_payment_attempt(
            rental_id=10,
            amount=3000.0,
            status=PaymentAttemptStatus.FAILED,
            failure_code="insufficient_funds",
            failure_reason="Account balance low",
            attempt_number=1,
            recovery_status=RecoveryStatus.PENDING,
        )

        nudge_provider = StubLLMProvider(response=json.dumps({
            "diagnosis": "Low balance in customer bank account",
            "failure_category": "CUSTOMER_ACTIONABLE",
            "confidence": 0.85,
            "likely_cause": "Low balance",
            "recommended_intervention": "NUDGE",
            "customer_explanation": "Please verify your account balance and retry payment.",
            "merchant_explanation": "Customer balance low",
            "reasoning_factors": ["Insufficient funds"],
        }))

        result = process_recovery_attempt(
            attempt_id=att_id,
            provider=nudge_provider,
            config_obj=self.config,
            razorpay_client=self.mock_razorpay,
            whatsapp_sender=self.mock_whatsapp,
        )

        self.assertEqual(result.status, "SUCCESS")
        self.assertEqual(result.action_taken, RecoveryAction.NUDGE_CUSTOMER)
        self.assertEqual(len(self.mock_whatsapp.sent_messages), 1)

        msg = self.mock_whatsapp.sent_messages[0]
        self.assertEqual(msg["to"], "+919876543210")
        self.assertIn("AgroRent", msg["body"])
        self.assertNotIn("PAID", msg["body"].split("\n")[0])  # Never claims paid
        self.assertNotIn("cvv", msg["body"].lower())

        # Verify nudge recorded in recovery_nudges
        nudges = get_recovery_nudges_by_attempt_id(att_id)
        self.assertEqual(len(nudges), 1)
        self.assertEqual(nudges[0]["delivery_status"], "SENT")

    # -------------------------------------------------------------------------
    # 4. Fraud / dispute -> ESCALATE flow
    # -------------------------------------------------------------------------
    def test_fraud_escalate_flow(self):
        att_id = create_payment_attempt(
            rental_id=10,
            amount=3000.0,
            status=PaymentAttemptStatus.FAILED,
            failure_code="fraud_suspected",
            failure_reason="Stolen card reported by network",
            attempt_number=1,
            recovery_status=RecoveryStatus.PENDING,
        )

        result = process_recovery_attempt(
            attempt_id=att_id,
            provider=self.mock_provider,
            config_obj=self.config,
            razorpay_client=self.mock_razorpay,
            whatsapp_sender=self.mock_whatsapp,
            fraud_signals_override=["stolen_card_blacklisted"],
        )

        self.assertEqual(result.status, "SUCCESS")
        self.assertEqual(result.action_taken, RecoveryAction.ESCALATE)
        self.assertFalse(result.policy_decision.eligible)

        # Zero customer contact
        self.assertEqual(len(self.mock_whatsapp.sent_messages), 0)
        # Zero payment orders/links created
        self.assertEqual(len(self.mock_razorpay.order.created_orders), 0)
        self.assertEqual(len(self.mock_razorpay.payment_link.created_links), 0)

        # Escalation review item created
        esc_row = get_recovery_escalation_by_attempt_id(att_id)
        self.assertIsNotNone(esc_row)
        self.assertEqual(esc_row["status"], "OPEN")
        self.assertEqual(esc_row["risk_level"], RiskLevel.CRITICAL)

        # Attempt marked ESCALATED
        att = dict(get_payment_attempt_by_id(att_id))
        self.assertEqual(att["recovery_status"], RecoveryStatus.ESCALATED)

    # -------------------------------------------------------------------------
    # 5. Uneconomic payment -> STOP flow
    # -------------------------------------------------------------------------
    def test_uneconomic_payment_stop_flow(self):
        # Amount ₹25 < min threshold ₹50
        att_id = create_payment_attempt(
            rental_id=10,
            amount=25.0,
            status=PaymentAttemptStatus.FAILED,
            failure_code="gateway_timeout",
            attempt_number=1,
            recovery_status=RecoveryStatus.PENDING,
        )

        result = process_recovery_attempt(
            attempt_id=att_id,
            provider=self.mock_provider,
            config_obj=self.config,
            razorpay_client=self.mock_razorpay,
            whatsapp_sender=self.mock_whatsapp,
        )

        self.assertEqual(result.status, "SUCCESS")
        self.assertEqual(result.action_taken, RecoveryAction.STOP)
        self.assertFalse(result.policy_decision.eligible)

        # Zero external side effects
        self.assertEqual(len(self.mock_razorpay.order.created_orders), 0)
        self.assertEqual(len(self.mock_razorpay.payment_link.created_links), 0)
        self.assertEqual(len(self.mock_whatsapp.sent_messages), 0)

        att = dict(get_payment_attempt_by_id(att_id))
        self.assertEqual(att["recovery_status"], RecoveryStatus.STOPPED)

    # -------------------------------------------------------------------------
    # 6. Already paid -> no-op / skip
    # -------------------------------------------------------------------------
    def test_already_paid_noop(self):
        att_id = create_payment_attempt(
            rental_id=10,
            amount=3000.0,
            status=PaymentAttemptStatus.PAID,
            attempt_number=1,
            recovery_status=RecoveryStatus.RECOVERED,
        )

        result = process_recovery_attempt(
            attempt_id=att_id,
            provider=self.mock_provider,
            config_obj=self.config,
            razorpay_client=self.mock_razorpay,
            whatsapp_sender=self.mock_whatsapp,
        )

        self.assertEqual(result.status, "SKIPPED")
        self.assertTrue(result.is_idempotent_skip)
        self.assertEqual(len(self.mock_razorpay.order.created_orders), 0)
        self.assertEqual(len(self.mock_whatsapp.sent_messages), 0)

    # -------------------------------------------------------------------------
    # 7. Payment link creation is idempotent
    # -------------------------------------------------------------------------
    def test_payment_link_creation_is_idempotent(self):
        att_id = create_payment_attempt(
            rental_id=10,
            amount=3000.0,
            status=PaymentAttemptStatus.FAILED,
            failure_code="card_declined",
            attempt_number=1,
        )

        ctx = RecoveryContext(
            payment_attempt={"id": att_id, "amount": 3000.0},
            rental={"id": 10},
            customer={"name": "Ramesh", "email": "ramesh@example.com", "phone": "+919876543210"},
            amount=3000.0,
        )
        pol_dec = RecoveryDecision(
            eligible=True,
            decision=RecoveryAction.CREATE_PAYMENT_LINK,
            reason="Card declined",
            failure_category=FailureCategory.CUSTOMER_ACTIONABLE,
            risk_level=RiskLevel.LOW,
            expected_recovery_value=1500.0,
            estimated_recovery_cost=3.0,
            estimated_recovery_probability=0.5,
        )

        # Call 1: creates link in Razorpay
        res_1 = execute_payment_link(ctx, pol_dec, razorpay_client=self.mock_razorpay)
        self.assertFalse(res_1["is_duplicate"])
        self.assertEqual(len(self.mock_razorpay.payment_link.created_links), 1)

        # Call 2: detects existing link in DB, does NOT call Razorpay again
        res_2 = execute_payment_link(ctx, pol_dec, razorpay_client=self.mock_razorpay)
        self.assertTrue(res_2["is_duplicate"])
        self.assertEqual(len(self.mock_razorpay.payment_link.created_links), 1)
        self.assertEqual(res_1["payment_link_id"], res_2["payment_link_id"])

    # -------------------------------------------------------------------------
    # 8. Duplicate nudge is prevented
    # -------------------------------------------------------------------------
    def test_duplicate_nudge_prevented(self):
        att_id = create_payment_attempt(
            rental_id=10,
            amount=3000.0,
            status=PaymentAttemptStatus.FAILED,
            failure_code="insufficient_funds",
            attempt_number=1,
        )

        ctx = RecoveryContext(
            payment_attempt={"id": att_id, "amount": 3000.0},
            rental={"id": 10},
            customer={"phone": "+919876543210"},
            amount=3000.0,
        )
        pol_dec = RecoveryDecision(
            eligible=True,
            decision=RecoveryAction.NUDGE_CUSTOMER,
            reason="Insufficient funds",
            failure_category=FailureCategory.CUSTOMER_ACTIONABLE,
            risk_level=RiskLevel.LOW,
            expected_recovery_value=1500.0,
            estimated_recovery_cost=1.5,
            estimated_recovery_probability=0.5,
        )

        # Send 1
        res_1 = execute_nudge(ctx, pol_dec, whatsapp_sender=self.mock_whatsapp)
        self.assertFalse(res_1["skipped"])
        self.assertEqual(len(self.mock_whatsapp.sent_messages), 1)

        # Send 2: Idempotent guard prevents duplicate WhatsApp
        res_2 = execute_nudge(ctx, pol_dec, whatsapp_sender=self.mock_whatsapp)
        self.assertTrue(res_2["skipped"])
        self.assertIn("Duplicate nudge prevented", res_2["reason"])
        self.assertEqual(len(self.mock_whatsapp.sent_messages), 1)

    # -------------------------------------------------------------------------
    # 9. Opted-out customer never receives a nudge
    # -------------------------------------------------------------------------
    def test_opted_out_customer_never_receives_nudge(self):
        att_id = create_payment_attempt(
            rental_id=10,
            amount=3000.0,
            status=PaymentAttemptStatus.FAILED,
            failure_code="insufficient_funds",
            attempt_number=1,
        )

        ctx = RecoveryContext(
            payment_attempt={"id": att_id, "amount": 3000.0},
            rental={"id": 10},
            customer={"phone": "+919876543210"},
            amount=3000.0,
            opt_out=True,  # Explicitly opted out
        )
        pol_dec = RecoveryDecision(
            eligible=True,
            decision=RecoveryAction.NUDGE_CUSTOMER,
            reason="Nudge recommended",
            failure_category=FailureCategory.CUSTOMER_ACTIONABLE,
            risk_level=RiskLevel.LOW,
            expected_recovery_value=1500.0,
            estimated_recovery_cost=1.5,
            estimated_recovery_probability=0.5,
        )

        res = execute_nudge(ctx, pol_dec, whatsapp_sender=self.mock_whatsapp)
        self.assertTrue(res["skipped"])
        self.assertIn("opted out", res["reason"])
        self.assertEqual(len(self.mock_whatsapp.sent_messages), 0)

    # -------------------------------------------------------------------------
    # 10. Payment link uses trusted database amount
    # -------------------------------------------------------------------------
    def test_payment_link_uses_trusted_database_amount(self):
        att_id = create_payment_attempt(
            rental_id=10,
            amount=3000.0,
            status=PaymentAttemptStatus.FAILED,
            failure_code="card_declined",
            attempt_number=1,
        )

        # Untrusted AI diagnosis with hallucinated amount
        untrusted_ai = AIDiagnosisResult(
            diagnosis="Card expired",
            failure_category=FailureCategory.CUSTOMER_ACTIONABLE,
            confidence=0.9,
            likely_cause="Card error",
            recommended_intervention=RecommendedIntervention.PAYMENT_LINK,
            customer_explanation="Please pay ₹1.00",  # Hallucinated cheap amount
            merchant_explanation="Diagnosed",
            reasoning_factors=[],
        )

        result = process_recovery_attempt(
            attempt_id=att_id,
            provider=StubLLMProvider(response=json.dumps(untrusted_ai.to_dict())),
            config_obj=self.config,
            razorpay_client=self.mock_razorpay,
            whatsapp_sender=self.mock_whatsapp,
        )

        created_link = self.mock_razorpay.payment_link.created_links[0]
        # In paise: ₹3000 * 100 = 300000 paise (strictly from DB!)
        self.assertEqual(created_link["amount"], 300000)

    # -------------------------------------------------------------------------
    # 11. AI recommendation cannot bypass deterministic policy
    # -------------------------------------------------------------------------
    def test_ai_recommendation_cannot_bypass_policy(self):
        # Max retries exceeded (attempt 4 > 3)
        att_id = create_payment_attempt(
            rental_id=10,
            amount=3000.0,
            status=PaymentAttemptStatus.FAILED,
            failure_code="gateway_timeout",
            attempt_number=4,
        )

        # AI recommends RETRY eagerly
        ai_diag = json.dumps({
            "diagnosis": "Temporary glitch, keep retrying",
            "failure_category": "TRANSIENT",
            "confidence": 0.95,
            "likely_cause": "Temporary",
            "recommended_intervention": "RETRY",
            "customer_explanation": "Please retry.",
            "merchant_explanation": "Retry.",
            "reasoning_factors": ["High confidence"]
        })

        result = process_recovery_attempt(
            attempt_id=att_id,
            provider=StubLLMProvider(response=ai_diag),
            config_obj=self.config,
            razorpay_client=self.mock_razorpay,
            whatsapp_sender=self.mock_whatsapp,
        )

        # Policy hard stop must be preserved!
        self.assertEqual(result.action_taken, RecoveryAction.STOP)
        self.assertFalse(result.policy_decision.eligible)
        self.assertEqual(len(self.mock_razorpay.order.created_orders), 0)

    # -------------------------------------------------------------------------
    # 12. Recovery is only marked RECOVERED after webhook resolution
    # -------------------------------------------------------------------------
    def test_recovery_is_only_marked_recovered_after_webhook(self):
        # Step 1: Attempt created and failed
        att_id = create_payment_attempt(
            rental_id=10,
            amount=3000.0,
            status=PaymentAttemptStatus.FAILED,
            failure_code="card_declined",
            attempt_number=1,
            recovery_status=RecoveryStatus.PENDING,
        )

        plink_provider = StubLLMProvider(response=json.dumps({
            "diagnosis": "Card declined by issuer",
            "failure_category": "CUSTOMER_ACTIONABLE",
            "confidence": 0.85,
            "likely_cause": "Card declined",
            "recommended_intervention": "PAYMENT_LINK",
            "customer_explanation": "Card was declined.",
            "merchant_explanation": "Card issue",
            "reasoning_factors": ["Card declined"],
        }))

        # Step 2: Orchestrator executes payment link action
        result = process_recovery_attempt(
            attempt_id=att_id,
            provider=plink_provider,
            config_obj=self.config,
            razorpay_client=self.mock_razorpay,
            whatsapp_sender=self.mock_whatsapp,
        )

        # Crucial invariant: Recovery status is ACTIONED, NOT RECOVERED!
        att_after_action = dict(get_payment_attempt_by_id(att_id))
        self.assertEqual(att_after_action["recovery_status"], RecoveryStatus.ACTIONED)
        self.assertIsNone(att_after_action["resolved_at"])

        # Step 3: Now simulate the authoritative Razorpay webhook arriving later
        from backend.database import update_payment_attempt_status, record_recovery_outcome
        update_payment_attempt_status(
            attempt_id=att_id,
            status=PaymentAttemptStatus.PAID,
            razorpay_payment_id="pay_recovered_123",
        )
        record_recovery_outcome(
            attempt_id=att_id,
            recovery_status=RecoveryStatus.RECOVERED,
        )

        # Only now is it RECOVERED
        att_final = dict(get_payment_attempt_by_id(att_id))
        self.assertEqual(att_final["status"], PaymentAttemptStatus.PAID)
        self.assertEqual(att_final["recovery_status"], RecoveryStatus.RECOVERED)
        self.assertIsNotNone(att_final["resolved_at"])

    # -------------------------------------------------------------------------
    # 13. Failed recovery action records failure in audit trail
    # -------------------------------------------------------------------------
    def test_failed_recovery_action_records_failure(self):
        att_id = create_payment_attempt(
            rental_id=10,
            amount=3000.0,
            status=PaymentAttemptStatus.FAILED,
            failure_code="gateway_timeout",
            attempt_number=1,
        )

        # Inject order creation failure into Razorpay client
        failing_razorpay = MockRazorpayClient(order_fail=True)

        with self.assertRaises(RuntimeError):
            process_recovery_attempt(
                attempt_id=att_id,
                provider=self.mock_provider,
                config_obj=self.config,
                razorpay_client=failing_razorpay,
            )

        # Inspect audit trail
        trail = get_audit_trail(att_id)
        action_failed_events = [e for e in trail if e["event_type"] == "ACTION_FAILED"]
        self.assertEqual(len(action_failed_events), 1)
        self.assertIn("Razorpay gateway connectivity error", action_failed_events[0]["reason"])

    # -------------------------------------------------------------------------
    # 14. Duplicate orchestrator invocation is idempotent
    # -------------------------------------------------------------------------
    def test_duplicate_orchestrator_invocation_is_idempotent(self):
        att_id = create_payment_attempt(
            rental_id=10,
            amount=3000.0,
            status=PaymentAttemptStatus.FAILED,
            failure_code="gateway_timeout",
            attempt_number=1,
        )

        # Call 1: Processed
        res_1 = process_recovery_attempt(
            attempt_id=att_id,
            provider=self.mock_provider,
            config_obj=self.config,
            razorpay_client=self.mock_razorpay,
        )
        self.assertEqual(res_1.status, "SUCCESS")
        self.assertFalse(res_1.is_idempotent_skip)
        self.assertEqual(len(self.mock_razorpay.order.created_orders), 1)

        # Call 2: Attempt is already in ACTIONED state -> Skips re-execution!
        res_2 = process_recovery_attempt(
            attempt_id=att_id,
            provider=self.mock_provider,
            config_obj=self.config,
            razorpay_client=self.mock_razorpay,
        )
        self.assertEqual(res_2.status, "SKIPPED")
        self.assertTrue(res_2.is_idempotent_skip)
        self.assertEqual(len(self.mock_razorpay.order.created_orders), 1)  # No second order

    # -------------------------------------------------------------------------
    # 15. Audit trail lifecycle completeness
    # -------------------------------------------------------------------------
    def test_audit_trail_lifecycle(self):
        att_id = create_payment_attempt(
            rental_id=10,
            amount=3000.0,
            status=PaymentAttemptStatus.FAILED,
            failure_code="gateway_timeout",
            attempt_number=1,
        )

        result = process_recovery_attempt(
            attempt_id=att_id,
            provider=self.mock_provider,
            config_obj=self.config,
            razorpay_client=self.mock_razorpay,
        )

        event_types = [e["event_type"] for e in result.audit_trail]
        self.assertIn("DETECTED", event_types)
        self.assertIn("POLICY_EVALUATED", event_types)
        self.assertIn("DIAGNOSED", event_types)
        self.assertIn("ACTION_SELECTED", event_types)
        self.assertIn("ACTION_EXECUTED", event_types)


if __name__ == "__main__":
    unittest.main()
