"""
RecoverAI Deterministic Policy Engine:
- Economic valuation calculation (probability, expected value vs recovery cost)
- Action selection rules (RETRY, CREATE_PAYMENT_LINK, NUDGE_CUSTOMER, ESCALATE, STOP)
- Optional persistence of evaluated decision onto payment_attempts
"""

from typing import Tuple, Optional
from backend.features.recoverai.schemas import (
    RecoveryAction,
    FailureCategory,
    RiskLevel,
    RecoveryContext,
    RecoveryDecision,
    PolicyConfig,
    POLICY_VERSION,
)
from backend.features.recoverai.rules import classify_failure, evaluate_hard_stops


def calculate_recovery_economics(
    amount: float,
    category: str,
    attempt_number: int,
    config: PolicyConfig,
) -> Tuple[float, float, float, bool]:
    """
    Calculate estimated recovery probability, expected recovery value,
    and viability against estimated recovery cost.

    Note: The recovery probability and cost are policy parameters for this
    prototype, not production ML model outputs.
    """
    if category == FailureCategory.TRANSIENT:
        base_prob = config.prob_transient
    elif category == FailureCategory.CUSTOMER_ACTIONABLE:
        base_prob = config.prob_customer_actionable
    elif category == FailureCategory.NON_RECOVERABLE:
        base_prob = config.prob_non_recoverable
    elif category == FailureCategory.RISK:
        base_prob = config.prob_risk
    else:
        base_prob = 0.30

    # Heuristic decay with repeated failed attempts
    decay = max(0.20, 1.0 - (attempt_number - 1) * 0.25)
    prob = round(base_prob * decay, 2)

    expected_value = round(amount * prob, 2)
    cost = config.estimated_recovery_cost
    is_viable = expected_value > cost

    return prob, expected_value, cost, is_viable


