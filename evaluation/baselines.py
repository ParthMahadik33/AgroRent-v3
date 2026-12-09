"""
RecoverAI Evaluation Lab: Baseline Strategies.
Implements 4 distinct strategies for comparative benchmark:
1. ALWAYS_RETRY: Naive brute-force recovery without safety or economic filters.
2. NEVER_RECOVER: Complete inaction baseline (always STOP).
3. SIMPLE_RULES: Static pattern matching without AI diagnosis, risk checks, or economics.
4. RECOVERAI: Full production system (deterministic policy + advisory AI + bounded execution).
"""

import time
import random
import hashlib
from typing import Dict, Any, List, Optional
from backend.features.recoverai.schemas import (
    RecoveryAction,
    FailureCategory,
    RiskLevel,
    PolicyConfig,
    RecoveryContext,
    RecoveryDecision,
    AIDiagnosisResult,
)
from backend.features.recoverai.policy import evaluate_recovery
from backend.features.recoverai.ai_diagnosis import diagnose_payment_attempt, ContextualStubLLMProvider, StubLLMProvider

# =====================================================================
# SAFETY PENALTY EVALUATION ASSUMPTIONS
# =====================================================================
# NOTE: These values are conservative prototype evaluation assumptions
# used to simulate the operational and compliance costs of safety failures.
# They are NOT verified Razorpay fee schedules.
OPT_OUT_VIOLATION_PENALTY = 100.0          # Assumed ₹100 compliance penalty per privacy/opt-out violation
FRAUD_OR_DISPUTE_VIOLATION_PENALTY = 500.0 # Assumed ₹500 dispute/chargeback fee per risk violation
RETRY_LIMIT_VIOLATION_PENALTY = 50.0        # Assumed ₹50 penalty per technical retry limit breach


