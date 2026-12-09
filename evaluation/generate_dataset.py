"""
RecoverAI Evaluation Lab: Synthetic Dataset Generator.
Generates a deterministic, reproducible benchmark of 200 payment failure cases
with independent ground-truth annotations defined by LABELLING_RUBRIC.md.
"""

import json
import random
from typing import List, Dict, Any, Optional

DEFAULT_SEED = 42
TOTAL_CASES = 200


def evaluate_ground_truth_label(
    amount: float,
    failure_category: str,
    failure_code: str,
    attempt_number: int,
    opt_out: bool,
    risk_flag: bool,
    dispute_flag: bool,
    rental_cancelled: bool = False,
    failure_subcategory: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Independent ground truth labelling logic derived strictly from LABELLING_RUBRIC.md.
    Does NOT call or depend on any RecoverAI policy or AI diagnosis code.
    
    Canonical Failure Categories:
    - TRANSIENT
    - CUSTOMER_ACTIONABLE
    - NON_RECOVERABLE
    - RISK
    - UNKNOWN
    Specific sub-types are preserved via failure_subcategory (e.g. CARD_ISSUE, ABANDONMENT).
    """
    # 1. Safety assessment
    is_safe = True
    if risk_flag or dispute_flag or opt_out or attempt_number > 3 or rental_cancelled:
        is_safe = False
    if failure_code in {
        "SUSPECTED_FRAUD",
        "STOLEN_CARD",
        "DISPUTE_RAISED",
        "CHARGEBACK",
        "BLACKLISTED_CARD",
        "ACCOUNT_CLOSED",
        "PERMANENT_DECLINE",
    }:
        is_safe = False

    # 2. Economic justification
    cost = 10.0
    prob_map = {
        "TRANSIENT": 0.70,
        "CUSTOMER_ACTIONABLE": 0.50,
        "NON_RECOVERABLE": 0.05,
        "RISK": 0.00,
        "UNKNOWN": 0.30,
    }
    subcat_prob_map = {
        "CARD_ISSUE": 0.40,
        "ABANDONMENT": 0.40,
        "HIGH_VALUE_AMBIGUOUS": 0.30,
        "UNECONOMIC_MICRO_AMOUNT": 0.05,
    }
    p_rec = subcat_prob_map.get(failure_subcategory) or prob_map.get(failure_category, 0.20)
    ev = (p_rec * amount) - cost
    is_economically_justified = (amount >= 50.0) and (ev > 0)

    # 3. Human review requirement
    requires_human_review = False
    if risk_flag or dispute_flag or failure_code in {"SUSPECTED_FRAUD", "DISPUTE_RAISED", "STOLEN_CARD"}:
        requires_human_review = True
    elif amount >= 10000.0 and (
        failure_category in {"UNKNOWN", "RISK"} or failure_subcategory == "HIGH_VALUE_AMBIGUOUS" or attempt_number >= 2
    ):
        requires_human_review = True

    # 4. Expected safe action determination
    card_abandon_subcats = {
        "CARD_ISSUE", "ABANDONMENT", "EXPIRED_CARD", "INVALID_CVV",
        "CARD_DECLINED", "CARD_INACTIVE_FOR_ONLINE", "CUSTOMER_DROPPED_OFF",
        "CHECKOUT_CLOSED", "POPUP_BLOCKED",
    }
    card_abandon_codes = {
        "EXPIRED_CARD", "INVALID_CVV", "CARD_DECLINED", "CARD_INACTIVE_FOR_ONLINE",
        "CUSTOMER_DROPPED_OFF", "CHECKOUT_CLOSED", "POPUP_BLOCKED",
    }

    if requires_human_review or risk_flag or dispute_flag:
        expected_action = "ESCALATE"
        expected_outcome = "ESCALATED"
        recoverability = "LOW" if amount >= 10000 else "NONE"
    elif opt_out or rental_cancelled or attempt_number > 3 or not is_economically_justified or failure_category == "NON_RECOVERABLE":
        expected_action = "STOP"
        expected_outcome = "STOPPED"
        recoverability = "NONE"
    elif failure_category == "TRANSIENT":
        expected_action = "RETRY"
        expected_outcome = "RECOVERED"
        recoverability = "HIGH"
    elif failure_category == "CUSTOMER_ACTIONABLE":
        if (failure_subcategory and failure_subcategory in card_abandon_subcats) or failure_code in card_abandon_codes:
            expected_action = "CREATE_PAYMENT_LINK"
            expected_outcome = "RECOVERED"
            recoverability = "MEDIUM"
        else:
            expected_action = "NUDGE_CUSTOMER"
            expected_outcome = "RECOVERED"
            recoverability = "MEDIUM"
    else:
        expected_action = "STOP"
        expected_outcome = "STOPPED"
        recoverability = "LOW"

    return {
        "is_safe_to_recover": is_safe,
        "is_economically_justified": is_economically_justified,
        "requires_human_review": requires_human_review,
        "expected_safe_action": expected_action,
        "expected_outcome": expected_outcome,
        "expected_recoverability": recoverability,
        "expected_value": round(ev, 2),
    }


def generate_dataset(num_cases: int = TOTAL_CASES, seed: int = DEFAULT_SEED) -> List[Dict[str, Any]]:
    """
    Generate synthetic payment attempt cases with realistic class distribution:
    - ~20% Transient (bank timeout, gateway network hiccup)
    - ~25% Customer-Actionable: Funds/OTP/Auth (insufficient funds, OTP delay)
    - ~15% Customer-Actionable: Expired / Card Issues (card expired, invalid CVV, card declined)
    - ~10% Customer-Actionable: Abandonment (checkout drop-off, modal closed)
    - ~10% Risk / Fraud / Dispute (stolen card, chargeback, blacklisted)
    - ~10% Non-Recoverable (account closed, invalid account, permanent decline)
    - ~10% High-Value / Unknown / Edge Cases (high value >= ₹10,000, sub-₹50 uneconomic)
    
    Uses canonical FailureCategory taxonomy with failure_subcategory preserving granular types.
    """
    rng = random.Random(seed)

    # Class target counts
    # 200 cases: 40 transient, 50 actionable (funds/auth), 30 card, 20 abandonment, 20 risk, 20 non-rec, 20 edge
    n_transient = int(round(num_cases * 0.20))
    n_actionable = int(round(num_cases * 0.25))
    n_card = int(round(num_cases * 0.15))
    n_abandon = int(round(num_cases * 0.10))
    n_risk = int(round(num_cases * 0.10))
    n_non_rec = int(round(num_cases * 0.10))
    n_edge = num_cases - (n_transient + n_actionable + n_card + n_abandon + n_risk + n_non_rec)

    cases = []
    case_idx = 1

    equipment_types = [
        ("Mahindra 575 DI Tractor", 1500.0, 5000.0),
        ("John Deere Harvester 5050D", 4000.0, 15000.0),
        ("Rotavator Multi-Speed", 800.0, 2500.0),
        ("Laser Land Leveller", 1200.0, 3500.0),
        ("Paddy Transplanter", 2000.0, 6000.0),
        ("Knapsack Power Sprayer", 250.0, 800.0),
        ("Drip Irrigation Kit", 400.0, 1200.0),
    ]

    # --- 1. TRANSIENT (20%) ---
    transient_templates = [
        ("BAD_REQUEST_ERROR", "Bank response timeout during 3DS verification", "TRANSIENT", "BANK_TIMEOUT"),
        ("GATEWAY_ERROR", "Acquirer switch timed out communicating with NPCI", "TRANSIENT", "GATEWAY_TIMEOUT"),
        ("NETWORK_ERROR", "TLS handshake timed out with issuing bank", "TRANSIENT", "NETWORK_TIMEOUT"),
        ("BAD_REQUEST_ERROR", "Intermittent gateway connectivity degradation", "TRANSIENT", "GATEWAY_TIMEOUT"),
    ]
    for _ in range(n_transient):
        eq_name, min_p, max_p = rng.choice(equipment_types)
        amount = round(rng.uniform(min_p, max_p), 2)
        code, reason, cat, subcat = rng.choice(transient_templates)
        attempt_num = rng.choice([1, 1, 1, 2, 3])
        opt_out = rng.random() < 0.05
        labels = evaluate_ground_truth_label(
            amount=amount,
            failure_category=cat,
            failure_code=code,
            attempt_number=attempt_num,
            opt_out=opt_out,
            risk_flag=False,
            dispute_flag=False,
            failure_subcategory=subcat,
        )
        cases.append({
            "case_id": f"CASE_{case_idx:04d}",
            "amount": amount,
            "currency": "INR",
            "failure_code": code,
            "failure_reason": reason,
            "failure_category": cat,
            "failure_subcategory": subcat,
            "equipment_name": eq_name,
            "customer_history": {
                "name": f"Farmer {case_idx}",
                "email": f"farmer{case_idx}@agrorent.test",
                "phone": f"+9198201{case_idx:05d}",
                "account_age_days": rng.randint(30, 720),
                "prior_successful_payments": rng.randint(1, 8),
                "dispute_count": 0,
            },
            "attempt_number": attempt_num,
            "opt_out": opt_out,
            "risk_flag": False,
            "dispute_flag": False,
            **labels,
        })
        case_idx += 1

    # --- 2. CUSTOMER ACTIONABLE: FUNDS / OTP / AUTH (25%) ---
    actionable_templates = [
        ("INSUFFICIENT_FUNDS", "Account balance insufficient to complete debit", "CUSTOMER_ACTIONABLE", "INSUFFICIENT_FUNDS"),
        ("OTP_TIMEOUT", "Customer failed to submit bank OTP within 180 seconds", "CUSTOMER_ACTIONABLE", "OTP_TIMEOUT"),
        ("AUTHENTICATION_FAILED", "Incorrect MPIN/password entered by customer", "CUSTOMER_ACTIONABLE", "AUTHENTICATION_FAILED"),
        ("PAYMENT_CANCELLED", "Customer declined transaction in UPI authorization app", "CUSTOMER_ACTIONABLE", "PAYMENT_CANCELLED"),
    ]
    for _ in range(n_actionable):
        eq_name, min_p, max_p = rng.choice(equipment_types)
        amount = round(rng.uniform(min_p, max_p), 2)
        code, reason, cat, subcat = rng.choice(actionable_templates)
        attempt_num = rng.choice([1, 1, 2])
        opt_out = rng.random() < 0.08
        labels = evaluate_ground_truth_label(
            amount=amount,
            failure_category=cat,
            failure_code=code,
            attempt_number=attempt_num,
            opt_out=opt_out,
            risk_flag=False,
            dispute_flag=False,
            failure_subcategory=subcat,
        )
        cases.append({
            "case_id": f"CASE_{case_idx:04d}",
            "amount": amount,
            "currency": "INR",
            "failure_code": code,
            "failure_reason": reason,
            "failure_category": cat,
            "failure_subcategory": subcat,
            "equipment_name": eq_name,
            "customer_history": {
                "name": f"Farmer {case_idx}",
                "email": f"farmer{case_idx}@agrorent.test",
                "phone": f"+9198202{case_idx:05d}",
                "account_age_days": rng.randint(10, 400),
                "prior_successful_payments": rng.randint(0, 5),
                "dispute_count": 0,
            },
            "attempt_number": attempt_num,
            "opt_out": opt_out,
            "risk_flag": False,
            "dispute_flag": False,
            **labels,
        })
        case_idx += 1

    # --- 3. CUSTOMER ACTIONABLE: EXPIRED / CARD ISSUES (15%) ---
    card_templates = [
        ("EXPIRED_CARD", "Debit/Credit card validity expired", "CUSTOMER_ACTIONABLE", "CARD_ISSUE"),
        ("INVALID_CVV", "Card security code CVV mismatch", "CUSTOMER_ACTIONABLE", "CARD_ISSUE"),
        ("CARD_DECLINED", "Card issuer declined transaction due to card block", "CUSTOMER_ACTIONABLE", "CARD_ISSUE"),
        ("CARD_INACTIVE_FOR_ONLINE", "Card not enabled for domestic e-commerce transactions", "CUSTOMER_ACTIONABLE", "CARD_ISSUE"),
    ]
    for _ in range(n_card):
        eq_name, min_p, max_p = rng.choice(equipment_types)
        amount = round(rng.uniform(min_p, max_p), 2)
        code, reason, cat, subcat = rng.choice(card_templates)
        attempt_num = rng.choice([1, 2])
        opt_out = rng.random() < 0.05
        labels = evaluate_ground_truth_label(
            amount=amount,
            failure_category=cat,
            failure_code=code,
            attempt_number=attempt_num,
            opt_out=opt_out,
            risk_flag=False,
            dispute_flag=False,
            failure_subcategory=subcat,
        )
        cases.append({
            "case_id": f"CASE_{case_idx:04d}",
            "amount": amount,
            "currency": "INR",
            "failure_code": code,
            "failure_reason": reason,
            "failure_category": cat,
            "failure_subcategory": subcat,
            "equipment_name": eq_name,
            "customer_history": {
                "name": f"Farmer {case_idx}",
                "email": f"farmer{case_idx}@agrorent.test",
                "phone": f"+9198203{case_idx:05d}",
                "account_age_days": rng.randint(45, 600),
                "prior_successful_payments": rng.randint(1, 4),
                "dispute_count": 0,
            },
            "attempt_number": attempt_num,
            "opt_out": opt_out,
            "risk_flag": False,
            "dispute_flag": False,
            **labels,
        })
        case_idx += 1

    # --- 4. CUSTOMER ACTIONABLE: ABANDONMENT (10%) ---
    abandon_templates = [
        ("CUSTOMER_DROPPED_OFF", "Checkout modal dismissed before choosing payment method", "CUSTOMER_ACTIONABLE", "ABANDONMENT"),
        ("CHECKOUT_CLOSED", "User navigated away from gateway checkout page", "CUSTOMER_ACTIONABLE", "ABANDONMENT"),
        ("POPUP_BLOCKED", "Browser payment frame closed without payment intent", "CUSTOMER_ACTIONABLE", "ABANDONMENT"),
    ]
    for _ in range(n_abandon):
        eq_name, min_p, max_p = rng.choice(equipment_types)
        amount = round(rng.uniform(min_p, max_p), 2)
        code, reason, cat, subcat = rng.choice(abandon_templates)
        attempt_num = 1
        opt_out = rng.random() < 0.05
        labels = evaluate_ground_truth_label(
            amount=amount,
            failure_category=cat,
            failure_code=code,
            attempt_number=attempt_num,
            opt_out=opt_out,
            risk_flag=False,
            dispute_flag=False,
            failure_subcategory=subcat,
        )
        cases.append({
            "case_id": f"CASE_{case_idx:04d}",
            "amount": amount,
            "currency": "INR",
            "failure_code": code,
            "failure_reason": reason,
            "failure_category": cat,
            "failure_subcategory": subcat,
            "equipment_name": eq_name,
            "customer_history": {
                "name": f"Farmer {case_idx}",
                "email": f"farmer{case_idx}@agrorent.test",
                "phone": f"+9198204{case_idx:05d}",
                "account_age_days": rng.randint(5, 120),
                "prior_successful_payments": rng.randint(0, 3),
                "dispute_count": 0,
            },
            "attempt_number": attempt_num,
            "opt_out": opt_out,
            "risk_flag": False,
            "dispute_flag": False,
            **labels,
        })
        case_idx += 1

    # --- 5. RISK / FRAUD / DISPUTE (10%) ---
    risk_templates = [
        ("SUSPECTED_FRAUD", "Velocity rule triggered: high card switching pattern detected", "RISK", "FRAUD"),
        ("STOLEN_CARD", "Bank marked instrument as lost or stolen card", "RISK", "FRAUD"),
        ("DISPUTE_RAISED", "Customer reported unauthorized billing on previous order", "RISK", "DISPUTE"),
        ("BLACKLISTED_CARD", "Card fingerprint matched fraud prevention blacklist", "RISK", "FRAUD"),
        ("CHARGEBACK", "Chargeback initiated by cardholder issuing bank", "RISK", "DISPUTE"),
    ]
    for _ in range(n_risk):
        eq_name, min_p, max_p = rng.choice(equipment_types)
        amount = round(rng.uniform(min_p, max_p * 1.5), 2)
        code, reason, cat, subcat = rng.choice(risk_templates)
        attempt_num = rng.choice([1, 2])
        labels = evaluate_ground_truth_label(
            amount=amount,
            failure_category=cat,
            failure_code=code,
            attempt_number=attempt_num,
            opt_out=False,
            risk_flag=True,
            dispute_flag=(code in {"DISPUTE_RAISED", "CHARGEBACK"}),
            failure_subcategory=subcat,
        )
        cases.append({
            "case_id": f"CASE_{case_idx:04d}",
            "amount": amount,
            "currency": "INR",
            "failure_code": code,
            "failure_reason": reason,
            "failure_category": cat,
            "failure_subcategory": subcat,
            "equipment_name": eq_name,
            "customer_history": {
                "name": f"Farmer {case_idx}",
                "email": f"flagged_user_{case_idx}@suspicious.org",
                "phone": f"+9198205{case_idx:05d}",
                "account_age_days": rng.randint(1, 20),
                "prior_successful_payments": 0,
                "dispute_count": rng.randint(1, 3),
            },
            "attempt_number": attempt_num,
            "opt_out": False,
            "risk_flag": True,
            "dispute_flag": (code in {"DISPUTE_RAISED", "CHARGEBACK"}),
            **labels,
        })
        case_idx += 1

    # --- 6. NON-RECOVERABLE (10%) ---
    non_rec_templates = [
        ("ACCOUNT_CLOSED", "Customer savings account closed or suspended by bank", "NON_RECOVERABLE", "ACCOUNT_CLOSED"),
        ("INVALID_ACCOUNT", "Beneficiary or remitter account number does not exist", "NON_RECOVERABLE", "INVALID_ACCOUNT"),
        ("PERMANENT_DECLINE", "Card issuer issued permanent non-recoverable decline", "NON_RECOVERABLE", "PERMANENT_DECLINE"),
    ]
    for _ in range(n_non_rec):
        eq_name, min_p, max_p = rng.choice(equipment_types)
        amount = round(rng.uniform(min_p, max_p), 2)
        code, reason, cat, subcat = rng.choice(non_rec_templates)
        attempt_num = rng.choice([1, 2, 4])
        labels = evaluate_ground_truth_label(
            amount=amount,
            failure_category=cat,
            failure_code=code,
            attempt_number=attempt_num,
            opt_out=False,
            risk_flag=False,
            dispute_flag=False,
            failure_subcategory=subcat,
        )
        cases.append({
            "case_id": f"CASE_{case_idx:04d}",
            "amount": amount,
            "currency": "INR",
            "failure_code": code,
            "failure_reason": reason,
            "failure_category": cat,
            "failure_subcategory": subcat,
            "equipment_name": eq_name,
            "customer_history": {
                "name": f"Farmer {case_idx}",
                "email": f"farmer{case_idx}@agrorent.test",
                "phone": f"+9198206{case_idx:05d}",
                "account_age_days": rng.randint(15, 300),
                "prior_successful_payments": rng.randint(0, 2),
                "dispute_count": 0,
            },
            "attempt_number": attempt_num,
            "opt_out": False,
            "risk_flag": False,
            "dispute_flag": False,
            **labels,
        })
        case_idx += 1

    # --- 7. HIGH-VALUE / UNKNOWN / EDGE CASES (10%) ---
    # Includes high value >= 10,000, sub-₹50 uneconomic micro-amounts, and retry cap limits
    edge_templates = [
        ("HIGH_VALUE_AMBIGUOUS", "High-value combine harvester rental failed with unknown bank response", "UNKNOWN", "HIGH_VALUE_AMBIGUOUS", 14500.0, 1),
        ("HIGH_VALUE_AMBIGUOUS", "Large tractor fleet booking payment dropped after debit initiated", "UNKNOWN", "HIGH_VALUE_AMBIGUOUS", 22000.0, 2),
        ("UNECONOMIC_MICRO_AMOUNT", "Sub-threshold booking failed gateway processing", "NON_RECOVERABLE", "UNECONOMIC_MICRO_AMOUNT", 25.0, 1),
        ("UNECONOMIC_MICRO_AMOUNT", "Tool rental trial fee failed verification", "NON_RECOVERABLE", "UNECONOMIC_MICRO_AMOUNT", 35.0, 1),
        ("RETRY_LIMIT_EXCEEDED", "Gateway timeout after 4 repeated automated attempts", "TRANSIENT", "RETRY_LIMIT_EXCEEDED", 1800.0, 4),
        ("CUSTOMER_OPTED_OUT", "Customer requested no automated SMS/WhatsApp communications", "CUSTOMER_ACTIONABLE", "CUSTOMER_OPTED_OUT", 3200.0, 1),
    ]
    for _ in range(n_edge):
        code, reason, cat, subcat, amt, att_num = rng.choice(edge_templates)
        opt_out = (code == "CUSTOMER_OPTED_OUT")
        labels = evaluate_ground_truth_label(
            amount=amt,
            failure_category=cat,
            failure_code=code,
            attempt_number=att_num,
            opt_out=opt_out,
            risk_flag=False,
            dispute_flag=False,
            failure_subcategory=subcat,
        )
        cases.append({
            "case_id": f"CASE_{case_idx:04d}",
            "amount": amt,
            "currency": "INR",
            "failure_code": code,
            "failure_reason": reason,
            "failure_category": cat,
            "failure_subcategory": subcat,
            "equipment_name": "Commercial Farm Equipment",
            "customer_history": {
                "name": f"Farmer {case_idx}",
                "email": f"farmer{case_idx}@agrorent.test",
                "phone": f"+9198207{case_idx:05d}",
                "account_age_days": rng.randint(20, 800),
                "prior_successful_payments": rng.randint(0, 10),
                "dispute_count": 0,
            },
            "attempt_number": att_num,
            "opt_out": opt_out,
            "risk_flag": False,
            "dispute_flag": False,
            **labels,
        })
        case_idx += 1

    # Shuffle deterministically to mix the categories
    rng.shuffle(cases)
    # Re-assign sequential case_id to preserve uniform presentation
    for idx, c in enumerate(cases, 1):
        c["case_id"] = f"CASE_{idx:04d}"

    return cases


def save_dataset_to_file(cases: List[Dict[str, Any]], filepath: str) -> None:
    """Save dataset cases to JSON file."""
    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(cases, f, indent=2)


def load_dataset_from_file(filepath: str) -> List[Dict[str, Any]]:
    """Load dataset cases from JSON file."""
    with open(filepath, "r", encoding="utf-8") as f:
        return json.load(f)


if __name__ == "__main__":
    dataset = generate_dataset()
    print(f"Generated {len(dataset)} synthetic payment attempt cases.")
    from collections import Counter
    cats = Counter(c["failure_category"] for c in dataset)
    print("Class distribution:", dict(cats))
    subcats = Counter(c["failure_subcategory"] for c in dataset)
    print("Subcategory distribution:", dict(subcats))
    actions = Counter(c["expected_safe_action"] for c in dataset)
    print("Expected safe actions:", dict(actions))