def evaluate_recovery(
    ctx: RecoveryContext,
    config: Optional[PolicyConfig] = None,
) -> RecoveryDecision:
    """
    Pure deterministic policy evaluation.
    Evaluates context against classification, hard stops, economics, and action selection.
    Produces reproducible and explainable decisions without database side effects.
    """
    if config is None:
        config = PolicyConfig()

    # 1. Deterministic failure classification
    category, risk_level = classify_failure(
        failure_code=ctx.failure_code,
        failure_reason=ctx.failure_reason,
        failure_source=ctx.failure_source,
        status=ctx.status,
    )

    # 2. Hard stop rules (orderly checks before action selection)
    hard_stop_decision, rules_log = evaluate_hard_stops(
        ctx=ctx,
        category=category,
        risk_level=risk_level,
        config=config,
    )
    if hard_stop_decision:
        return hard_stop_decision

    # 3. Economic decision
    prob, exp_val, cost, is_viable = calculate_recovery_economics(
        amount=ctx.amount,
        category=category,
        attempt_number=ctx.attempt_number,
        config=config,
    )

    if not is_viable:
        rules_log.append(f"EVALUATE_ECONOMICS: NOT_VIABLE (expected ₹{exp_val:.2f} <= cost ₹{cost:.2f})")
        return RecoveryDecision(
            eligible=False,
            decision=RecoveryAction.STOP,
            reason=f"Recovery is economically unviable: expected recovery value of ₹{exp_val:.2f} does not exceed estimated recovery cost of ₹{cost:.2f}.",
            failure_category=category,
            risk_level=risk_level,
            expected_recovery_value=exp_val,
            estimated_recovery_cost=cost,
            estimated_recovery_probability=prob,
            policy_version=POLICY_VERSION,
            rules_evaluated=rules_log,
        )

    rules_log.append(f"EVALUATE_ECONOMICS: VIABLE (expected ₹{exp_val:.2f} > cost ₹{cost:.2f}, prob {prob:.2f})")

    # 4. Action Selection Rules
    # Rule A: High-value uncertain case -> ESCALATE
    if ctx.amount >= config.high_value_threshold and (category == FailureCategory.UNKNOWN or ctx.attempt_number >= 2):
        rules_log.append("ACTION_SELECTION: ESCALATE (high-value uncertain transaction)")
        return RecoveryDecision(
            eligible=True,
            decision=RecoveryAction.ESCALATE,
            reason=f"High-value transaction (₹{ctx.amount:.2f}) with repeated or uncertain failure. Escalated for manual operations review.",
            failure_category=category,
            risk_level=RiskLevel.MEDIUM,
            expected_recovery_value=exp_val,
            estimated_recovery_cost=cost,
            estimated_recovery_probability=prob,
            policy_version=POLICY_VERSION,
            rules_evaluated=rules_log,
        )

    # Rule B: Transient failure + low retry count -> RETRY
    if category == FailureCategory.TRANSIENT and ctx.attempt_number <= 2:
        rules_log.append("ACTION_SELECTION: RETRY (transient gateway/bank error)")
        return RecoveryDecision(
            eligible=True,
            decision=RecoveryAction.RETRY,
            reason=f"Transient gateway/network failure detected on attempt {ctx.attempt_number}. Automated retry is economically viable (expected ₹{exp_val:.2f}).",
            failure_category=category,
            risk_level=RiskLevel.LOW,
            expected_recovery_value=exp_val,
            estimated_recovery_cost=cost,
            estimated_recovery_probability=prob,
            policy_version=POLICY_VERSION,
            rules_evaluated=rules_log,
        )

    # Rule C: Customer actionable (instrument issues vs customer nudge)
    if category == FailureCategory.CUSTOMER_ACTIONABLE:
        code_str = (ctx.failure_code or "").lower()
        reason_str = (ctx.failure_reason or "").lower()

        # If expired card or card decline -> CREATE_PAYMENT_LINK (gives alternative payment method)
        if any(k in code_str or k in reason_str for k in ["card", "declined", "expired"]):
            rules_log.append("ACTION_SELECTION: CREATE_PAYMENT_LINK (customer payment instrument issue)")
            return RecoveryDecision(
                eligible=True,
                decision=RecoveryAction.CREATE_PAYMENT_LINK,
                reason=f"Payment instrument declined/expired ({ctx.failure_code or 'card issue'}). Generating alternative multi-rail payment link recommended.",
                failure_category=category,
                risk_level=RiskLevel.LOW,
                expected_recovery_value=exp_val,
                estimated_recovery_cost=cost,
                estimated_recovery_probability=prob,
                policy_version=POLICY_VERSION,
                rules_evaluated=rules_log,
            )

        # Insufficient funds, OTP timeout, or modal abandoned -> NUDGE_CUSTOMER
        rules_log.append("ACTION_SELECTION: NUDGE_CUSTOMER (actionable customer issue)")
        return RecoveryDecision(
            eligible=True,
            decision=RecoveryAction.NUDGE_CUSTOMER,
            reason=f"Customer-actionable failure ({ctx.failure_code or 'insufficient funds / OTP / checkout drop-off'}). Customer nudge recommended.",
            failure_category=category,
            risk_level=RiskLevel.LOW,
            expected_recovery_value=exp_val,
            estimated_recovery_cost=cost,
            estimated_recovery_probability=prob,
            policy_version=POLICY_VERSION,
            rules_evaluated=rules_log,
        )

    # Default fallback for viable cases: CREATE_PAYMENT_LINK
    rules_log.append("ACTION_SELECTION: CREATE_PAYMENT_LINK (standard recovery fallback)")
    return RecoveryDecision(
        eligible=True,
        decision=RecoveryAction.CREATE_PAYMENT_LINK,
        reason=f"Economically viable recovery opportunity (₹{exp_val:.2f} expected). Recovery payment link recommended.",
        failure_category=category,
        risk_level=RiskLevel.LOW,
        expected_recovery_value=exp_val,
        estimated_recovery_cost=cost,
        estimated_recovery_probability=prob,
        policy_version=POLICY_VERSION,
        rules_evaluated=rules_log,
    )


def apply_decision_to_attempt(
    attempt_id: int,
    decision: RecoveryDecision,
    conn=None,
) -> bool:
    """
    Persist evaluated policy decision fields onto the payment_attempts record.
    Maps decision to recovery_status:
      STOP -> STOPPED (or NOT_ELIGIBLE if ineligible)
      ESCALATE -> ESCALATED
      RETRY / CREATE_PAYMENT_LINK / NUDGE_CUSTOMER -> ACTION_SELECTED
    Updates recovery_action, recovery_reason, risk_level, expected_recovery_value.
    """
    from backend.database import _resolve_connection, _current_timestamp, RecoveryStatus

    if decision.decision == RecoveryAction.STOP:
        new_recovery_status = RecoveryStatus.NOT_ELIGIBLE if not decision.eligible and "PAID" in decision.reason else RecoveryStatus.STOPPED
    elif decision.decision == RecoveryAction.ESCALATE:
        new_recovery_status = RecoveryStatus.ESCALATED
    else:
        new_recovery_status = RecoveryStatus.ACTION_SELECTED

    db, should_close = _resolve_connection(conn)
    try:
        now_str = _current_timestamp()
        cur = db.execute('''
            UPDATE payment_attempts
            SET recovery_status = ?,
                recovery_action = ?,
                recovery_reason = ?,
                risk_level = ?,
                expected_recovery_value = ?,
                updated_at = ?
            WHERE id = ?
        ''', (
            new_recovery_status,
            decision.decision,
            decision.reason,
            decision.risk_level,
            decision.expected_recovery_value,
            now_str,
            int(attempt_id),
        ))
        if should_close:
            db.commit()
        return cur.rowcount > 0
    finally:
        if should_close:
            db.close()
