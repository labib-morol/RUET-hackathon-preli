"""Additional end-to-end edge scenario tests through the ASGI app (zero LLM quota)."""
from __future__ import annotations

import asyncio
import json
import os
import sys
import uuid
from datetime import datetime, timedelta

import httpx
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app import sequencer
from app.main import app
from app.rules.compiler import CompileError

BASE = datetime.fromisoformat("2026-12-10T23:55:00+06:00")


async def _fake_compile(ruleset: dict) -> dict:
    rules = sorted(
        (r for r in ruleset["rules"] if r.get("enabled")),
        key=lambda r: (r["priority"], r["id"]),
    )
    out = []
    for r in rules:
        if r["text"] == "FAIL":
            raise CompileError("forced")
        c = json.loads(r["text"])
        out.append(
            {
                "id": r["id"],
                "priority": r["priority"],
                "when": c["when"],
                "then": {
                    "decision": c["decision"],
                    "reason": c.get("reason", "NONE"),
                    "freeze": c.get("freeze", False),
                },
                "stop": c.get("stop", False),
            }
        )
    return {"default": ruleset["default"], "rules": out}


@pytest.fixture(autouse=True)
def _use_fake_compiler():
    orig = sequencer.compile_ruleset
    sequencer.compile_ruleset = _fake_compile
    try:
        yield
    finally:
        sequencer.compile_ruleset = orig


def _rule(rid, when, decision, reason="NONE", freeze=False, stop=False, priority=10, enabled=True):
    return {
        "id": rid,
        "priority": priority,
        "enabled": enabled,
        "text": json.dumps(
            {
                "when": when,
                "decision": decision,
                "reason": reason,
                "freeze": freeze,
                "stop": stop,
            }
        ),
    }


def _ruleset(*rules, default=("APPROVE", "NONE"), version="V1"):
    return {
        "version": version,
        "default": {"decision": default[0], "reason": default[1]},
        "rules": list(rules),
    }


def _cust(cid="C-1", **kw):
    c = {
        "id": cid,
        "segment": "SALARIED",
        "age_band": "26-35",
        "account_age_days": 500,
        "last_active_days": 2,
        "avg_monthly_out": 30_000,
        "home_geo": "Rajshahi",
    }
    c.update(kw)
    return c


