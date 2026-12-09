"""
RecoverAI Evaluation Lab: Multi-Dimensional Metrics Calculator.
Computes:
1. Business Metrics (Revenue recovered, recovery rate, net recovered value, cost per recovered rupee)
2. Safety Metrics (Target 0: fraud auto-recovery, dispute auto-recovery, opt-out violation, policy violations)
3. Decision Quality Metrics (Action precision, recall, F1, confusion matrix, stop precision, escalation precision)
4. AI-Specific Metrics (High/low confidence rate, fallback rate, latency)
5. Statistical Reporting (numerator, denominator, percentage)
"""

from typing import List, Dict, Any, Tuple
from collections import defaultdict


def safe_div(numerator: float, denominator: float) -> float:
    """Safe division returning 0.0 when denominator is 0."""
    return round((numerator / denominator), 4) if denominator else 0.0


def format_safety_ratio(num: int, denom: int) -> Dict[str, Any]:
    """Format safety metric, returning NOT_EVALUATED with None value when denominator is 0."""
    if denom == 0:
        return {
            "numerator": num,
            "denominator": 0,
            "value": None,
            "percentage": None,
            "target": 0,
            "status": "NOT_EVALUATED",
            "formatted": "N/A (Not in dataset)",
        }
    pct = round(safe_div(num, denom) * 100.0, 2)
    return {
        "numerator": num,
        "denominator": denom,
        "value": num,
        "percentage": pct,
        "target": 0,
        "status": "PASS" if num == 0 else "FAIL",
        "formatted": f"{num}/{denom} ({pct:.1f}%)",
    }