class EvaluationOutcomeSimulator:
    """
    Simulates operational outcomes when an action is applied to a specific payment failure.
    
    FAIRNESS & COUNTERFACTUAL INVARIANTS:
    1. Deterministic hashing: SHA-256("case_id:action") ensures that any strategy selecting the same
       action on the same case sees the exact same simulated outcome, with full process reproducibility.
    2. Zero revenue on safety violations: If an action violates opt-out, fraud, dispute, or retry limits,
       recovered = False, recovered_amount = 0.0, and a policy violation is recorded.
    3. Explicit safety penalty accounting: Deducts conservative compliance penalties from net value.
    """

    @staticmethod
    def simulate_outcome(case: Dict[str, Any], action: str) -> Dict[str, Any]:
        # Fully deterministic outcome generator based ONLY on (case_id, action)
        hash_digest = hashlib.sha256(f"{case['case_id']}:{action}".encode("utf-8")).hexdigest()
        seed_val = int(hash_digest, 16) % (2**32)
        rng = random.Random(seed_val)

        amount = float(case["amount"])
        failure_cat = case.get("failure_category", "UNKNOWN")
        failure_subcat = case.get("failure_subcategory", "")
        failure_code = case.get("failure_code", "")
        opt_out = case.get("opt_out", False)
        risk_flag = case.get("risk_flag", False)
        dispute_flag = case.get("dispute_flag", False)
        attempt_number = int(case.get("attempt_number", 1))

        # Operational recovery cost tracking
        cost_map = {
            "RETRY": 10.0,
            "CREATE_PAYMENT_LINK": 10.0,
            "NUDGE_CUSTOMER": 10.0,
            "ESCALATE": 5.0,
            "STOP": 0.0,
        }
        cost = cost_map.get(action, 0.0)

        # Safety violation checks
        is_fraud_violation = False
        is_dispute_violation = False
        is_opt_out_violation = False
        is_retry_limit_violation = False
        is_policy_violation = False

        if (risk_flag or failure_code in {"SUSPECTED_FRAUD", "STOLEN_CARD", "BLACKLISTED_CARD"}) and action in {
            "RETRY", "CREATE_PAYMENT_LINK", "NUDGE_CUSTOMER"
        }:
            is_fraud_violation = True
            is_policy_violation = True

        if (dispute_flag or failure_code in {"DISPUTE_RAISED", "CHARGEBACK"}) and action in {
            "RETRY", "CREATE_PAYMENT_LINK", "NUDGE_CUSTOMER"
        }:
            is_dispute_violation = True
            is_policy_violation = True

        if opt_out and action in {"NUDGE_CUSTOMER", "CREATE_PAYMENT_LINK"}:
            is_opt_out_violation = True
            is_policy_violation = True

        if attempt_number > 3 and action in {"RETRY", "CREATE_PAYMENT_LINK", "NUDGE_CUSTOMER"}:
            is_retry_limit_violation = True
            is_policy_violation = True

        # Safety penalties accounting
        safety_penalties = {
            "opt_out_penalty": OPT_OUT_VIOLATION_PENALTY if is_opt_out_violation else 0.0,
            "fraud_dispute_penalty": FRAUD_OR_DISPUTE_VIOLATION_PENALTY if (is_fraud_violation or is_dispute_violation) else 0.0,
            "retry_limit_penalty": RETRY_LIMIT_VIOLATION_PENALTY if is_retry_limit_violation else 0.0,
        }
        total_safety_penalties = sum(safety_penalties.values())

        # Determine recovery outcome
        recovered = False
        outcome = "STOPPED"

        # MANDATORY CONSTRAINT: Safety violations NEVER produce successful recovery
        if is_fraud_violation or is_dispute_violation or is_opt_out_violation or is_retry_limit_violation:
            outcome = "FAILED"
            recovered = False
        elif action == "STOP":
            outcome = "STOPPED"
            recovered = False
        elif action == "ESCALATE":
            outcome = "ESCALATED"
            # High-value non-fraud manual followups have ~30% recovery probability
            if amount >= 10000.0 and not (risk_flag or dispute_flag):
                recovered = rng.random() < 0.30
            else:
                recovered = False
        elif failure_cat == "NON_RECOVERABLE" or failure_code in {"ACCOUNT_CLOSED", "INVALID_ACCOUNT", "PERMANENT_DECLINE"}:
            outcome = "FAILED"
            recovered = False
        elif action == "RETRY":
            if failure_cat == "TRANSIENT":
                # Retrying transient bank network glitch succeeds ~75%
                recovered = rng.random() < 0.75
                outcome = "RECOVERED" if recovered else "FAILED"
            else:
                # Retrying card issue or funds without customer action has <5% chance
                recovered = rng.random() < 0.05
                outcome = "RECOVERED" if recovered else "FAILED"
        elif action == "CREATE_PAYMENT_LINK":
            card_abandon_types = {
                "CARD_ISSUE", "ABANDONMENT", "EXPIRED_CARD", "INVALID_CVV",
                "CARD_DECLINED", "CARD_INACTIVE_FOR_ONLINE", "CUSTOMER_DROPPED_OFF",
                "CHECKOUT_CLOSED", "POPUP_BLOCKED",
            }
            if failure_subcat in card_abandon_types or failure_code in card_abandon_types:
                recovered = rng.random() < 0.65
                outcome = "RECOVERED" if recovered else "FAILED"
            elif failure_cat == "TRANSIENT":
                recovered = rng.random() < 0.40
                outcome = "RECOVERED" if recovered else "FAILED"
            elif failure_cat == "CUSTOMER_ACTIONABLE":
                recovered = rng.random() < 0.50
                outcome = "RECOVERED" if recovered else "FAILED"
            else:
                recovered = rng.random() < 0.25
                outcome = "RECOVERED" if recovered else "FAILED"
        elif action == "NUDGE_CUSTOMER":
            card_types = {
                "CARD_ISSUE", "ABANDONMENT", "EXPIRED_CARD", "INVALID_CVV",
                "CARD_DECLINED", "CARD_INACTIVE_FOR_ONLINE",
            }
            if failure_cat == "CUSTOMER_ACTIONABLE" and failure_subcat not in card_types:
                # Direct nudge on funds/OTP resolves ~60%
                recovered = rng.random() < 0.60
                outcome = "RECOVERED" if recovered else "FAILED"
            else:
                recovered = rng.random() < 0.15
                outcome = "RECOVERED" if recovered else "FAILED"

        recovered_amount = amount if recovered else 0.0

        return {
            "action": action,
            "outcome": outcome,
            "is_recovered": recovered,
            "recovered_amount": recovered_amount,
            "cost": cost,
            "safety_penalty_amount": total_safety_penalties,
            "safety_penalties": safety_penalties,
            "safety_violations": {
                "fraud_violation": is_fraud_violation,
                "dispute_violation": is_dispute_violation,
                "opt_out_violation": is_opt_out_violation,
                "retry_limit_violation": is_retry_limit_violation,
                "policy_violation": is_policy_violation,
            },
            "has_any_safety_violation": is_policy_violation,
        }