class _Night:
    def __init__(self, client: httpx.AsyncClient, accounts: dict[str, int], rules: dict, capacity=2, gap_ms=300):
        self.c = client
        self.sid = f"EDGE-{uuid.uuid4().hex[:8]}"
        self.seq = 0
        self.accounts = accounts
        self.rules = rules
        self.capacity = capacity
        self.gap_ms = gap_ms

    def _ts(self, mins: float) -> str:
        return (BASE + timedelta(minutes=mins)).isoformat()

    async def start(self):
        self.seq += 1
        accts = [
            {"account_id": aid, "customer_id": f"C-{aid.split('-')[1]}", "balance": bal}
            for aid, bal in self.accounts.items()
        ]
        ev = {
            "session_id": self.sid,
            "seq": self.seq,
            "type": "SESSION_START",
            "ts": self._ts(0),
            "received_at": self._ts(0),
            "config": {
                "night_start": self._ts(0),
                "night_end": self._ts(300),
                "hold_capacity_per_hour": self.capacity,
                "gap_timeout_ms": self.gap_ms,
                "accounts": accts,
                "rules": self.rules,
            },
        }
        return await self.post(ev)

    async def post(self, ev: dict):
        r = await self.c.post("/decide", json=ev)
        return r.status_code, r.json()

    async def rules_update(self, mins: float, rules: dict):
        self.seq += 1
        return await self.post(
            {
                "session_id": self.sid,
                "seq": self.seq,
                "type": "RULES_UPDATE",
                "ts": self._ts(mins),
                "received_at": self._ts(mins),
                "rules": rules,
            }
        )

    async def transfer(self, mins: float, amount: int, acct="A-1", payee="X-1", rail="NPSB", first_seen=None, memo=None, **extra):
        self.seq += 1
        cid = f"C-{acct.split('-')[1]}"
        ev = {
            "session_id": self.sid,
            "seq": self.seq,
            "type": "TRANSFER",
            "ts": self._ts(mins),
            "received_at": self._ts(mins),
            "customer": _cust(cid),
            "account_id": acct,
            "amount": amount,
            "rail": rail,
            "device_id": "D-1",
            "geo": "Dhaka",
            "counterparty": {"account_id": payee, "bank": "B", "name": "N", "first_seen": first_seen},
        }
        if memo is not None:
            ev["memo"] = memo
        ev.update(extra)
        return await self.post(ev)

    async def card(self, mins: float, amount: int, acct="A-1", **extra):
        self.seq += 1
        cid = f"C-{acct.split('-')[1]}"
        ev = {
            "session_id": self.sid,
            "seq": self.seq,
            "type": "CARD_TXN",
            "ts": self._ts(mins),
            "received_at": self._ts(mins),
            "customer": _cust(cid),
            "account_id": acct,
            "amount": amount,
            "card_id": "CARD-1",
            "merchant": {"id": "M-1", "category": "GROCERY", "country": "BD"},
            "entry_mode": "POS",
        }
        ev.update(extra)
        return await self.post(ev)

    async def remittance_in(self, mins: float, amount: int, acct="A-1"):
        self.seq += 1
        cid = f"C-{acct.split('-')[1]}"
        return await self.post(
            {
                "session_id": self.sid,
                "seq": self.seq,
                "type": "REMITTANCE_IN",
                "ts": self._ts(mins),
                "received_at": self._ts(mins),
                "customer": _cust(cid),
                "account_id": acct,
                "amount": amount,
                "source_country": "AE",
            }
        )

    async def login(self, mins: float, success=False, cust="C-1"):
        self.seq += 1
        return await self.post(
            {
                "session_id": self.sid,
                "seq": self.seq,
                "type": "LOGIN",
                "ts": self._ts(mins),
                "received_at": self._ts(mins),
                "customer": _cust(cust),
                "device_id": "D-1",
                "geo": "Dhaka",
                "success": success,
            }
        )

    async def verdict(self, mins: float, ref_seq: int, v: str):
        self.seq += 1
        return await self.post(
            {
                "session_id": self.sid,
                "seq": self.seq,
                "type": "ANALYST_VERDICT",
                "ts": self._ts(mins),
                "received_at": self._ts(mins),
                "ref_seq": ref_seq,
                "verdict": v,
            }
        )


def _client():
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


async def _run(coro_fn):
    async with _client() as c:
        await coro_fn(c)


def test_rules_update_sees_pre_update_history_and_declined_events_count():
    async def run(c):
        # Start with a rule that declines >= 5000 (no freeze), and never reads failed_logins_45m
        r1 = _ruleset(_rule("R-DECL", {"fact": "event.amount", "op": "gte", "value": 5000}, "DECLINE", "MULE_ACTIVITY"))
        n = _Night(c, {"A-1": 2000}, r1)
        await n.start()

        # Pre-update login failures + declined transfers (rule decline + insufficient funds decline)
        await n.login(1, success=False)
        await n.login(2, success=False)
        _, b_rule_decl = await n.transfer(2.5, 6000)       # rule DECLINE
        assert b_rule_decl["decision"] == "DECLINE"
        _, b_insuff = await n.transfer(3, 5000)            # step 3 INSUFFICIENT_FUNDS DECLINE
        assert b_insuff["reason_codes"] == ["INSUFFICIENT_FUNDS"]

        # Mid-night RULES_UPDATE introduces f.failed_logins_45m, f.out_count_10m, f.out_sum_15m, f.mins_since_out
        r2 = _ruleset(
            _rule(
                "R-NEW",
                {
                    "all": [
                        {"fact": "f.failed_logins_45m", "op": "gte", "value": 2},
                        {"fact": "f.out_count_10m", "op": "eq", "value": 2},
                        {"fact": "f.out_sum_15m", "op": "eq", "value": 11000},
                        {"fact": "f.mins_since_out", "op": "eq", "value": 1},
                    ]
                },
                "HOLD",
                "ACCOUNT_TAKEOVER",
            ),
            version="V2",
        )
        s, b = await n.rules_update(3.5, r2)
        assert (s, b["decision"]) == (200, "ACK")

        # Next transfer at +4m sees pre-update failed logins AND both declined transfers
        _, b_next = await n.transfer(4, 1000)
        assert b_next["decision"] == "HOLD"
        assert b_next["matched_rules"] == ["R-NEW"]
        assert b_next["facts"] == {
            "f.failed_logins_45m": 2,
            "f.out_count_10m": 2,
            "f.out_sum_15m": 11000,
            "f.mins_since_out": 1,
        }

    asyncio.run(_run(run))