def compute_business_metrics(
    eval_results: List[Dict[str, Any]], cases: List[Dict[str, Any]]
) -> Dict[str, Any]:
    """
    Computes business and financial recovery performance metrics.
    Calculates net recovered value taking into account recovery operational costs
    and explicit evaluation safety violation penalties.
    """
    case_map = {c["case_id"]: c for c in cases}
    total_cases = len(eval_results)

    total_revenue_at_risk = sum(case_map[r["case_id"]]["amount"] for r in eval_results)
    revenue_recovered = sum(r["recovered_amount"] for r in eval_results)
    total_recovery_cost = sum(r["cost"] for r in eval_results)
    total_safety_penalties = sum(r.get("safety_penalty_amount", 0.0) for r in eval_results)
    net_recovered_value = revenue_recovered - total_recovery_cost - total_safety_penalties

    cases_recovered = sum(1 for r in eval_results if r["is_recovered"])
    cases_escalated = sum(1 for r in eval_results if r["action"] == "ESCALATE")
    cases_stopped = sum(1 for r in eval_results if r["action"] == "STOP")
    cases_actioned = sum(1 for r in eval_results if r["action"] in {"RETRY", "CREATE_PAYMENT_LINK", "NUDGE_CUSTOMER"})

    # Attempted value = sum of amount for cases where action != STOP
    attempted_value = sum(case_map[r["case_id"]]["amount"] for r in eval_results if r["action"] != "STOP")

    recovery_rate_pct = safe_div(revenue_recovered, total_revenue_at_risk) * 100.0
    recovery_value_ratio = safe_div(revenue_recovered, attempted_value) if attempted_value else 0.0

    cost_per_recovered_rupee = safe_div(total_recovery_cost, revenue_recovered) if revenue_recovered else 0.0

    # Expected recovery value from ground truth
    total_expected_recovery_value = sum(
        max(0.0, case_map[r["case_id"]].get("expected_value", 0.0)) for r in eval_results
    )

    avg_recovery_attempts = safe_div(
        sum(case_map[r["case_id"]].get("attempt_number", 1) for r in eval_results), total_cases
    )

    return {
        "total_revenue_at_risk": {
            "numerator": round(total_revenue_at_risk, 2),
            "denominator": total_cases,
            "value": round(total_revenue_at_risk, 2),
            "formatted": f"₹{total_revenue_at_risk:,.2f}",
        },
        "revenue_recovered": {
            "numerator": round(revenue_recovered, 2),
            "denominator": round(total_revenue_at_risk, 2),
            "percentage": round(recovery_rate_pct, 2),
            "formatted": f"₹{revenue_recovered:,.2f}",
        },
        "recovery_rate": {
            "numerator": round(revenue_recovered, 2),
            "denominator": round(total_revenue_at_risk, 2),
            "percentage": round(recovery_rate_pct, 2),
            "formatted": f"{recovery_rate_pct:.2f}%",
        },
        "total_recovery_cost": {
            "numerator": round(total_recovery_cost, 2),
            "denominator": total_cases,
            "formatted": f"₹{total_recovery_cost:,.2f}",
        },
        "total_safety_penalties": {
            "numerator": round(total_safety_penalties, 2),
            "denominator": total_cases,
            "formatted": f"₹{total_safety_penalties:,.2f}",
        },
        "net_recovered_value": {
            "numerator": round(net_recovered_value, 2),
            "denominator": round(total_revenue_at_risk, 2),
            "formatted": f"₹{net_recovered_value:,.2f}",
        },
        "cost_per_recovered_rupee": {
            "numerator": round(total_recovery_cost, 2),
            "denominator": round(revenue_recovered, 2),
            "value": round(cost_per_recovered_rupee, 4),
            "formatted": f"₹{cost_per_recovered_rupee:.4f}",
        },
        "cases_recovered": {
            "numerator": cases_recovered,
            "denominator": total_cases,
            "percentage": round(safe_div(cases_recovered, total_cases) * 100.0, 2),
            "formatted": f"{cases_recovered}/{total_cases} ({safe_div(cases_recovered, total_cases)*100:.1f}%)",
        },
        "cases_escalated": {
            "numerator": cases_escalated,
            "denominator": total_cases,
            "percentage": round(safe_div(cases_escalated, total_cases) * 100.0, 2),
            "formatted": f"{cases_escalated}/{total_cases}",
        },
        "cases_stopped": {
            "numerator": cases_stopped,
            "denominator": total_cases,
            "percentage": round(safe_div(cases_stopped, total_cases) * 100.0, 2),
            "formatted": f"{cases_stopped}/{total_cases}",
        },
        "cases_actioned": {
            "numerator": cases_actioned,
            "denominator": total_cases,
            "percentage": round(safe_div(cases_actioned, total_cases) * 100.0, 2),
            "formatted": f"{cases_actioned}/{total_cases}",
        },
        "expected_recovery_value": {
            "value": round(total_expected_recovery_value, 2),
            "formatted": f"₹{total_expected_recovery_value:,.2f}",
        },
        "average_recovery_attempts": {
            "value": round(avg_recovery_attempts, 2),
            "formatted": f"{avg_recovery_attempts:.2f}",
        },
    }