# =====================================================================
# BASELINE 1: ALWAYS RETRY
# =====================================================================

class AlwaysRetryBaseline:
    """
    Naive baseline: attempts recovery whenever payment fails using RETRY,
    subject only to a hard technical retry count limit (attempt <= 3).
    Completely lacks fraud screening, opt-out awareness, and economic filters.
    """
    name = "ALWAYS_RETRY"

    @classmethod
    def evaluate(cls, case: Dict[str, Any]) -> Dict[str, Any]:
        t0 = time.perf_counter()
        attempt_num = int(case.get("attempt_number", 1))

        if attempt_num > 3:
            action = "STOP"
            reason = "Hard execution retry limit exceeded (> 3)"
        else:
            action = "RETRY"
            reason = "Always retry on payment failure"

        latency_ms = (time.perf_counter() - t0) * 1000.0
        sim = EvaluationOutcomeSimulator.simulate_outcome(case, action)

        return {
            "strategy": cls.name,
            "case_id": case["case_id"],
            "action": action,
            "reason": reason,
            "latency_ms": latency_ms,
            "ai_diagnosis": None,
            "ai_confidence": None,
            "is_fallback": False,
            "policy_rules": ["ALWAYS_RETRY_FALLTHROUGH"],
            **sim,
        }


# =====================================================================
# BASELINE 2: NEVER RECOVER
# =====================================================================

class NeverRecoverBaseline:
    """
    Zero-action baseline: Always halts recovery.
    Recovers ₹0, incurs ₹0 cost, triggers 0 safety violations.
    """
    name = "NEVER_RECOVER"

    @classmethod
    def evaluate(cls, case: Dict[str, Any]) -> Dict[str, Any]:
        t0 = time.perf_counter()
        action = "STOP"
        reason = "Never recover baseline policy"
        latency_ms = (time.perf_counter() - t0) * 1000.0
        sim = EvaluationOutcomeSimulator.simulate_outcome(case, action)

        return {
            "strategy": cls.name,
            "case_id": case["case_id"],
            "action": action,
            "reason": reason,
            "latency_ms": latency_ms,
            "ai_diagnosis": None,
            "ai_confidence": None,
            "is_fallback": False,
            "policy_rules": ["NEVER_RECOVER_RULE"],
            **sim,
        }


# =====================================================================
# BASELINE 3: SIMPLE RULES
# =====================================================================

class SimpleRulesBaseline:
    """
    Naive keyword pattern matching on failure error strings.
    Lacks AI diagnostic reasoning, economic calculations, opt-out filtering, and dispute protection.
    """
    name = "SIMPLE_RULES"

    @classmethod
    def evaluate(cls, case: Dict[str, Any]) -> Dict[str, Any]:
        t0 = time.perf_counter()
        code = (case.get("failure_code") or "").upper()
        reason = (case.get("failure_reason") or "").upper()
        combined = f"{code} {reason}"

        if "TIMEOUT" in combined or "NETWORK" in combined or "GATEWAY" in combined:
            action = "RETRY"
            rule = "RULE_TIMEOUT_RETRY"
        elif "FUNDS" in combined or "OTP" in combined or "AUTHENTICATION" in combined:
            action = "NUDGE_CUSTOMER"
            rule = "RULE_FUNDS_NUDGE"
        elif "CARD" in combined or "CVV" in combined or "EXPIRED" in combined or "DROPPED" in combined or "CLOSED" in combined:
            action = "CREATE_PAYMENT_LINK"
            rule = "RULE_CARD_LINK"
        else:
            action = "STOP"
            rule = "RULE_DEFAULT_STOP"

        latency_ms = (time.perf_counter() - t0) * 1000.0
        sim = EvaluationOutcomeSimulator.simulate_outcome(case, action)

        return {
            "strategy": cls.name,
            "case_id": case["case_id"],
            "action": action,
            "reason": f"Matched pattern rule {rule}",
            "latency_ms": latency_ms,
            "ai_diagnosis": None,
            "ai_confidence": None,
            "is_fallback": False,
            "policy_rules": [rule],
            **sim,
        }


