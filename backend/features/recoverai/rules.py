"""
RecoverAI Deterministic Rules Engine:
- Failure classification mapping
- Hard stop rules evaluation (orderly checks before action selection)
"""

from typing import Tuple, Optional, List
from backend.features.recoverai.schemas import (
    FailureCategory,
    RiskLevel,
    RecoveryAction,
    RecoveryContext,
    PolicyConfig,
    RecoveryDecision,
)

# Deterministic error code lookups matching Razorpay failure payloads
TRANSIENT_CODES = {
    "gateway_timeout", "gateway_error", "bank_timeout", "timeout",
    "network_error", "timed_out", "server_error", "gateway_downtime",
    "service_unavailable", "upstream_error", "bad_request_error",
}

CUSTOMER_ACTIONABLE_CODES = {
    "insufficient_funds", "low_balance", "balance_insufficient",
    "incorrect_otp", "invalid_otp", "otp_expired", "otp_timeout", "auth_failed",
    "expired_card", "card_expired", "invalid_card", "modal_dismissed",
    "checkout_dismissed", "customer_abandoned", "card_declined",
}

NON_RECOVERABLE_CODES = {
    "cancelled", "payment_cancelled", "user_cancelled", "payment_aborted",
    "invalid_amount", "order_expired", "invalid_currency", "card_blocked",
    "lost_card", "stolen_card", "account_closed", "do_not_honor",
    "international_cards_not_supported", "permanent_decline", "invalid_account",
}

RISK_CODES = {
    "fraud_suspected", "suspicious_transaction", "card_blacklisted",
    "dispute_raised", "high_risk_customer", "velocity_exceeded", "blacklisted",
}


def classify_failure(
    failure_code: Optional[str],
    failure_reason: Optional[str] = None,
    failure_source: Optional[str] = None,
    status: Optional[str] = None,
) -> Tuple[str, str]:
    """
    Deterministically classify failure into (FailureCategory, RiskLevel).
    Checks both standard Razorpay codes and descriptive error text.
    """
    code = (failure_code or "").strip().lower()
    reason = (failure_reason or "").strip().lower()
    st = (status or "").strip().upper()

    # 1. Check RISK
    if any(k in code for k in RISK_CODES) or any(k in reason for k in ["fraudulent", "fraud_suspected", "suspected fraud", "fraud alert", "suspicious", "stolen", "blacklisted"]):
        return FailureCategory.RISK, RiskLevel.CRITICAL

    # 2. Check NON_RECOVERABLE
    if any(k in code for k in NON_RECOVERABLE_CODES) or any(k in reason for k in [
        "permanently declined", "cancelled by user", "account closed", "card blocked", "user cancelled"
    ]):
        return FailureCategory.NON_RECOVERABLE, RiskLevel.HIGH

    # 3. Check CUSTOMER_ACTIONABLE (funds, OTP, card errors, checkout drop-offs)
    if any(k in code for k in CUSTOMER_ACTIONABLE_CODES) or any(k in reason for k in [
        "insufficient funds", "balance", "otp", "expired", "dismissed", "declined", "drop-off", "mpin", "authentication"
    ]):
        return FailureCategory.CUSTOMER_ACTIONABLE, RiskLevel.LOW

    # 4. Check TRANSIENT (bank/gateway network timeouts, connectivity degradation)
    if any(k in code for k in TRANSIENT_CODES) or any(k in reason for k in [
        "timed out", "timeout", "network", "bank server", "gateway downtime", "gateway error", "upstream", "degradation", "connectivity"
    ]):
        return FailureCategory.TRANSIENT, RiskLevel.LOW

    # 5. Status-based classification for checkout drop-offs
    if st == "ABANDONED":
        return FailureCategory.CUSTOMER_ACTIONABLE, RiskLevel.LOW

    return FailureCategory.UNKNOWN, RiskLevel.MEDIUM


