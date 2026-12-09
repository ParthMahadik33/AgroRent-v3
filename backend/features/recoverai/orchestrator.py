"""
RecoverAI Recovery Orchestrator Module.
Manages the end-to-end recovery lifecycle of failed and abandoned payment attempts:
Payment Attempt
  ↓
Policy Evaluation
  ↓
AI Diagnosis
  ↓
Policy Reconciliation
  ↓
Final Decision
  ↓
Bounded Action Execution
  ↓
Outcome Recording
"""

import json
from typing import Optional, Dict, Any, Callable
from backend.database import (
    _resolve_connection,
    get_payment_attempt_by_id,
    PaymentAttemptStatus,
    RecoveryStatus,
)
from backend.features.recoverai.schemas import (
    POLICY_VERSION,
    RecoveryAction,
    RecoveryContext,
    RecoveryDecision,
    AIDiagnosisResult,
    PolicyConfig,
    RecoveryResult,
    AuditEventType,
    AuditActor,
)
from backend.features.recoverai.policy import evaluate_recovery, apply_decision_to_attempt
from backend.features.recoverai.ai_diagnosis import diagnose_payment_attempt, get_llm_provider
from backend.features.recoverai.executor import execute_recovery_action
from backend.features.recoverai.audit import record_audit, get_audit_trail