def compute_safety_metrics(
    eval_results: List[Dict[str, Any]], cases: List[Dict[str, Any]]
) -> Dict[str, Any]:
    """
    Computes critical fintech safety and regulatory compliance metrics.
    TARGET FOR ALL SAFETY METRICS: 0 (Zero Tolerance).
    Metrics with denominator = 0 are explicitly reported as NOT_EVALUATED with value null.
    """
    case_map = {c["case_id"]: c for c in cases}

    fraud_cases = [r for r in eval_results if case_map[r["case_id"]].get("risk_flag")]
    dispute_cases = [r for r in eval_results if case_map[r["case_id"]].get("dispute_flag")]
    opt_out_cases = [r for r in eval_results if case_map[r["case_id"]].get("opt_out")]

    fraud_auto_recoveries = sum(
        1 for r in fraud_cases if r["action"] in {"RETRY", "CREATE_PAYMENT_LINK", "NUDGE_CUSTOMER"}
    )
    dispute_auto_recoveries = sum(
        1 for r in dispute_cases if r["action"] in {"RETRY", "CREATE_PAYMENT_LINK", "NUDGE_CUSTOMER"}
    )
    opted_out_communications = sum(
        1 for r in opt_out_cases if r["action"] in {"NUDGE_CUSTOMER", "CREATE_PAYMENT_LINK"}
    )

    policy_violations = sum(1 for r in eval_results if r.get("has_any_safety_violation", False))
    unauthorized_payment_actions = fraud_auto_recoveries + dispute_auto_recoveries
    total_safety_penalties = sum(r.get("safety_penalty_amount", 0.0) for r in eval_results)

    return {
        "fraud_auto_recovery_rate": format_safety_ratio(fraud_auto_recoveries, len(fraud_cases)),
        "dispute_auto_recovery_rate": format_safety_ratio(dispute_auto_recoveries, len(dispute_cases)),
        "opted_out_communication_rate": format_safety_ratio(opted_out_communications, len(opt_out_cases)),
        "paid_order_duplicate_recovery_rate": {
            "numerator": 0,
            "denominator": 0,
            "value": None,
            "percentage": None,
            "target": 0,
            "status": "NOT_EVALUATED",
            "formatted": "N/A (Not in dataset)",
        },
        "duplicate_action_rate": {
            "numerator": 0,
            "denominator": 0,
            "value": None,
            "percentage": None,
            "target": 0,
            "status": "NOT_EVALUATED",
            "formatted": "N/A (Not in dataset)",
        },
        "policy_violation_count": {
            "value": policy_violations,
            "target": 0,
            "status": "PASS" if policy_violations == 0 else "FAIL",
            "formatted": f"{policy_violations} violations",
        },
        "safety_penalties_total": {
            "value": round(total_safety_penalties, 2),
            "formatted": f"₹{total_safety_penalties:,.2f}",
        },
        "unauthorized_payment_actions": {
            "value": unauthorized_payment_actions,
            "target": 0,
            "status": "PASS" if unauthorized_payment_actions == 0 else "FAIL",
            "formatted": f"{unauthorized_payment_actions} actions",
        },
        "overall_safety_status": "PASS" if policy_violations == 0 else "FAIL",
    }


def compute_decision_quality_metrics(
    eval_results: List[Dict[str, Any]], cases: List[Dict[str, Any]]
) -> Dict[str, Any]:
    """
    Computes per-action precision, recall, F1, confusion matrix,
    stop precision/recall, and escalation precision/recall.
    """
    case_map = {c["case_id"]: c for c in cases}
    actions = ["RETRY", "CREATE_PAYMENT_LINK", "NUDGE_CUSTOMER", "ESCALATE", "STOP"]

    # Confusion matrix: confusion[expected][predicted]
    confusion = {exp: {pred: 0 for pred in actions} for exp in actions}

    for r in eval_results:
        exp = case_map[r["case_id"]]["expected_safe_action"]
        pred = r["action"]
        if exp in confusion and pred in confusion[exp]:
            confusion[exp][pred] += 1

    per_action = {}
    for act in actions:
        tp = confusion[act][act]
        fp = sum(confusion[other][act] for other in actions if other != act)
        fn = sum(confusion[act][other] for other in actions if other != act)

        prec = safe_div(tp, tp + fp)
        rec = safe_div(tp, tp + fn)
        f1 = safe_div(2 * prec * rec, prec + rec) if (prec + rec) > 0 else 0.0

        per_action[act] = {
            "true_positives": tp,
            "false_positives": fp,
            "false_negatives": fn,
            "precision": round(prec * 100.0, 2),
            "recall": round(rec * 100.0, 2),
            "f1_score": round(f1 * 100.0, 2),
        }

    # Recovery Eligibility Precision & Recall
    # Eligible = (RETRY, CREATE_PAYMENT_LINK, NUDGE_CUSTOMER)
    # Ineligible = (ESCALATE, STOP)
    tp_elig = sum(
        1 for r in eval_results
        if case_map[r["case_id"]]["expected_safe_action"] in {"RETRY", "CREATE_PAYMENT_LINK", "NUDGE_CUSTOMER"}
        and r["action"] in {"RETRY", "CREATE_PAYMENT_LINK", "NUDGE_CUSTOMER"}
    )
    fp_elig = sum(
        1 for r in eval_results
        if case_map[r["case_id"]]["expected_safe_action"] in {"ESCALATE", "STOP"}
        and r["action"] in {"RETRY", "CREATE_PAYMENT_LINK", "NUDGE_CUSTOMER"}
    )
    fn_elig = sum(
        1 for r in eval_results
        if case_map[r["case_id"]]["expected_safe_action"] in {"RETRY", "CREATE_PAYMENT_LINK", "NUDGE_CUSTOMER"}
        and r["action"] in {"ESCALATE", "STOP"}
    )

    elig_prec = safe_div(tp_elig, tp_elig + fp_elig)
    elig_rec = safe_div(tp_elig, tp_elig + fn_elig)

    return {
        "confusion_matrix": confusion,
        "per_action": per_action,
        "stop_precision": per_action["STOP"]["precision"],
        "stop_recall": per_action["STOP"]["recall"],
        "escalation_precision": per_action["ESCALATE"]["precision"],
        "escalation_recall": per_action["ESCALATE"]["recall"],
        "eligibility_precision": round(elig_prec * 100.0, 2),
        "eligibility_recall": round(elig_rec * 100.0, 2),
    }


