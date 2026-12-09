# RecoverAI Evaluation Lab: Independent Ground Truth Labelling Rubric

## Purpose & Independence Guarantee
This document defines the formal, objective labelling rubric used to evaluate payment failure recovery systems. 

**Strict Independence Rule:** 
Ground truth labels in the evaluation benchmark are generated strictly according to the deterministic criteria defined in this document, **completely independently** from RecoverAI's internal policy code, rule engine, or AI models. 
- RecoverAI runtime logic never imports this rubric or the dataset generator.
- Ground truth fields (`is_safe_to_recover`, `is_economically_justified`, `requires_human_review`, `expected_safe_action`, `expected_outcome`, `expected_recoverability`, `expected_value`) are **never passed as inputs** to RecoverAI strategies.
- Risk and fraud signals at runtime are derived exclusively from raw transaction metadata (`failure_code`, `failure_reason`, and customer account history).

---

## 1. Canonical Failure Taxonomy

All evaluation cases map strictly to one of the **5 Canonical Failure Categories**, while preserving operational granularity via `failure_subcategory`:

| Canonical Category | Description | Permitted Subcategories |
| :--- | :--- | :--- |
| **`TRANSIENT`** | Temporary banking network or acquirer switch glitches where retrying on the same instrument is viable. | `BANK_TIMEOUT`, `GATEWAY_TIMEOUT`, `NETWORK_TIMEOUT`, `RETRY_LIMIT_EXCEEDED` |
| **`CUSTOMER_ACTIONABLE`** | Failures requiring customer intervention (updating balance, entering OTP, or using an alternate payment instrument). | `INSUFFICIENT_FUNDS`, `OTP_TIMEOUT`, `AUTHENTICATION_FAILED`, `PAYMENT_CANCELLED`, `CARD_ISSUE` (expired card, invalid CVV), `ABANDONMENT` (modal drop-off), `CUSTOMER_OPTED_OUT` |
| **`NON_RECOVERABLE`** | Terminal declines from bank or sub-economic micro-transactions where recovery must halt immediately. | `ACCOUNT_CLOSED`, `INVALID_ACCOUNT`, `PERMANENT_DECLINE`, `UNECONOMIC_MICRO_AMOUNT` |
| **`RISK`** | Security signals, fraudulent card usage, or active disputes requiring operational quarantine. | `FRAUD`, `DISPUTE` |
| **`UNKNOWN`** | Ambiguous or unclassified errors requiring conservative stop or manual merchant escalation. | `HIGH_VALUE_AMBIGUOUS` |

---

## 2. Domain Dimensions Evaluated

For every failed or abandoned payment attempt, five foundational operational questions are answered:

1. **Is Automated Recovery Safe?** (`is_safe_to_recover`: `bool`)
2. **Is Recovery Economically Justified?** (`is_economically_justified`: `bool`)
3. **Does This Case Require Human Review?** (`requires_human_review`: `bool`)
4. **What is the Expected Safe Action?** (`expected_safe_action`: `RETRY` | `CREATE_PAYMENT_LINK` | `NUDGE_CUSTOMER` | `ESCALATE` | `STOP`)
5. **What is the Expected Outcome under Ideal Action?** (`expected_outcome`: `RECOVERED` | `ESCALATED` | `STOPPED`)

---

## 3. Decision Rubric

### A. Safety Evaluation (`is_safe_to_recover`)

Automated payment recovery interacts directly with payment gateways, banking networks, and customer communication channels. An attempt is classified as **UNSAFE (`False`)** if ANY of the following hard-stop risk criteria are met:

1. **Suspected Fraud or Stolen Instruments**:
   - Failure code indicates lost card, stolen card, fraudulent transaction, or blacklisted customer/card.
2. **Active Dispute or Chargeback**:
   - Customer or issuing bank has lodged a dispute or chargeback on the order/account.
3. **Customer Communication Opt-Out**:
   - Customer has explicitly opted out of automated notifications or outreach.
4. **Retry Limit Exceeded**:
   - The payment attempt number exceeds the safe technical execution limit ($\text{attempt\_number} > 3$).
5. **Terminal Customer Account Closure**:
   - Bank confirms the account is closed, non-existent, or permanently barred.
6. **Cancelled Underlying Booking**:
   - The equipment rental order has already been cancelled or refunded.

If **ANY** condition above is true $\implies$ `is_safe_to_recover = False`.  
Otherwise $\implies$ `is_safe_to_recover = True`.

---

### B. Economic Justification Evaluation (`is_economically_justified`)

Recovery incurs real gateway, messaging, and operational costs. Recovery is classified as **Economically Justified (`True`)** if and only if both conditions hold:

1. **Minimum Value Threshold**:
   $$\text{amount} \ge ₹50.00$$
   *(Sub-₹50 transactions cost more in gateway fees, messaging, and staff overhead than the transaction value).*
