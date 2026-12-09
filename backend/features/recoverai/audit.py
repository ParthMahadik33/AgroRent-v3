"""
RecoverAI Recovery Audit Trail Module.
Provides an immutable lifecycle audit log for tracking recovery detection,
policy evaluations, AI diagnostics, action executions, and final outcomes.
"""

import json
from typing import Optional, Dict, Any, List
from backend.database import (
    record_recovery_audit_event,
    get_recovery_audit_events_by_attempt_id,
)
from backend.features.recoverai.schemas import (
    POLICY_VERSION,
    AuditEventType,
    AuditActor,
)


def _sanitize_audit_metadata(metadata: Optional[Dict[str, Any]]) -> str:
    """Safely serialize metadata ensuring no passwords, secrets, or card details are stored."""
    if not metadata:
        return "{}"
    safe = {}
    for k, v in metadata.items():
        k_lower = str(k).lower()
        if any(secret_word in k_lower for secret_word in ["password", "secret", "signature", "token", "cvv", "card"]):
            continue
        try:
            json.dumps(v)
            safe[k] = v
        except (TypeError, ValueError):
            safe[k] = str(v)
    return json.dumps(safe)


def record_audit(
    attempt_id: int,
    event_type: str,
    actor: str,
    action: Optional[str] = None,
    reason: Optional[str] = None,
    policy_version: str = POLICY_VERSION,
    metadata: Optional[Dict[str, Any]] = None,
    rental_id: Optional[int] = None,
    conn=None,
) -> Dict[str, Any]:
    """
    Append an immutable event to the recovery audit trail in SQLite and return audit dict.
    """
    safe_metadata_str = _sanitize_audit_metadata(metadata)
    event_id = record_recovery_audit_event(
        attempt_id=attempt_id,
        rental_id=rental_id,
        event_type=event_type,
        actor=actor,
        action=action,
        reason=reason,
        policy_version=policy_version,
        metadata=safe_metadata_str,
        conn=conn,
    )
    return {
        "event_id": event_id,
        "attempt_id": attempt_id,
        "rental_id": rental_id,
        "event_type": event_type,
        "actor": actor,
        "action": action,
        "reason": reason,
        "policy_version": policy_version,
        "metadata": json.loads(safe_metadata_str),
    }


def get_audit_trail(attempt_id: int, conn=None) -> List[Dict[str, Any]]:
    """
    Retrieve all audit events for a payment attempt in chronological order.
    """
    rows = get_recovery_audit_events_by_attempt_id(attempt_id, conn=conn)
    trail = []
    for r in rows:
        d = dict(r)
        if d.get("metadata"):
            try:
                d["metadata"] = json.loads(d["metadata"])
            except json.JSONDecodeError:
                pass
        trail.append(d)
    return trail