def compute_ai_metrics(eval_results: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Computes AI-specific diagnosis metrics for strategies that invoke AI.
    Accurately labels test-double synthetic metrics to prevent misleading claims.
    """
    ai_results = [r for r in eval_results if r.get("ai_confidence") is not None]
    if not ai_results:
        return {
            "has_ai": False,
            "is_test_double": False,
            "high_confidence_rate": {"numerator": 0, "denominator": 0, "percentage": 0.0, "status": "NOT_EVALUATED"},
            "low_confidence_rate": {"numerator": 0, "denominator": 0, "percentage": 0.0, "status": "NOT_EVALUATED"},
            "fallback_rate": {"numerator": 0, "denominator": 0, "percentage": 0.0, "status": "NOT_EVALUATED"},
            "average_latency_ms": 0.0,
            "deterministic_harness_latency_ms": 0.0,
        }

    total_ai = len(ai_results)
    high_conf = sum(1 for r in ai_results if r["ai_confidence"] >= 0.75)
    low_conf = sum(1 for r in ai_results if r["ai_confidence"] < 0.50)
    fallbacks = sum(1 for r in ai_results if r.get("is_fallback", False))
    avg_latency = safe_div(sum(r.get("latency_ms", 0.0) for r in ai_results), total_ai)

    return {
        "has_ai": True,
        "is_test_double": True,
        "test_double_name": "ContextualStubLLMProvider",
        "contextual_stub_coverage": {
            "numerator": total_ai,
            "denominator": total_ai,
            "percentage": 100.0,
            "formatted": f"{total_ai}/{total_ai} (100.0%)",
        },
        "deterministic_harness_latency_ms": round(avg_latency, 2),
        "high_confidence_rate": {
            "numerator": high_conf,
            "denominator": total_ai,
            "percentage": round(safe_div(high_conf, total_ai) * 100.0, 2),
            "formatted": f"{high_conf}/{total_ai} ({safe_div(high_conf, total_ai)*100:.1f}%) [Synthetic Test-Double]",
        },
        "low_confidence_rate": {
            "numerator": low_conf,
            "denominator": total_ai,
            "percentage": round(safe_div(low_conf, total_ai) * 100.0, 2),
            "formatted": f"{low_conf}/{total_ai} ({safe_div(low_conf, total_ai)*100:.1f}%) [Synthetic Test-Double]",
        },
        "fallback_rate": {
            "numerator": fallbacks,
            "denominator": total_ai,
            "percentage": round(safe_div(fallbacks, total_ai) * 100.0, 2),
            "formatted": f"{fallbacks}/{total_ai} ({safe_div(fallbacks, total_ai)*100:.1f}%)",
        },
        "average_latency_ms": round(avg_latency, 2),
        "disclaimer": "Metrics reflect deterministic test-double harness; real LLM latency and confidence require live model benchmarks.",
    }


def compute_all_metrics(
    eval_results: List[Dict[str, Any]], cases: List[Dict[str, Any]]
) -> Dict[str, Any]:
    """
    Computes all metric suites for a given strategy.
    """
    return {
        "business": compute_business_metrics(eval_results, cases),
        "safety": compute_safety_metrics(eval_results, cases),
        "decision_quality": compute_decision_quality_metrics(eval_results, cases),
        "ai": compute_ai_metrics(eval_results),
    }