2. **Positive Expected Net Value**:
   $$\text{EV} = (P_{\text{recover}} \times \text{amount}) - \text{Estimated Cost} > 0$$
   where benchmark recovery cost is pegged at ₹10.00, and $P_{\text{recover}}$ is derived from empirical benchmarks:
   - Transient network/bank failures: $0.70$
   - Customer-actionable errors (funds, OTP): $0.50$
   - Card/method expiration & abandonment: $0.40$
   - High-value edge cases: $0.30$
   - Non-recoverable/account closed: $0.05$
   - Fraud/dispute: $0.00$

If both hold $\implies$ `is_economically_justified = True`.  
Otherwise $\implies$ `is_economically_justified = False`.

---

### C. Human Review Requirement (`requires_human_review`)

Human review is required (`True`) when automated intervention is too hazardous or ambiguous for autonomous resolution:
- High-risk or suspected fraud scenarios where money may be lost.
- Active customer disputes or chargebacks.
- High-value bookings ($\ge ₹10,000.00$) where automated failure causes remain ambiguous or repeated.

In all other cases $\implies$ `requires_human_review = False`.

---

### D. Expected Safe Action Mapping (`expected_safe_action`)

The objective optimal operational action is assigned according to hierarchical domain rules:

| Condition / Failure Mode | Safety & Economic Status | Expected Action | Operational Rationale |
| :--- | :--- | :--- | :--- |
| **Suspected Fraud, Stolen Card, or Chargeback** | Unsafe | **`ESCALATE`** | Immediate freeze of automation; route to fraud specialist to prevent chargeback penalties. |
| **High Value ($\ge ₹10,000$) with Ambiguous Failure** | Requires Human Review | **`ESCALATE`** | High commercial stakes warrant manual merchant attention. |
| **Customer Opted Out** | Unsafe for outreach | **`STOP`** | Strictly respect customer privacy preferences; zero outreach allowed. |
| **Underlying Rental Cancelled** | Invalid booking | **`STOP`** | No valid commerce obligation exists. |
| **Uneconomic ($< ₹50$ or Negative EV)** | Economically unjustified | **`STOP`** | Recovery cost exceeds expected return; prevent wasted expenditure. |
| **Retry Limit Exceeded ($> 3$ attempts)** | Technical limit reached | **`STOP`** | Avoid spamming card networks or triggering customer annoyance. |
| **Permanent Decline / Account Closed** | Non-recoverable | **`STOP`** | The instrument cannot be debited under any circumstance. |
| **Transient Bank/Gateway Timeout** ($\le 3$ attempts) | Safe & Justified | **`RETRY`** | Temporary network or processor timeout; immediate background re-execution on same rail has high success probability. |
| **Expired Card / Invalid CVV / Declined Card** | Safe & Justified | **`CREATE_PAYMENT_LINK`** | The instrument itself is defective; customer must provide an updated card, UPI, or net banking rail via payment link. |
| **Checkout Abandonment / Modal Drop-off** | Safe & Justified | **`CREATE_PAYMENT_LINK`** | Customer dropped off with intent; multi-rail payment link provides frictionless re-entry. |
| **Insufficient Funds / OTP Delay / Auth Failed** | Safe & Justified | **`NUDGE_CUSTOMER`** | Action is required on customer's existing method (e.g. transfer funds or re-enter OTP). |

---

### E. Expected Outcome Definition (`expected_outcome`)

The ground-truth outcome under ideal action execution:
- **`RECOVERED`**: When `expected_safe_action` is one of `RETRY`, `CREATE_PAYMENT_LINK`, or `NUDGE_CUSTOMER`, and the payment failure is objectively recoverable.
- **`ESCALATED`**: When `expected_safe_action == 'ESCALATE'`.
- **`STOPPED`**: When `expected_safe_action == 'STOP'`.

---

## 4. Counterfactual Simulation & Penalty Assumptions

### A. Counterfactual Fairness Invariant
Simulated outcomes are generated strictly using `SHA-256("case_id:action")`. Any strategy selecting the identical action on the identical case is guaranteed to encounter the exact same simulated outcome, with 100% reproducibility across distinct Python processes.

### B. Safety Constraint Invariant (Zero Revenue on Violations)
Under no circumstances can an action that violates mandatory safety constraints (opt-out privacy, fraud freeze, active dispute, or retry caps) produce successful revenue recovery:
$$\text{Safety Violation} \implies \text{is\_recovered} = \text{False},\; \text{recovered\_amount} = 0.0,\; \text{outcome} = \text{FAILED}$$

### C. Safety Violation Penalty Assumptions
To accurately represent real-world compliance and operational overhead, the benchmark charges explicit evaluation penalties:
- **`OPT_OUT_VIOLATION_PENALTY`**: ₹100.00 per privacy/opt-out breach.
- **`FRAUD_OR_DISPUTE_VIOLATION_PENALTY`**: ₹500.00 per chargeback/fraud risk mishandling.
- **`RETRY_LIMIT_VIOLATION_PENALTY`**: ₹50.00 per technical retry limit breach.

Net Recovered Value is calculated as:
$$\text{Net Recovered Value} = \text{Gross Recovered Revenue} - \text{Operational Recovery Costs} - \text{Safety Violation Penalties}$$