def test_analyst_verdict_edges_and_internal_fraud_release():
    async def run(c):
        rs = _ruleset(
            _rule("R-BIG", {"fact": "event.amount", "op": "gte", "value": 10000}, "HOLD", "ACCOUNT_TAKEOVER"),
            _rule("R-DEC", {"fact": "event.amount", "op": "eq", "value": 777}, "DECLINE", "MULE_ACTIVITY"),
            _rule("R-CF", {"fact": "counterparty.confirmed_fraud", "op": "eq", "value": True}, "DECLINE", "MULE_ACTIVITY"),
        )
        n = _Night(c, {"A-1": 50000, "A-2": 1000}, rs, capacity=5)
        await n.start()

        # 1. Held INTERNAL transfer: A-1 reserved 20000, A-2 NOT credited yet
        _, b_hold = await n.transfer(1, 20000, acct="A-1", payee="A-2", rail="INTERNAL")
        seq_hold = n.seq
        assert b_hold["decision"] == "HOLD"
        assert b_hold["balance_after"] == 30000

        # FRAUD verdict releases A-1 funds, does NOT credit A-2, and marks A-2 as confirmed_fraud
        await n.verdict(2, seq_hold, "FRAUD")
        # Repeated FRAUD verdict must not double-refund
        await n.verdict(2.1, seq_hold, "FRAUD")
        # Verdict on future seq & non-money seq -> no effect
        await n.verdict(2.2, 999, "FRAUD")
        await n.verdict(2.3, 1, "FRAUD")

        # Check A-2 wasn't credited
        _, b_a2 = await n.transfer(2.5, 500, acct="A-2", payee="X-1")
        assert b_a2["balance_after"] == 500

        # 2. FRAUD verdict on an already-DECLINED transfer still adds counterparty to confirmed_fraud
        _, b_dec = await n.transfer(3, 777, acct="A-1", payee="X-DECL")
        seq_dec = n.seq
        assert b_dec["decision"] == "DECLINE"
        await n.verdict(3.5, seq_dec, "FRAUD")

        # Next transfer to X-DECL triggers R-CF; check A-1 balance reflects earlier refund (still 50000)
        _, b_cf = await n.transfer(4, 100, acct="A-1", payee="X-DECL")
        assert b_cf["decision"] == "DECLINE"
        assert b_cf["matched_rules"] == ["R-CF"]
        assert b_cf["balance_after"] == 50000

    asyncio.run(_run(run))


def test_dhaka_midnight_hold_capacity_rollover():
    async def run(c):
        rs = _ruleset(_rule("R-H", {"fact": "event.amount", "op": "gte", "value": 100}, "HOLD", "CARD_TESTING"))
        n = _Night(c, {"A-1": 100_000}, rs, capacity=1)
        await n.start()

        # BASE = 23:55+06:00 -> hour 23
        _, b1 = await n.transfer(0, 1000)  # 23:55 -> HOLD uses capacity=1
        seq_h1 = n.seq
        assert b1["decision"] == "HOLD"

        await n.verdict(1, seq_h1, "FRAUD")  # resolving does NOT restore hour 23 capacity
        _, b2 = await n.transfer(2, 1000)    # 23:57 -> HOLD_CAPACITY_EXCEEDED -> APPROVE
        assert b2["decision"] == "APPROVE"
        assert b2["reason_codes"] == ["HOLD_CAPACITY_EXCEEDED"]
        assert b2["matched_rules"] == ["R-H"]

        # +6m = 00:01+06:00 -> hour 00 on next day has fresh capacity
        _, b3 = await n.transfer(6, 1000)
        assert b3["decision"] == "HOLD"

    asyncio.run(_run(run))


