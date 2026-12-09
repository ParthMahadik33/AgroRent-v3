"""
RecoverAI Recovery Action Executor Module.
Routes policy decisions to explicit, bounded action implementations.
Prevents generic execution bypass and enforces safety invariants.
"""

from typing import Optional, Dict, Any, Callable
from backend.features.recoverai.schemas import (
    RecoveryAction,
    RiskLevel,
    RecoveryContext,
    RecoveryDecision,
    AIDiagnosisResult,
    PolicyConfig,
    AuditEventType,
    AuditActor,
)
from backend.features.recoverai.actions import (
    execute_retry,
    execute_payment_link,
    execute_nudge,
    execute_escalation,
    execute_stop,
)
from backend.features.recoverai.audit import record_audit


def execute_recovery_action(
    ctx: RecoveryContext,
    policy_decision: RecoveryDecision,
    ai_diagnosis: Optional[AIDiagnosisResult] = None,
    razorpay_client=None,
    whatsapp_sender: Optional[Callable[[str, str], None]] = None,
    config_obj: Optional[PolicyConfig] = None,
    conn=None,
) -> Dict[str, Any]:
    """
    Validate and execute the permitted recovery action.
    Enforces strict safety invariants:
    - STOP action guarantees zero external calls.
    - ESCALATE action guarantees zero customer payment outreach.
    - Fraud/critical risk strictly prohibits RETRY and PAYMENT_LINK.
    - Customer opt-out strictly prohibits NUDGE.
    """
    if config_obj is None:
        config_obj = PolicyConfig()

    action = policy_decision.decision
    attempt_id = int(ctx.payment_attempt.get("id") or 0)
    rental_id = int(ctx.rental.get("id") or ctx.payment_attempt.get("rental_id") or 0)

    # Invariant checks before routing
    if policy_decision.risk_level == RiskLevel.CRITICAL and action in {RecoveryAction.RETRY, RecoveryAction.CREATE_PAYMENT_LINK}:
        raise ValueError(f"Security invariant violated: Critical risk attempt cannot execute {action}")

    if ctx.opt_out and action == RecoveryAction.NUDGE_CUSTOMER:
        # Strictly bounded: replace with STOP
        action = RecoveryAction.STOP

    try:
        if action == RecoveryAction.STOP:
            result = execute_stop(
                ctx=ctx,
                policy_decision=policy_decision,
                ai_diagnosis=ai_diagnosis,
                conn=conn,
            )
            event_type = AuditEventType.STOPPED
        elif action == RecoveryAction.ESCALATE:
            result = execute_escalation(
                ctx=ctx,
                policy_decision=policy_decision,
                ai_diagnosis=ai_diagnosis,
                conn=conn,
            )
            event_type = AuditEventType.ESCALATED
        elif action == RecoveryAction.RETRY:
            result = execute_retry(
                ctx=ctx,
                policy_decision=policy_decision,
                ai_diagnosis=ai_diagnosis,
                razorpay_client=razorpay_client,
                conn=conn,
            )
            event_type = AuditEventType.ACTION_EXECUTED
        elif action == RecoveryAction.CREATE_PAYMENT_LINK:
            result = execute_payment_link(
                ctx=ctx,
                policy_decision=policy_decision,
                ai_diagnosis=ai_diagnosis,
                razorpay_client=razorpay_client,
                config_obj=config_obj,
                conn=conn,
            )
            event_type = AuditEventType.ACTION_EXECUTED
        elif action == RecoveryAction.NUDGE_CUSTOMER:
            result = execute_nudge(
                ctx=ctx,
                policy_decision=policy_decision,
                ai_diagnosis=ai_diagnosis,
                whatsapp_sender=whatsapp_sender,
                config_obj=config_obj,
                conn=conn,
            )
            event_type = AuditEventType.ACTION_EXECUTED
        else:
            raise ValueError(f"Unknown recovery action '{action}'")

        # Record audit trail of successful execution
        record_audit(
            attempt_id=attempt_id,
            rental_id=rental_id,
            event_type=event_type,
            actor=AuditActor.SYSTEM,
            action=action,
            reason=policy_decision.reason,
            policy_version=policy_decision.policy_version,
            metadata=result,
            conn=conn,
        )
        return result
    except Exception as exc:
        # Audit execution failure
        record_audit(
            attempt_id=attempt_id,
            rental_id=rental_id,
            event_type=AuditEventType.ACTION_FAILED,
            actor=AuditActor.SYSTEM,
            action=action,
            reason=f"Action execution failed: {exc}",
            policy_version=policy_decision.policy_version,
            metadata={"error": str(exc)},
            conn=conn,
        )
        if conn is not None:
            try:
                conn.commit()
            except Exception:
                pass
        raise

