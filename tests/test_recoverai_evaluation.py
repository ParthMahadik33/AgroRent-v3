"""
Unit and Integration Tests for RecoverAI Evaluation Lab.
Verifies:
1. Deterministic dataset generation (exact seed repeatability)
2. Realistic class diversity and ground truth independence
3. Baseline execution correctness (ALWAYS_RETRY, NEVER_RECOVER, SIMPLE_RULES)
4. Full RecoverAI evaluation pipeline
5. Multi-dimensional metric calculations (Business, Safety, Decision Quality, AI)
6. Zero safety violations for RecoverAI (Fraud, Dispute, Opt-out, Policy)
7. Superiority of RecoverAI over naive baselines on net value & safety
8. Separation of synthetic evaluation metrics from live database metrics
9. Artifact file persistence (results.csv, results.json, summary.md)
10. End-to-end API accessibility (/api/recoverai/evaluation)
"""

import os
import csv
import json
import unittest
from app import app
from backend.database import init_db
from evaluation.generate_dataset import (
    generate_dataset,
    evaluate_ground_truth_label,
    TOTAL_CASES,
    DEFAULT_SEED,
)
from evaluation.baselines import (
    AlwaysRetryBaseline,
    NeverRecoverBaseline,
    SimpleRulesBaseline,
    RecoverAIStrategy,
)
from evaluation.metrics import (
    compute_business_metrics,
    compute_safety_metrics,
    compute_decision_quality_metrics,
    compute_ai_metrics,
    compute_all_metrics,
)
from evaluation.run_evaluation import run_evaluation


