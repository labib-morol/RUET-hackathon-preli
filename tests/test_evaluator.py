import unittest

from app.facts import MISSING
from app.rules.evaluator import evaluate, facts_read, holds, leaf


class EvaluatorTests(unittest.TestCase):
    def test_equality_preserves_json_types_at_each_level(self):
        actual = {"values": [True, {"amount": 1}]}
        different = {"values": [1, {"amount": True}]}
        equal = {"values": [True, {"amount": 1.0}]}

        self.assertTrue(leaf(actual, "eq", equal))
        self.assertFalse(leaf(actual, "eq", different))
        self.assertTrue(leaf(actual, "neq", different))
        self.assertFalse(leaf(actual, "in", [different]))
        self.assertTrue(leaf(actual, "not_in", [different]))
        self.assertFalse(leaf(True, "neq", 1))

    def test_numeric_comparison_requires_integer_threshold(self):
        self.assertTrue(leaf(3.5, "gt", 3))
        self.assertTrue(leaf(2**40, "gte", 2**40))
        self.assertFalse(leaf(3, "gt", 2.5))
        self.assertFalse(leaf(3, "gte", 3.0))
        self.assertFalse(leaf(True, "gt", 0))
        self.assertFalse(leaf(3, "gt", True))

    def test_contains_any_uses_nfc_and_requires_only_string_values(self):
        self.assertTrue(leaf("Cafe\u0301", "contains_any", ["CAFÉ"]))
        self.assertFalse(leaf("Cafe\u0301", "contains_any", ["CAFÉ", 1]))
        self.assertFalse(leaf("Cafe\u0301", "contains_any", []))
        self.assertTrue(leaf("", "contains_any", [""]))
        self.assertFalse(leaf(123, "contains_any", ["123"]))

    def test_missing_leaves_are_false_before_group_negation(self):
        payee_was_paid = {"fact": "counterparty.is_new", "op": "eq", "value": False}

        for missing in (MISSING, None):
            with self.subTest(missing=missing):
                self.assertTrue(leaf(missing, "is_missing", None))
                self.assertFalse(leaf(missing, "neq", False))
                self.assertFalse(leaf(missing, "not_in", []))
                self.assertTrue(holds({"not": payee_was_paid}, lambda _: missing))

    def test_facts_read_is_independent_of_an_earlier_matching_stop(self):
        amount = {"fact": "event.amount", "op": "gt", "value": 0}
        balance = {"fact": "account.balance", "op": "gte", "value": 100}
        risk = {"fact": "undefined.risk_score", "op": "gt", "value": 80}
        history = {"fact": "f.out_count_10m", "op": "gt", "value": 0}
        compiled = {
            "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [
                {
                    "id": "R-1",
                    "when": {"all": [amount, balance, {"not": risk}]},
                    "then": {"decision": "HOLD", "reason": "MULE_ACTIVITY"},
                    "stop": True,
                },
                {
                    "id": "R-2",
                    "when": {"any": [history, balance]},
                    "then": {"decision": "DECLINE", "reason": "CARD_TESTING"},
                    "stop": False,
                },
            ],
        }
        values = {"event.amount": 10, "account.balance": 500}

        result = evaluate(compiled, lambda name: values.get(name, MISSING))

        self.assertEqual(result["decision"], "HOLD")
        self.assertEqual(result["matched_rules"], ["R-1"])
        self.assertEqual(facts_read(compiled), ["account.balance", "f.out_count_10m"])
