import hmac
import hashlib
from datetime import datetime, timedelta, timezone

import razorpay
from flask import Blueprint, jsonify, request, session

from backend.config import RAZORPAY_KEY_ID, RAZORPAY_KEY_SECRET, RAZORPAY_WEBHOOK_SECRET
from backend.database import (
    get_db,
    PaymentAttemptStatus,
    RecoveryStatus,
    create_payment_attempt,
    get_recovery_payment_link_by_link_id,
    update_recovery_payment_link_status,
    record_webhook_event,
    get_webhook_event_by_event_id,
    mark_webhook_event_processed,
)
from backend.utils.auth import login_required

payments_bp = Blueprint('payments', __name__)

_client = None


def _get_razorpay_client():
    global _client
    if _client is None:
        if not RAZORPAY_KEY_ID or not RAZORPAY_KEY_SECRET:
            raise RuntimeError('RAZORPAY_KEY_ID / RAZORPAY_KEY_SECRET not configured')
        _client = razorpay.Client(auth=(RAZORPAY_KEY_ID, RAZORPAY_KEY_SECRET))
    return _client


def _parse_sqlite_datetime(val):
    """Parse SQLite CURRENT_TIMESTAMP (stored as UTC) into a timezone-aware UTC datetime."""
    if isinstance(val, datetime):
        return val if val.tzinfo is not None else val.replace(tzinfo=timezone.utc)
    s = str(val).strip()
    if s.endswith('Z'):
        s = s[:-1] + '+00:00'
    try:
        dt = datetime.fromisoformat(s)
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        pass
    for fmt in ('%Y-%m-%d %H:%M:%S.%f', '%Y-%m-%d %H:%M:%S'):
        try:
            return datetime.strptime(s, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    raise ValueError(f'Unparseable datetime: {val!r}')


def initiate_refund_for_rental(rental_row):
    """Issue Razorpay refund for a paid rental. rental_row must support dict-like access."""
    row = dict(rental_row)
    pid = row.get('payment_id')
    if not pid:
        return None
    client = _get_razorpay_client()
    rid = row['id']
    amt = row['total_amount']
    paise = int(round(float(amt) * 100))
    return client.payment.refund(
        pid,
        {
            'amount': paise,
            'notes': {
                'reason': 'Owner cancelled booking',
                'rental_id': str(rid),
            },
        },
    )


@payments_bp.route('/create_order', methods=['POST'])
@login_required
def create_order():
    """Create Razorpay order after booking is created"""
    try:
        data = request.get_json(silent=True) or {}
        rental_id = data.get('rental_id')
        amount = data.get('amount')

        if rental_id is None or amount is None:
            return jsonify({'success': False, 'error': 'Missing rental_id or amount'}), 400

        user_id = session['user_id']
        conn = get_db()
        rental = conn.execute(
            'SELECT id, user_id, total_amount, status FROM rentals WHERE id = ?',
            (int(rental_id),),
        ).fetchone()
        conn.close()

        if not rental or rental['user_id'] != user_id:
            return jsonify({'success': False, 'error': 'Rental not found'}), 404

        expected = float(rental['total_amount'])
        received = float(amount)
        if abs(expected - received) > 0.01:
            return jsonify({'success': False, 'error': 'Amount mismatch'}), 400

        client = _get_razorpay_client()
        order = client.order.create({
            'amount': int(round(float(amount) * 100)),
            'currency': 'INR',
            'receipt': f'rental_{rental_id}',
            'notes': {'rental_id': str(rental_id)},
        })

        # RecoverAI: Persist payment attempt before returning successfully to frontend
        try:
            attempt_id = create_payment_attempt(
                rental_id=int(rental_id),
                amount=expected,
                currency='INR',
                razorpay_order_id=order['id'],
                status=PaymentAttemptStatus.CREATED,
                recovery_status=RecoveryStatus.PENDING,
            )
        except Exception as persist_err:
            print(f'Payment attempt persistence error: {persist_err}')
            return jsonify({
                'success': False,
                'error': 'Failed to initialize payment tracking. Please try again.',
            }), 500

        return jsonify({
            'success': True,
            'order_id': order['id'],
            'amount': order['amount'],
            'currency': order['currency'],
            'key': RAZORPAY_KEY_ID,
            'attempt_id': attempt_id,
        })
    except RuntimeError as e:
        return jsonify({'success': False, 'error': str(e)}), 503
    except Exception as e:
        print(f'Order creation error: {e}')
        return jsonify({'success': False, 'error': str(e)}), 500


@payments_bp.route('/payment_success', methods=['POST'])
@login_required
def payment_success():
    """Verify payment and activate rental"""
    conn = None
    try:
        data = request.get_json(silent=True) or {}

        razorpay_order_id = data.get('razorpay_order_id')
        razorpay_payment_id = data.get('razorpay_payment_id')
        razorpay_signature = data.get('razorpay_signature')
        rental_id = data.get('rental_id')

        if not all([razorpay_order_id, razorpay_payment_id, razorpay_signature, rental_id]):
            return jsonify({'success': False, 'error': 'Missing payment fields'}), 400

        if not RAZORPAY_KEY_SECRET:
            return jsonify({'success': False, 'error': 'Payment not configured'}), 503

        msg = f'{razorpay_order_id}|{razorpay_payment_id}'
        generated_signature = hmac.new(
            RAZORPAY_KEY_SECRET.encode(),
            msg.encode(),
            hashlib.sha256,
        ).hexdigest()

        if not hmac.compare_digest(generated_signature, str(razorpay_signature)):
            return jsonify({'success': False, 'error': 'Invalid signature'}), 400

        user_id = session['user_id']
        conn = get_db()
        rental = conn.execute(
            'SELECT id, user_id, total_amount FROM rentals WHERE id = ?',
            (int(rental_id),),
        ).fetchone()

        if not rental or rental['user_id'] != user_id:
            conn.close()
            return jsonify({'success': False, 'error': 'Rental not found'}), 404

        rid = int(rental_id)
        # 1. Update rental status
        conn.execute(
            '''
            UPDATE rentals
            SET status = 'Active', payment_id = ?
            WHERE id = ?
            ''',
            (str(razorpay_payment_id), rid),
        )

        now_str = datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')

        # 2. RecoverAI: Locate payment attempt and mark as PAID / RECOVERED (Idempotent)
        attempt = conn.execute(
            '''
            SELECT id, status, recovery_status, resolved_at
            FROM payment_attempts
            WHERE razorpay_order_id = ?
            ORDER BY attempt_number DESC, id DESC
            LIMIT 1
            ''',
            (str(razorpay_order_id),),
        ).fetchone()

        if attempt:
            conn.execute(
                '''
                UPDATE payment_attempts
                SET status = ?,
                    razorpay_payment_id = ?,
                    recovery_status = ?,
                    resolved_at = COALESCE(resolved_at, ?),
                    updated_at = ?
                WHERE id = ?
                ''',
                (
                    PaymentAttemptStatus.PAID,
                    str(razorpay_payment_id),
                    RecoveryStatus.RECOVERED,
                    now_str,
                    now_str,
                    attempt['id'],
                ),
            )
        else:
            # Fallback if attempt was not pre-recorded
            conn.execute(
                '''
                INSERT INTO payment_attempts (
                    rental_id, razorpay_order_id, razorpay_payment_id,
                    amount, currency, status, recovery_status,
                    resolved_at, created_at, updated_at
                ) VALUES (?, ?, ?, ?, 'INR', ?, ?, ?, ?, ?)
                ''',
                (
                    rid,
                    str(razorpay_order_id),
                    str(razorpay_payment_id),
                    float(rental['total_amount']),
                    PaymentAttemptStatus.PAID,
                    RecoveryStatus.RECOVERED,
                    now_str,
                    now_str,
                    now_str,
                ),
            )

        conn.commit()

        full = conn.execute(
            '''
            SELECT r.*, l.title, l.phone AS owner_phone,
                   l.owner_name, u.name AS farmer_name, u.phone AS farmer_phone
            FROM rentals r
            JOIN listings l ON r.listing_id = l.id
            JOIN users u ON r.user_id = u.id
            WHERE r.id = ?
            ''',
            (rid,),
        ).fetchone()
        conn.close()
        conn = None

        if full:
            from backend.features.whatsapp.notifications import notify_owner_new_booking

            try:
                notify_owner_new_booking(dict(full))
            except Exception as notify_err:
                print(f'Owner WhatsApp notify error: {notify_err}')

        return jsonify({'success': True})

    except Exception as e:
        print(f'Payment verification error: {e}')
        if conn:
            conn.rollback()
            conn.close()
        return jsonify({'success': False, 'error': str(e)}), 500


@payments_bp.route('/api/recovery/payment-event', methods=['POST'])
@login_required
def record_payment_event():
    """
    RecoverAI browser failure and drop-off capture endpoint.
    Records failure metadata or user abandonment for an existing payment attempt.
    Enforces state transitions and idempotency protection.
    Never marks a payment as PAID.
    """
    try:
        data = request.get_json(silent=True) or {}

        razorpay_order_id = data.get('razorpay_order_id')
        if not razorpay_order_id:
            return jsonify({'success': False, 'error': 'Missing razorpay_order_id'}), 400

        event_type = (data.get('event_type') or data.get('status') or '').strip().lower()
        if not event_type:
            return jsonify({'success': False, 'error': 'Missing event_type or status'}), 400

        # Security rule: Never allow client to declare payment as PAID
        if event_type in ('paid', 'payment.success', 'payment.authorized', 'authorized'):
            return jsonify({
                'success': False,
                'error': 'This endpoint cannot mark a payment as PAID. Use verified /payment_success.',
            }), 400

        user_id = session.get('user_id')
        conn = get_db()

        # Locate existing attempt for this order
        attempt = conn.execute(
            '''
            SELECT pa.*, r.user_id AS renter_id
            FROM payment_attempts pa
            JOIN rentals r ON pa.rental_id = r.id
            WHERE pa.razorpay_order_id = ?
            ORDER BY pa.attempt_number DESC, pa.id DESC
            LIMIT 1
            ''',
            (str(razorpay_order_id),),
        ).fetchone()

        if not attempt:
            conn.close()
            return jsonify({'success': False, 'error': 'Payment attempt not found for order'}), 404

        if attempt['renter_id'] != user_id:
            conn.close()
            return jsonify({'success': False, 'error': 'Unauthorized'}), 403

        current_status = attempt['status']

        # STATE RULE: If already PAID, ignore failure or abandonment (terminal success state)
        if current_status == PaymentAttemptStatus.PAID:
            conn.close()
            return jsonify({
                'success': True,
                'message': 'Payment already confirmed as PAID. State preserved.',
                'status': PaymentAttemptStatus.PAID,
                'recovery_status': attempt['recovery_status'],
            })

        is_failure_event = event_type in ('payment.failed', 'failed', 'error')
        is_abandon_event = event_type in ('modal.dismissed', 'modal.ondismiss', 'abandoned', 'dismissed', 'dropoff')

        if not (is_failure_event or is_abandon_event):
            conn.close()
            return jsonify({'success': False, 'error': f'Unsupported event_type: {event_type}'}), 400

        now_str = datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')
        attempt_id = attempt['id']

        if is_failure_event:
            razorpay_payment_id = data.get('razorpay_payment_id') or attempt['razorpay_payment_id']
            failure_code = data.get('error_code') or data.get('code') or attempt['failure_code']
            failure_reason = data.get('error_reason') or data.get('reason') or attempt['failure_reason']
            failure_source = data.get('error_source') or data.get('source') or attempt['failure_source']
            error_description = data.get('error_description') or data.get('description')

            if error_description and not failure_reason:
                failure_reason = error_description
            elif error_description and failure_reason and error_description not in failure_reason:
                failure_reason = f"{failure_reason}: {error_description}"

            conn.execute(
                '''
                UPDATE payment_attempts
                SET status = ?,
                    razorpay_payment_id = ?,
                    failure_code = ?,
                    failure_reason = ?,
                    failure_source = ?,
                    recovery_status = ?,
                    updated_at = ?
                WHERE id = ?
                ''',
                (
                    PaymentAttemptStatus.FAILED,
                    razorpay_payment_id,
                    failure_code,
                    failure_reason,
                    failure_source,
                    RecoveryStatus.PENDING,
                    now_str,
                    attempt_id,
                ),
            )
            conn.commit()
            conn.close()

            return jsonify({
                'success': True,
                'status': PaymentAttemptStatus.FAILED,
                'recovery_status': RecoveryStatus.PENDING,
                'attempt_id': attempt_id,
            })

        elif is_abandon_event:
            # STATE RULE: If already FAILED, do NOT downgrade to ABANDONED (preserves rich failure diagnostics)
            if current_status == PaymentAttemptStatus.FAILED:
                conn.close()
                return jsonify({
                    'success': True,
                    'message': 'Attempt already recorded as FAILED with error details. State preserved.',
                    'status': PaymentAttemptStatus.FAILED,
                    'recovery_status': attempt['recovery_status'],
                    'attempt_id': attempt_id,
                })

            dismiss_reason = data.get('reason') or 'Checkout modal dismissed by user before completing payment'
            conn.execute(
                '''
                UPDATE payment_attempts
                SET status = ?,
                    failure_reason = COALESCE(failure_reason, ?),
                    failure_source = COALESCE(failure_source, 'customer'),
                    recovery_status = ?,
                    updated_at = ?
                WHERE id = ?
                ''',
                (
                    PaymentAttemptStatus.ABANDONED,
                    dismiss_reason,
                    RecoveryStatus.PENDING,
                    now_str,
                    attempt_id,
                ),
            )
            conn.commit()
            conn.close()

            return jsonify({
                'success': True,
                'status': PaymentAttemptStatus.ABANDONED,
                'recovery_status': RecoveryStatus.PENDING,
                'attempt_id': attempt_id,
            })

    except Exception as e:
        print(f'Payment event capture error: {e}')
        return jsonify({'success': False, 'error': 'Failed to record payment event'}), 500


# ==============================================================================
# RecoverAI - Razorpay Server-Side Webhook Reconciliation
# ==============================================================================

def verify_webhook_signature(raw_body, signature: str, secret: str) -> bool:
    """
    Verify Razorpay webhook signature using HMAC-SHA256 constant-time digest comparison.
    """
    if not signature or not secret:
        return False
    body_bytes = raw_body.encode('utf-8') if isinstance(raw_body, str) else raw_body
    generated = hmac.new(secret.encode('utf-8'), body_bytes, hashlib.sha256).hexdigest()
    return hmac.compare_digest(generated, str(signature))


def extract_webhook_event_details(data: dict) -> dict:
    """
    Extract event_id, event_type, order_id, payment_id, and entity details
    from Razorpay webhook payload format.
    """
    event_id = data.get('id') or data.get('event_id')
    event_type = (data.get('event') or data.get('event_type') or '').strip().lower()

    payload = data.get('payload', {})
    payment_entity = payload.get('payment', {}).get('entity', {})
    order_entity = payload.get('order', {}).get('entity', {})
    payment_link_entity = payload.get('payment_link', {}).get('entity', {})

    payment_id = payment_entity.get('id') or data.get('razorpay_payment_id') or data.get('payment_id')
    order_id = (
        payment_entity.get('order_id')
        or order_entity.get('id')
        or data.get('razorpay_order_id')
        or data.get('order_id')
    )
    payment_link_id = (
        payment_link_entity.get('id')
        or data.get('razorpay_payment_link_id')
        or data.get('payment_link_id')
    )

    notes = (
        payment_entity.get('notes')
        or order_entity.get('notes')
        or payment_link_entity.get('notes')
        or {}
    )
    rental_id = notes.get('rental_id')
    attempt_id_hint = notes.get('attempt_id')

    return {
        'event_id': event_id,
        'event_type': event_type,
        'payment_id': payment_id,
        'order_id': order_id,
        'payment_link_id': payment_link_id,
        'rental_id': rental_id,
        'attempt_id_hint': attempt_id_hint,
        'payment_entity': payment_entity,
        'order_entity': order_entity,
        'payment_link_entity': payment_link_entity,
    }


def _activate_rental_if_needed(conn, rental_id: int, razorpay_payment_id: str) -> bool:
    """
    Activates rental and notifies owner, ensuring idempotent execution so duplicate
    webhooks or prior browser activations do NOT send duplicate notifications.
    Returns True if newly activated, False if already active.
    """
    if not rental_id:
        return False

    rental = conn.execute(
        'SELECT id, status, payment_id FROM rentals WHERE id = ?',
        (int(rental_id),)
    ).fetchone()

    if not rental:
        return False

    already_active = (rental['status'] == 'Active')
    if not already_active:
        conn.execute(
            '''
            UPDATE rentals
            SET status = 'Active', payment_id = ?
            WHERE id = ?
            ''',
            (str(razorpay_payment_id) if razorpay_payment_id else None, int(rental_id))
        )
        conn.commit()

        # Fetch full details for notification
        full = conn.execute(
            '''
            SELECT r.*, l.title, l.phone AS owner_phone,
                   l.owner_name, u.name AS farmer_name, u.phone AS farmer_phone
            FROM rentals r
            JOIN listings l ON r.listing_id = l.id
            JOIN users u ON r.user_id = u.id
            WHERE r.id = ?
            ''',
            (int(rental_id),)
        ).fetchone()

        if full:
            from backend.features.whatsapp.notifications import notify_owner_new_booking
            try:
                notify_owner_new_booking(dict(full))
            except Exception as notify_err:
                print(f'Owner WhatsApp notify error: {notify_err}')
        return True
    else:
        # Rental already active: ensure payment_id is saved if missing
        if razorpay_payment_id and not rental['payment_id']:
            conn.execute(
                'UPDATE rentals SET payment_id = ? WHERE id = ?',
                (str(razorpay_payment_id), int(rental_id))
            )
            conn.commit()
        return False


@payments_bp.route('/api/recovery/webhook', methods=['POST'])
def razorpay_webhook():
    """
    RecoverAI Razorpay Webhook Reconciliation Endpoint.
    Receives server-side payment events from Razorpay, validates signatures,
    enforces idempotency, reconciles payment_attempts state, and activates rentals safely.
    """
    raw_body = request.get_data()
    signature = request.headers.get('X-Razorpay-Signature')

    webhook_secret = RAZORPAY_WEBHOOK_SECRET
    if not webhook_secret:
        # Fallback to key secret if dedicated webhook secret is not explicitly configured
        webhook_secret = RAZORPAY_KEY_SECRET

    if not webhook_secret:
        return jsonify({'success': False, 'error': 'Webhook secret not configured on server'}), 503

    if not signature:
        return jsonify({'success': False, 'error': 'Missing X-Razorpay-Signature header'}), 400

    # Cryptographic HMAC-SHA256 signature verification
    if not verify_webhook_signature(raw_body, signature, webhook_secret):
        return jsonify({'success': False, 'error': 'Invalid webhook signature'}), 400

    data = request.get_json(silent=True) or {}
    details = extract_webhook_event_details(data)
    event_id = details['event_id']
    event_type = details['event_type']
    payment_id = details['payment_id']
    order_id = details['order_id']
    payment_link_id = details['payment_link_id']
    attempt_id_hint = details['attempt_id_hint']
    payment_entity = details['payment_entity']

    conn = get_db()
    webhook_row_id = None

    try:
        # 1. Idempotency Check: check if this event_id was already delivered
        if event_id:
            existing = get_webhook_event_by_event_id(event_id, conn=conn)
            if existing:
                conn.close()
                return jsonify({
                    'success': True,
                    'message': 'Duplicate webhook event ignored (idempotent)',
                    'event_id': event_id,
                }), 200

        # 2. Record incoming webhook event
        webhook_row_id = record_webhook_event(
            event_id=event_id,
            event_type=event_type,
            razorpay_order_id=order_id,
            razorpay_payment_id=payment_id,
            payload=raw_body.decode('utf-8', errors='replace')[:4000],
            processing_status='PROCESSING',
            conn=conn,
        )

        # 3. Match payment attempt in order of preference:
        #    a) razorpay_payment_id
        #    b) razorpay_order_id
        #    c) recovery_payment_links.razorpay_payment_link_id (for payment_link.paid)
        #    d) explicit attempt_id in payment_link notes
        attempt = None
        if payment_id:
            attempt = conn.execute(
                'SELECT * FROM payment_attempts WHERE razorpay_payment_id = ? ORDER BY attempt_number DESC, id DESC LIMIT 1',
                (str(payment_id),)
            ).fetchone()

        if not attempt and order_id:
            attempt = conn.execute(
                'SELECT * FROM payment_attempts WHERE razorpay_order_id = ? ORDER BY attempt_number DESC, id DESC LIMIT 1',
                (str(order_id),)
            ).fetchone()

        if not attempt and payment_link_id:
            link_row = get_recovery_payment_link_by_link_id(str(payment_link_id), conn=conn)
            if link_row:
                attempt = conn.execute(
                    'SELECT * FROM payment_attempts WHERE id = ?',
                    (int(link_row['attempt_id']),)
                ).fetchone()

        if not attempt and attempt_id_hint:
            try:
                attempt = conn.execute(
                    'SELECT * FROM payment_attempts WHERE id = ?',
                    (int(attempt_id_hint),)
                ).fetchone()
            except (TypeError, ValueError):
                attempt = None

        now_str = datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')

        # 4. Handle unmatched event safely
        if not attempt:
            print(f"RecoverAI Webhook: unmapped order {order_id} / payment {payment_id} / link {payment_link_id} for event {event_type}")
            if webhook_row_id:
                mark_webhook_event_processed(webhook_row_id, processing_status='UNMATCHED', conn=conn)
            conn.commit()
            conn.close()
            return jsonify({
                'success': True,
                'message': 'Webhook received, no matching payment attempt found',
                'event_type': event_type,
            }), 200

        attempt_id = attempt['id']
        current_status = attempt['status']
        rental_id = attempt['rental_id']

        # 5. State Reconciliation Rules
        if event_type in ('payment.captured', 'order.paid', 'payment_link.paid'):
            # Terminal success state: Transition to PAID / RECOVERED
            conn.execute(
                '''
                UPDATE payment_attempts
                SET status = ?,
                    razorpay_payment_id = COALESCE(?, razorpay_payment_id),
                    recovery_status = ?,
                    resolved_at = COALESCE(resolved_at, ?),
                    updated_at = ?
                WHERE id = ?
                ''',
                (
                    PaymentAttemptStatus.PAID,
                    str(payment_id) if payment_id else None,
                    RecoveryStatus.RECOVERED,
                    now_str,
                    now_str,
                    attempt_id,
                )
            )
            if payment_link_id:
                update_recovery_payment_link_status(str(payment_link_id), 'PAID', conn=conn)
            conn.commit()

            # Activate rental idempotently (suppresses duplicate notifications)
            _activate_rental_if_needed(conn, rental_id, payment_id or attempt['razorpay_payment_id'])

        elif event_type == 'payment.authorized':
            # Authorized: Transition CREATED/ABANDONED/FAILED -> AUTHORIZED (unless already PAID)
            if current_status != PaymentAttemptStatus.PAID:
                conn.execute(
                    '''
                    UPDATE payment_attempts
                    SET status = ?,
                        razorpay_payment_id = COALESCE(?, razorpay_payment_id),
                        recovery_status = ?,
                        updated_at = ?
                    WHERE id = ?
                    ''',
                    (
                        PaymentAttemptStatus.AUTHORIZED,
                        str(payment_id) if payment_id else None,
                        RecoveryStatus.PENDING,
                        now_str,
                        attempt_id,
                    )
                )
                conn.commit()

        elif event_type == 'payment.failed':
            # Failure: Only update if not already PAID (terminal state protection)
            if current_status == PaymentAttemptStatus.PAID:
                # Rule: PAID + payment.failed -> preserve PAID / RECOVERED
                pass
            else:
                failure_code = payment_entity.get('error_code') or attempt['failure_code'] or 'PAYMENT_FAILED'
                failure_reason = (
                    payment_entity.get('error_description')
                    or payment_entity.get('error_reason')
                    or attempt['failure_reason']
                )
                failure_source = payment_entity.get('error_source') or attempt['failure_source'] or 'gateway'

                conn.execute(
                    '''
                    UPDATE payment_attempts
                    SET status = ?,
                        razorpay_payment_id = COALESCE(?, razorpay_payment_id),
                        failure_code = ?,
                        failure_reason = ?,
                        failure_source = ?,
                        recovery_status = ?,
                        updated_at = ?
                    WHERE id = ?
                    ''',
                    (
                        PaymentAttemptStatus.FAILED,
                        str(payment_id) if payment_id else None,
                        failure_code,
                        failure_reason,
                        failure_source,
                        RecoveryStatus.PENDING,
                        now_str,
                        attempt_id,
                    )
                )
                conn.commit()

        # Mark webhook event record as PROCESSED
        if webhook_row_id:
            mark_webhook_event_processed(webhook_row_id, processing_status='PROCESSED', conn=conn)
        conn.commit()
        conn.close()

        return jsonify({
            'success': True,
            'event_type': event_type,
            'attempt_id': attempt_id,
            'status': PaymentAttemptStatus.PAID if event_type in ('payment.captured', 'order.paid', 'payment_link.paid') else current_status,
        }), 200

    except Exception as e:
        print(f'RecoverAI Webhook processing error: {e}')
        if webhook_row_id and conn:
            try:
                mark_webhook_event_processed(webhook_row_id, processing_status='ERROR', conn=conn)
                conn.commit()
            except Exception:
                pass
        if conn:
            conn.close()
        return jsonify({'success': False, 'error': 'Webhook processing error'}), 500



@payments_bp.route('/cancel_booking/<int:rental_id>', methods=['POST'])
@login_required
def cancel_booking(rental_id):
    """Owner cancels booking — initiates refund within 2 hours of payment."""
    conn = None
    try:
        conn = get_db()
        rental = conn.execute(
            '''
            SELECT r.*, l.user_id AS owner_id, l.title,
                   l.owner_name, u.name AS farmer_name, u.phone AS farmer_phone
            FROM rentals r
            JOIN listings l ON r.listing_id = l.id
            JOIN users u ON r.user_id = u.id
            WHERE r.id = ?
            ''',
            (rental_id,),
        ).fetchone()

        if not rental:
            conn.close()
            return jsonify({'success': False, 'error': 'Rental not found'}), 404

        if session.get('user_id') != rental['owner_id']:
            conn.close()
            return jsonify({'success': False, 'error': 'Unauthorized'}), 403

        created_at = _parse_sqlite_datetime(rental['created_at'])
        if datetime.now(timezone.utc) - created_at > timedelta(hours=2):
            conn.close()
            return jsonify({'success': False, 'error': 'Cancellation window expired (2 hours)'}), 400

        if rental['payment_id']:
            try:
                initiate_refund_for_rental(rental)
            except Exception as refund_err:
                conn.close()
                print(f'Refund error: {refund_err}')
                return jsonify({'success': False, 'error': f'Refund failed: {refund_err}'}), 502

        conn.execute(
            'UPDATE rentals SET status = ? WHERE id = ?',
            ('Cancelled', rental_id),
        )
        conn.commit()
        conn.close()
        conn = None

        from backend.features.whatsapp.notifications import notify_farmer_cancelled

        try:
            notify_farmer_cancelled(dict(rental))
        except Exception as notify_err:
            print(f'Farmer WhatsApp notify error: {notify_err}')

        return jsonify({'success': True, 'message': 'Booking cancelled and refund initiated'})

    except ValueError as ve:
        if conn:
            conn.close()
        return jsonify({'success': False, 'error': str(ve)}), 400
    except Exception as e:
        print(f'Cancellation error: {e}')
        if conn:
            try:
                conn.rollback()
            except Exception:
                pass
            conn.close()
        return jsonify({'success': False, 'error': str(e)}), 500
