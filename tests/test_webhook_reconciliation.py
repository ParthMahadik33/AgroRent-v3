"""
Automated unit and integration tests for RecoverAI Razorpay Server-Side Webhook Reconciliation Layer:
1. Valid webhook signature accepted
2. Invalid signature rejected (HTTP 400)
3. payment.failed updates attempt to FAILED with error metadata
4. payment.authorized updates attempt to AUTHORIZED
5. payment.captured resolves attempt to PAID and activates rental
6. order.paid resolves attempt to PAID and activates rental
7. Duplicate webhook delivery is idempotent (via event_id & state checks)
8. FAILED -> payment.captured resolves correctly
9. ABANDONED -> payment.captured resolves correctly
10. PAID cannot be downgraded by payment.failed
11. Webhook for already Active rental does not duplicate owner notification
12. Unknown order/payment ID is safely acknowledged without creating fake records
"""

import hashlib
import hmac
import json
import os
import tempfile
import unittest
from unittest.mock import patch, MagicMock

import backend.database as database
from app import create_app
from backend.database import (
    PaymentAttemptStatus,
    RecoveryStatus,
    init_db,
    get_db,
    get_payment_attempt_by_order_id,
    get_payment_attempt_by_payment_id,
    get_webhook_event_by_event_id,
)

TEST_WEBHOOK_SECRET = 'whsec_test_mock_secret_key_12345'


