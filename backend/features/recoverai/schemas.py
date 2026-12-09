"""
RecoverAI Recovery Policy Engine Data Schemas and Context Structures.
"""

from dataclasses import dataclass, field, asdict
from typing import Optional, List, Dict, Any

POLICY_VERSION = "RECOVERAI_POLICY_V1"


class RecoveryAction:
    RETRY = "RETRY"
    CREATE_PAYMENT_LINK = "CREATE_PAYMENT_LINK"
    NUDGE_CUSTOMER = "NUDGE_CUSTOMER"
    ESCALATE = "ESCALATE"
    STOP = "STOP"

    ALL = {RETRY, CREATE_PAYMENT_LINK, NUDGE_CUSTOMER, ESCALATE, STOP}


class FailureCategory:
    TRANSIENT = "TRANSIENT"
    CUSTOMER_ACTIONABLE = "CUSTOMER_ACTIONABLE"
    NON_RECOVERABLE = "NON_RECOVERABLE"
    RISK = "RISK"
    UNKNOWN = "UNKNOWN"

    ALL = {TRANSIENT, CUSTOMER_ACTIONABLE, NON_RECOVERABLE, RISK, UNKNOWN}


class RiskLevel:
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


@dataclass
class PolicyConfig:
    """Configurable economic and operational parameters for RecoverAI policy prototype."""
    min_amount_threshold: float = 50.0       # Minimum payment in INR to justify recovery
    high_value_threshold: float = 10000.0    # High-value booking threshold in INR
    max_retry_attempts: int = 3              # Maximum number of automated attempts
    estimated_recovery_cost: float = 10.0    # Estimated cost per recovery attempt in INR
    max_message_length: int = 500            # Maximum character length for customer outreach
    cooldown_seconds: int = 300              # Minimum seconds between repeated outreach actions
    payment_link_expiry_minutes: int = 1440  # Default payment link expiry (24 hours)

    # Base recovery probabilities by failure category (policy parameters for prototype)
    prob_transient: float = 0.70
    prob_customer_actionable: float = 0.50
    prob_abandoned: float = 0.40
    prob_non_recoverable: float = 0.05
    prob_risk: float = 0.00


@dataclass
class RecoveryContext:
    """
    Normalized input context for policy evaluation.
    Holds only verifiable data from payment_attempts, rentals, and customer records.
    """
    payment_attempt: Dict[str, Any]
    rental: Optional[Dict[str, Any]] = None
    customer: Optional[Dict[str, Any]] = None

    # Normalized fields
    amount: float = 0.0
    failure_code: Optional[str] = None
    failure_reason: Optional[str] = None
    failure_source: Optional[str] = None
    failure_step: Optional[str] = None
    status: str = "CREATED"
    attempt_number: int = 1
    previous_attempts: List[Dict[str, Any]] = field(default_factory=list)
    customer_history: Dict[str, Any] = field(default_factory=dict)
    opt_out: bool = False
    fraud_signals: List[str] = field(default_factory=list)

    @classmethod
    def from_attempt_id(cls, attempt_id: int, conn=None) -> Optional["RecoveryContext"]:
        """
        Build RecoveryContext by looking up real persisted records in the SQLite database.
        """
        from backend.database import _resolve_connection
        db, should_close = _resolve_connection(conn)
        try:
            # 1. Payment attempt
            cur = db.execute("SELECT * FROM payment_attempts WHERE id = ?", (int(attempt_id),))
            attempt_row = cur.fetchone()
            if not attempt_row:
                return None
            attempt_dict = dict(attempt_row)

            # 2. Rental
            rental_dict = None
            rental_id = attempt_dict.get("rental_id")
            if rental_id:
                cur = db.execute("SELECT * FROM rentals WHERE id = ?", (int(rental_id),))
                rental_row = cur.fetchone()
                if rental_row:
                    rental_dict = dict(rental_row)
                    if rental_dict.get("listing_id"):
                        cur = db.execute("SELECT title, equipment_name, category, price, pricing_type FROM listings WHERE id = ?", (int(rental_dict["listing_id"]),))
                        listing_row = cur.fetchone()
                        if listing_row:
                            for k in listing_row.keys():
                                if k not in rental_dict:
                                    rental_dict[k] = listing_row[k]

            # 3. Customer
            customer_dict = None
            user_id = rental_dict.get("user_id") if rental_dict else None
            if user_id:
                cur = db.execute("SELECT id, name, email, phone FROM users WHERE id = ?", (int(user_id),))
                user_row = cur.fetchone()
                if user_row:
                    customer_dict = dict(user_row)

            # 4. Previous attempts for this rental
            prev_attempts = []
            if rental_id:
                cur = db.execute(
                    "SELECT * FROM payment_attempts WHERE rental_id = ? AND id != ? ORDER BY attempt_number ASC",
                    (int(rental_id), int(attempt_id))
                )
                prev_attempts = [dict(r) for r in cur.fetchall()]

            # 5. Customer historical stats (prior completed rentals vs prior failed rentals)
            customer_history = {}
            if user_id:
                cur = db.execute(
                    "SELECT COUNT(*) as total_rentals, SUM(CASE WHEN status='Active' THEN 1 ELSE 0 END) as active_rentals FROM rentals WHERE user_id = ?",
                    (int(user_id),)
                )
                stats = cur.fetchone()
                if stats:
                    customer_history = {
                        "total_rentals": stats["total_rentals"],
                        "completed_or_active_rentals": stats["active_rentals"] or 0,
                    }

            amount = float(attempt_dict.get("amount") or (rental_dict.get("total_amount") if rental_dict else 0.0) or 0.0)

            return cls(
                payment_attempt=attempt_dict,
                rental=rental_dict,
                customer=customer_dict,
                amount=amount,
                failure_code=attempt_dict.get("failure_code"),
                failure_reason=attempt_dict.get("failure_reason"),
                failure_source=attempt_dict.get("failure_source"),
                failure_step=attempt_dict.get("failure_step"),
                status=attempt_dict.get("status", "CREATED"),
                attempt_number=int(attempt_dict.get("attempt_number", 1)),
                previous_attempts=prev_attempts,
                customer_history=customer_history,
                opt_out=False,
                fraud_signals=[],
            )
        finally:
            if should_close:
                db.close()


