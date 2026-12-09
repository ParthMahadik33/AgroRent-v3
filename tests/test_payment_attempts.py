"""
Automated unit tests for RecoverAI foundational persistence layer:
- Table creation and migration idempotency
- Payment attempt creation
- Auto-incrementing attempt_number per rental
- Failure state updates
- Recovery state and outcome recording
- Razorpay order ID and status queries
- External connection/transaction management
"""

import os
import tempfile
import unittest
import sqlite3

import backend.database as database
from backend.database import (
    PaymentAttemptStatus,
    RecoveryStatus,
    PAYMENT_STATUS_CREATED,
    PAYMENT_STATUS_FAILED,
    PAYMENT_STATUS_PAID,
    RECOVERY_STATUS_NOT_ELIGIBLE,
    RECOVERY_STATUS_PENDING,
    RECOVERY_STATUS_DIAGNOSING,
    RECOVERY_STATUS_ACTION_SELECTED,
    RECOVERY_STATUS_ACTIONED,
    RECOVERY_STATUS_RECOVERED,
    init_db,
    get_db,
    create_payment_attempt,
    get_payment_attempt_by_id,
    get_payment_attempts_by_rental_id,
    get_latest_payment_attempt_for_rental,
    get_payment_attempts_by_order_id,
    get_payment_attempt_by_order_id,
    get_payment_attempt_by_payment_id,
    get_payment_attempts_by_recovery_status,
    update_payment_attempt_status,
    update_recovery_state,
    record_recovery_outcome,
)