class TestWebhookReconciliation(unittest.TestCase):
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
        self.user_id, self.listing_id, self.rental_id = self._create_sample_data(amount=4500.0)

    def tearDown(self):
        database.DATABASE = self.orig_db
        if os.path.exists(self.temp_file.name):
            try:
                os.remove(self.temp_file.name)
            except OSError:
                pass

    def _create_sample_data(self, amount=4500.0):
        conn = get_db()
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO users (name, email, phone, password) VALUES ('Farmer Anil', 'anil@farm.com', '9876500001', 'hash')"
        )
        user_id = cursor.lastrowid

        cursor.execute("""
            INSERT INTO listings (
                user_id, owner_name, phone, contact_method, category,
                equipment_name, brand, condition, state, district,
                village_city, pincode, service_radius, pricing_type,
                price, available_from, transport_included, title, description
            ) VALUES (?, 'Owner Balaji', '9123400002', 'Call', 'Harvester',
                      'Preet 987', 'Preet', 'Good', 'Punjab', 'Ludhiana',
                      'Ludhiana', '141001', '25km', 'Per day',
                      4500.0, '2024-01-01', 'Yes', 'Preet Harvester', 'Combine Harvester')
        """, (user_id,))
        listing_id = cursor.lastrowid

        cursor.execute("""
            INSERT INTO rentals (
                user_id, listing_id, start_date, end_date, days,
                total_amount, status, renter_address, location_of_use
            ) VALUES (?, ?, '2024-06-01', '2024-06-02', 1, ?, 'Pending', 'Farm Field 2', 'Farm Field 2')
        """, (user_id, listing_id, amount))
        rental_id = cursor.lastrowid

        conn.commit()
        conn.close()
        return user_id, listing_id, rental_id

    def _send_webhook(self, payload_dict, secret=TEST_WEBHOOK_SECRET, signature_override=None):
        raw_body = json.dumps(payload_dict)
        if signature_override is not None:
            sig = signature_override
        else:
            sig = hmac.new(secret.encode('utf-8'), raw_body.encode('utf-8'), hashlib.sha256).hexdigest()
        headers = {
            'Content-Type': 'application/json',
            'X-Razorpay-Signature': sig,
        }
        return self.client.post('/api/recovery/webhook', data=raw_body, headers=headers)

    @patch('backend.features.payments.routes.RAZORPAY_WEBHOOK_SECRET', TEST_WEBHOOK_SECRET)
    def test_valid_webhook_signature_accepted(self):
        """Test that a valid HMAC signature is verified and accepted."""
        order_id = 'order_valid_sig_001'
        conn = get_db()
        conn.execute("""
            INSERT INTO payment_attempts (
                rental_id, razorpay_order_id, amount, status, recovery_status, attempt_number
            ) VALUES (?, ?, 4500.0, 'CREATED', 'PENDING', 1)
        """, (self.rental_id, order_id))
        conn.commit()
        conn.close()

        payload = {
            'id': 'evt_valid_sig_101',
            'event': 'payment.authorized',
            'payload': {
                'payment': {
                    'entity': {
                        'id': 'pay_auth_101',
                        'order_id': order_id,
                        'amount': 450000,
                        'status': 'authorized',
                    }
                }
            }
        }
        res = self._send_webhook(payload)
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data['success'])
        self.assertEqual(data['event_type'], 'payment.authorized')

    @patch('backend.features.payments.routes.RAZORPAY_WEBHOOK_SECRET', TEST_WEBHOOK_SECRET)
    def test_invalid_signature_rejected(self):
        """Test that missing or invalid signatures are rejected with HTTP 400."""
        payload = {'id': 'evt_bad_sig_1', 'event': 'payment.failed'}
        
        # 1. Invalid signature
        res_bad = self._send_webhook(payload, signature_override='bad_signature_hash')
        self.assertEqual(res_bad.status_code, 400)
        self.assertFalse(res_bad.get_json()['success'])
        self.assertEqual(res_bad.get_json()['error'], 'Invalid webhook signature')

        # 2. Missing signature header
        raw_body = json.dumps(payload)
        res_missing = self.client.post('/api/recovery/webhook', data=raw_body, headers={'Content-Type': 'application/json'})
        self.assertEqual(res_missing.status_code, 400)
        self.assertIn('Missing', res_missing.get_json()['error'])

    @patch('backend.features.payments.routes.RAZORPAY_WEBHOOK_SECRET', TEST_WEBHOOK_SECRET)
    def test_payment_failed_updates_attempt(self):
        """Test that payment.failed webhook sets FAILED and captures error details."""
        order_id = 'order_wh_fail_001'
        conn = get_db()
        conn.execute("""
            INSERT INTO payment_attempts (
                rental_id, razorpay_order_id, amount, status, recovery_status, attempt_number
            ) VALUES (?, ?, 4500.0, 'CREATED', 'PENDING', 1)
        """, (self.rental_id, order_id))
        conn.commit()
        conn.close()

        payload = {
            'id': 'evt_fail_201',
            'event': 'payment.failed',
            'payload': {
                'payment': {
                    'entity': {
                        'id': 'pay_wh_failed_201',
                        'order_id': order_id,
                        'amount': 450000,
                        'error_code': 'BAD_REQUEST_ERROR',
                        'error_description': 'Customer card has expired',
                        'error_source': 'gateway',
                        'error_reason': 'card_expired',
                    }
                }
            }
        }
        res = self._send_webhook(payload)
        self.assertEqual(res.status_code, 200)

        attempt = get_payment_attempt_by_order_id(order_id)
        self.assertEqual(attempt['status'], PaymentAttemptStatus.FAILED)
        self.assertEqual(attempt['razorpay_payment_id'], 'pay_wh_failed_201')
        self.assertEqual(attempt['failure_code'], 'BAD_REQUEST_ERROR')
        self.assertIn('card has expired', attempt['failure_reason'])
        self.assertEqual(attempt['failure_source'], 'gateway')
        self.assertEqual(attempt['recovery_status'], RecoveryStatus.PENDING)

    @patch('backend.features.payments.routes.RAZORPAY_WEBHOOK_SECRET', TEST_WEBHOOK_SECRET)
    def test_payment_authorized_updates_attempt(self):
        """Test that payment.authorized webhook sets status=AUTHORIZED."""
        order_id = 'order_wh_auth_001'
        conn = get_db()
        conn.execute("""
            INSERT INTO payment_attempts (
                rental_id, razorpay_order_id, amount, status, recovery_status, attempt_number
            ) VALUES (?, ?, 4500.0, 'CREATED', 'PENDING', 1)
        """, (self.rental_id, order_id))
        conn.commit()
        conn.close()

        payload = {
            'id': 'evt_auth_301',
            'event': 'payment.authorized',
            'payload': {
                'payment': {
                    'entity': {
                        'id': 'pay_wh_auth_301',
                        'order_id': order_id,
                        'amount': 450000,
                        'status': 'authorized',
                    }
                }
            }
        }
        res = self._send_webhook(payload)
        self.assertEqual(res.status_code, 200)

        attempt = get_payment_attempt_by_order_id(order_id)
        self.assertEqual(attempt['status'], PaymentAttemptStatus.AUTHORIZED)
        self.assertEqual(attempt['razorpay_payment_id'], 'pay_wh_auth_301')
        self.assertEqual(attempt['recovery_status'], RecoveryStatus.PENDING)

    @patch('backend.features.payments.routes.RAZORPAY_WEBHOOK_SECRET', TEST_WEBHOOK_SECRET)
    def test_payment_captured_resolves_to_paid(self):
        """Test that payment.captured resolves attempt to PAID, RECOVERED and activates rental."""
        order_id = 'order_wh_capture_001'
        payment_id = 'pay_wh_captured_401'
        conn = get_db()
        conn.execute("""
            INSERT INTO payment_attempts (
                rental_id, razorpay_order_id, amount, status, recovery_status, attempt_number
            ) VALUES (?, ?, 4500.0, 'CREATED', 'PENDING', 1)
        """, (self.rental_id, order_id))
        conn.commit()
        conn.close()

        payload = {
            'id': 'evt_cap_401',
            'event': 'payment.captured',
            'payload': {
                'payment': {
                    'entity': {
                        'id': payment_id,
                        'order_id': order_id,
                        'amount': 450000,
                        'status': 'captured',
                    }
                }
            }
        }
        res = self._send_webhook(payload)
        self.assertEqual(res.status_code, 200)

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

    @patch('backend.features.payments.routes.RAZORPAY_WEBHOOK_SECRET', TEST_WEBHOOK_SECRET)
    def test_order_paid_resolves_to_paid(self):
        """Test that order.paid webhook resolves attempt to PAID, RECOVERED and activates rental."""
        order_id = 'order_wh_orderpaid_001'
        payment_id = 'pay_wh_orderpaid_501'
        conn = get_db()
        conn.execute("""
            INSERT INTO payment_attempts (
                rental_id, razorpay_order_id, amount, status, recovery_status, attempt_number
            ) VALUES (?, ?, 4500.0, 'CREATED', 'PENDING', 1)
        """, (self.rental_id, order_id))
        conn.commit()
        conn.close()

        payload = {
            'id': 'evt_orderpaid_501',
            'event': 'order.paid',
            'payload': {
                'order': {
                    'entity': {
                        'id': order_id,
                        'amount_paid': 450000,
                        'status': 'paid',
                    }
                },
                'payment': {
                    'entity': {
                        'id': payment_id,
                        'order_id': order_id,
                    }
                }
            }
        }
        res = self._send_webhook(payload)
        self.assertEqual(res.status_code, 200)

        attempt = get_payment_attempt_by_order_id(order_id)
        self.assertEqual(attempt['status'], PaymentAttemptStatus.PAID)
        self.assertEqual(attempt['recovery_status'], RecoveryStatus.RECOVERED)

    @patch('backend.features.payments.routes.RAZORPAY_WEBHOOK_SECRET', TEST_WEBHOOK_SECRET)
    def test_duplicate_webhook_is_idempotent(self):
        """Test that identical event_id delivered twice is ignored without error."""
        order_id = 'order_wh_dup_001'
        conn = get_db()
        conn.execute("""
            INSERT INTO payment_attempts (
                rental_id, razorpay_order_id, amount, status, recovery_status, attempt_number
            ) VALUES (?, ?, 4500.0, 'CREATED', 'PENDING', 1)
        """, (self.rental_id, order_id))
        conn.commit()
        conn.close()

        payload = {
            'id': 'evt_unique_dup_601',
            'event': 'payment.authorized',
            'payload': {
                'payment': {
                    'entity': {
                        'id': 'pay_auth_dup_601',
                        'order_id': order_id,
                    }
                }
            }
        }

        # First delivery
        res1 = self._send_webhook(payload)
        self.assertEqual(res1.status_code, 200)

        # Duplicate delivery
        res2 = self._send_webhook(payload)
        self.assertEqual(res2.status_code, 200)
        self.assertIn('Duplicate', res2.get_json()['message'])

        # Verify only one event in razorpay_webhook_events
        conn = get_db()
        count = conn.execute(
            'SELECT COUNT(*) as cnt FROM razorpay_webhook_events WHERE event_id = ?',
            ('evt_unique_dup_601',)
        ).fetchone()['cnt']
        conn.close()
        self.assertEqual(count, 1)

    @patch('backend.features.payments.routes.RAZORPAY_WEBHOOK_SECRET', TEST_WEBHOOK_SECRET)
    def test_failed_to_captured_resolves_correctly(self):
        """Test state transition: FAILED + payment.captured -> PAID / RECOVERED."""
        order_id = 'order_fail_to_cap_001'
        payment_id = 'pay_late_cap_701'
        conn = get_db()
        conn.execute("""
            INSERT INTO payment_attempts (
                rental_id, razorpay_order_id, amount, status, failure_code,
                failure_reason, recovery_status, attempt_number
            ) VALUES (?, ?, 4500.0, 'FAILED', 'PAYMENT_FAILED', 'Prior attempt failed', 'PENDING', 1)
        """, (self.rental_id, order_id))
        conn.commit()
        conn.close()

        payload = {
            'id': 'evt_cap_late_701',
            'event': 'payment.captured',
            'payload': {
                'payment': {
                    'entity': {
                        'id': payment_id,
                        'order_id': order_id,
                        'amount': 450000,
                    }
                }
            }
        }
        res = self._send_webhook(payload)
        self.assertEqual(res.status_code, 200)

        attempt = get_payment_attempt_by_order_id(order_id)
        self.assertEqual(attempt['status'], PaymentAttemptStatus.PAID)
        self.assertEqual(attempt['recovery_status'], RecoveryStatus.RECOVERED)
        self.assertEqual(attempt['razorpay_payment_id'], payment_id)

    @patch('backend.features.payments.routes.RAZORPAY_WEBHOOK_SECRET', TEST_WEBHOOK_SECRET)
    def test_abandoned_to_captured_resolves_correctly(self):
        """Test state transition: ABANDONED + payment.captured -> PAID / RECOVERED."""
        order_id = 'order_aban_to_cap_001'
        payment_id = 'pay_resumed_cap_801'
        conn = get_db()
        conn.execute("""
            INSERT INTO payment_attempts (
                rental_id, razorpay_order_id, amount, status,
                recovery_status, attempt_number
            ) VALUES (?, ?, 4500.0, 'ABANDONED', 'PENDING', 1)
        """, (self.rental_id, order_id))
        conn.commit()
        conn.close()

        payload = {
            'id': 'evt_cap_resumed_801',
            'event': 'payment.captured',
            'payload': {
                'payment': {
                    'entity': {
                        'id': payment_id,
                        'order_id': order_id,
                        'amount': 450000,
                    }
                }
            }
        }
        res = self._send_webhook(payload)
        self.assertEqual(res.status_code, 200)

        attempt = get_payment_attempt_by_order_id(order_id)
        self.assertEqual(attempt['status'], PaymentAttemptStatus.PAID)
        self.assertEqual(attempt['recovery_status'], RecoveryStatus.RECOVERED)

    @patch('backend.features.payments.routes.RAZORPAY_WEBHOOK_SECRET', TEST_WEBHOOK_SECRET)
    def test_paid_cannot_be_downgraded_by_payment_failed(self):
        """Test state rule: PAID + payment.failed preserves PAID / RECOVERED."""
        order_id = 'order_stay_paid_001'
        conn = get_db()
        conn.execute("""
            INSERT INTO payment_attempts (
                rental_id, razorpay_order_id, razorpay_payment_id, amount,
                status, recovery_status, resolved_at, attempt_number
            ) VALUES (?, ?, 'pay_confirmed_901', 4500.0, 'PAID', 'RECOVERED', '2024-06-01 12:00:00', 1)
        """, (self.rental_id, order_id))
        conn.commit()
        conn.close()

        payload = {
            'id': 'evt_late_fail_901',
            'event': 'payment.failed',
            'payload': {
                'payment': {
                    'entity': {
                        'id': 'pay_failed_charge_901',
                        'order_id': order_id,
                        'error_code': 'GATEWAY_ERROR',
                    }
                }
            }
        }
        res = self._send_webhook(payload)
        self.assertEqual(res.status_code, 200)

        attempt = get_payment_attempt_by_order_id(order_id)
        self.assertEqual(attempt['status'], PaymentAttemptStatus.PAID)
        self.assertEqual(attempt['recovery_status'], RecoveryStatus.RECOVERED)

    @patch('backend.features.payments.routes.RAZORPAY_WEBHOOK_SECRET', TEST_WEBHOOK_SECRET)
    def test_successful_webhook_does_not_duplicate_rental_notification(self):
        """Test that if rental is already Active, webhook does not trigger duplicate notifications."""
        order_id = 'order_no_dup_notif_001'
        payment_id = 'pay_already_active_1001'

        # Pre-set rental as Active (as if browser callback already completed)
        conn = get_db()
        conn.execute(
            "UPDATE rentals SET status = 'Active', payment_id = ? WHERE id = ?",
            (payment_id, self.rental_id)
        )
        conn.execute("""
            INSERT INTO payment_attempts (
                rental_id, razorpay_order_id, razorpay_payment_id, amount,
                status, recovery_status, attempt_number
            ) VALUES (?, ?, ?, 4500.0, 'PAID', 'RECOVERED', 1)
        """, (self.rental_id, order_id, payment_id))
        conn.commit()
        conn.close()

        payload = {
            'id': 'evt_cap_no_dup_1001',
            'event': 'payment.captured',
            'payload': {
                'payment': {
                    'entity': {
                        'id': payment_id,
                        'order_id': order_id,
                    }
                }
            }
        }

        with patch('backend.features.whatsapp.notifications.notify_owner_new_booking') as mock_notify:
            res = self._send_webhook(payload)
            self.assertEqual(res.status_code, 200)
            mock_notify.assert_not_called()

    @patch('backend.features.payments.routes.RAZORPAY_WEBHOOK_SECRET', TEST_WEBHOOK_SECRET)
    def test_unknown_order_handled_safely(self):
        """Test that an unknown order ID is acknowledged with HTTP 200 and logged as UNMATCHED."""
        payload = {
            'id': 'evt_unknown_order_1101',
            'event': 'payment.captured',
            'payload': {
                'payment': {
                    'entity': {
                        'id': 'pay_unknown_1101',
                        'order_id': 'order_completely_unknown_999999',
                        'amount': 990000,
                    }
                }
            }
        }
        res = self._send_webhook(payload)
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data['success'])
        self.assertIn('no matching payment attempt found', data['message'])

        # Verify event was recorded as UNMATCHED in idempotency log
        event_record = get_webhook_event_by_event_id('evt_unknown_order_1101')
        self.assertIsNotNone(event_record)
        self.assertEqual(event_record['processing_status'], 'UNMATCHED')


if __name__ == '__main__':
    unittest.main()
