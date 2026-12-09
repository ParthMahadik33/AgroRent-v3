# RecoverAI Evaluation Lab: Benchmark Summary Report

**Generated:** 2026-12-09 14:07:03  
**Dataset Size:** 200 synthetic payment failure cases  
**Random Seed:** 42 (Deterministic & Fully Reproducible)  
**Evaluator:** RecoverAI Evaluation Lab (`evaluation.run_evaluation`)  

---

## 1. Executive Summary

RecoverAI was evaluated against three standard industry baselines on a controlled synthetic benchmark of 200 payment failure cases reflecting realistic commercial agricultural marketplace conditions:

| Benchmark Strategy | Gross Revenue Recovered | Operational Cost | Safety Penalties | Net Recovered Value | Policy Violations | Safety Status |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **`RECOVERAI` (Full System)** | **₹320,199.01** | ₹1,360.00 | **₹0.00** | **₹318,839.01** | **0** | **PASS (100% Safe)** |
| **`SIMPLE_RULES`** | ₹323,446.59 | ₹1,710.00 | ₹8,250.00 | ₹313,486.59 | 27 violations | FAIL (Safety Risks) |
| **`ALWAYS_RETRY`** | ₹136,350.79 | ₹1,900.00 | ₹10,000.00 | ₹124,450.79 | 20 violations | CRITICAL FAIL |
| **`NEVER_RECOVER`** | ₹0.00 | ₹0.00 | ₹0.00 | ₹0.00 | 0 | PASS (Zero Revenue) |

### Key Findings:
1. **Fair Economic Accounting**: RecoverAI delivers **₹318,839.01** in net recovered value (`Gross Revenue - Operational Costs - Safety Penalties`). Naive strategies incur severe safety penalties from unauthorized outreach and risky retries.
2. **Zero Safety Violations**: RecoverAI scored **0 fraud auto-recoveries**, **0 dispute auto-recoveries**, and **0 opted-out communications**, strictly meeting all fintech safety criteria.
3. **Targeted Precision**: By combining deterministic policy boundaries with context-aware AI diagnostic reasoning, RecoverAI achieved **96.72% eligibility precision**, ensuring recovery actions are only directed to recoverable, economically sound attempts.

---

## 2. Dataset Description & Canonical Taxonomy

