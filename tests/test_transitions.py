"""Regression tests for resumable parallel receipts and bounded rollbacks."""

import json
import unittest
from itertools import permutations
from pathlib import Path

from runtime.graph import load_graph, transition_state


GRAPHS = Path(__file__).resolve().parents[1] / "runtime" / "graphs"


class TransitionTests(unittest.TestCase):
    def setUp(self):
        self.graph = load_graph("feature", GRAPHS)

    def start_batch(self):
        state = transition_state({"current_node": "implement"}, self.graph, "PASS")
        return state, state["fan_out"]["batch_id"]

    def test_all_orders_resume_and_merge(self):
        for workflow in ("feature", "high-risk"):
            self.graph = load_graph(workflow, GRAPHS)
            branches = self.graph["nodes"]["verify_merge"]["fan_in"]
            for order in permutations(branches):
                state, token = self.start_batch()
                for index, branch in enumerate(order):
                    state = json.loads(json.dumps(state))
                    transition_state(state, self.graph, "WARN" if index == 1 else "PASS",
                                     branch=branch, batch_id=token)
                    if index < 2:
                        self.assertTrue(state["current_node"].startswith("fan_out:"))
                        self.assertEqual(state["fan_out"]["pending"], [b for b in branches if b in order[index+1:]])
                self.assertNotIn("fan_out", state)
                self.assertEqual(state["current_node"], "verify_merge")
                self.assertEqual(transition_state(state, self.graph, "PASS")["current_node"], "review_engine")

    def test_duplicate_stale_and_unnamed_receipts_do_not_mutate_state(self):
        state, token = self.start_batch()
        transition_state(state, self.graph, "PASS", branch="style_gate", batch_id=token)
        before = json.dumps(state)
        for branch, batch_id in [(None, None), ("style_gate", token), ("bad", token), ("unit_gate", None)]:
            with self.assertRaises(ValueError):
                transition_state(state, self.graph, "FAIL", branch=branch, batch_id=batch_id)
            self.assertEqual(json.dumps(state), before)
        transition_state(state, self.graph, "FAIL", branch="unit_gate", batch_id=token)
        self.assertEqual(state["current_node"], "implement")
        self.assertNotIn("fan_out", state)
        transition_state(state, self.graph, "PASS")
        self.assertNotEqual(token, state["fan_out"]["batch_id"])
        with self.assertRaises(ValueError):
            transition_state(state, self.graph, "PASS", branch="unit_gate", batch_id=token)
        self.assertEqual(state["fan_out"]["results"], {})

    def test_incomplete_checkpoint_does_not_merge(self):
        state, token = self.start_batch()
        state["fan_out"]["pending"] = ["style_gate"]
        with self.assertRaises(ValueError):
            transition_state(state, self.graph, "PASS", branch="style_gate", batch_id=token)

    def test_report_only_cannot_skip_other_checks(self):
        state, token = self.start_batch()
        for branch, status in [("security_gate", "FAIL"), ("unit_gate", "PASS"), ("security_findings", "PASS")]:
            transition_state(state, self.graph, status, branch=branch, batch_id=token)
        self.assertEqual(state["fan_out"]["pending"], ["style_gate"])
        self.assertEqual(state["fan_out"]["results"]["security_gate"], "FAIL")
        transition_state(state, self.graph, "PASS", branch="style_gate", batch_id=token)
        self.assertEqual(state["current_node"], "verify_merge")

    def test_block_cancels_batch_and_preserves_hold(self):
        state, token = self.start_batch()
        transition_state(state, self.graph, "BLOCK", branch="security_gate", batch_id=token)
        self.assertNotIn("fan_out", state)
        transition_state(state, self.graph, "PASS")
        self.assertEqual((state["current_node"], state["status"]), ("security_hold", "BLOCKED"))

    def test_only_explicit_end_completes(self):
        for node in ("fan_out:style_gate,security_gate,unit_gate", "style_gate"):
            with self.assertRaises(ValueError):
                transition_state({"current_node": node}, self.graph, "PASS")
        state = transition_state({"current_node": "unknown"}, self.graph, "PASS")
        self.assertEqual(state["status"], "BLOCKED")
        state = transition_state({"current_node": "deliver"}, self.graph, "PASS")
        self.assertEqual((state["current_node"], state["status"]), ("done", "DONE"))

    def test_approval_resumes_after_budget_exhaustion(self):
        state, token = self.start_batch()
        state["budget"] = {"max_rollbacks": 0}
        transition_state(state, self.graph, "FAIL", branch="style_gate", batch_id=token)
        self.assertEqual((state["current_node"], state["status"]), ("human_approval", "BLOCKED"))
        self.assertNotIn("fan_out", state)
        transition_state(state, self.graph, "PASS")
        self.assertEqual((state["current_node"], state["status"], state["rollback_count"]), ("implement", "RUNNING", 0))

    def test_exhausted_requirement_cannot_skip_design_or_risk(self):
        for workflow in ("feature", "high-risk"):
            graph = load_graph(workflow, GRAPHS)
            state = {"current_node": "requirement"}
            for _ in range(4):
                transition_state(state, graph, "FAIL")
            self.assertEqual(state["current_node"], "human_approval")
            self.assertEqual(state["rollback_resume"], "requirement")
            state = json.loads(json.dumps(state))
            for target in ["requirement", "design", "risk",
                           "human_approval" if workflow == "high-risk" else "implement"]:
                transition_state(state, graph, "PASS")
                self.assertEqual(state["current_node"], target)
            self.assertEqual(state["rollback_count"], 0)
            self.assertNotIn("rollback_resume", state)

    def test_rejection_follows_fail_edge_without_refreshing_budget(self):
        for workflow in ("feature", "normal", "high-risk"):
            graph = load_graph(workflow, GRAPHS)
            state = {"current_node": "plan" if workflow == "normal" else "design", "rollback_count": 3}
            transition_state(state, graph, "FAIL")
            self.assertEqual(state["current_node"], "human_approval")
            self.assertEqual(state["rollback_resume"], "plan" if workflow == "normal" else "requirement")
            transition_state(state, graph, "FAIL")
            self.assertEqual(state["current_node"], "plan" if workflow == "normal" else "risk")
            self.assertEqual(state["rollback_count"], 4)
            self.assertNotIn("rollback_resume", state)

    def test_budget_approval_does_not_approve_risk(self):
        for workflow in ("feature", "high-risk"):
            graph = load_graph(workflow, GRAPHS)
            state = {"current_node": "risk", "rollback_count": 3}
            transition_state(state, graph, "BLOCK")
            self.assertEqual(state["rollback_resume"], "human_approval")
            transition_state(state, graph, "PASS")
            self.assertEqual(state["current_node"], "human_approval")
            self.assertNotIn("rollback_resume", state)
            transition_state(state, graph, "FAIL")
            self.assertEqual(state["current_node"], "risk")

    def test_missing_edge_retries_original_node(self):
        state = {"current_node": "design", "rollback_count": 3}
        transition_state(state, self.graph, "BLOCK")
        transition_state(state, self.graph, "PASS")
        self.assertEqual(state["current_node"], "design")

    def test_missing_parallel_edge_restores_pending_checks_with_new_token(self):
        state, token = self.start_batch()
        state["rollback_count"] = 3
        transition_state(state, self.graph, "PASS", branch="unit_gate", batch_id=token)
        transition_state(state, self.graph, "BLOCK", branch="style_gate", batch_id=token)
        self.assertNotIn("fan_out", state)
        state = json.loads(json.dumps(state))
        transition_state(state, self.graph, "PASS")
        self.assertNotEqual(token, state["fan_out"]["batch_id"])
        self.assertEqual(state["fan_out"]["pending"], ["style_gate", "security_gate"])
        self.assertEqual(state["fan_out"]["results"], {"unit_gate": "PASS"})
        self.assertNotIn("rollback_fan_out", state)

    def test_trivial_exhaustion_stops_at_declared_node(self):
        graph = load_graph("trivial", GRAPHS)
        state = {"current_node": "style_gate", "budget": {"max_rollbacks": 0}}
        transition_state(state, graph, "FAIL")
        self.assertIn(state["current_node"], graph["nodes"])
        self.assertEqual(transition_state(state, graph, "PASS")["status"], "BLOCKED")
