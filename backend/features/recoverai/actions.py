"""
RecoverAI Action Implementation Module.
Provides explicit, bounded recovery action functions:
- execute_retry
- execute_payment_link
- execute_nudge
- execute_escalation
- execute_stop
"""

import json
import re
from datetime import datetime, timezone, timedelta
from typing import Optional, Dict, Any, Callable

import backend.config as config
from backend.database import (
    _resolve_connection,
    _current_timestamp,
    PaymentAttemptStatus,
    RecoveryStatus,
    create_payment_attempt,
    update_payment_attempt_status,
    update_recovery_state,
    record_recovery_payment_link,
    get_recovery_payment_link_by_attempt_id,
    record_recovery_nudge,
    has_recovery_nudge_been_sent,
    record_recovery_escalation,
    get_recovery_escalation_by_attempt_id,
)
from backend.features.recoverai.schemas import (
    RecoveryAction,
    RecoveryContext,
    RecoveryDecision,
    AIDiagnosisResult,
    PolicyConfig,
)


def _get_default_razorpay_client():
    """Retrieve application Razorpay client singleton."""
    from backend.features.payments.routes import _get_razorpay_client
    return _get_razorpay_client()


def _get_default_whatsapp_sender() -> Callable[[str, str], None]:
    """Retrieve default notification sender."""
    from backend.features.whatsapp.notifications import send_whatsapp
    return send_whatsapp


# ==============================================================================
# ACTION 1: RETRY
# ==============================================================================

def execute_retry(
    ctx: RecoveryContext,
    policy_decision: RecoveryDecision,
    ai_diagnosis: Optional[AIDiagnosisResult] = None,
    razorpay_client=None,
    conn=None,
) -> Dict[str, Any]:
    """
    Execute RETRY action:
    - Generates a NEW Razorpay order and a NEW payment attempt.
    - Never overwrites the old attempt; associates the new attempt with the same rental.
    - Preserves previous failure history, linking parent_attempt_id.
    - Marks old attempt as ACTIONED.
    - Does NOT automatically execute payment; provides clean payment path.
    """
    old_attempt_id = int(ctx.payment_attempt.get("id") or 0)
    rental_id = int(ctx.rental.get("id") or ctx.payment_attempt.get("rental_id") or 0)
    trusted_amount = float(ctx.amount)
    new_attempt_number = int(ctx.attempt_number) + 1

    # 1. Create new Razorpay order
    client = razorpay_client or _get_default_razorpay_client()
    paise = int(round(trusted_amount * 100))
    order_data = client.order.create({
        "amount": paise,
        "currency": "INR",
        "receipt": f"recovery_rental_{rental_id}_att_{new_attempt_number}",
        "notes": {
            "rental_id": str(rental_id),
            "parent_attempt_id": str(old_attempt_id),
            "recovery_retry": "true",
        },
    })
    new_order_id = order_data["id"]

    # 2. Persist new payment attempt in database
    new_attempt_id = create_payment_attempt(
        rental_id=rental_id,
        amount=trusted_amount,
        currency="INR",
        razorpay_order_id=new_order_id,
        status=PaymentAttemptStatus.CREATED,
        attempt_number=new_attempt_number,
        recovery_status=RecoveryStatus.PENDING,
        parent_attempt_id=old_attempt_id,
        conn=conn,
    )

    # 3. Mark the parent attempt as ACTIONED
    if old_attempt_id:
        update_recovery_state(
            attempt_id=old_attempt_id,
            recovery_status=RecoveryStatus.ACTIONED,
            recovery_action=RecoveryAction.RETRY,
            recovery_reason=f"Spawned retry attempt #{new_attempt_number} (Order ID: {new_order_id})",
            risk_level=policy_decision.risk_level,
            expected_recovery_value=policy_decision.expected_recovery_value,
            conn=conn,
        )

    payment_path = f"/renting?rental_id={rental_id}"

    return {
        "action": RecoveryAction.RETRY,
        "success": True,
        "new_attempt_id": new_attempt_id,
        "new_order_id": new_order_id,
        "amount": trusted_amount,
        "attempt_number": new_attempt_number,
        "parent_attempt_id": old_attempt_id,
        "payment_path": payment_path,
    }


# ==============================================================================
# ACTION 2: CREATE_PAYMENT_LINK
# ==============================================================================

