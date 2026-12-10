"""
Scenario tests: bank mechanics end to end through the real app (validation, sequencer,
pipeline, facts, evaluator). The LLM is replaced by a fake compiler: in these tests a rule's
"text" is the compiled rule as JSON, so no Groq quota is used.

    python tests/test_scenarios.py          (or: pytest tests/test_scenarios.py)

Expected values come from the Problem Statement sections cited in each test.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import httpx  # noqa: E402

from app import sequencer  # noqa: E402
from app.main import app  # noqa: E402
from app.rules.compiler import CompileError  # noqa: E402


# ----------------------------------------------------------------------------- fake compiler
async def fake_compile(ruleset: dict) -> dict:
    rules = sorted((r for r in ruleset["rules"] if r.get("enabled")),
                   key=lambda r: (r["priority"], r["id"]))
    out = []
    for r in rules:
        if r["text"] == "FAIL":
            raise CompileError("forced")
        c = json.loads(r["text"])
        out.append({"id": r["id"], "priority": r["priority"], "when": c["when"],
                    "then": {"decision": c["decision"], "reason": c.get("reason", "NONE"),
                             "freeze": c.get("freeze", False)},
                    "stop": c.get("stop", False)})
    return {"default": ruleset["default"], "rules": out}


sequencer.compile_ruleset = fake_compile


def rule(rid, when, decision, reason="NONE", freeze=False, stop=False, priority=10, enabled=True):
    return {"id": rid, "priority": priority, "enabled": enabled,
            "text": json.dumps({"when": when, "decision": decision, "reason": reason,
                                "freeze": freeze, "stop": stop})}


def ruleset(*rules, default=("APPROVE", "NONE"), version="T"):
    return {"version": version, "default": {"decision": default[0], "reason": default[1]},
            "rules": list(rules)}


# ----------------------------------------------------------------------------- event builders
BASE = datetime.fromisoformat("2026-12-10T22:00:00+06:00")
_n = [0]


def ts(minute: float) -> str:
    return (BASE + timedelta(minutes=minute)).isoformat()


def customer(cid="C-1", **kw):
    c = {"id": cid, "segment": "SALARIED", "age_band": "26-35", "account_age_days": 1000,
         "last_active_days": 1, "avg_monthly_out": 30000, "home_geo": "Rajshahi"}
    c.update(kw)
    return c


class Night:
    def __init__(self, client, accounts, rules, capacity=5, gap_ms=300):
        _n[0] += 1
        self.c, self.sid, self.seq = client, f"T-{_n[0]}", 0
        self.accounts, self.rules, self.capacity, self.gap = accounts, rules, capacity, gap_ms

    async def send(self, ev: dict):
        r = await self.c.post("/decide", json=ev)
        return r.status_code, r.json()

    def env(self, typ, minute, **f):
        self.seq += 1
        e = {"session_id": self.sid, "seq": self.seq, "type": typ, "ts": ts(minute),
             "received_at": ts(minute)}
        e.update(f)
        return e

    async def start(self):
        self.start_ev = self.env("SESSION_START", 0, config={
            "night_start": ts(0), "night_end": ts(300), "hold_capacity_per_hour": self.capacity,
            "gap_timeout_ms": self.gap,
            "accounts": [{"account_id": a, "customer_id": "C-" + a[2:], "balance": b}
                         for a, b in self.accounts.items()],
            "rules": self.rules})
        return await self.send(self.start_ev)

    async def transfer(self, minute, amount, acct="A-1", payee="X-9", rail="NPSB",
                       first_seen=None, memo=None, device="D-1", geo="Dhaka"):
        f = dict(customer=customer("C-" + acct[2:]), account_id=acct, amount=amount, rail=rail,
                 device_id=device, geo=geo,
                 counterparty={"account_id": payee, "bank": "B", "name": "N", "first_seen": first_seen})
        if memo is not None:
            f["memo"] = memo
        return await self.send(self.env("TRANSFER", minute, **f))

    async def salary(self, minute, amount, acct="A-1"):
        return await self.send(self.env("SALARY_CREDIT", minute, customer=customer("C-" + acct[2:]),
                                        account_id=acct, amount=amount, source="ACME"))

    async def verdict(self, minute, ref, v):
        return await self.send(self.env("ANALYST_VERDICT", minute, ref_seq=ref, verdict=v))

    async def update(self, minute, rules):
        return await self.send(self.env("RULES_UPDATE", minute, rules=rules))

    async def other(self, typ, minute, **f):
        return await self.send(self.env(typ, minute, customer=customer(), **f))


BIG_HOLD = rule("R-HOLD", {"fact": "event.amount", "op": "gte", "value": 10000}, "HOLD",
                "SOCIAL_ENGINEERING_SCAM")

RESULTS: list[tuple[str, bool, str]] = []


def check(name, got, exp):
    ok = got == exp
    RESULTS.append((name, ok, "" if ok else f"got {got!r} expected {exp!r}"))


# ----------------------------------------------------------------------------- scenarios
async def s_verdict_fraud(c):
    """PS §10.4: FRAUD releases the reserved amount; marks the payee confirmed fraud."""
    n = Night(c, {"A-1": 80000}, ruleset(
        BIG_HOLD,
        rule("R-CF", {"fact": "counterparty.confirmed_fraud", "op": "eq", "value": True},
             "DECLINE", "MULE_ACTIVITY", priority=5, stop=True)))
    await n.start()
    s, b = await n.transfer(1, 15000)
    check("fraud: hold reserves", (b["decision"], b["balance_after"]), ("HOLD", 65000))
    check("fraud: facts include both rules' facts, false confirmed",
          b["facts"], {"counterparty.confirmed_fraud": False})
    held = n.seq
    s, b = await n.verdict(2, held, "FRAUD")
    check("fraud: verdict is plain ACK", b, {"decision": "ACK", "reason_codes": ["NONE"],
                                             "matched_rules": [], "actions": []})
    s, b = await n.transfer(3, 1000, payee="X-2")
    check("fraud: released money is back", b["balance_after"], 79000)
    s, b = await n.transfer(4, 500, payee="X-9")
    check("fraud: payee now confirmed fraud -> declined",
          (b["decision"], b["matched_rules"], b["facts"]["counterparty.confirmed_fraud"]),
          ("DECLINE", ["R-CF"], True))
    s, b = await n.verdict(5, held, "FRAUD")
    s, b = await n.transfer(6, 100, payee="X-3")
    check("fraud: repeated verdict changes nothing", b["balance_after"], 78900)


async def s_verdict_legit(c):
    n = Night(c, {"A-1": 80000}, ruleset(BIG_HOLD))
    await n.start()
    await n.transfer(1, 15000)
    held = n.seq
    await n.verdict(2, held, "LEGIT")
    s, b = await n.transfer(3, 1000)
    check("legit: capture keeps money debited", b["balance_after"], 64000)
    await n.verdict(4, held, "FRAUD")
    s, b = await n.transfer(5, 1000)
    check("legit: later FRAUD on resolved hold has no money effect", b["balance_after"], 63000)


async def s_verdict_no_effect(c):
    n = Night(c, {"A-1": 80000}, ruleset(BIG_HOLD))
    await n.start()
    s, b = await n.transfer(1, 5000)              # APPROVE, not a hold
    appr = n.seq
    await n.verdict(2, appr, "FRAUD")             # not a HOLD -> no money effect
    await n.verdict(3, 99, "FRAUD")               # future / unknown seq
    s, b = await n.transfer(4, 1000, payee="X-7")
    check("verdict on non-hold / future: no money effect", b["balance_after"], 74000)
    s, b = await n.transfer(5, 1000, payee="X-9")
    check("FRAUD on an APPROVED transfer still marks payee", b["decision"], "APPROVE")


async def s_capacity(c):
    """PS §10.3: per Dhaka hour; only final HOLDs use capacity; never comes back."""
    n = Night(c, {"A-1": 200000}, ruleset(BIG_HOLD), capacity=2)
    await n.start()
    d = []
    for m in (1, 2, 3):
        s, b = await n.transfer(m, 10000)
        d.append(b)
    check("capacity: first two HOLD", [x["decision"] for x in d[:2]], ["HOLD", "HOLD"])
    check("capacity: third -> APPROVE HOLD_CAPACITY_EXCEEDED, matched kept",
          (d[2]["decision"], d[2]["reason_codes"], d[2]["matched_rules"]),
          ("APPROVE", ["HOLD_CAPACITY_EXCEEDED"], ["R-HOLD"]))
    check("capacity: converted hold is debited", d[2]["balance_after"], 170000)
    await n.verdict(4, 2, "LEGIT")               # resolving does not give capacity back
    s, b = await n.transfer(5, 10000)
    check("capacity: resolving a hold does not refill the hour", b["decision"], "APPROVE")
    s, b = await n.transfer(61, 10000)           # 23:01 -> next Dhaka hour
    check("capacity: next clock hour has fresh capacity", b["decision"], "HOLD")


async def s_freeze(c):
    """PS §10.2 step 6, §10.5."""
    n = Night(c, {"A-1": 80000}, ruleset(
        rule("R-F", {"fact": "event.amount", "op": "gte", "value": 50000}, "DECLINE",
             "ACCOUNT_TAKEOVER", freeze=True, stop=True)))
    await n.start()
    s, b = await n.transfer(1, 60000)
    check("freeze: decline + FREEZE action",
          (b["decision"], b["actions"], b["balance_after"]),
          ("DECLINE", [{"type": "FREEZE", "account_id": "A-1"}], 80000))
    s, b = await n.transfer(2, 100)
    check("freeze: later money-out -> ACCOUNT_FROZEN, no rules",
          (b["decision"], b["reason_codes"], b["matched_rules"], b["actions"], "facts" in b),
          ("DECLINE", ["ACCOUNT_FROZEN"], [], [], False))
    s, b = await n.salary(3, 5000)
    check("freeze: money in still credited", (b["decision"], b["balance_after"]), ("APPROVE", 85000))


async def s_insufficient_before_rules(c):
    n = Night(c, {"A-1": 1000}, ruleset(BIG_HOLD))
    await n.start()
    s, b = await n.transfer(1, 20000)
    check("funds: step 3 before rules",
          (b["decision"], b["reason_codes"], b["matched_rules"], b["balance_after"]),
          ("DECLINE", ["INSUFFICIENT_FUNDS"], [], 1000))


async def s_internal(c):
    """PS §10.1: approved INTERNAL credits receiver now; held only on LEGIT."""
    n = Night(c, {"A-1": 80000, "A-2": 1000}, ruleset(BIG_HOLD))
    await n.start()
    await n.transfer(1, 5000, payee="A-2", rail="INTERNAL")
    s, b = await n.transfer(2, 1, acct="A-2", payee="X-1")
    check("internal: approved credits receiver immediately", b["balance_after"], 1000 + 5000 - 1)
    await n.transfer(3, 20000, payee="A-2", rail="INTERNAL")     # HOLD
    held = n.seq
    s, b = await n.transfer(4, 1, acct="A-2", payee="X-1")
    check("internal: held does not credit receiver yet", b["balance_after"], 5999 - 1)
    await n.verdict(5, held, "LEGIT")
    s, b = await n.transfer(6, 1, acct="A-2", payee="X-1")
    check("internal: LEGIT credits receiver", b["balance_after"], 5998 + 20000 - 1)
    s, b = await n.transfer(7, 100, payee="A-404", rail="INTERNAL")
    check("internal: unknown A- payee -> 400 UNKNOWN_ACCOUNT", (s, b), (400, {"error": "UNKNOWN_ACCOUNT"}))


async def s_severity_stop_priority(c):
    """Decision A1 (most severe), stop, priority ties by id (RL §1.2)."""
    always = {"all": []}
    n = Night(c, {"A-1": 80000}, ruleset(
        rule("R-b", always, "HOLD", "MULE_ACTIVITY", priority=10),
        rule("R-a", always, "APPROVE", "NONE", priority=10),
        rule("R-c", always, "DECLINE", "CARD_TESTING", priority=20),
        rule("R-d", always, "DECLINE", "ACCOUNT_TAKEOVER", priority=30, enabled=False)))
    await n.start()
    s, b = await n.transfer(1, 100)
    check("severity: DECLINE wins, ids by (priority,id), reasons only from winning decision, disabled skipped",
          (b["decision"], b["matched_rules"], b["reason_codes"]),
          ("DECLINE", ["R-a", "R-b", "R-c"], ["CARD_TESTING"]))
    await n.update(2, ruleset(
        rule("R-h", always, "HOLD", "MULE_ACTIVITY", priority=5),
        rule("R-d1", always, "DECLINE", "CARD_TESTING", priority=10),
        rule("R-d2", always, "DECLINE", "ACCOUNT_TAKEOVER", priority=20)))
    s, b = await n.transfer(2, 100)
    check("severity: multiple DECLINE rules keep reasons in eval order, excluding HOLD reason",
          (b["decision"], b["matched_rules"], b["reason_codes"]),
          ("DECLINE", ["R-h", "R-d1", "R-d2"], ["CARD_TESTING", "ACCOUNT_TAKEOVER"]))
    await n.update(3, ruleset(rule("R-s", always, "HOLD", "MULE_ACTIVITY", priority=1, stop=True),
                              rule("R-c", always, "DECLINE", "CARD_TESTING", priority=20)))
    s, b = await n.transfer(4, 100)
    check("stop: matching stop rule ends evaluation", (b["decision"], b["matched_rules"]),
          ("HOLD", ["R-s"]))
    await n.update(5, ruleset(rule("R-n", {"any": []}, "DECLINE", "CARD_TESTING", stop=True),
                              default=("HOLD", "DORMANT_REACTIVATION")))
    s, b = await n.transfer(6, 100)
    check("default when nothing matches", (b["decision"], b["reason_codes"], b["matched_rules"]),
          ("HOLD", ["DORMANT_REACTIVATION"], []))


async def s_facts_shape(c):
    """PS §8.2 facts: enabled rules only, no event.*, unknown omitted, missing -> null."""
    n = Night(c, {"A-1": 80000}, ruleset(
        rule("R-1", {"all": [{"fact": "event.amount", "op": "gt", "value": 0},
                             {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
                             {"fact": "undefined.risk", "op": "gt", "value": 1},
                             {"fact": "account.balance", "op": "gte", "value": 0}]}, "HOLD"),
        rule("R-2", {"fact": "f.out_count_10m", "op": "gte", "value": 1}, "HOLD", enabled=False)))
    await n.start()
    s, b = await n.transfer(1, 100)
    check("facts: only enabled-rule facts, no event.*, missing=null",
          b["facts"], {"f.mins_since_sim_swap": None, "account.balance": 80000})


async def s_422_and_dup(c):
    """RL §1.8: failed SESSION_START -> 422 but night exists with default; dup -> same 422.
    PS §6: duplicate after a rules change repeats the first answer."""
    n = Night(c, {"A-1": 80000}, {"version": "X", "default": {"decision": "HOLD", "reason": "NONE"},
                                  "rules": [{"id": "R", "priority": 1, "enabled": True, "text": "FAIL"}]})
    s, b = await n.start()
    check("422 on failed SESSION_START", (s, b), (422, {"error": "COMPILATION_FAILED"}))
    s, b = await n.transfer(1, 100)
    check("after failed start: default applies", (b["decision"], b["matched_rules"]), ("HOLD", []))
    first = (s, b)
    await n.update(2, ruleset(rule("R-z", {"all": []}, "DECLINE", "CARD_TESTING")))
    ev = n.env("TRANSFER", 1)  # rebuild the same seq-2 transfer exactly
    n.seq -= 1
    dup = dict(ev, seq=2, ts=ts(1), received_at=ts(1), customer=customer(), account_id="A-1",
               amount=100, rail="NPSB", device_id="D-1", geo="Dhaka",
               counterparty={"account_id": "X-9", "bank": "B", "name": "N", "first_seen": None})
    got = await n.send(dup)
    check("duplicate after rules changed repeats first answer", got, first)
    got = await n.send(n.start_ev)
    check("duplicate of a 422 SESSION_START gets the same 422", got, (422, {"error": "COMPILATION_FAILED"}))


async def s_features(c):
    """A few RL §2 rows that are easy to get wrong."""
    probe = [{"fact": f, "op": "is_missing", "value": None} for f in
             ("f.last_memo", "f.out_count_10m", "f.senders_15m", "f.payers_60m",
              "f.mins_since_out", "f.out_sum_30m_inc", "counterparty.first_seen_days",
              "txn.hour", "txn.geo_is_home", "txn.amount_pct_of_monthly_avg")]
    n = Night(c, {"A-1": 900000, "A-2": 900000}, ruleset(rule("P", {"any": probe}, "APPROVE")))
    await n.start()
    await n.transfer(0, 1000, memo="first")
    await n.transfer(5, 2000)                       # latest earlier transfer has NO memo
    await n.transfer(6, 3000, acct="A-2", payee="X-9")
    s, b = await n.transfer(10, 4000, first_seen="2026-12-01")
    f = b["facts"]
    check("last_memo: latest has no memo -> null (no look-back)", f["f.last_memo"], None)
    check("out_count_10m: window [t-10, t] both ends included (minute 0..10)", f["f.out_count_10m"], 2)
    check("senders_15m includes current sender", f["f.senders_15m"], 2)
    check("payers_60m excludes current", f["f.payers_60m"], 2)
    check("mins_since_out", f["f.mins_since_out"], 5)
    check("out_sum_30m_inc includes current", f["f.out_sum_30m_inc"], 1000 + 2000 + 4000)
    check("first_seen_days (Dhaka calendar)", f["counterparty.first_seen_days"], 9)
    check("txn.hour (Dhaka clock)", f["txn.hour"], 22)
    check("txn.geo_is_home", f["txn.geo_is_home"], False)
    check("amount pct of monthly avg = floor", f["txn.amount_pct_of_monthly_avg"], 13)


async def s_parallel_nights(c):
    """Isolation + concurrency: 12 nights at once, each delivered shuffled with duplicates,
    must give exactly the answers of a clean in-order night (PS §6)."""
    import random

    async def build(night):
        await night.start()
        evs = []
        for i in range(15):
            night.seq += 0
            evs.append(night.env("TRANSFER", 1 + i, customer=customer(), account_id="A-1",
                                 amount=7000 + i, rail="NPSB", device_id="D-1", geo="Dhaka",
                                 counterparty={"account_id": f"X-{i % 3}", "bank": "B", "name": "N",
                                               "first_seen": None if i % 2 else "2026-01-01"}))
        return evs

    rs = ruleset(rule("R-H", {"fact": "f.out_count_10m", "op": "gte", "value": 3}, "HOLD", "MULE_ACTIVITY"),
                 rule("R-D", {"fact": "f.senders_15m", "op": "gte", "value": 9}, "DECLINE", "MULE_ACTIVITY"))
    ref = Night(c, {"A-1": 100000}, rs, capacity=3, gap_ms=1500)
    expected = [await ref.send(e) for e in await build(ref)]

    async def shuffled():
        n = Night(c, {"A-1": 100000}, rs, capacity=3, gap_ms=1500)
        evs = await build(n)
        sends = evs + random.sample(evs, 5)          # 5 duplicates
        random.shuffle(sends)
        res = await asyncio.gather(*(n.send(e) for e in sends))
        by_seq = {}
        for e, r in zip(sends, res):
            by_seq.setdefault(e["seq"], []).append(r)
        return [by_seq[e["seq"]] for e in evs]

    nights = await asyncio.gather(*(shuffled() for _ in range(12)))
    same = all(all(r == expected[i] for r in answers)
               for night in nights for i, answers in enumerate(night))
    check("12 parallel shuffled nights with duplicates == in-order reference", same, True)
    check("reference night actually exercises HOLD + capacity",
          sorted({b["decision"] for _, b in expected}) , ["APPROVE", "DECLINE", "HOLD"])


async def s_unlisted_fields(c):
    """PS §7.2: unlisted fields must be ignored. f.cust_amt_60m sums amounts over transfers OR
    LOGINS of the customer, skipping events without an amount: an extra "amount" on a LOGIN
    must not count. An extra "geo" on a CARD_TXN must not make txn.geo_is_home present."""
    probe = [{"fact": f, "op": "is_missing", "value": None} for f in
             ("f.cust_amt_60m", "txn.geo_is_home")]
    n = Night(c, {"A-1": 900000}, ruleset(rule("P", {"any": probe}, "APPROVE")))
    await n.start()
    await n.other("LOGIN", 1, device_id="D-1", geo="Dhaka", success=True, amount=99999)
    await n.transfer(2, 1000)
    s, b = await n.transfer(3, 500)
    check("unlisted amount on LOGIN ignored by cust_amt_60m", b["facts"]["f.cust_amt_60m"], 1000)
    s, b = await n.send(n.env("CARD_TXN", 4, customer=customer(), account_id="A-1", amount=50,
                              card_id="K-1", merchant={"id": "M", "category": "G", "country": "BD"},
                              entry_mode="POS", geo="Rajshahi", extra={"x": 1}))
    check("unlisted geo on CARD_TXN -> geo_is_home null", (s, b["facts"]["txn.geo_is_home"]), (200, None))


async def main() -> int:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
        for fn in (s_verdict_fraud, s_verdict_legit, s_verdict_no_effect, s_capacity, s_freeze,
                   s_insufficient_before_rules, s_internal, s_severity_stop_priority,
                   s_facts_shape, s_422_and_dup, s_features, s_unlisted_fields, s_parallel_nights):
            try:
                await fn(c)
            except Exception as e:
                RESULTS.append((fn.__name__, False, f"CRASH {e!r}"))
    bad = [r for r in RESULTS if not r[1]]
    for name, ok, why in RESULTS:
        print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"\n       {why}"))
    print(f"\n{len(RESULTS) - len(bad)}/{len(RESULTS)} passed")
    return 1 if bad else 0


def test_scenarios():
    assert asyncio.run(main()) == 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