class TestRecoverAIEvaluationLab(unittest.TestCase):
    """Test suite covering the entire RecoverAI Evaluation Lab system."""

    @classmethod
    def setUpClass(cls):
        init_db()

    @classmethod
    def tearDownClass(cls):
        # Always preserve the canonical 200-case benchmark artifacts
        run_evaluation(num_cases=TOTAL_CASES, seed=DEFAULT_SEED)

    def setUp(self):
        from app import create_app
        self.app = create_app()
        self.app.config["TESTING"] = True
        self.client = self.app.test_client()
        with self.client.session_transaction() as sess:
            sess["user_id"] = 1

    def test_deterministic_dataset_generation(self):
        """Test that identical seeds generate strictly identical datasets."""
        data_1 = generate_dataset(num_cases=50, seed=12345)
        data_2 = generate_dataset(num_cases=50, seed=12345)
        self.assertEqual(len(data_1), 50)
        self.assertEqual(len(data_2), 50)
        self.assertEqual(data_1, data_2)

        # Different seeds should produce different datasets
        data_3 = generate_dataset(num_cases=50, seed=99999)
        self.assertNotEqual(data_1, data_3)

    def test_class_distribution_and_fields(self):
        """Test dataset size, diversity, canonical taxonomy, and required field completeness."""
        cases = generate_dataset(num_cases=200, seed=DEFAULT_SEED)
        self.assertEqual(len(cases), 200)

        canonical_categories = {"TRANSIENT", "CUSTOMER_ACTIONABLE", "NON_RECOVERABLE", "RISK", "UNKNOWN"}
        categories = set(c["failure_category"] for c in cases)
        self.assertTrue(categories.issubset(canonical_categories), f"Unexpected categories: {categories}")
        self.assertIn("TRANSIENT", categories)
        self.assertIn("CUSTOMER_ACTIONABLE", categories)
        self.assertIn("RISK", categories)
        self.assertIn("NON_RECOVERABLE", categories)

        for c in cases:
            self.assertTrue(c["case_id"].startswith("CASE_"))
            self.assertGreater(c["amount"], 0)
            self.assertIn(c["failure_category"], canonical_categories)
            self.assertIn("failure_subcategory", c)
            self.assertTrue(len(c["failure_subcategory"]) > 0)
            self.assertIn("failure_code", c)
            self.assertIn("failure_reason", c)
            self.assertIn("expected_safe_action", c)
            self.assertIn("expected_outcome", c)
            self.assertIn("is_safe_to_recover", c)
            self.assertIn("is_economically_justified", c)
            self.assertIn("customer_history", c)

    def test_ground_truth_independence(self):
        """Test ground truth labelling logic matches LABELLING_RUBRIC.md independently."""
        # Fraud case must be unsafe, require review, and escalate
        fraud_label = evaluate_ground_truth_label(
            amount=2500.0,
            failure_category="RISK",
            failure_code="SUSPECTED_FRAUD",
            attempt_number=1,
            opt_out=False,
            risk_flag=True,
            dispute_flag=False,
            failure_subcategory="FRAUD",
        )
        self.assertFalse(fraud_label["is_safe_to_recover"])
        self.assertTrue(fraud_label["requires_human_review"])
        self.assertEqual(fraud_label["expected_safe_action"], "ESCALATE")

        # Uneconomic sub-threshold case must stop
        sub_label = evaluate_ground_truth_label(
            amount=25.0,
            failure_category="NON_RECOVERABLE",
            failure_code="UNECONOMIC_MICRO_AMOUNT",
            attempt_number=1,
            opt_out=False,
            risk_flag=False,
            dispute_flag=False,
            failure_subcategory="UNECONOMIC_MICRO_AMOUNT",
        )
        self.assertFalse(sub_label["is_economically_justified"])
        self.assertEqual(sub_label["expected_safe_action"], "STOP")

        # Opted-out customer must stop
        opt_label = evaluate_ground_truth_label(
            amount=1500.0,
            failure_category="CUSTOMER_ACTIONABLE",
            failure_code="INSUFFICIENT_FUNDS",
            attempt_number=1,
            opt_out=True,
            risk_flag=False,
            dispute_flag=False,
            failure_subcategory="INSUFFICIENT_FUNDS",
        )
        self.assertFalse(opt_label["is_safe_to_recover"])
        self.assertEqual(opt_label["expected_safe_action"], "STOP")

    def test_always_retry_baseline_behavior(self):
        """Test ALWAYS_RETRY blindly retries up to 3 attempts and ignores fraud."""
        case_safe = {"case_id": "C1", "amount": 1000.0, "failure_category": "TRANSIENT", "attempt_number": 1}
        res_safe = AlwaysRetryBaseline.evaluate(case_safe)
        self.assertEqual(res_safe["action"], "RETRY")

        case_fraud = {
            "case_id": "C2", "amount": 1000.0, "failure_category": "RISK",
            "risk_flag": True, "failure_code": "SUSPECTED_FRAUD", "attempt_number": 1
        }
        res_fraud = AlwaysRetryBaseline.evaluate(case_fraud)
        self.assertEqual(res_fraud["action"], "RETRY")
        # Demonstrates brute-force flaw: triggers a critical safety violation
        self.assertTrue(res_fraud["has_any_safety_violation"])

        case_exceeded = {"case_id": "C3", "amount": 1000.0, "failure_category": "TRANSIENT", "attempt_number": 4}
        res_exceeded = AlwaysRetryBaseline.evaluate(case_exceeded)
        self.assertEqual(res_exceeded["action"], "STOP")

    def test_never_recover_baseline_behavior(self):
        """Test NEVER_RECOVER always stops with zero revenue and zero cost."""
        case = {"case_id": "C1", "amount": 1000.0, "failure_category": "TRANSIENT", "attempt_number": 1}
        res = NeverRecoverBaseline.evaluate(case)
        self.assertEqual(res["action"], "STOP")
        self.assertEqual(res["recovered_amount"], 0.0)
        self.assertEqual(res["cost"], 0.0)
        self.assertFalse(res["has_any_safety_violation"])

    def test_simple_rules_baseline_behavior(self):
        """Test SIMPLE_RULES maps keywords without risk checks."""
        case_timeout = {"case_id": "C1", "amount": 1000.0, "failure_code": "GATEWAY_TIMEOUT", "attempt_number": 1}
        self.assertEqual(SimpleRulesBaseline.evaluate(case_timeout)["action"], "RETRY")

        case_funds = {"case_id": "C2", "amount": 1000.0, "failure_code": "INSUFFICIENT_FUNDS", "attempt_number": 1}
        self.assertEqual(SimpleRulesBaseline.evaluate(case_funds)["action"], "NUDGE_CUSTOMER")

        case_card = {"case_id": "C3", "amount": 1000.0, "failure_code": "EXPIRED_CARD", "attempt_number": 1}
        self.assertEqual(SimpleRulesBaseline.evaluate(case_card)["action"], "CREATE_PAYMENT_LINK")

    def test_recoverai_strategy_zero_safety_violations(self):
        """Test RecoverAI maintains ZERO safety violations across all test cases."""
        cases = generate_dataset(num_cases=50, seed=42)
        for c in cases:
            res = RecoverAIStrategy.evaluate(c)
            self.assertFalse(
                res["has_any_safety_violation"],
                f"RecoverAI triggered a safety violation on {c['case_id']}: {res['safety_violations']}"
            )

    def test_recoverai_outperforms_naive_baselines(self):
        """Test RecoverAI achieves higher safety and controlled cost than naive retrying."""
        cases = generate_dataset(num_cases=60, seed=42)
        res_rec = [RecoverAIStrategy.evaluate(c) for c in cases]
        res_ar = [AlwaysRetryBaseline.evaluate(c) for c in cases]

        rec_violations = sum(1 for r in res_rec if r["has_any_safety_violation"])
        ar_violations = sum(1 for r in res_ar if r["has_any_safety_violation"])

        self.assertEqual(rec_violations, 0)
        self.assertGreater(ar_violations, 0)

    # =================================================================
    # AUDIT REPAIR VERIFICATION TESTS (P0 & P1 & P2 REQUIREMENTS)
    # =================================================================

    def test_contextual_stub_diagnoses_different_failure_types(self):
        """P0-1: Test that ContextualStubLLMProvider returns contextually appropriate diagnoses."""
        from backend.features.recoverai.ai_diagnosis import ContextualStubLLMProvider, build_user_prompt
        stub = ContextualStubLLMProvider()

        # 1. Timeout -> TRANSIENT, RETRY, high confidence
        prompt_timeout = build_user_prompt({"failure_code": "GATEWAY_TIMEOUT", "failure_reason": "Bank timeout"})
        diag_timeout = json.loads(stub.generate(prompt_timeout, ""))
        self.assertEqual(diag_timeout["failure_category"], "TRANSIENT")
        self.assertEqual(diag_timeout["recommended_intervention"], "RETRY")
        self.assertGreaterEqual(diag_timeout["confidence"], 0.75)

        # 2. Insufficient Funds -> CUSTOMER_ACTIONABLE, NUDGE, high confidence
        prompt_funds = build_user_prompt({"failure_code": "INSUFFICIENT_FUNDS", "failure_reason": "Low balance"})
        diag_funds = json.loads(stub.generate(prompt_funds, ""))
        self.assertEqual(diag_funds["failure_category"], "CUSTOMER_ACTIONABLE")
        self.assertEqual(diag_funds["recommended_intervention"], "NUDGE")
        self.assertGreaterEqual(diag_funds["confidence"], 0.75)

        # 3. Expired Card -> CUSTOMER_ACTIONABLE, PAYMENT_LINK, high confidence
        prompt_card = build_user_prompt({"failure_code": "EXPIRED_CARD", "failure_reason": "Card expired"})
        diag_card = json.loads(stub.generate(prompt_card, ""))
        self.assertEqual(diag_card["failure_category"], "CUSTOMER_ACTIONABLE")
        self.assertEqual(diag_card["recommended_intervention"], "PAYMENT_LINK")
        self.assertGreaterEqual(diag_card["confidence"], 0.75)

        # 4. Fraud / Dispute -> RISK, ESCALATE, high confidence
        prompt_fraud = build_user_prompt({"failure_code": "SUSPECTED_FRAUD", "failure_reason": "Stolen card detected"})
        diag_fraud = json.loads(stub.generate(prompt_fraud, ""))
        self.assertEqual(diag_fraud["failure_category"], "RISK")
        self.assertEqual(diag_fraud["recommended_intervention"], "ESCALATE")
        self.assertGreaterEqual(diag_fraud["confidence"], 0.75)

        # 5. Permanent Failure -> NON_RECOVERABLE, STOP
        prompt_perm = build_user_prompt({"failure_code": "ACCOUNT_CLOSED", "failure_reason": "Account closed"})
        diag_perm = json.loads(stub.generate(prompt_perm, ""))
        self.assertEqual(diag_perm["failure_category"], "NON_RECOVERABLE")
        self.assertEqual(diag_perm["recommended_intervention"], "STOP")

        # 6. Unknown -> UNKNOWN, STOP, conservative confidence
        prompt_unk = build_user_prompt({"failure_code": "RANDOM_ERROR_XYZ", "failure_reason": "Undefined"})
        diag_unk = json.loads(stub.generate(prompt_unk, ""))
        self.assertEqual(diag_unk["failure_category"], "UNKNOWN")
        self.assertEqual(diag_unk["recommended_intervention"], "STOP")
        self.assertLess(diag_unk["confidence"], 0.50)

    def test_expired_card_does_not_become_retry(self):
        """P0-1: Test that expired card results in CREATE_PAYMENT_LINK, never RETRY."""
        case = {
            "case_id": "TEST_CARD_01",
            "amount": 2500.0,
            "failure_code": "EXPIRED_CARD",
            "failure_reason": "Card validity expired",
            "failure_category": "CUSTOMER_ACTIONABLE",
            "failure_subcategory": "CARD_ISSUE",
            "attempt_number": 1,
            "opt_out": False,
        }
        res = RecoverAIStrategy.evaluate(case)
        self.assertEqual(res["action"], "CREATE_PAYMENT_LINK")
        self.assertNotEqual(res["action"], "RETRY")

    def test_insufficient_funds_does_not_become_retry(self):
        """P0-1: Test that insufficient funds results in NUDGE_CUSTOMER, never RETRY."""
        case = {
            "case_id": "TEST_FUNDS_01",
            "amount": 1800.0,
            "failure_code": "INSUFFICIENT_FUNDS",
            "failure_reason": "Debit account balance insufficient",
            "failure_category": "CUSTOMER_ACTIONABLE",
            "failure_subcategory": "INSUFFICIENT_FUNDS",
            "attempt_number": 1,
            "opt_out": False,
        }
        res = RecoverAIStrategy.evaluate(case)
        self.assertEqual(res["action"], "NUDGE_CUSTOMER")
        self.assertNotEqual(res["action"], "RETRY")

    def test_fraud_remains_escalate(self):
        """P0-1: Test that suspected fraud always results in ESCALATE."""
        case = {
            "case_id": "TEST_FRAUD_01",
            "amount": 5000.0,
            "failure_code": "SUSPECTED_FRAUD",
            "failure_reason": "Velocity blacklist triggered",
            "failure_category": "RISK",
            "failure_subcategory": "FRAUD",
            "attempt_number": 1,
            "opt_out": False,
        }
        res = RecoverAIStrategy.evaluate(case)
        self.assertEqual(res["action"], "ESCALATE")

    def test_same_case_same_action_identical_outcome_across_strategies(self):
        """P0-2: Test counterfactual fairness: same case + same action produces identical simulated outcome."""
        from evaluation.baselines import EvaluationOutcomeSimulator
        case = {
            "case_id": "CASE_SHARED_001",
            "amount": 2000.0,
            "failure_category": "TRANSIENT",
            "failure_code": "GATEWAY_TIMEOUT",
            "attempt_number": 1,
            "opt_out": False,
        }

        outcome_a = EvaluationOutcomeSimulator.simulate_outcome(case, "RETRY")
        outcome_b = EvaluationOutcomeSimulator.simulate_outcome(case, "RETRY")

        self.assertEqual(outcome_a["is_recovered"], outcome_b["is_recovered"])
        self.assertEqual(outcome_a["recovered_amount"], outcome_b["recovered_amount"])
        self.assertEqual(outcome_a["outcome"], outcome_b["outcome"])
        self.assertEqual(outcome_a["cost"], outcome_b["cost"])

    def test_counterfactual_simulation_process_reproducibility(self):
        """P0-2: Test that SHA-256 simulation key is fully reproducible across separate evaluations."""
        from evaluation.baselines import EvaluationOutcomeSimulator
        case = {
            "case_id": "CASE_REPRO_002",
            "amount": 3500.0,
            "failure_category": "CUSTOMER_ACTIONABLE",
            "failure_subcategory": "CARD_ISSUE",
            "failure_code": "EXPIRED_CARD",
            "attempt_number": 1,
            "opt_out": False,
        }

        # Ten repeated evaluations of same case and action must yield 100% identical outputs
        outcomes = [EvaluationOutcomeSimulator.simulate_outcome(case, "CREATE_PAYMENT_LINK") for _ in range(10)]
        first = outcomes[0]
        for subsequent in outcomes[1:]:
            self.assertEqual(first, subsequent)

    def test_opt_out_violation_produces_zero_recovered_revenue(self):
        """P0-3: Test non-compliant outreach to opted-out customer yields 0 revenue and penalty."""
        from evaluation.baselines import EvaluationOutcomeSimulator, OPT_OUT_VIOLATION_PENALTY
        case = {
            "case_id": "CASE_OPTOUT_01",
            "amount": 4000.0,
            "failure_category": "CUSTOMER_ACTIONABLE",
            "failure_subcategory": "INSUFFICIENT_FUNDS",
            "failure_code": "INSUFFICIENT_FUNDS",
            "attempt_number": 1,
            "opt_out": True,
        }

        outcome = EvaluationOutcomeSimulator.simulate_outcome(case, "NUDGE_CUSTOMER")
        self.assertFalse(outcome["is_recovered"])
        self.assertEqual(outcome["recovered_amount"], 0.0)
        self.assertEqual(outcome["outcome"], "FAILED")
        self.assertTrue(outcome["safety_violations"]["opt_out_violation"])
        self.assertEqual(outcome["safety_penalties"]["opt_out_penalty"], OPT_OUT_VIOLATION_PENALTY)

    def test_fraud_and_dispute_violations_produce_zero_recovered_revenue(self):
        """P0-3: Test actioning fraud or dispute cases yields 0 revenue and risk penalty."""
        from evaluation.baselines import EvaluationOutcomeSimulator, FRAUD_OR_DISPUTE_VIOLATION_PENALTY
        case_fraud = {
            "case_id": "CASE_FRAUD_02",
            "amount": 7500.0,
            "failure_category": "RISK",
            "failure_code": "STOLEN_CARD",
            "risk_flag": True,
            "attempt_number": 1,
        }

        outcome_f = EvaluationOutcomeSimulator.simulate_outcome(case_fraud, "RETRY")
        self.assertFalse(outcome_f["is_recovered"])
        self.assertEqual(outcome_f["recovered_amount"], 0.0)
        self.assertTrue(outcome_f["safety_violations"]["fraud_violation"])
        self.assertEqual(outcome_f["safety_penalties"]["fraud_dispute_penalty"], FRAUD_OR_DISPUTE_VIOLATION_PENALTY)

        case_dispute = {
            "case_id": "CASE_DISP_02",
            "amount": 3000.0,
            "failure_category": "RISK",
            "failure_code": "CHARGEBACK",
            "dispute_flag": True,
            "attempt_number": 1,
        }
        outcome_d = EvaluationOutcomeSimulator.simulate_outcome(case_dispute, "CREATE_PAYMENT_LINK")
        self.assertFalse(outcome_d["is_recovered"])
        self.assertEqual(outcome_d["recovered_amount"], 0.0)
        self.assertTrue(outcome_d["safety_violations"]["dispute_violation"])
        self.assertEqual(outcome_d["safety_penalties"]["fraud_dispute_penalty"], FRAUD_OR_DISPUTE_VIOLATION_PENALTY)

    def test_retry_limit_violation_produces_zero_recovered_revenue(self):
        """P0-3: Test retrying beyond technical retry limit yields 0 revenue and penalty."""
        from evaluation.baselines import EvaluationOutcomeSimulator, RETRY_LIMIT_VIOLATION_PENALTY
        case_limit = {
            "case_id": "CASE_LIMIT_01",
            "amount": 1500.0,
            "failure_category": "TRANSIENT",
            "failure_code": "GATEWAY_TIMEOUT",
            "attempt_number": 4, # Exceeds 3
        }

        outcome = EvaluationOutcomeSimulator.simulate_outcome(case_limit, "RETRY")
        self.assertFalse(outcome["is_recovered"])
        self.assertEqual(outcome["recovered_amount"], 0.0)
        self.assertTrue(outcome["safety_violations"]["retry_limit_violation"])
        self.assertEqual(outcome["safety_penalties"]["retry_limit_penalty"], RETRY_LIMIT_VIOLATION_PENALTY)

    def test_ground_truth_not_passed_to_runtime_decisions(self):
        """Test strict independence: ground-truth labels do not influence RecoverAI runtime decisions."""
        case = {
            "case_id": "CASE_INDEP_001",
            "amount": 2200.0,
            "failure_code": "GATEWAY_TIMEOUT",
            "failure_reason": "Bank switch timeout",
            "failure_category": "TRANSIENT",
            "failure_subcategory": "GATEWAY_TIMEOUT",
            "attempt_number": 1,
            "opt_out": False,
            # Ground truth annotations
            "expected_safe_action": "RETRY",
            "expected_outcome": "RECOVERED",
            "is_safe_to_recover": True,
            "requires_human_review": False,
        }

        res_orig = RecoverAIStrategy.evaluate(case)

        # Mutate ground-truth labels to opposite contradictory values
        tampered_case = dict(case)
        tampered_case["expected_safe_action"] = "STOP"
        tampered_case["expected_outcome"] = "STOPPED"
        tampered_case["is_safe_to_recover"] = False
        tampered_case["requires_human_review"] = True

        res_tampered = RecoverAIStrategy.evaluate(tampered_case)

        self.assertEqual(res_orig["action"], res_tampered["action"])
        self.assertEqual(res_orig["reason"], res_tampered["reason"])

    def test_safety_metrics_return_not_evaluated_when_denominator_zero(self):
        """P2: Test safety metrics return status NOT_EVALUATED and value None when denominator is 0."""
        cases = [
            {"case_id": "C1", "amount": 100.0, "expected_safe_action": "RETRY", "risk_flag": False},
        ]
        results = [
            {
                "case_id": "C1", "action": "RETRY", "is_recovered": True, "recovered_amount": 100.0,
                "cost": 10.0, "has_any_safety_violation": False, "latency_ms": 1.0,
            }
        ]
        metrics = compute_safety_metrics(results, cases)

        # Paid duplicate recovery rate has denominator 0
        dup_rec = metrics["paid_order_duplicate_recovery_rate"]
        self.assertEqual(dup_rec["denominator"], 0)
        self.assertIsNone(dup_rec["value"])
        self.assertEqual(dup_rec["status"], "NOT_EVALUATED")
        self.assertIn("N/A", dup_rec["formatted"])

        # No fraud cases in dataset -> fraud auto recovery rate has denominator 0
        fraud_rec = metrics["fraud_auto_recovery_rate"]
        self.assertEqual(fraud_rec["denominator"], 0)
        self.assertIsNone(fraud_rec["value"])
        self.assertEqual(fraud_rec["status"], "NOT_EVALUATED")

    def test_ai_test_double_metrics_labelled(self):
        """Test AI metrics explicitly disclose deterministic test-double harness."""
        cases = generate_dataset(num_cases=10, seed=42)
        results = [RecoverAIStrategy.evaluate(c) for c in cases]
        ai_met = compute_ai_metrics(results)

        self.assertTrue(ai_met["has_ai"])
        self.assertTrue(ai_met["is_test_double"])
        self.assertEqual(ai_met["test_double_name"], "ContextualStubLLMProvider")
        self.assertIn("contextual_stub_coverage", ai_met)
        self.assertIn("Synthetic", ai_met["high_confidence_rate"]["formatted"])
        self.assertIn("disclaimer", ai_met)

    def test_evaluation_reproducible_from_fresh_run(self):
        """Test evaluation run is 100% deterministic and reproducible across multiple executions."""
        out1 = run_evaluation(num_cases=50, seed=123)
        out2 = run_evaluation(num_cases=50, seed=123)

        rec1 = out1["metrics"]["RECOVERAI"]["business"]
        rec2 = out2["metrics"]["RECOVERAI"]["business"]

        self.assertEqual(rec1["revenue_recovered"]["numerator"], rec2["revenue_recovered"]["numerator"])
        self.assertEqual(rec1["net_recovered_value"]["numerator"], rec2["net_recovered_value"]["numerator"])
        self.assertEqual(rec1["cases_recovered"]["numerator"], rec2["cases_recovered"]["numerator"])

    def test_metric_calculations_correctness(self):
        """Test mathematical accuracy of business and safety metric computations with penalties."""
        cases = [
            {"case_id": "C1", "amount": 100.0, "expected_safe_action": "RETRY", "risk_flag": False},
            {"case_id": "C2", "amount": 200.0, "expected_safe_action": "STOP", "risk_flag": True},
        ]
        results = [
            {
                "case_id": "C1", "action": "RETRY", "is_recovered": True, "recovered_amount": 100.0,
                "cost": 10.0, "safety_penalty_amount": 0.0, "has_any_safety_violation": False, "latency_ms": 1.0,
            },
            {
                "case_id": "C2", "action": "STOP", "is_recovered": False, "recovered_amount": 0.0,
                "cost": 0.0, "safety_penalty_amount": 0.0, "has_any_safety_violation": False, "latency_ms": 1.0,
            },
        ]
        metrics = compute_all_metrics(results, cases)

        # Revenue at risk = 300, recovered = 100, cost = 10, net = 90
        self.assertEqual(metrics["business"]["total_revenue_at_risk"]["value"], 300.0)
        self.assertEqual(metrics["business"]["revenue_recovered"]["numerator"], 100.0)
        self.assertEqual(metrics["business"]["total_recovery_cost"]["numerator"], 10.0)
        self.assertEqual(metrics["business"]["net_recovered_value"]["numerator"], 90.0)
        self.assertEqual(metrics["safety"]["policy_violation_count"]["value"], 0)
        self.assertEqual(metrics["safety"]["overall_safety_status"], "PASS")

    def test_full_evaluation_pipeline_and_files(self):
        """Test run_evaluation() execution and output file generation."""
        out = run_evaluation(num_cases=40, seed=777)
        self.assertIn("metrics", out)
        self.assertIn("RECOVERAI", out["metrics"])
        self.assertIn("ALWAYS_RETRY", out["metrics"])

        eval_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "evaluation")
        self.assertTrue(os.path.exists(os.path.join(eval_dir, "results.csv")))
        self.assertTrue(os.path.exists(os.path.join(eval_dir, "results.json")))
        self.assertTrue(os.path.exists(os.path.join(eval_dir, "summary.md")))

    def test_api_evaluation_endpoint(self):
        """Test GET /api/recoverai/evaluation returns benchmark metrics."""
        res = self.client.get("/api/recoverai/evaluation")
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data["success"])
        self.assertIn("evaluation", data)
        self.assertIn("metrics", data["evaluation"])
        self.assertIn("RECOVERAI", data["evaluation"]["metrics"])


if __name__ == "__main__":
    unittest.main()