def execute_payment_link(
    ctx: RecoveryContext,
    policy_decision: RecoveryDecision,
    ai_diagnosis: Optional[AIDiagnosisResult] = None,
    razorpay_client=None,
    config_obj: Optional[PolicyConfig] = None,
    conn=None,
) -> Dict[str, Any]:
    """
    Execute CREATE_PAYMENT_LINK action:
    - Creates a server-side multi-rail Razorpay payment link.
    - Uses trusted amount from database (never from LLM).
    - Idempotent: returns existing payment link if already created for this attempt.
    - Persists link ID, URL, and expiration.
    """
    attempt_id = int(ctx.payment_attempt.get("id") or 0)
    rental_id = int(ctx.rental.get("id") or ctx.payment_attempt.get("rental_id") or 0)
    trusted_amount = float(ctx.amount)
    if config_obj is None:
        config_obj = PolicyConfig()

    # 1. Idempotency check: Return existing link if already created for this attempt
    existing_link = get_recovery_payment_link_by_attempt_id(attempt_id, conn=conn)
    if existing_link:
        return {
            "action": RecoveryAction.CREATE_PAYMENT_LINK,
            "success": True,
            "payment_link_id": existing_link["razorpay_payment_link_id"],
            "payment_link_url": existing_link["payment_link_url"],
            "amount": float(existing_link["amount"]),
            "is_duplicate": True,
        }

    # 2. Extract safe customer details
    cust_name = (ctx.customer.get("name") if ctx.customer else None) or "AgroRent Customer"
    cust_email = (ctx.customer.get("email") if ctx.customer else None) or "customer@agrorent.local"
    raw_phone = (ctx.customer.get("phone") if ctx.customer else None) or "+919820123456"
    digits_only = re.sub(r"\D", "", raw_phone)
    if len(digits_only) < 10 or len(set(digits_only[-10:])) <= 1:
        cust_phone = "+919820123456"
    else:
        cust_phone = raw_phone

    # Expiration calculation
    expiry_minutes = config_obj.payment_link_expiry_minutes
    expires_dt = datetime.now(timezone.utc) + timedelta(minutes=expiry_minutes)
    expires_timestamp = int(expires_dt.timestamp())
    expires_str = expires_dt.strftime("%Y-%m-%d %H:%M:%S")

    # 3. Create payment link with official Razorpay SDK
    client = razorpay_client or _get_default_razorpay_client()
    paise = int(round(trusted_amount * 100))
    link_payload = {
        "amount": paise,
        "currency": "INR",
        "accept_partial": False,
        "reference_id": f"rec_att_{attempt_id}_{int(datetime.now(timezone.utc).timestamp())}",
        "description": f"AgroRent Equipment Booking Recovery #{rental_id}",
        "customer": {
            "name": cust_name,
            "email": cust_email,
            "contact": cust_phone,
        },
        "notify": {"sms": False, "email": False},  # RecoverAI orchestrates communication
        "expire_by": expires_timestamp,
        "notes": {
            "rental_id": str(rental_id),
            "attempt_id": str(attempt_id),
            "recovery_policy": policy_decision.policy_version,
        },
    }

    resp = client.payment_link.create(link_payload)
    link_id = resp["id"]
    link_url = resp.get("short_url") or resp.get("url") or f"https://rzp.io/i/{link_id}"

    # 4. Persist in recovery_payment_links
    record_recovery_payment_link(
        attempt_id=attempt_id,
        rental_id=rental_id,
        razorpay_payment_link_id=link_id,
        payment_link_url=link_url,
        amount=trusted_amount,
        status="CREATED",
        expires_at=expires_str,
        conn=conn,
    )

    # 5. Update attempt recovery status to ACTIONED
    update_recovery_state(
        attempt_id=attempt_id,
        recovery_status=RecoveryStatus.ACTIONED,
        recovery_action=RecoveryAction.CREATE_PAYMENT_LINK,
        recovery_reason=f"Payment link generated: {link_url}",
        risk_level=policy_decision.risk_level,
        expected_recovery_value=policy_decision.expected_recovery_value,
        conn=conn,
    )

    return {
        "action": RecoveryAction.CREATE_PAYMENT_LINK,
        "success": True,
        "payment_link_id": link_id,
        "payment_link_url": link_url,
        "amount": trusted_amount,
        "expires_at": expires_str,
        "is_duplicate": False,
    }


# ==============================================================================
# ACTION 3: NUDGE_CUSTOMER
# ==============================================================================

