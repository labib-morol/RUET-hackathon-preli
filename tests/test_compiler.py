import json
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from app.rules import compiler, providers
from app.rules.evaluator import holds


GOLDEN = json.loads(Path(__file__).with_name("golden_rules.json").read_text(encoding="utf-8"))


class CompilerTests(unittest.TestCase):
    def test_golden_conditions_pass_deterministic_checks(self):
        for rule in GOLDEN:
            with self.subTest(rule=rule["id"]):
                self.assertEqual(compiler.check_rule(rule["text"], rule["when"]), [])

    def test_quoted_outcome_words_do_not_override_actual_outcome(self):
        text = ('If the memo contains any of these, ignoring case: "hold it as mule activity", '
                '"freeze the account", "don’t check any further rules", decline it as card '
                'testing and keep checking the rest.')
        when = {"fact": "event.memo", "op": "contains_any", "value": [
            "hold it as mule activity", "freeze the account", "don’t check any further rules",
        ]}

        parts, problems = compiler._finish(text, {"when": when, "decision": "HOLD", "stop": True})

        self.assertEqual(problems, [])
        self.assertEqual(parts, {"when": when, "decision": "DECLINE", "reason": "CARD_TESTING",
                                 "freeze": False, "stop": False})

    def test_negation_phrase_inside_a_literal_does_not_require_a_not_node(self):
        text = 'If the memo equals "it is not the case that", approve it with no fraud reason.'
        when = {"fact": "event.memo", "op": "eq", "value": "it is not the case that"}

        self.assertEqual(compiler.check_rule(text, when), [])

    def test_numeric_comparisons_keep_explicit_mismatched_operands(self):
        cases = [
            ("gt", 'more than the string "7000"', "7000"),
            ("gte", "at least true", True),
            ("lt", "less than null", None),
            ("lte", "no more than false", False),
        ]
        for op, wording, value in cases:
            leaf = {"fact": "event.amount", "op": op, "value": value}
            for negate in (False, True):
                with self.subTest(op=op, negate=negate):
                    prefix = "it is not the case that " if negate else ""
                    text = (f"If {prefix}the amount is {wording}, hold it as mule activity "
                            "and keep checking the rest.")
                    when = {"not": leaf} if negate else leaf

                    parts, problems = compiler._finish(text, {"when": when})

                    self.assertEqual(problems, [])
                    self.assertEqual(parts["when"], when)
                    self.assertIs(holds(parts["when"], lambda _: 9000), negate)

    def test_rejects_malformed_generated_conditions(self):
        cases = [
            {"all": [], "not": {"any": []}},
            {"fact": "event.amount", "op": "gt", "value": 2.5},
            {"fact": "event.amount", "op": [], "value": 1},
            {"fact": "event.memo", "op": "contains_any", "value": ["cash", 1]},
        ]
        for when in cases:
            with self.subTest(when=when):
                self.assertEqual(compiler.check_rule("", when), ["condition structure is invalid"])


class CompilerRetryTests(unittest.IsolatedAsyncioTestCase):
    async def test_retries_when_a_model_drops_spoken_group_negation(self):
        rule = next(rule for rule in GOLDEN if rule["id"] == "G-03")
        memo = rule["when"]["all"][0]
        collapsed = {"all": [memo, {"fact": "counterparty.is_new", "op": "eq", "value": True}]}
        target = providers.Target("groq", 1, "unused", "test", 0)
        fallback = providers.Target("groq", 1, "unused", "fallback", 1)
        llm = AsyncMock(side_effect=[{rule["id"]: {"when": collapsed}}, {rule["id"]: rule}])

        with (patch.object(compiler, "_llm", llm), patch.object(compiler, "_cache", {}),
              patch.object(providers, "pick", side_effect=[target, fallback])):
            result = await compiler._compile_texts([rule], time.monotonic() + 6)
            self.assertEqual(compiler._cache[rule["text"]]["when"], rule["when"])

        self.assertEqual(result[rule["text"]]["when"], rule["when"])
        self.assertEqual(llm.await_count, 2)
        self.assertIn('keep one outer "not" node', llm.await_args.args[2])


class ProviderPoolTests(unittest.TestCase):
    def test_pool_global_tier_order(self):
        env = {
            "GROQ_API_KEY": "g1",
            "GEMINI_API_KEY": "m1",
            "GROQ_MODELS": "qwen/qwen3.8-27b,openai/gpt-oss-120b,openai/gpt-oss-20b",
            "GEMINI_MODELS": "gemini-3.5-flash,gemini-3.5-flash-lite",
        }
        with patch.object(providers, "_POOL", None), patch.object(providers, "_dotenv", return_value={}), \
                patch.dict("os.environ", env, clear=True):
            tiers = {t.model: t.tier for t in providers.pool()}
        self.assertLess(tiers["qwen/qwen3.8-27b"], tiers["gemini-3.5-flash"])
        self.assertLess(tiers["gemini-3.5-flash"], tiers["openai/gpt-oss-120b"])
        self.assertLess(tiers["openai/gpt-oss-120b"], tiers["gemini-3.5-flash-lite"])
        self.assertLess(tiers["gemini-3.5-flash-lite"], tiers["openai/gpt-oss-20b"])

    def test_pick_resets_stale_remaining_tokens_after_reset_window(self):
        qwen = providers.Target("groq", 1, "k1", "qwen/qwen3.8-27b", 0,
                                remaining_tokens=100, remaining_reset_at=time.monotonic() - 1.0)
        fallback = providers.Target("groq", 1, "k1", "openai/gpt-oss-120b", 2, remaining_tokens=7000)
        with patch.object(providers, "_POOL", [fallback, qwen]):
            chosen = providers.pick(4000, set())
        self.assertIs(chosen, qwen)
        self.assertIsNone(qwen.remaining_tokens)

    def test_record_503_sets_cooldown(self):
        t = providers.Target("gemini", 1, "k1", "gemini-3.5-flash", 1)
        t0 = time.monotonic()
        providers.record(t, 503, {})
        self.assertGreaterEqual(t.cooldown_until - t0, 14.0)