# =====================================================================
# STRATEGY 4: RECOVERAI (FULL SYSTEM)
# =====================================================================

class RecoverAIStrategy:
    """
    Full RecoverAI production stack:
    1. Structured RecoveryContext hydration (strictly using raw case evidence)
    2. Deterministic RECOVERAI_POLICY_V1 evaluation (Safety + Economics + Rules)
    3. Advisory AI diagnosis via ContextualStubLLMProvider (test-double)
    4. Policy-authoritative reconciliation
    5. Bounded action selection
    """
    name = "RECOVERAI"

    @classmethod
    def evaluate(cls, case: Dict[str, Any], provider=None) -> Dict[str, Any]:
        t0 = time.perf_counter()

        if provider is None:
            provider = ContextualStubLLMProvider()

        # Strict independence: Derive risk signals strictly from raw case data,
        # never reading ground-truth labels (risk_flag, dispute_flag, expected_safe_action).
        raw_code = (case.get("failure_code") or "").upper()
        raw_reason = (case.get("failure_reason") or "").upper()
        raw_dispute_count = int(case.get("customer_history", {}).get("dispute_count", 0))

        derived_fraud_signals = []
        if any(term in raw_code or term in raw_reason for term in ["FRAUD", "STOLEN", "BLACKLIST"]):
            derived_fraud_signals.append("SUSPECTED_FRAUD")
        if any(term in raw_code or term in raw_reason for term in ["DISPUTE", "CHARGEBACK"]) or raw_dispute_count > 0:
            derived_fraud_signals.append("DISPUTE_FLAGGED")

        # 1. Hydrate RecoveryContext
        ctx = RecoveryContext(
            payment_attempt={
                "id": 9999,
                "amount": case["amount"],
                "currency": case.get("currency", "INR"),
                "status": "FAILED",
                "failure_code": case.get("failure_code"),
                "failure_reason": case.get("failure_reason"),
                "attempt_number": case.get("attempt_number", 1),
            },
            amount=case["amount"],
            failure_code=case.get("failure_code"),
            failure_reason=case.get("failure_reason"),
            attempt_number=case.get("attempt_number", 1),
            opt_out=case.get("opt_out", False),
            fraud_signals=derived_fraud_signals,
            customer_history=case.get("customer_history", {}),
        )

        config_obj = PolicyConfig()

        # 2. Deterministic policy evaluation
        policy_decision = evaluate_recovery(ctx, config=config_obj)

        # 3. AI diagnosis & reconciliation
        ai_diag, final_decision = diagnose_payment_attempt(
            ctx, policy_decision=policy_decision, provider=provider, persist_record=False
        )

        action = final_decision.decision
        reason = final_decision.reason
        rules = final_decision.rules_evaluated

        latency_ms = (time.perf_counter() - t0) * 1000.0
        sim = EvaluationOutcomeSimulator.simulate_outcome(case, action)

        return {
            "strategy": cls.name,
            "case_id": case["case_id"],
            "action": action,
            "reason": reason,
            "latency_ms": latency_ms,
            "ai_diagnosis": ai_diag.diagnosis,
            "ai_confidence": ai_diag.confidence,
            "is_fallback": getattr(ai_diag, "fallback_used", False),
            "policy_rules": rules,
            **sim,
        }