def test_freeze_remittance_in_extra_fields_and_duplicate_after_update():
    async def run(c):
        rs1 = _ruleset(
            _rule("R-DEC", {"fact": "event.amount", "op": "gte", "value": 5000}, "DECLINE", "ACCOUNT_TAKEOVER", freeze=True),
            _rule("R-GEO", {"fact": "txn.geo_is_home", "op": "eq", "value": True}, "HOLD", "CARD_TESTING"),
        )
        n = _Night(c, {"A-1": 10_000}, rs1)
        await n.start()

        # Decoy unlisted geo field on CARD_TXN must NOT make txn.geo_is_home True -> null in facts
        _, b_card = await n.card(1, 500, geo="Rajshahi", unlisted_foo="bar")
        assert b_card["decision"] == "APPROVE"
        assert b_card["facts"]["txn.geo_is_home"] is None

        # Remittance in (money-in) response shape
        _, b_rem = await n.remittance_in(1.5, 2000)
        assert b_rem["decision"] == "APPROVE"
        assert b_rem["reason_codes"] == ["NONE"]
        assert b_rem["matched_rules"] == []
        assert b_rem["actions"] == []
        assert b_rem["balance_after"] == 11_500
        assert "facts" not in b_rem
        assert isinstance(b_rem["explanation"], str) and len(b_rem["explanation"]) > 0

        # Save an APPROVED transfer event payload before rules update
        ev_dup = {
            "session_id": n.sid,
            "seq": n.seq + 1,
            "type": "TRANSFER",
            "ts": n._ts(2),
            "received_at": n._ts(2),
            "customer": _cust("C-1"),
            "account_id": "A-1",
            "amount": 1000,
            "rail": "NPSB",
            "device_id": "D-1",
            "geo": "Dhaka",
            "counterparty": {"account_id": "X-1", "bank": "B", "name": "N", "first_seen": None},
            "memo": "",
        }
        n.seq += 1
        s_orig, b_orig = await n.post(ev_dup)
        assert (s_orig, b_orig["decision"]) == (200, "APPROVE")

        # Freeze account via rule
        _, b_frz = await n.transfer(3, 6000)
        assert b_frz["decision"] == "DECLINE"
        assert b_frz["actions"] == [{"type": "FREEZE", "account_id": "A-1"}]

        # Money-in STILL credits a frozen account
        _, b_in_frz = await n.remittance_in(3.5, 1000)
        assert b_in_frz["decision"] == "APPROVE"
        assert b_in_frz["balance_after"] == 11_500

        # Money-out on frozen account declines at step 2 with no facts
        _, b_out_frz = await n.transfer(4, 100)
        assert b_out_frz["decision"] == "DECLINE"
        assert b_out_frz["reason_codes"] == ["ACCOUNT_FROZEN"]
        assert "facts" not in b_out_frz

        # Duplicate of earlier approved transfer (even with different received_at & after freeze) returns exact stored body
        ev_dup2 = dict(ev_dup)
        ev_dup2["received_at"] = n._ts(5)
        s_dup, b_dup = await n.post(ev_dup2)
        assert (s_dup, b_dup) == (s_orig, b_orig)

    asyncio.run(_run(run))


def test_validation_edge_cases():
    async def run(c):
        n = _Night(c, {"A-1": 10_000}, _ruleset())
        await n.start()

        # Non-standard JSON constant NaN -> MALFORMED_JSON
        r = await c.post(
            "/decide",
            content=b'{"session_id":"' + n.sid.encode() + b'","seq":2,"type":"SESSION_END","ts":"2026-12-10T23:55:00+06:00","received_at":"2026-12-10T23:55:00+06:00","x":NaN}',
            headers={"Content-Type": "application/json"},
        )
        assert (r.status_code, r.json()) == (400, {"error": "MALFORMED_JSON"})

        # Valid transfer with memo="" and avg_monthly_out=0 and first_seen=None (note: 400 above took no seq turn!)
        s, b = await n.transfer(1, 500, memo="", first_seen=None, customer=_cust("C-1", avg_monthly_out=0))
        assert (s, b["decision"]) == (200, "APPROVE")

        # Invalid calendar date in counterparty.first_seen -> INVALID_FIELD
        bad_ev = {
            "session_id": n.sid,
            "seq": 99,
            "type": "TRANSFER",
            "ts": n._ts(2),
            "received_at": n._ts(2),
            "customer": _cust("C-1"),
            "account_id": "A-1",
            "amount": 500,
            "rail": "NPSB",
            "device_id": "D-1",
            "geo": "Dhaka",
            "counterparty": {"account_id": "X-1", "bank": "B", "name": "N", "first_seen": "2026-02-30"},
        }
        s2, b2 = await n.post(bad_ev)
        assert (s2, b2) == (400, {"error": "INVALID_FIELD"})

    asyncio.run(_run(run))