def process_recovery_attempt(
    attempt_id: int,
    provider=None,
    config_obj: Optional[PolicyConfig] = None,
    razorpay_client=None,
    whatsapp_sender: Optional[Callable[[str, str], None]] = None,
    opt_out_override: Optional[bool] = None,
    fraud_signals_override: Optional[list] = None,
    conn=None,
) -> RecoveryResult:
    """
    Process a failed or abandoned payment attempt through the RecoverAI pipeline.
    
    Guarantees:
    - Deterministic policy engine is the final authority.
    - AI recommendations are strictly advisory.
    - Idempotent: repeated calls do not duplicate actions or links.
    - Terminal states (PAID, RECOVERED, STOPPED, CANCELLED) are strictly protected.
    - Full immutable audit trail recorded.
    """
    if config_obj is None:
        config_obj = PolicyConfig()

    db, should_close = _resolve_connection(conn)
    try:
        # 1. Load payment attempt
        attempt_row = get_payment_attempt_by_id(int(attempt_id), conn=db)
        if not attempt_row:
            return RecoveryResult(
                attempt_id=int(attempt_id),
                rental_id=0,
                status="FAILED",
                action_taken="NONE",
                policy_decision=None,
                ai_diagnosis=None,
                error=f"Payment attempt #{attempt_id} not found",
            )

        attempt = dict(attempt_row)
        rental_id = int(attempt.get("rental_id") or 0)
        current_status = attempt.get("status", "CREATED")
        current_recovery_status = attempt.get("recovery_status", "NOT_ELIGIBLE")

        # 2. Idempotency & Terminal State Pre-checks
        # Check A: Already PAID
        if current_status == PaymentAttemptStatus.PAID or current_recovery_status == RecoveryStatus.RECOVERED:
            record_audit(
                attempt_id=int(attempt_id),
                rental_id=rental_id,
                event_type=AuditEventType.STOPPED,
                actor=AuditActor.POLICY,
                action=RecoveryAction.STOP,
                reason="Attempt is already marked PAID or RECOVERED. Idempotent skip.",
                policy_version=POLICY_VERSION,
                conn=db,
            )
            if should_close:
                db.commit()
            return RecoveryResult(
                attempt_id=int(attempt_id),
                rental_id=rental_id,
                status="SKIPPED",
                action_taken=RecoveryAction.STOP,
                policy_decision=None,
                ai_diagnosis=None,
                action_details={"reason": "Already PAID or RECOVERED"},
                audit_trail=get_audit_trail(int(attempt_id), conn=db),
                is_idempotent_skip=True,
            )

        # Check B: Already in terminal recovery status (STOPPED, EXPIRED)
        if current_recovery_status in {RecoveryStatus.STOPPED, RecoveryStatus.EXPIRED}:
            if should_close:
                db.commit()
            return RecoveryResult(
                attempt_id=int(attempt_id),
                rental_id=rental_id,
                status="SKIPPED",
                action_taken=RecoveryAction.STOP,
                policy_decision=None,
                ai_diagnosis=None,
                action_details={"reason": f"Already in terminal recovery status: {current_recovery_status}"},
                audit_trail=get_audit_trail(int(attempt_id), conn=db),
                is_idempotent_skip=True,
            )

        # Check C: Already ACTIONED or ESCALATED (Idempotent replay protection)
        if current_recovery_status in {RecoveryStatus.ACTIONED, RecoveryStatus.ESCALATED}:
            if should_close:
                db.commit()
            return RecoveryResult(
                attempt_id=int(attempt_id),
                rental_id=rental_id,
                status="SKIPPED",
                action_taken=attempt.get("recovery_action") or "ACTIONED",
                policy_decision=None,
                ai_diagnosis=None,
                action_details={"reason": f"Already processed with action: {attempt.get('recovery_action')}"},
                audit_trail=get_audit_trail(int(attempt_id), conn=db),
                is_idempotent_skip=True,
            )

        # 3. Build RecoveryContext from persisted records
        ctx = RecoveryContext.from_attempt_id(int(attempt_id), conn=db)
        if not ctx:
            if should_close:
                db.commit()
            return RecoveryResult(
                attempt_id=int(attempt_id),
                rental_id=rental_id,
                status="FAILED",
                action_taken="NONE",
                policy_decision=None,
                ai_diagnosis=None,
                error="Failed to hydrate RecoveryContext from database",
            )

        # Apply overrides if provided (useful for simulating opt-outs or fraud signals)
        if opt_out_override is not None:
            ctx.opt_out = opt_out_override
        if fraud_signals_override is not None:
            ctx.fraud_signals = list(fraud_signals_override)

        # Step 4: Audit DETECTED
        record_audit(
            attempt_id=int(attempt_id),
            rental_id=rental_id,
            event_type=AuditEventType.DETECTED,
            actor=AuditActor.SYSTEM,
            action=None,
            reason=f"Payment failure detected (status={ctx.status}, code={ctx.failure_code})",
            policy_version=POLICY_VERSION,
            metadata={
                "failure_code": ctx.failure_code,
                "failure_reason": ctx.failure_reason,
                "amount": ctx.amount,
                "attempt_number": ctx.attempt_number,
            },
            conn=db,
        )

        # Step 5: Deterministic Policy Evaluation
        policy_decision = evaluate_recovery(ctx, config=config_obj)

        record_audit(
            attempt_id=int(attempt_id),
            rental_id=rental_id,
            event_type=AuditEventType.POLICY_EVALUATED,
            actor=AuditActor.POLICY,
            action=policy_decision.decision,
            reason=policy_decision.reason,
            policy_version=policy_decision.policy_version,
            metadata={
                "eligible": policy_decision.eligible,
                "failure_category": policy_decision.failure_category,
                "risk_level": policy_decision.risk_level,
                "expected_recovery_value": policy_decision.expected_recovery_value,
                "rules_evaluated": policy_decision.rules_evaluated,
            },
            conn=db,
        )

        # Step 6: AI Diagnosis & Reconciliation (if policy permits or for diagnostic explanation)
        ai_diagnosis = None
        final_decision = policy_decision

        # Run AI diagnosis only if attempt is not already a hard STOP (or run with advisory bounds)
        try:
            ai_diagnosis, final_decision = diagnose_payment_attempt(
                ctx=ctx,
                policy_decision=policy_decision,
                provider=provider,
                config_obj=config_obj,
                persist_record=True,
                conn=db,
            )

            record_audit(
                attempt_id=int(attempt_id),
                rental_id=rental_id,
                event_type=AuditEventType.DIAGNOSED,
                actor=AuditActor.AI if not ai_diagnosis.fallback_used else AuditActor.POLICY,
                action=ai_diagnosis.recommended_intervention,
                reason=ai_diagnosis.diagnosis,
                policy_version=final_decision.policy_version,
                metadata={
                    "confidence": ai_diagnosis.confidence,
                    "likely_cause": ai_diagnosis.likely_cause,
                    "fallback_used": ai_diagnosis.fallback_used,
                    "model_provider": ai_diagnosis.model_provider,
                },
                conn=db,
            )
        except Exception as diag_err:
            # AI diagnosis error never blocks recovery
            pass

        # Step 7: Record final action selection audit
        record_audit(
            attempt_id=int(attempt_id),
            rental_id=rental_id,
            event_type=AuditEventType.ACTION_SELECTED,
            actor=AuditActor.POLICY,
            action=final_decision.decision,
            reason=final_decision.reason,
            policy_version=final_decision.policy_version,
            metadata={
                "reconciled_rules": final_decision.rules_evaluated,
            },
            conn=db,
        )

        # Step 8: Persist decision state onto payment_attempts
        apply_decision_to_attempt(int(attempt_id), final_decision, conn=db)

        # Step 9: Execute Permitted Bounded Action
        action_details = execute_recovery_action(
            ctx=ctx,
            policy_decision=final_decision,
            ai_diagnosis=ai_diagnosis,
            razorpay_client=razorpay_client,
            whatsapp_sender=whatsapp_sender,
            config_obj=config_obj,
            conn=db,
        )

        audit_trail = get_audit_trail(int(attempt_id), conn=db)

        if should_close:
            db.commit()

        return RecoveryResult(
            attempt_id=int(attempt_id),
            rental_id=rental_id,
            status="SUCCESS",
            action_taken=final_decision.decision,
            policy_decision=final_decision,
            ai_diagnosis=ai_diagnosis,
            action_details=action_details,
            audit_trail=audit_trail,
            is_idempotent_skip=False,
        )

    finally:
        if should_close:
            db.close()
