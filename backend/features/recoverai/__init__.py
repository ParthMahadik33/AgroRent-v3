"""
RecoverAI Deterministic Recovery Policy Engine.
Pure deterministic evaluation of failed and abandoned payment attempts.
"""

from backend.features.recoverai.schemas import (
    POLICY_VERSION,
    RecoveryAction,
    FailureCategory,
    RiskLevel,
    PolicyConfig,
    RecoveryContext,
    RecoveryDecision,
    RecommendedIntervention,
    AIDiagnosisResult,
    AIDiagnosisRecord,
    AuditEventType,
    AuditActor,
    RecoveryResult,
)
from backend.features.recoverai.rules import (
    classify_failure,
    evaluate_hard_stops,
)
from backend.features.recoverai.policy import (
    calculate_recovery_economics,
    evaluate_recovery,
    apply_decision_to_attempt,
)
from backend.features.recoverai.ai_diagnosis import (
    BaseLLMProvider,
    StubLLMProvider,
    GeminiLLMProvider,
    OpenAILLMProvider,
    GroqLLMProvider,
    get_llm_provider,
    sanitize_context_for_ai,
    validate_ai_response,
    create_deterministic_fallback_diagnosis,
    DiagnosisCache,
    default_diagnosis_cache,
    reconcile_decision_with_ai,
    diagnose_payment_attempt,
)
from backend.features.recoverai.audit import (
    record_audit,
    get_audit_trail,
)
from backend.features.recoverai.actions import (
    execute_retry,
    execute_payment_link,
    execute_nudge,
    execute_escalation,
    execute_stop,
)
from backend.features.recoverai.executor import (
    execute_recovery_action,
)
from backend.features.recoverai.orchestrator import (
    process_recovery_attempt,
)

__all__ = [
    "POLICY_VERSION",
    "RecoveryAction",
    "FailureCategory",
    "RiskLevel",
    "PolicyConfig",
    "RecoveryContext",
    "RecoveryDecision",
    "RecommendedIntervention",
    "AIDiagnosisResult",
    "AIDiagnosisRecord",
    "AuditEventType",
    "AuditActor",
    "RecoveryResult",
    "classify_failure",
    "evaluate_hard_stops",
    "calculate_recovery_economics",
    "evaluate_recovery",
    "apply_decision_to_attempt",
    "BaseLLMProvider",
    "StubLLMProvider",
    "GeminiLLMProvider",
    "OpenAILLMProvider",
    "GroqLLMProvider",
    "get_llm_provider",
    "sanitize_context_for_ai",
    "validate_ai_response",
    "create_deterministic_fallback_diagnosis",
    "DiagnosisCache",
    "default_diagnosis_cache",
    "reconcile_decision_with_ai",
    "diagnose_payment_attempt",
    "record_audit",
    "get_audit_trail",
    "execute_retry",
    "execute_payment_link",
    "execute_nudge",
    "execute_escalation",
    "execute_stop",
    "execute_recovery_action",
    "process_recovery_attempt",
]