def execute_nudge(
    ctx: RecoveryContext,
    policy_decision: RecoveryDecision,
    ai_diagnosis: Optional[AIDiagnosisResult] = None,
    payment_link_url: Optional[str] = None,
    whatsapp_sender: Optional[Callable[[str, str], None]] = None,
    config_obj: Optional[PolicyConfig] = None,
    conn=None,
) -> Dict[str, Any]:
    """
    Execute NUDGE_CUSTOMER action:
    - Dispatches a polite, plain-language recovery notification via WhatsApp.
    - Strictly respects opt-out status (never sends to opted-out users).
    - Idempotent: checks for prior duplicate sends on this attempt.
    - Limits message length according to config_obj.max_message_length.
    - Never exposes sensitive credit card tokens or auth details.
    """
    attempt_id = int(ctx.payment_attempt.get("id") or 0)
    rental_id = int(ctx.rental.get("id") or ctx.payment_attempt.get("rental_id") or 0)
    if config_obj is None:
        config_obj = PolicyConfig()

    # 1. Opt-out safety guard
    if ctx.opt_out:
        record_recovery_nudge(
            attempt_id=attempt_id,
            rental_id=rental_id,
            channel="whatsapp",
            message_type="payment_recovery",
            recipient_phone=ctx.customer.get("phone") if ctx.customer else None,
            message_body="[SKIPPED: CUSTOMER_OPTED_OUT]",
            delivery_status="OPTED_OUT",
            conn=conn,
        )
        return {
            "action": RecoveryAction.NUDGE_CUSTOMER,
            "success": False,
            "skipped": True,
            "reason": "Customer opted out of recovery communications",
        }

    # 2. Idempotency guard: Prevent duplicate nudges for the same payment attempt
    if has_recovery_nudge_been_sent(attempt_id, channel="whatsapp", conn=conn):
        return {
            "action": RecoveryAction.NUDGE_CUSTOMER,
            "success": True,
            "skipped": True,
            "reason": "Duplicate nudge prevented; message already sent for this attempt",
        }

    # 3. Recipient phone lookup
    recipient_phone = (
        (ctx.customer.get("phone") if ctx.customer else None) or
        (ctx.rental.get("farmer_phone") if ctx.rental else None) or
        (ctx.rental.get("phone") if ctx.rental else None)
    )
    if not recipient_phone:
        return {
            "action": RecoveryAction.NUDGE_CUSTOMER,
            "success": False,
            "skipped": True,
            "reason": "No recipient phone number available",
        }

    # 4. Message formulation
    amount = float(ctx.amount)
    equipment_title = (ctx.rental.get("title") or ctx.rental.get("equipment_name") or "Equipment") if ctx.rental else "Equipment"
    
    # Use payment link URL if provided or look up if existing
    link_url = payment_link_url
    if not link_url:
        existing_link = get_recovery_payment_link_by_attempt_id(attempt_id, conn=conn)
        if existing_link:
            link_url = existing_link["payment_link_url"]

    link_text = f"\nComplete your payment here: {link_url}" if link_url else f"\nView your booking here: agrorent.local/renting"

    if ai_diagnosis and not ai_diagnosis.fallback_used and ai_diagnosis.customer_explanation:
        body = (
            f"Hello from AgroRent!\n\n"
            f"We noticed an issue with your recent booking payment of ₹{amount:.2f} for *{equipment_title}*.\n\n"
            f"{ai_diagnosis.customer_explanation}\n"
            f"{link_text}\n\n"
            f"Need assistance? Reply to this message or contact AgroRent support."
        )
    else:
        body = (
            f"Hello from AgroRent!\n\n"
            f"Your booking payment of ₹{amount:.2f} for *{equipment_title}* could not be processed.\n"
            f"Please verify your payment method or account details and try again.\n"
            f"{link_text}\n\n"
            f"Need assistance? Reply to this message or contact AgroRent support."
        )

    # Truncate to maximum message length if needed
    if len(body) > config_obj.max_message_length:
        body = body[:config_obj.max_message_length - 3] + "..."

    # 5. Dispatch notification
    sender = whatsapp_sender or _get_default_whatsapp_sender()
    try:
        res = sender(recipient_phone, body)
        if res is False:
            delivery_status = "FAILED: Delivery provider error / quota exceeded"
            success = False
        else:
            delivery_status = "SENT"
            success = True
    except Exception as exc:
        delivery_status = f"FAILED: {exc}"
        success = False

    # 6. Record nudge in database
    record_recovery_nudge(
        attempt_id=attempt_id,
        rental_id=rental_id,
        channel="whatsapp",
        message_type="payment_recovery",
        recipient_phone=recipient_phone,
        message_body=body,
        delivery_status=delivery_status,
        conn=conn,
    )

    # 7. Update attempt status to ACTIONED (even if delivery failed, action was attempted)
    update_recovery_state(
        attempt_id=attempt_id,
        recovery_status=RecoveryStatus.ACTIONED,
        recovery_action=RecoveryAction.NUDGE_CUSTOMER,
        recovery_reason=f"Recovery nudge processed via WhatsApp to {recipient_phone} ({delivery_status})",
        risk_level=policy_decision.risk_level,
        expected_recovery_value=policy_decision.expected_recovery_value,
        conn=conn,
    )

    return {
        "action": RecoveryAction.NUDGE_CUSTOMER,
        "success": success,
        "recipient_phone": recipient_phone,
        "delivery_status": delivery_status,
        "message_length": len(body),
        "skipped": False,
    }