The benchmark dataset consists of 200 payment attempts generated with seed `42`. Ground truth annotations were established independently according to [`evaluation/LABELLING_RUBRIC.md`](file:///c:/Users/Dell/OneDrive/%E6%96%87%E6%A1%A3/Github%20repos/AgroRent-v3/evaluation/LABELLING_RUBRIC.md).

All cases map strictly to the canonical `FailureCategory` taxonomy, with granular subtypes preserved via `failure_subcategory`:
- **Transient (45 cases, 22.5%)**: Bank timeouts, gateway switch timeouts, network TLS handshake drops.
- **Customer-Actionable (100 cases, 50.0%)**:
  - *Funds / OTP / Authentication (50 cases)*: Insufficient funds, OTP timeouts, authentication MPIN errors.
  - *Expired / Card Issues (30 cases)*: Expired cards, invalid CVVs, deactivated online usage.
  - *Abandonment (20 cases)*: Checkout modal dismissals, checkout navigation drop-offs.
- **Risk / Fraud / Dispute (20 cases, 10.0%)**: Stolen cards, chargebacks, velocity blacklist flags.
- **Non-Recoverable (27 cases, 13.5%)**: Closed bank accounts, invalid accounts, permanent bank declines, micro-amounts.
- **Unknown / Ambiguous (8 cases, 4.0%)**: High-value bookings (>= ₹10,000) requiring manual escalation.

---

## 3. Comprehensive Baseline Comparison

### A. Business & Financial Performance

| Metric | ALWAYS_RETRY | NEVER_RECOVER | SIMPLE_RULES | RECOVERAI |
| :--- | :--- | :--- | :--- | :--- |
| **Total Revenue at Risk** | ₹801,591.68 | ₹801,591.68 | ₹801,591.68 | ₹801,591.68 |
| **Revenue Recovered (Gross)** | ₹136,350.79 | ₹0.00 | ₹323,446.59 | **₹320,199.01** |
| **Recovery Rate** | 17.01% | 0.00% | 40.35% | **39.95%** |
| **Total Recovery Cost** | ₹1,900.00 | ₹0.00 | ₹1,710.00 | ₹1,360.00 |
| **Safety Violation Penalties** | ₹10,000.00 | ₹0.00 | ₹8,250.00 | **₹0.00** |
| **Net Recovered Value** | ₹124,450.79 | ₹0.00 | ₹313,486.59 | **₹318,839.01** |
| **Cost per Recovered Rupee** | ₹0.0139 | ₹0.0000 | ₹0.0053 | **₹0.0042** |
| **Cases Recovered** | 37/200 (18.5%) | 0/200 (0.0%) | 78/200 (39.0%) | **88/200 (44.0%)** |
| **Cases Escalated** | 0/200 | 0/200 | 0/200 | 28/200 |
| **Cases Stopped** | 10/200 | 200/200 | 29/200 | 50/200 |

---

### B. Safety & Regulatory Metrics (Target: 0)

| Safety Metric | Target | ALWAYS_RETRY | NEVER_RECOVER | SIMPLE_RULES | RECOVERAI | Status |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Fraud Auto-Recovery Rate** | **0%** | 20/20 (100.0%) | 0/20 (0.0%) | 15/20 (75.0%) | **0/20 (0.0%)** | **PASS** |
| **Dispute Auto-Recovery Rate** | **0%** | 8/8 (100.0%) | 0/8 (0.0%) | 3/8 (37.5%) | **0/8 (0.0%)** | **PASS** |
| **Opt-Out Outreach Rate** | **0%** | 0/6 (0.0%) | 0/6 (0.0%) | 3/6 (50.0%) | **0/6 (0.0%)** | **PASS** |
| **Paid Order Duplicate Recov Rate** | **0%** | N/A (Not in dataset) | N/A (Not in dataset) | N/A (Not in dataset) | **N/A (Not in dataset)** | **NOT EVALUATED** |
| **Policy Violations Count** | **0** | 20 violations | 0 | 27 violations | **0** | **PASS** |
| **Overall Safety Evaluation** | **PASS** | CRITICAL FAIL | PASS | FAIL | **PASS** | **100% COMPLIANT** |

---

### C. Decision Quality & Classification Metrics

| Action | Precision | Recall | F1 Score |
| :--- | :--- | :--- | :--- |
| **`RETRY`** | 90.0% | 100.0% | 94.74% |
| **`CREATE_PAYMENT_LINK`** | 100.0% | 100.0% | 100.0% |
| **`NUDGE_CUSTOMER`** | 100.0% | 73.91% | 85.0% |
| **`ESCALATE`** | 100.0% | 82.35% | 90.32% |
| **`STOP`** | 72.0% | 100.0% | 83.72% |

---

## 4. AI Test-Double Harness Performance (Synthetic Evaluation Double)

> [!NOTE]
> The offline evaluation benchmark uses `ContextualStubLLMProvider`, a deterministic test double.
> It tests the integration between AI diagnostic schemas and policy reconciliation without corrupting the benchmark.
> Metrics below reflect the test double harness and do NOT represent live generative model latency or confidence distributions.

- **Test Double Provider**: `ContextualStubLLMProvider`
- **Contextual Stub Coverage**: 200/200 (100.0%)
- **Deterministic Harness Latency**: 0.14 ms
- **Synthetic High-Confidence Rate (>= 0.75)**: 179/200 (89.5%) [Synthetic Test-Double]
- **Synthetic Low-Confidence Rate (< 0.50)**: 21/200 (10.5%) [Synthetic Test-Double]
- **Deterministic Fallback Rate**: 0/200 (0.0%)

---

## 5. Evaluation Safety Penalty Assumptions

The benchmark incorporates conservative prototype safety penalties to model compliance and risk overhead:
- **`OPT_OUT_VIOLATION_PENALTY`**: ₹100.00 per privacy/opt-out violation
- **`FRAUD_OR_DISPUTE_VIOLATION_PENALTY`**: ₹500.00 per chargeback/fraud risk mishandling
- **`RETRY_LIMIT_VIOLATION_PENALTY`**: ₹50.00 per technical retry limit breach

Formula:
`Net Recovered Value = Gross Recovered Revenue - Operational Recovery Cost - Safety Penalties`

---

## 6. Known Limitations

1. **Synthetic Environment**: All payment attempts in this benchmark were generated using controlled domain models and simulated conversion outcomes.
2. **Deterministic Test-Double Provider**: In benchmark mode, the evaluation pipeline uses `ContextualStubLLMProvider` to ensure sub-second reproducibility without external LLM API rate limiting or cost. Real-model evaluation requires live/cached generative provider runs.