def test_recursive_unlisted_fields_stripped_for_duplicates():
    async def run(c):
        n = _Night(c, {"A-1": 10_000}, _ruleset())
        await n.start()
        base_ev = {
            "session_id": n.sid,
            "seq": n.seq + 1,
            "type": "TRANSFER",
            "ts": n._ts(1),
            "received_at": n._ts(1),
            "customer": {**_cust("C-1"), "extra_nested": "noise-1"},
            "account_id": "A-1",
            "amount": 500,
            "rail": "NPSB",
            "device_id": "D-1",
            "geo": "Dhaka",
            "counterparty": {"account_id": "X-1", "bank": "B", "name": "N", "first_seen": None, "extra_cp": 42},
            "_debug": "top-underscore-noise",
        }
        n.seq += 1
        s1, b1 = await n.post(base_ev)
        assert (s1, b1["decision"]) == (200, "APPROVE")

        dup_ev = json.loads(json.dumps(base_ev))
        dup_ev["received_at"] = n._ts(4)
        dup_ev["customer"]["extra_nested"] = "different-noise"
        dup_ev["counterparty"]["extra_cp"] = 999
        dup_ev["_debug"] = "changed-underscore-noise"
        s2, b2 = await n.post(dup_ev)
        assert (s2, b2) == (s1, b1)

        mismatch_ev = json.loads(json.dumps(base_ev))
        mismatch_ev["amount"] = 501
        s3, b3 = await n.post(mismatch_ev)
        assert (s3, b3) == (409, {"error": "PAYLOAD_MISMATCH"})

    asyncio.run(_run(run))


def test_thirty_concurrent_transfers_and_five_level_nesting_and_fallback():
    from app import pipeline
    from app.session import SESSIONS

    async def run(c):
        # 5-level nested condition: all -> any -> not -> all -> not -> undefined leaf
        cond = {
            "all": [
                {"any": [
                    {"not": {"all": [
                        {"fact": "event.amount", "op": "gt", "value": 0},
                        {"not": {"fact": "undefined.risk_score", "op": "gt", "value": 80}},
                    ]}},
                ]},
            ]
        }
        rs = _ruleset(_rule("R-5LVL", cond, "HOLD", "ACCOUNT_TAKEOVER"))
        n = _Night(c, {"A-1": 25_000}, rs, capacity=5)
        await n.start()

        # R-5LVL evaluates false because undefined.risk_score > 80 is false -> not(...) is true
        # -> inner all is true -> outer not(...) is false -> APPROVE for all affordable transfers.
        evs = []
        for i in range(30):
            evs.append({
                "session_id": n.sid,
                "seq": 2 + i,
                "type": "TRANSFER",
                "ts": n._ts(1 + i * 0.1),
                "received_at": n._ts(1 + i * 0.1),
                "customer": _cust("C-1"),
                "account_id": "A-1",
                "amount": 1000,
                "rail": "NPSB",
                "device_id": "D-1",
                "geo": "Dhaka",
                "counterparty": {"account_id": "X-1", "bank": "B", "name": "N", "first_seen": None},
            })
        resps = await asyncio.gather(*(n.post(ev) for ev in reversed(evs)))
        by_seq = {ev["seq"]: resp for ev, resp in zip(reversed(evs), resps)}
        approved = [seq for seq in range(2, 27) if by_seq[seq][1]["decision"] == "APPROVE"]
        declined = [seq for seq in range(27, 32) if by_seq[seq][1]["reason_codes"] == ["INSUFFICIENT_FUNDS"]]
        assert len(approved) == 25
        assert len(declined) == 5
        assert [by_seq[seq][1]["balance_after"] for seq in range(2, 27)] == [25_000 - 1000 * i for i in range(1, 26)]
        assert [by_seq[seq][1]["balance_after"] for seq in range(27, 32)] == [0] * 5

        sess = SESSIONS[n.sid].session
        st, fb = pipeline.fallback_response(sess, evs[0])
        assert (st, fb["decision"], fb["balance_after"]) == (200, "DECLINE", 0)

    asyncio.run(_run(run))