# ==============================================================================
# ACTION 4: ESCALATE
# ==============================================================================

def execute_escalation(
    ctx: RecoveryContext,
    policy_decision: RecoveryDecision,
    ai_diagnosis: Optional[AIDiagnosisResult] = None,
    conn=None,
) -> Dict[str, Any]:
    """
    Execute ESCALATE action:
    - Creates a structured merchant review record in recovery_escalations.
    - Zero automated contact with the customer.
    - Sets attempt recovery_status to ESCALATED.
    """
    attempt_id = int(ctx.payment_attempt.get("id") or 0)
    rental_id = int(ctx.rental.get("id") or ctx.payment_attempt.get("rental_id") or 0)
    amount = float(ctx.amount)

    ai_diag_text = ai_diagnosis.diagnosis if ai_diagnosis else None
    likely_cause = ai_diagnosis.likely_cause if ai_diagnosis else (ctx.failure_reason or "Unknown")
    recommended_step = f"Manual investigation required for {policy_decision.risk_level} risk case ({likely_cause})"

    escalation_id = record_recovery_escalation(
        attempt_id=attempt_id,
        rental_id=rental_id,
        amount=amount,
        failure_reason=ctx.failure_reason or ctx.failure_code,
        risk_level=policy_decision.risk_level,
        ai_diagnosis=ai_diag_text,
        policy_decision=policy_decision.decision,
        recommended_next_step=recommended_step,
        status="OPEN",
        conn=conn,
    )

    update_recovery_state(
        attempt_id=attempt_id,
        recovery_status=RecoveryStatus.ESCALATED,
        recovery_action=RecoveryAction.ESCALATE,
        recovery_reason=policy_decision.reason,
        risk_level=policy_decision.risk_level,
        expected_recovery_value=policy_decision.expected_recovery_value,
        conn=conn,
    )

    return {
        "action": RecoveryAction.ESCALATE,
        "success": True,
        "escalation_id": escalation_id,
        "status": "OPEN",
        "risk_level": policy_decision.risk_level,
    }


# ==============================================================================
# ACTION 5: STOP
# ==============================================================================

def execute_stop(
    ctx: RecoveryContext,
    policy_decision: RecoveryDecision,
    ai_diagnosis: Optional[AIDiagnosisResult] = None,
    conn=None,
) -> Dict[str, Any]:
    """
    Execute STOP action:
    - Zero external side effects (no payments, links, or messages created).
    - Persists final stop status and decision reason.
    """
    attempt_id = int(ctx.payment_attempt.get("id") or 0)
    
    # If already PAID, set NOT_ELIGIBLE, otherwise STOPPED
    new_status = RecoveryStatus.NOT_ELIGIBLE if not policy_decision.eligible and "PAID" in policy_decision.reason else RecoveryStatus.STOPPED

    if attempt_id:
        update_recovery_state(
            attempt_id=attempt_id,
            recovery_status=new_status,
            recovery_action=RecoveryAction.STOP,
            recovery_reason=policy_decision.reason,
            risk_level=policy_decision.risk_level,
            expected_recovery_value=policy_decision.expected_recovery_value,
            conn=conn,
        )

    return {
        "action": RecoveryAction.STOP,
        "success": True,
        "recovery_status": new_status,
        "reason": policy_decision.reason,
    }