@dataclass
class RecoveryDecision:
    """
    Structured outcome of a deterministic policy evaluation.
    """
    eligible: bool
    decision: str                            # RETRY | CREATE_PAYMENT_LINK | NUDGE_CUSTOMER | ESCALATE | STOP
    reason: str                              # Human-readable explanation
    failure_category: str                    # TRANSIENT | CUSTOMER_ACTIONABLE | NON_RECOVERABLE | RISK | UNKNOWN
    risk_level: str                          # LOW | MEDIUM | HIGH | CRITICAL
    expected_recovery_value: float           # In INR
    estimated_recovery_cost: float           # In INR
    estimated_recovery_probability: float    # 0.0 to 1.0 (prototype parameter)
    policy_version: str = POLICY_VERSION
    rules_evaluated: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class RecommendedIntervention:
    RETRY = "RETRY"
    PAYMENT_LINK = "PAYMENT_LINK"
    NUDGE = "NUDGE"
    ESCALATE = "ESCALATE"
    STOP = "STOP"

    ALL = {RETRY, PAYMENT_LINK, NUDGE, ESCALATE, STOP}


@dataclass
class AIDiagnosisResult:
    """
    Structured AI failure diagnosis output.
    """
    diagnosis: str
    failure_category: str                    # TRANSIENT | CUSTOMER_ACTIONABLE | NON_RECOVERABLE | RISK | UNKNOWN
    confidence: float                        # 0.0 to 1.0 (model-reported confidence)
    likely_cause: str
    recommended_intervention: str            # RETRY | PAYMENT_LINK | NUDGE | ESCALATE | STOP
    customer_explanation: str
    merchant_explanation: str
    reasoning_factors: List[str]
    model_provider: str = "stub"
    fallback_used: bool = False
    raw_response: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @property
    def is_high_confidence(self) -> bool:
        return self.confidence >= 0.75

    @property
    def is_uncertain(self) -> bool:
        return 0.50 <= self.confidence < 0.75

    @property
    def is_low_confidence(self) -> bool:
        return self.confidence < 0.50


@dataclass
class AIDiagnosisRecord:
    """
    Observability audit record for persisting or exporting diagnostic results.
    """
    attempt_id: int
    model_provider: str
    policy_version: str
    diagnosis: str
    confidence: float
    recommended_intervention: str
    fallback_used: bool
    created_at: str
    raw_response: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class AuditEventType:
    DETECTED = "DETECTED"
    DIAGNOSED = "DIAGNOSED"
    POLICY_EVALUATED = "POLICY_EVALUATED"
    ACTION_SELECTED = "ACTION_SELECTED"
    ACTION_EXECUTED = "ACTION_EXECUTED"
    ACTION_FAILED = "ACTION_FAILED"
    RECOVERED = "RECOVERED"
    ESCALATED = "ESCALATED"
    STOPPED = "STOPPED"

    ALL = {
        DETECTED, DIAGNOSED, POLICY_EVALUATED, ACTION_SELECTED,
        ACTION_EXECUTED, ACTION_FAILED, RECOVERED, ESCALATED, STOPPED
    }


class AuditActor:
    SYSTEM = "system"
    POLICY = "policy"
    AI = "ai"
    MERCHANT = "merchant"

    ALL = {SYSTEM, POLICY, AI, MERCHANT}


@dataclass
class RecoveryResult:
    """
    Structured outcome of orchestrating a recovery lifecycle on a payment attempt.
    """
    attempt_id: int
    rental_id: int
    status: str                         # SUCCESS | SKIPPED | FAILED
    action_taken: str                   # RETRY | CREATE_PAYMENT_LINK | NUDGE_CUSTOMER | ESCALATE | STOP | NONE
    policy_decision: RecoveryDecision
    ai_diagnosis: Optional[AIDiagnosisResult]
    action_details: Dict[str, Any] = field(default_factory=dict)
    audit_trail: List[Dict[str, Any]] = field(default_factory=list)
    is_idempotent_skip: bool = False
    error: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "attempt_id": self.attempt_id,
            "rental_id": self.rental_id,
            "status": self.status,
            "action_taken": self.action_taken,
            "policy_decision": self.policy_decision.to_dict() if self.policy_decision else None,
            "ai_diagnosis": self.ai_diagnosis.to_dict() if self.ai_diagnosis else None,
            "action_details": self.action_details,
            "audit_trail": self.audit_trail,
            "is_idempotent_skip": self.is_idempotent_skip,
            "error": self.error,
        }