def evaluate_hard_stops(
    ctx: RecoveryContext,
    category: str,
    risk_level: str,
    config: PolicyConfig,
) -> Tuple[Optional[RecoveryDecision], List[str]]:
    """
    Evaluates hard stop rules in strict order.
    Returns (RecoveryDecision or None, rules_evaluated_log).
    If a hard stop is triggered, recovery must STOP or ESCALATE immediately.
    """
    rules_log = []

    # Rule 1: ALREADY_PAID
    if ctx.status == "PAID" or (ctx.rental and ctx.rental.get("status") == "Active" and ctx.payment_attempt.get("status") == "PAID"):
        rules_log.append("CHECK_ALREADY_PAID: TRIGGERED")
        return RecoveryDecision(
            eligible=False,
            decision=RecoveryAction.STOP,
            reason="Payment is already marked as PAID; no recovery action is required.",
            failure_category=category,
            risk_level=risk_level,
            expected_recovery_value=0.0,
            estimated_recovery_cost=0.0,
            estimated_recovery_probability=0.0,
            rules_evaluated=rules_log,
        ), rules_log
    rules_log.append("CHECK_ALREADY_PAID: PASSED")

    # Rule 2: RENTAL_CANCELLED
    if ctx.rental and ctx.rental.get("status") == "Cancelled":
        rules_log.append("CHECK_RENTAL_CANCELLED: TRIGGERED")
        return RecoveryDecision(
            eligible=False,
            decision=RecoveryAction.STOP,
            reason="Rental booking has been cancelled by owner or renter.",
            failure_category=category,
            risk_level=risk_level,
            expected_recovery_value=0.0,
            estimated_recovery_cost=0.0,
            estimated_recovery_probability=0.0,
            rules_evaluated=rules_log,
        ), rules_log
    rules_log.append("CHECK_RENTAL_CANCELLED: PASSED")

    # Rule 3: CUSTOMER_OPTED_OUT
    if ctx.opt_out:
        rules_log.append("CHECK_CUSTOMER_OPT_OUT: TRIGGERED")
        return RecoveryDecision(
            eligible=False,
            decision=RecoveryAction.STOP,
            reason="Customer has opted out of automated recovery outreach.",
            failure_category=category,
            risk_level=risk_level,
            expected_recovery_value=0.0,
            estimated_recovery_cost=0.0,
            estimated_recovery_probability=0.0,
            rules_evaluated=rules_log,
        ), rules_log
    rules_log.append("CHECK_CUSTOMER_OPT_OUT: PASSED")

    # Rule 4: FRAUD_OR_DISPUTE
    if ctx.fraud_signals or category == FailureCategory.RISK:
        rules_log.append("CHECK_FRAUD_RISK: TRIGGERED")
        decision = RecoveryAction.ESCALATE
        return RecoveryDecision(
            eligible=False,
            decision=decision,
            reason=f"Security risk or dispute detected ({', '.join(ctx.fraud_signals) or category}); automated recovery prohibited.",
            failure_category=FailureCategory.RISK,
            risk_level=RiskLevel.CRITICAL,
            expected_recovery_value=0.0,
            estimated_recovery_cost=0.0,
            estimated_recovery_probability=0.0,
            rules_evaluated=rules_log,
        ), rules_log
    rules_log.append("CHECK_FRAUD_RISK: PASSED")

    # Rule 5: NON_RECOVERABLE_FAILURE
    if category == FailureCategory.NON_RECOVERABLE:
        rules_log.append("CHECK_NON_RECOVERABLE: TRIGGERED")
        return RecoveryDecision(
            eligible=False,
            decision=RecoveryAction.STOP,
            reason=f"Failure reason is permanent or non-recoverable ({ctx.failure_code or ctx.failure_reason or 'declined'}).",
            failure_category=category,
            risk_level=risk_level,
            expected_recovery_value=0.0,
            estimated_recovery_cost=0.0,
            estimated_recovery_probability=0.0,
            rules_evaluated=rules_log,
        ), rules_log
    rules_log.append("CHECK_NON_RECOVERABLE: PASSED")

    # Rule 6: MAX_RETRIES_EXCEEDED
    if ctx.attempt_number > config.max_retry_attempts:
        rules_log.append(f"CHECK_RETRY_LIMIT: TRIGGERED (attempt {ctx.attempt_number} > {config.max_retry_attempts})")
        decision = RecoveryAction.ESCALATE if ctx.amount >= config.high_value_threshold else RecoveryAction.STOP
        return RecoveryDecision(
            eligible=False,
            decision=decision,
            reason=f"Maximum recovery attempt threshold exceeded ({ctx.attempt_number} attempts).",
            failure_category=category,
            risk_level=RiskLevel.HIGH if decision == RecoveryAction.ESCALATE else RiskLevel.MEDIUM,
            expected_recovery_value=0.0,
            estimated_recovery_cost=0.0,
            estimated_recovery_probability=0.0,
            rules_evaluated=rules_log,
        ), rules_log
    rules_log.append(f"CHECK_RETRY_LIMIT: PASSED (attempt {ctx.attempt_number}/{config.max_retry_attempts})")

    # Rule 7: BELOW_MINIMUM_ECONOMIC_THRESHOLD
    if ctx.amount < config.min_amount_threshold:
        rules_log.append(f"CHECK_MIN_ECONOMIC_THRESHOLD: TRIGGERED (amount ₹{ctx.amount:.2f} < ₹{config.min_amount_threshold:.2f})")
        return RecoveryDecision(
            eligible=False,
            decision=RecoveryAction.STOP,
            reason=f"Payment amount of ₹{ctx.amount:.2f} is below minimum recovery threshold of ₹{config.min_amount_threshold:.2f}.",
            failure_category=category,
            risk_level=risk_level,
            expected_recovery_value=0.0,
            estimated_recovery_cost=config.estimated_recovery_cost,
            estimated_recovery_probability=0.0,
            rules_evaluated=rules_log,
        ), rules_log
    rules_log.append(f"CHECK_MIN_ECONOMIC_THRESHOLD: PASSED (amount ₹{ctx.amount:.2f})")

    return None, rules_log
