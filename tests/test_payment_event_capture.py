"""
Automated unit and integration tests for RecoverAI Payment Event Capture layer:
1. Successful order creation creates PAYMENT_ATTEMPT (CREATED, PENDING)
2. Failed payment event updates existing attempt (FAILED, error details, PENDING)
3. Abandoned modal event records ABANDONED (PENDING)
4. Payment success marks attempt PAID (RECOVERED, resolved_at)
5. Duplicate failure event is idempotent
6. Duplicate success callback is idempotent
7. Failure followed by success resolves correctly (FAILED -> PAID)
8. Abandonment after success does not overwrite PAID
9. Modal dismissal after failure preserves FAILED (no downgrade)
10. Endpoint rejects client attempts to set status=PAID
"""

import hashlib
import hmac
import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import backend.database as database
from app import create_app
from backend.config import RAZORPAY_KEY_SECRET
from backend.database import (
    PaymentAttemptStatus,
    RecoveryStatus,
    init_db,
    get_db,
    get_payment_attempt_by_order_id,
    get_payment_attempts_by_order_id,
)


class TestPaymentEventCapture(unittest.TestCase):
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

        # Seed sample user, listing, and rental
        self.user_id, self.listing_id, self.rental_id = self._create_sample_data(amount=3500.0)

    def tearDown(self):
        database.DATABASE = self.orig_db
        if os.path.exists(self.temp_file.name):
            try:
                os.remove(self.temp_file.name)
            except OSError:
                pass

    def _create_sample_data(self, amount=3500.0):
        conn = get_db()
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO users (name, email, phone, password) VALUES ('Farmer Suresh', 'suresh@farm.com', '9876543210', 'hash')"
        )
        user_id = cursor.lastrowid

        cursor.execute("""
            INSERT INTO listings (
                user_id, owner_name, phone, contact_method, category,
                equipment_name, brand, condition, state, district,
                village_city, pincode, service_radius, pricing_type,
                price, available_from, transport_included, title, description
            ) VALUES (?, 'Owner Ramesh', '9123456789', 'Call', 'Tractor',
                      'John Deere 5310', 'John Deere', 'Good', 'Punjab', 'Ludhiana',
                      'Ludhiana', '141001', '25km', 'Per day',
                      3500.0, '2024-01-01', 'Yes', 'John Deere Tractor', '55 HP Tractor')
        """, (user_id,))
        listing_id = cursor.lastrowid

        cursor.execute("""
            INSERT INTO rentals (
                user_id, listing_id, start_date, end_date, days,
                total_amount, status, renter_address, location_of_use
            ) VALUES (?, ?, '2024-06-01', '2024-06-02', 1, ?, 'Pending', 'Farm A', 'Farm A')
        """, (user_id, listing_id, amount))
        rental_id = cursor.lastrowid

        conn.commit()
        conn.close()
        return user_id, listing_id, rental_id

    def _login(self, client, user_id):
        with client.session_transaction() as sess:
            sess['user_id'] = user_id

    def _generate_signature(self, order_id, payment_id):
        secret = RAZORPAY_KEY_SECRET or 'rzp_test_mock_secret_for_tests'
        msg = f"{order_id}|{payment_id}"
        return hmac.new(secret.encode(), msg.encode(), hashlib.sha256).hexdigest()

    @patch('backend.features.payments.routes.RAZORPAY_KEY_SECRET', 'test_secret')
    @patch('backend.features.payments.routes._get_razorpay_client')
    def test_successful_order_creation_creates_payment_attempt(self, mock_client_func):
        """Test that /create_order creates a payment_attempts record with CREATED and PENDING."""
        mock_client = MagicMock()
        mock_client.order.create.return_value = {
            'id': 'order_test_capture_001',
            'amount': 350000,
            'currency': 'INR',
            'status': 'created',
        }
        mock_client_func.return_value = mock_client

        self._login(self.client, self.user_id)

        res = self.client.post('/create_order', json={
            'rental_id': self.rental_id,
            'amount': 3500.0,
        })
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data['success'])
        self.assertEqual(data['order_id'], 'order_test_capture_001')
        self.assertIn('attempt_id', data)

        # Verify attempt in database
        attempt = get_payment_attempt_by_order_id('order_test_capture_001')
        self.assertIsNotNone(attempt)
        self.assertEqual(attempt['rental_id'], self.rental_id)
        self.assertEqual(attempt['amount'], 3500.0)
        self.assertEqual(attempt['currency'], 'INR')
        self.assertEqual(attempt['status'], PaymentAttemptStatus.CREATED)
        self.assertEqual(attempt['recovery_status'], RecoveryStatus.PENDING)
        self.assertEqual(attempt['attempt_number'], 1)

    def test_failed_payment_updates_existing_attempt(self):
        """Test that /api/recovery/payment-event updates attempt to FAILED with error metadata."""
        self._login(self.client, self.user_id)

        # Pre-seed a CREATED payment attempt
        conn = get_db()
        conn.execute("""
            INSERT INTO payment_attempts (
                rental_id, razorpay_order_id, amount, status, recovery_status, attempt_number
            ) VALUES (?, 'order_fail_001', 3500.0, 'CREATED', 'PENDING', 1)
        """, (self.rental_id,))
        conn.commit()
        conn.close()

        # Post payment.failed event
        res = self.client.post('/api/recovery/payment-event', json={
            'event_type': 'payment.failed',
            'razorpay_order_id': 'order_fail_001',
            'razorpay_payment_id': 'pay_failed_test_999',
            'error_code': 'BAD_REQUEST_ERROR',
            'error_description': 'Payment was declined by bank',
            'error_source': 'bank',
            'error_reason': 'payment_failed',
        })
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data['success'])
        self.assertEqual(data['status'], PaymentAttemptStatus.FAILED)
        self.assertEqual(data['recovery_status'], RecoveryStatus.PENDING)

        # Verify attempt state in DB
        attempt = get_payment_attempt_by_order_id('order_fail_001')
        self.assertIsNotNone(attempt)
        self.assertEqual(attempt['status'], PaymentAttemptStatus.FAILED)
        self.assertEqual(attempt['razorpay_payment_id'], 'pay_failed_test_999')
        self.assertEqual(attempt['failure_code'], 'BAD_REQUEST_ERROR')
        self.assertIn('declined by bank', attempt['failure_reason'])
        self.assertEqual(attempt['failure_source'], 'bank')
        self.assertEqual(attempt['recovery_status'], RecoveryStatus.PENDING)

    def test_abandoned_modal_records_abandoned(self):
        """Test that modal.dismissed records attempt as ABANDONED with PENDING recovery."""
        self._login(self.client, self.user_id)

        # Pre-seed a CREATED payment attempt
        conn = get_db()
        conn.execute("""
            INSERT INTO payment_attempts (
                rental_id, razorpay_order_id, amount, status, recovery_status, attempt_number
            ) VALUES (?, 'order_abandon_001', 3500.0, 'CREATED', 'PENDING', 1)
        """, (self.rental_id,))
        conn.commit()
        conn.close()

        res = self.client.post('/api/recovery/payment-event', json={
            'event_type': 'modal.dismissed',
            'razorpay_order_id': 'order_abandon_001',
            'reason': 'User closed payment modal',
        })
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data['success'])
        self.assertEqual(data['status'], PaymentAttemptStatus.ABANDONED)

        attempt = get_payment_attempt_by_order_id('order_abandon_001')
        self.assertEqual(attempt['status'], PaymentAttemptStatus.ABANDONED)
        self.assertEqual(attempt['recovery_status'], RecoveryStatus.PENDING)
        self.assertEqual(attempt['failure_source'], 'customer')

    @patch('backend.features.payments.routes.RAZORPAY_KEY_SECRET', 'test_secret_for_success')
    def test_payment_success_marks_attempt_paid(self):
        """Test that /payment_success marks attempt as PAID, sets RECOVERED, and records resolved_at."""
        self._login(self.client, self.user_id)

        order_id = 'order_success_001'
        payment_id = 'pay_success_123'
        signature = hmac.new('test_secret_for_success'.encode(), f"{order_id}|{payment_id}".encode(), hashlib.sha256).hexdigest()

        # Pre-seed a CREATED payment attempt
        conn = get_db()
        conn.execute("""
            INSERT INTO payment_attempts (
                rental_id, razorpay_order_id, amount, status, recovery_status, attempt_number
            ) VALUES (?, ?, 3500.0, 'CREATED', 'PENDING', 1)
        """, (self.rental_id, order_id))
        conn.commit()
        conn.close()

        res = self.client.post('/payment_success', json={
            'rental_id': self.rental_id,
            'razorpay_order_id': order_id,
            'razorpay_payment_id': payment_id,
            'razorpay_signature': signature,
        })
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.get_json()['success'])

        # Verify payment attempt is PAID and RECOVERED
        attempt = get_payment_attempt_by_order_id(order_id)
        self.assertEqual(attempt['status'], PaymentAttemptStatus.PAID)
        self.assertEqual(attempt['razorpay_payment_id'], payment_id)
        self.assertEqual(attempt['recovery_status'], RecoveryStatus.RECOVERED)
        self.assertIsNotNone(attempt['resolved_at'])

        # Verify rental is Active
        conn = get_db()
        rental = conn.execute('SELECT status, payment_id FROM rentals WHERE id = ?', (self.rental_id,)).fetchone()
        conn.close()
        self.assertEqual(rental['status'], 'Active')
        self.assertEqual(rental['payment_id'], payment_id)

    def test_duplicate_failure_event_is_idempotent(self):
        """Test that duplicate failure callbacks are handled idempotently without error."""
        self._login(self.client, self.user_id)

        order_id = 'order_dup_fail_001'
        conn = get_db()
        conn.execute("""
            INSERT INTO payment_attempts (
                rental_id, razorpay_order_id, amount, status, recovery_status, attempt_number
            ) VALUES (?, ?, 3500.0, 'CREATED', 'PENDING', 1)
        """, (self.rental_id, order_id))
        conn.commit()
        conn.close()

        payload = {
            'event_type': 'payment.failed',
            'razorpay_order_id': order_id,
            'error_code': 'GATEWAY_TIMEOUT',
            'error_description': 'Timeout contacting issuer',
        }

        res1 = self.client.post('/api/recovery/payment-event', json=payload)
        self.assertEqual(res1.status_code, 200)

        # Duplicate event
        res2 = self.client.post('/api/recovery/payment-event', json=payload)
        self.assertEqual(res2.status_code, 200)

        attempts = get_payment_attempts_by_order_id(order_id)
        self.assertEqual(len(attempts), 1)
        self.assertEqual(attempts[0]['status'], PaymentAttemptStatus.FAILED)
        self.assertEqual(attempts[0]['failure_code'], 'GATEWAY_TIMEOUT')

    @patch('backend.features.payments.routes.RAZORPAY_KEY_SECRET', 'test_secret_for_dup_success')
    def test_duplicate_success_callback_is_idempotent(self):
        """Test that duplicate payment_success callbacks are handled cleanly without error."""
        self._login(self.client, self.user_id)

        order_id = 'order_dup_success_001'
        payment_id = 'pay_dup_success_888'
        signature = hmac.new('test_secret_for_dup_success'.encode(), f"{order_id}|{payment_id}".encode(), hashlib.sha256).hexdigest()

        conn = get_db()
        conn.execute("""
            INSERT INTO payment_attempts (
                rental_id, razorpay_order_id, amount, status, recovery_status, attempt_number
            ) VALUES (?, ?, 3500.0, 'CREATED', 'PENDING', 1)
        """, (self.rental_id, order_id))
        conn.commit()
        conn.close()

        payload = {
            'rental_id': self.rental_id,
            'razorpay_order_id': order_id,
            'razorpay_payment_id': payment_id,
            'razorpay_signature': signature,
        }

        res1 = self.client.post('/payment_success', json=payload)
        self.assertEqual(res1.status_code, 200)
        resolved_at_first = get_payment_attempt_by_order_id(order_id)['resolved_at']

        # Duplicate success callback
        res2 = self.client.post('/payment_success', json=payload)
        self.assertEqual(res2.status_code, 200)

        attempt = get_payment_attempt_by_order_id(order_id)
        self.assertEqual(attempt['status'], PaymentAttemptStatus.PAID)
        self.assertEqual(attempt['resolved_at'], resolved_at_first)

    @patch('backend.features.payments.routes.RAZORPAY_KEY_SECRET', 'test_secret_fail_to_success')
    def test_failure_followed_by_success_resolves_correctly(self):
        """Test valid state transition FAILED -> PAID when late payment succeeds."""
        self._login(self.client, self.user_id)

        order_id = 'order_fail_then_success_001'
        conn = get_db()
        conn.execute("""
            INSERT INTO payment_attempts (
                rental_id, razorpay_order_id, amount, status, recovery_status, attempt_number
            ) VALUES (?, ?, 3500.0, 'CREATED', 'PENDING', 1)
        """, (self.rental_id, order_id))
        conn.commit()
        conn.close()

        # 1. Failure event arrives
        self.client.post('/api/recovery/payment-event', json={
            'event_type': 'payment.failed',
            'razorpay_order_id': order_id,
            'error_code': 'CARD_DECLINED',
            'error_description': 'Customer retry required',
        })
        attempt = get_payment_attempt_by_order_id(order_id)
        self.assertEqual(attempt['status'], PaymentAttemptStatus.FAILED)

        # 2. Success arrives afterwards
        payment_id = 'pay_late_retry_success_456'
        signature = hmac.new('test_secret_fail_to_success'.encode(), f"{order_id}|{payment_id}".encode(), hashlib.sha256).hexdigest()

        res = self.client.post('/payment_success', json={
            'rental_id': self.rental_id,
            'razorpay_order_id': order_id,
            'razorpay_payment_id': payment_id,
            'razorpay_signature': signature,
        })
        self.assertEqual(res.status_code, 200)

        # Verify state transitioned cleanly to PAID and RECOVERED
        attempt = get_payment_attempt_by_order_id(order_id)
        self.assertEqual(attempt['status'], PaymentAttemptStatus.PAID)
        self.assertEqual(attempt['recovery_status'], RecoveryStatus.RECOVERED)
        self.assertIsNotNone(attempt['resolved_at'])

    def test_abandonment_after_success_does_not_overwrite_paid(self):
        """Test that modal.dismissed event arriving after payment success never overwrites PAID."""
        self._login(self.client, self.user_id)

        order_id = 'order_paid_already_001'
        conn = get_db()
        conn.execute("""
            INSERT INTO payment_attempts (
                rental_id, razorpay_order_id, razorpay_payment_id, amount,
                status, recovery_status, resolved_at, attempt_number
            ) VALUES (?, ?, 'pay_confirmed_123', 3500.0, 'PAID', 'RECOVERED', '2024-06-01 10:00:00', 1)
        """, (self.rental_id, order_id))
        conn.commit()
        conn.close()

        # Send abandonment event
        res = self.client.post('/api/recovery/payment-event', json={
            'event_type': 'modal.dismissed',
            'razorpay_order_id': order_id,
            'reason': 'Modal dismissed after payment confirmed',
        })
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data['success'])
        self.assertEqual(data['status'], PaymentAttemptStatus.PAID)

        # Verify DB still has PAID
        attempt = get_payment_attempt_by_order_id(order_id)
        self.assertEqual(attempt['status'], PaymentAttemptStatus.PAID)
        self.assertEqual(attempt['recovery_status'], RecoveryStatus.RECOVERED)

    def test_modal_dismissal_after_failure_preserves_failed(self):
        """Test that modal dismissal arriving after a failure event preserves FAILED (no downgrade)."""
        self._login(self.client, self.user_id)

        order_id = 'order_no_downgrade_001'
        conn = get_db()
        conn.execute("""
            INSERT INTO payment_attempts (
                rental_id, razorpay_order_id, amount, status, failure_code,
                failure_reason, recovery_status, attempt_number
            ) VALUES (?, ?, 3500.0, 'FAILED', 'INSUFFICIENT_FUNDS', 'Not enough balance', 'PENDING', 1)
        """, (self.rental_id, order_id))
        conn.commit()
        conn.close()

        res = self.client.post('/api/recovery/payment-event', json={
            'event_type': 'modal.dismissed',
            'razorpay_order_id': order_id,
            'reason': 'User closed modal after failure',
        })
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data['success'])
        self.assertEqual(data['status'], PaymentAttemptStatus.FAILED)

        attempt = get_payment_attempt_by_order_id(order_id)
        self.assertEqual(attempt['status'], PaymentAttemptStatus.FAILED)
        self.assertEqual(attempt['failure_code'], 'INSUFFICIENT_FUNDS')

    def test_endpoint_rejects_client_attempt_to_set_paid(self):
        """Security: Verify /api/recovery/payment-event rejects client claiming PAID."""
        self._login(self.client, self.user_id)

        res = self.client.post('/api/recovery/payment-event', json={
            'event_type': 'PAID',
            'razorpay_order_id': 'order_spoof_001',
        })
        self.assertEqual(res.status_code, 400)
        self.assertFalse(res.get_json()['success'])


if __name__ == '__main__':
    unittest.main()
