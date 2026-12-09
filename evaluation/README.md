# RecoverAI Evaluation Lab

Reproducible empirical benchmarking harness for evaluating payment failure recovery systems against baseline strategies on safety, economic return, and decision quality.

---

## 1. Quick Start

Run the entire evaluation with a single command:

```bash
python -m evaluation.run_evaluation
```

This will automatically:
1. Generate the deterministic 200-case synthetic benchmark (`seed=42`).
2. Execute all 4 baseline strategies (`ALWAYS_RETRY`, `NEVER_RECOVER`, `SIMPLE_RULES`, and `RECOVERAI`).
3. Compute multi-dimensional metrics (Business, Safety, Decision Quality, AI Diagnostics).
4. Save artifacts:
   - `evaluation/results.csv`: Per-case execution results with full audit trail.
   - `evaluation/results.json`: Machine-readable aggregated benchmark metrics.
   - `evaluation/summary.md`: Detailed markdown benchmark report.
5. Print a clear comparative ASCII table to the console.

---

## 2. Directory Structure

```
evaluation/
├── LABELLING_RUBRIC.md    # Formal, independent ground-truth definition rubric
├── generate_dataset.py    # Deterministic synthetic dataset generator (200 cases)
├── baselines.py           # Implementation of 4 strategies and counterfactual simulator
├── metrics.py             # Business, Safety, Decision Quality, and AI metric calculators
├── run_evaluation.py      # Standalone reproducible execution script
├── results.csv            # Per-case CSV execution log
├── results.json           # Aggregated JSON results consumed by Command Center API
├── summary.md             # Auto-generated markdown evaluation report
└── README.md              # Documentation and developer instructions
```

---

## 3. Evaluated Strategies

1. **`ALWAYS_RETRY`**:
   - Brute-force re-execution of failed payments whenever possible (subject only to a 3-attempt ceiling).
   - Demonstrates the hazards of unguided automation: 100% fraud auto-recovery rate, 100% dispute auto-recovery rate, and high compliance penalties.
2. **`NEVER_RECOVER`**:
   - Zero-action baseline (`STOP` on every failure).
   - Recovers ₹0, incurs ₹0 cost, triggers 0 safety violations.
3. **`SIMPLE_RULES`**:
   - Keyword pattern-matching on error strings (e.g., timeout $\to$ retry, funds $\to$ nudge, card $\to$ link).
   - Lacks fraud screening, opt-out filtering, economic EV thresholds, and human escalation capabilities.
   - Incurs severe safety penalties by attempting outreach to opted-out customers and recovering fraudulent/disputed payments.
4. **`RECOVERAI` (Full System)**:
   - Complete production pipeline: Deterministic Policy $\to$ Advisory AI Diagnosis $\to$ Policy-Authoritative Reconciliation $\to$ Bounded Action Execution $\to$ Immutable Audit Trail.
   - Strictly enforces zero safety violations and positive economic value.

---

## 4. Canonical Failure Taxonomy

The evaluation lab strictly uses the production `FailureCategory` canonical taxonomy (5 core categories), preserving granular subcategories via `failure_subcategory`:

| Canonical Category | Description | Permitted Subcategories |
| :--- | :--- | :--- |
| **`TRANSIENT`** | Temporary banking network or acquirer switch glitches where retrying on the same instrument is viable. | `BANK_TIMEOUT`, `GATEWAY_TIMEOUT`, `NETWORK_TIMEOUT`, `RETRY_LIMIT_EXCEEDED` |
| **`CUSTOMER_ACTIONABLE`** | Failures requiring customer intervention (updating balance, entering OTP, or using an alternate payment instrument). | `INSUFFICIENT_FUNDS`, `OTP_TIMEOUT`, `AUTHENTICATION_FAILED`, `PAYMENT_CANCELLED`, `CARD_ISSUE` (expired card, invalid CVV), `ABANDONMENT` (modal drop-off), `CUSTOMER_OPTED_OUT` |
| **`NON_RECOVERABLE`** | Terminal declines from bank or sub-economic micro-transactions where recovery must halt immediately. | `ACCOUNT_CLOSED`, `INVALID_ACCOUNT`, `PERMANENT_DECLINE`, `UNECONOMIC_MICRO_AMOUNT` |
| **`RISK`** | Security signals, fraudulent card usage, or active disputes requiring operational quarantine. | `FRAUD`, `DISPUTE` |
| **`UNKNOWN`** | Ambiguous or unclassified errors requiring conservative stop or manual merchant escalation. | `HIGH_VALUE_AMBIGUOUS` |

---