class TestPaymentAttemptsPersistence(unittest.TestCase):
    def setUp(self):
        # Create an isolated temporary database for each test
        self.temp_file = tempfile.NamedTemporaryFile(suffix='.db', delete=False)
        self.temp_file.close()
        self.orig_db = database.DATABASE
        database.DATABASE = self.temp_file.name
        init_db()

    def tearDown(self):
        database.DATABASE = self.orig_db
        if os.path.exists(self.temp_file.name):
            try:
                os.remove(self.temp_file.name)
            except OSError:
                pass

    def _create_sample_rental(self, amount=2500.0) -> int:
        """Helper to create a sample user, listing, and rental record."""
        conn = get_db()
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO users (name, email, password) VALUES ('Farmer Ramesh', 'ramesh@example.com', 'secret')"
        )
        user_id = cursor.lastrowid

        cursor.execute("""
            INSERT INTO listings (
                user_id, owner_name, phone, contact_method, category,
                equipment_name, brand, condition, state, district,
                village_city, pincode, service_radius, pricing_type,
                price, available_from, transport_included, title, description
            ) VALUES (?, 'Owner Suresh', '9876543210', 'Call', 'Tractor',
                      'Mahindra 575 DI', 'Mahindra', 'Good', 'Maharashtra', 'Pune',
                      'Baramati', '413102', '25km', 'Per day',
                      2500.0, '2024-01-01', 'Yes', 'Mahindra Tractor', 'Great condition')
        """, (user_id,))
        listing_id = cursor.lastrowid

        cursor.execute("""
            INSERT INTO rentals (
                user_id, listing_id, start_date, end_date, days,
                total_amount, status, renter_address, location_of_use
            ) VALUES (?, ?, '2024-06-01', '2024-06-02', 1, ?, 'Pending', 'Farm 1', 'Farm 1')
        """, (user_id, listing_id, amount))
        rental_id = cursor.lastrowid

        conn.commit()
        conn.close()
        return rental_id

    def test_create_payment_attempt(self):
        """Test creating a single payment attempt with default and explicit fields."""
        rental_id = self._create_sample_rental(amount=3000.0)

        attempt_id = create_payment_attempt(
            rental_id=rental_id,
            amount=3000.0,
            currency='INR',
            razorpay_order_id='order_test_1001',
            status=PAYMENT_STATUS_CREATED,
            recovery_status=RECOVERY_STATUS_PENDING,
        )

        self.assertIsNotNone(attempt_id)
        self.assertGreater(attempt_id, 0)

        attempt = get_payment_attempt_by_id(attempt_id)
        self.assertIsNotNone(attempt)
        self.assertEqual(attempt['id'], attempt_id)
        self.assertEqual(attempt['rental_id'], rental_id)
        self.assertEqual(attempt['amount'], 3000.0)
        self.assertEqual(attempt['currency'], 'INR')
        self.assertEqual(attempt['razorpay_order_id'], 'order_test_1001')
        self.assertIsNone(attempt['razorpay_payment_id'])
        self.assertEqual(attempt['status'], PAYMENT_STATUS_CREATED)
        self.assertEqual(attempt['attempt_number'], 1)
        self.assertEqual(attempt['recovery_status'], RECOVERY_STATUS_PENDING)
        self.assertIsNotNone(attempt['created_at'])
        self.assertIsNotNone(attempt['updated_at'])
        self.assertIsNone(attempt['resolved_at'])

    def test_multiple_attempts_for_one_rental(self):
        """Test that multiple attempts for the same rental auto-increment attempt_number."""
        rental_id = self._create_sample_rental(amount=5000.0)

        id1 = create_payment_attempt(
            rental_id=rental_id,
            amount=5000.0,
            razorpay_order_id='order_first_try',
            status=PaymentAttemptStatus.FAILED,
            failure_code='BAD_REQUEST_ERROR',
            failure_reason='Card declined by issuing bank',
        )

        id2 = create_payment_attempt(
            rental_id=rental_id,
            amount=5000.0,
            razorpay_order_id='order_second_try',
            status=PaymentAttemptStatus.FAILED,
            failure_code='GATEWAY_TIMEOUT',
            failure_reason='Network timed out during 3DS OTP',
        )

        id3 = create_payment_attempt(
            rental_id=rental_id,
            amount=5000.0,
            razorpay_order_id='order_third_try',
            status=PaymentAttemptStatus.PAID,
            razorpay_payment_id='pay_third_success_999',
        )

        attempts = get_payment_attempts_by_rental_id(rental_id)
        self.assertEqual(len(attempts), 3)

        self.assertEqual(attempts[0]['id'], id1)
        self.assertEqual(attempts[0]['attempt_number'], 1)
        self.assertEqual(attempts[0]['status'], PaymentAttemptStatus.FAILED)

        self.assertEqual(attempts[1]['id'], id2)
        self.assertEqual(attempts[1]['attempt_number'], 2)
        self.assertEqual(attempts[1]['status'], PaymentAttemptStatus.FAILED)

        self.assertEqual(attempts[2]['id'], id3)
        self.assertEqual(attempts[2]['attempt_number'], 3)
        self.assertEqual(attempts[2]['status'], PaymentAttemptStatus.PAID)

        # Test fetching the latest attempt for the rental
        latest = get_latest_payment_attempt_for_rental(rental_id)
        self.assertIsNotNone(latest)
        self.assertEqual(latest['id'], id3)
        self.assertEqual(latest['attempt_number'], 3)

    def test_update_failure_state(self):
        """Test updating an attempt from CREATED to FAILED with failure metadata."""
        rental_id = self._create_sample_rental(amount=1800.0)

        attempt_id = create_payment_attempt(
            rental_id=rental_id,
            amount=1800.0,
            razorpay_order_id='order_fail_test_1',
            status=PaymentAttemptStatus.CREATED,
        )

        initial = get_payment_attempt_by_id(attempt_id)
        self.assertEqual(initial['status'], PaymentAttemptStatus.CREATED)
        self.assertIsNone(initial['failure_code'])

        # Update failure state
        success = update_payment_attempt_status(
            attempt_id=attempt_id,
            status=PaymentAttemptStatus.FAILED,
            razorpay_payment_id='pay_failed_123',
            failure_code='INSUFFICIENT_FUNDS',
            failure_reason='Customer account has insufficient funds',
            failure_source='customer',
        )
        self.assertTrue(success)

        updated = get_payment_attempt_by_id(attempt_id)
        self.assertEqual(updated['status'], PaymentAttemptStatus.FAILED)
        self.assertEqual(updated['razorpay_payment_id'], 'pay_failed_123')
        self.assertEqual(updated['failure_code'], 'INSUFFICIENT_FUNDS')
        self.assertEqual(updated['failure_reason'], 'Customer account has insufficient funds')
        self.assertEqual(updated['failure_source'], 'customer')
        self.assertIsNotNone(updated['updated_at'])

    def test_update_recovery_state(self):
        """Test diagnosing and selecting recovery action state."""
        rental_id = self._create_sample_rental(amount=4200.0)

        attempt_id = create_payment_attempt(
            rental_id=rental_id,
            amount=4200.0,
            razorpay_order_id='order_rec_test_1',
            status=PaymentAttemptStatus.FAILED,
            recovery_status=RecoveryStatus.PENDING,
        )

        # Diagnosing state
        self.assertTrue(update_recovery_state(
            attempt_id=attempt_id,
            recovery_status=RecoveryStatus.DIAGNOSING,
            risk_level='LOW',
            expected_recovery_value=4200.0,
        ))

        mid_state = get_payment_attempt_by_id(attempt_id)
        self.assertEqual(mid_state['recovery_status'], RecoveryStatus.DIAGNOSING)
        self.assertEqual(mid_state['risk_level'], 'LOW')
        self.assertEqual(mid_state['expected_recovery_value'], 4200.0)

        # Action selected state
        self.assertTrue(update_recovery_state(
            attempt_id=attempt_id,
            recovery_status=RecoveryStatus.ACTION_SELECTED,
            recovery_action='INSTANT_RETRY_LINK',
            recovery_reason='Transient gateway timeout; payment link dispatched to WhatsApp',
        ))

        action_state = get_payment_attempt_by_id(attempt_id)
        self.assertEqual(action_state['recovery_status'], RecoveryStatus.ACTION_SELECTED)
        self.assertEqual(action_state['recovery_action'], 'INSTANT_RETRY_LINK')
        self.assertIn('WhatsApp', action_state['recovery_reason'])

    def test_record_recovery_outcome(self):
        """Test marking a recovery attempt as RECOVERED with resolved_at."""
        rental_id = self._create_sample_rental(amount=3500.0)

        attempt_id = create_payment_attempt(
            rental_id=rental_id,
            amount=3500.0,
            razorpay_order_id='order_resolved_test',
            status=PaymentAttemptStatus.FAILED,
            recovery_status=RecoveryStatus.ACTIONED,
            recovery_action='WHATSAPP_RECOVERY_LINK',
        )

        # Record outcome as RECOVERED
        outcome_success = record_recovery_outcome(
            attempt_id=attempt_id,
            recovery_status=RecoveryStatus.RECOVERED,
            recovery_reason='Customer completed checkout via recovered payment link',
        )
        self.assertTrue(outcome_success)

        resolved = get_payment_attempt_by_id(attempt_id)
        self.assertEqual(resolved['recovery_status'], RecoveryStatus.RECOVERED)
        self.assertIsNotNone(resolved['resolved_at'])
        self.assertEqual(
            resolved['recovery_reason'],
            'Customer completed checkout via recovered payment link'
        )

    def test_query_by_razorpay_order_id(self):
        """Test querying attempts by Razorpay order ID (both singular latest and list)."""
        rental_id = self._create_sample_rental(amount=2000.0)
        order_id = 'order_unique_rzp_9999'

        id1 = create_payment_attempt(
            rental_id=rental_id,
            amount=2000.0,
            razorpay_order_id=order_id,
            status=PaymentAttemptStatus.CREATED,
        )

        id2 = create_payment_attempt(
            rental_id=rental_id,
            amount=2000.0,
            razorpay_order_id=order_id,
            status=PaymentAttemptStatus.FAILED,
        )

        # List query
        attempts = get_payment_attempts_by_order_id(order_id)
        self.assertEqual(len(attempts), 2)
        self.assertEqual([a['id'] for a in attempts], [id1, id2])

        # Latest query
        latest = get_payment_attempt_by_order_id(order_id)
        self.assertIsNotNone(latest)
        self.assertEqual(latest['id'], id2)
        self.assertEqual(latest['status'], PaymentAttemptStatus.FAILED)

        # Non-existent order ID
        self.assertEqual(len(get_payment_attempts_by_order_id('order_nonexistent')), 0)
        self.assertIsNone(get_payment_attempt_by_order_id('order_nonexistent'))

    def test_query_by_payment_id_and_recovery_status(self):
        """Test querying by Razorpay payment ID and filtering by recovery status."""
        rental_id = self._create_sample_rental(amount=1500.0)

        attempt_id = create_payment_attempt(
            rental_id=rental_id,
            amount=1500.0,
            razorpay_order_id='order_pay_query',
            razorpay_payment_id='pay_live_unique_555',
            status=PaymentAttemptStatus.PAID,
            recovery_status=RecoveryStatus.RECOVERED,
        )

        by_pay_id = get_payment_attempt_by_payment_id('pay_live_unique_555')
        self.assertIsNotNone(by_pay_id)
        self.assertEqual(by_pay_id['id'], attempt_id)

        # Query by recovery status
        recovered_list = get_payment_attempts_by_recovery_status(RecoveryStatus.RECOVERED)
        self.assertGreaterEqual(len(recovered_list), 1)
        self.assertTrue(any(a['id'] == attempt_id for a in recovered_list))

    def test_schema_indexes_and_idempotency(self):
        """Verify that indexes exist and running init_db() multiple times is safe."""
        conn = get_db()
        cursor = conn.execute("PRAGMA index_list('payment_attempts')")
        index_names = {row['name'] for row in cursor.fetchall()}
        conn.close()

        expected_indexes = {
            'idx_payment_attempts_rental_id',
            'idx_payment_attempts_order_id',
            'idx_payment_attempts_payment_id',
            'idx_payment_attempts_status',
            'idx_payment_attempts_recovery_status',
        }
        for idx in expected_indexes:
            self.assertIn(idx, index_names, f"Missing index: {idx}")

        # Idempotency check: running init_db() again should not fail
        try:
            init_db()
        except Exception as e:
            self.fail(f"init_db() is not idempotent: {e}")

    def test_transaction_rollback_with_external_conn(self):
        """Verify that callers can manage transactions with an external connection."""
        rental_id = self._create_sample_rental(amount=7000.0)

        conn = get_db()
        attempt_id = create_payment_attempt(
            rental_id=rental_id,
            amount=7000.0,
            razorpay_order_id='order_rollback_test',
            conn=conn,
        )
        # Roll back without committing
        conn.rollback()
        conn.close()

        # The attempt should not exist in the database
        attempt = get_payment_attempt_by_id(attempt_id)
        self.assertIsNone(attempt)


if __name__ == '__main__':
    unittest.main()