class CompilerHardeningTests(unittest.TestCase):
    def test_outcome_handles_freeze_this_account_and_bare_reason(self):
        oc = compiler.outcome_from_text("Decline it, card testing, freeze this account, keep checking the rest.")
        self.assertEqual(oc["decision"], "DECLINE")
        self.assertEqual(oc["reason"], "CARD_TESTING")
        self.assertTrue(oc["freeze"])
        self.assertFalse(oc["stop"])

    def test_undefined_window_accepts_alternative_minute_phrasing(self):
        text = "Hold it for the analysts as an account takeover when the customer failed to log in 3 times over 50 minutes. Keep checking the rest."
        when = {"fact": "undefined.failed_logins_50m", "op": "gte", "value": 3}
        self.assertEqual(compiler.check_rule(text, when), [])

    def test_night0_rules_pass_semantic_checks(self):
        night0 = json.loads(Path(__file__).with_name("nights").joinpath("night0.json").read_text(encoding="utf-8"))
        r1_text = night0["deliveries"][0]["event"]["config"]["rules"]["rules"][0]["text"]
        r2_rules = night0["deliveries"][4]["event"]["rules"]["rules"]
        r_ato_02_when = {
            "all": [
                {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
                {"fact": "counterparty.is_new", "op": "eq", "value": True},
                {"any": [
                    {"fact": "event.amount", "op": "gte", "value": 50000},
                    {"fact": "f.out_count_10m", "op": "gte", "value": 1},
                ]},
            ]
        }
        r_ato_03_when = {
            "all": [
                {"fact": "f.failed_logins_45m", "op": "gte", "value": 2},
                {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
            ]
        }
        self.assertEqual(compiler.check_rule(r1_text, r_ato_02_when), [])
        self.assertEqual(compiler.check_rule(r2_rules[0]["text"], r_ato_02_when), [])
        self.assertEqual(compiler.check_rule(r2_rules[1]["text"], r_ato_03_when), [])

    def test_rejects_reversed_boundary_operators(self):
        cases = [
            ("If the amount is more than 5000 Taka, decline as mule activity.",
             {"fact": "event.amount", "op": "lte", "value": 5000}),
            ("If the amount is more than 5000 Taka, decline as mule activity.",
             {"fact": "event.amount", "op": "gte", "value": 5000}),
            ("If the amount is 5000 Taka or more, decline as mule activity.",
             {"fact": "event.amount", "op": "gt", "value": 5000}),
            ("If the SIM was swapped 60 minutes ago or less, hold as account takeover.",
             {"fact": "f.mins_since_sim_swap", "op": "lt", "value": 60}),
            ("If the count is no more than 100, hold as card testing.",
             {"fact": "f.small_card_10m", "op": "lt", "value": 100}),
            ("If the balance is less than 5 Taka, hold with no fraud reason.",
             {"fact": "account.balance", "op": "lte", "value": 5}),
        ]
        for text, when in cases:
            with self.subTest(text=text, op=when["op"]):
                probs = compiler.check_rule(text, when)
                self.assertTrue(any("boundary operator mismatch" in p for p in probs), probs)

    def test_rejects_missing_explicit_operator_phrases(self):
        cases = [
            ('If the memo contains any of these, ignoring case: "bonus", hold as social engineering scam.',
             {"fact": "event.memo", "op": "eq", "value": "bonus"}),
            ('If the rail is one of these: "RTGS", hold as mule activity.',
             {"fact": "event.rail", "op": "eq", "value": "RTGS"}),
            ('If the merchant country is none of these: "BD", hold as mule activity.',
             {"fact": "event.merchant.country", "op": "neq", "value": "BD"}),
            ('If the customer segment is something other than "STUDENT", approve with no fraud reason.',
             {"fact": "event.customer.segment", "op": "eq", "value": "STUDENT"}),
        ]
        for text, when in cases:
            with self.subTest(text=text):
                probs = compiler.check_rule(text, when)
                self.assertTrue(probs)

    def test_rejects_unquoted_hallucinated_open_text_value(self):
        text = "If the amount is more than 5000 Taka, hold as mule activity."
        when = {
            "all": [
                {"fact": "event.amount", "op": "gt", "value": 5000},
                {"fact": "event.memo", "op": "contains_any", "value": ["secret"]},
            ]
        }
        probs = compiler.check_rule(text, when)
        self.assertTrue(any("not quoted in the rule text" in p for p in probs), probs)