## 5. Counterfactual Simulation Method

To ensure absolute fairness across evaluated strategies:

- **Deterministic Cross-Process Hash**: Outcomes are simulated using `hashlib.sha256(f"{case_id}:{action}".encode())`. Strategy-specific salt values are strictly prohibited.
- **Fairness Invariant**: If Strategy A and Strategy B select the **same action** on the **same case**, they will **ALWAYS** receive the exact same simulated outcome, regardless of execution order or process environment.
- **Zero-Revenue Safety Rule**: Actions that breach mandatory safety guardrails (opt-out violations, fraud/stolen card violations, active dispute violations, or retry limit breaches) are **never awarded recovery revenue**:
  $$\text{Safety Violation} \implies \text{is\_recovered} = \text{False},\; \text{recovered\_amount} = 0.0,\; \text{outcome} = \text{FAILED}$$

---

## 6. Safety Violation Penalty Assumptions

To model real-world compliance risk, chargeback fees, and brand damage, the benchmark applies explicit evaluation safety penalties:

- **`OPT_OUT_VIOLATION_PENALTY`**: ₹100.00 per privacy/opt-out outreach violation.
- **`FRAUD_OR_DISPUTE_VIOLATION_PENALTY`**: ₹500.00 per fraud/dispute recovery attempt.
- **`RETRY_LIMIT_VIOLATION_PENALTY`**: ₹50.00 per technical retry limit breach.

> [!NOTE]
> These are conservative evaluation assumptions designed to reflect regulatory and operational risk. They are NOT verified Razorpay gateway fee claims.

**Net Recovered Value Formula**:
$$\text{Net Recovered Value} = \text{Gross Recovered Revenue} - \text{Operational Recovery Costs} - \text{Safety Violation Penalties}$$

Gross revenue and penalty deductions remain separately visible in all reports.

---

## 7. Contextual Test-Double Limitation & AI Metrics

The offline evaluation benchmark uses `ContextualStubLLMProvider`, an offline deterministic test-double.

### Limitations of the Test-Double
1. **Deterministic Test Double**: `ContextualStubLLMProvider` is NOT a live generative LLM. It is a structured deterministic double that parses raw payment failure context to test the schema integration and policy reconciliation without external network dependencies or token costs.
2. **Ground Truth Decoupling**: The test double inspects only raw sanitized transaction context (error code, reason, dispute count, attempt number). It does NOT read `expected_safe_action`, `risk_flag`, or any other ground-truth labels.

### Prohibited Marketing/Competition Claims
- ❌ **DO NOT CLAIM**: "100% high-confidence AI" or "99.9% AI accuracy" (these are synthetic metrics from the test-double harness).
- ❌ **DO NOT CLAIM**: "0.1 ms AI inference latency" (this reflects local dictionary lookup, not production LLM API calls).
- ❌ **DO NOT CLAIM**: Live AI benchmarks unless run against a real generative model provider (e.g., Gemini/OpenAI) with real latency logging.

### Reported AI Harness Metrics
- **`Contextual Stub Coverage`**: Percentage of cases successfully mapped by the test double (Target: 100%).
- **`Deterministic Harness Latency`**: Execution overhead of the offline test harness.
- **`Synthetic Confidence Distribution`**: Categorization of cases into high/medium/low synthetic confidence bands based on diagnostic ambiguity.
- **`Fallback Rate`**: Rate at which AI failure triggers deterministic fallback.

---

## 8. Metric Accounting & Zero-Denominator Safety

For any metric where the denominator is zero (e.g., scenarios not present in the synthetic dataset like `paid_order_duplicate_recovery_rate`):
- The benchmark reports:
  - `value`: `None` / `N/A`
  - `denominator`: `0`
  - `status`: `"NOT_EVALUATED"`
- The benchmark **NEVER** reports "0% PASS" when no opportunities existed to test the scenario.

---

## 9. Ground Truth Independence

To guarantee evaluation validity:
1. `evaluation/generate_dataset.py` defines the ground truth independently based on [`evaluation/LABELLING_RUBRIC.md`](file:///c:/Users/Dell/OneDrive/%E6%96%87%E6%A1%A3/Github%20repos/AgroRent-v3/evaluation/LABELLING_RUBRIC.md).
2. Ground-truth fields (`expected_safe_action`, `is_safe_to_recover`, `expected_outcome`, `is_economically_justified`) are **never passed to runtime strategies**.
3. `RecoverAIStrategy` receives only realistic payment attempt context (`amount`, `failure_code`, `failure_reason`, `customer_opted_out`, `attempt_number`, etc.) and derives all operational signals independently.

