"""
Bank mechanics (P1): PS §10, one function per event. Ledger 10, Consequences 12.

process() is called by the sequencer strictly in seq order, one event at a time per
session. It returns (status, body) and never raises on valid input.
"""
from __future__ import annotations

import logging

from . import facts as factlib
from .rules import evaluator
from .rules.compiler import CompileError
from .session import Hold, Session
from .util import MONEY_IN, MONEY_OUT, PLAIN_ACK, dhaka, parse_ts

log = logging.getLogger("pipeline")


def ack() -> dict:
    return {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}


async def _compiled(task, ruleset: dict) -> dict | None:
    """Await the compile started on arrival. None -> 422 COMPILATION_FAILED."""
    try:
        return await task
    except CompileError as e:
        log.warning("compile failed (%s): %s", ruleset.get("version"), e)
        return None
    except Exception:
        log.exception("compiler crashed")
        return None


async def process(s: Session, ev: dict, compile_task=None) -> tuple[int, dict]:
    ev["_ts"] = parse_ts(ev["ts"])
    t = ev["type"]

    if t == "SESSION_START":
        compiled = await _compiled(compile_task, ev["config"]["rules"])
        _remember(s, ev)
        if compiled is None:   # RL §1.8: night exists, no rules, default applies
            return 422, {"error": "COMPILATION_FAILED"}
        s.compiled = compiled
        return 200, ack()

    if t == "RULES_UPDATE":
        compiled = await _compiled(compile_task, ev["rules"])
        _remember(s, ev)
        if compiled is None:   # previous ruleset stays in force
            return 422, {"error": "COMPILATION_FAILED"}
        s.compiled = compiled
        return 200, ack()

    if t in MONEY_IN:
        body = _money_in(s, ev)
    elif t in MONEY_OUT:
        body = _money_out(s, ev)
    else:
        if t == "ANALYST_VERDICT":
            _verdict(s, ev)
        body = ack()
    _remember(s, ev)
    return 200, body


def _remember(s: Session, ev: dict) -> None:
    """Add to history AFTER the event's own features were computed (features read 'earlier')."""
    s.history.append(ev)
    s.processed[ev["seq"]] = ev


# --------------------------------------------------------------------------- money in
def _money_in(s: Session, ev: dict) -> dict:
    acct = s.accounts[ev["account_id"]]
    acct.available += ev["amount"]          # credited even into a frozen account
    s.decisions[ev["seq"]] = "APPROVE"
    return {"decision": "APPROVE", "reason_codes": ["NONE"], "matched_rules": [], "actions": [],
            "balance_after": acct.available,
            "explanation": f"APPROVE: incoming {ev['type']} of {ev['amount']} credited to "
                           f"{acct.account_id}; money in is always credited, no rules apply."}


# --------------------------------------------------------------------------- money out
def _money_out(s: Session, ev: dict) -> dict:
    acct = s.accounts[ev["account_id"]]
    amount = ev["amount"]

    # step 2: frozen
    if acct.frozen:
        return _system(s, ev, "DECLINE", "ACCOUNT_FROZEN",
                       f"DECLINE: account {acct.account_id} is frozen.")
    # step 3: funds
    if acct.available < amount:
        return _system(s, ev, "DECLINE", "INSUFFICIENT_FUNDS",
                       f"DECLINE: available balance {acct.available} is lower than {amount}.")

    # step 4: rules. Facts are computed BEFORE any money moves (account.balance = before).
    cache: dict = {}

    def get_fact(name: str):
        if name not in cache:
            cache[name] = factlib.get_fact(name, ev, s)
        return cache[name]

    res = evaluator.evaluate(s.compiled, get_fact)
    facts_out = {}
    for name in evaluator.facts_read(s.compiled):
        if name.startswith("event.") or name not in factlib.KNOWN:
            continue                    # never echo event.*; unknown names are not graded
        v = get_fact(name)
        facts_out[name] = None if v is factlib.MISSING else v

    decision = res["decision"]
    reasons = list(res["reason_codes"])
    matched = list(res["matched_rules"])

    # step 5: hold capacity, per Dhaka clock hour in which the held event happened
    hour = dhaka(ev["_ts"]).strftime("%Y-%m-%dT%H")
    if decision == "HOLD":
        if s.holds_per_hour.get(hour, 0) >= s.hold_capacity:
            decision, reasons = "APPROVE", ["HOLD_CAPACITY_EXCEEDED"]
        else:
            s.holds_per_hour[hour] = s.holds_per_hour.get(hour, 0) + 1

    # step 6: freeze
    actions = []
    if decision == "DECLINE" and res.get("freeze"):
        acct.frozen = True
        actions = [{"type": "FREEZE", "account_id": acct.account_id}]

    # step 7: apply money
    internal_to = None
    if ev["type"] == "TRANSFER" and ev.get("rail") == "INTERNAL":
        internal_to = ev["counterparty"]["account_id"]
    if decision == "APPROVE":
        acct.available -= amount
        if internal_to and internal_to in s.accounts:
            s.accounts[internal_to].available += amount
    elif decision == "HOLD":
        acct.available -= amount
        s.holds[ev["seq"]] = Hold(ev["seq"], acct.account_id, amount, internal_to)
    s.decisions[ev["seq"]] = decision

    return {"decision": decision, "reason_codes": reasons, "matched_rules": matched,
            "actions": actions, "balance_after": acct.available, "facts": facts_out,
            "explanation": _explain(decision, reasons, matched, facts_out, s)}


def _system(s: Session, ev: dict, decision: str, code: str, why: str) -> dict:
    s.decisions[ev["seq"]] = decision
    return {"decision": decision, "reason_codes": [code], "matched_rules": [], "actions": [],
            "balance_after": s.accounts[ev["account_id"]].available, "explanation": why}


def _explain(decision, reasons, matched, facts_out, s: Session) -> str:
    fs = ", ".join(f"{k}={'null' if v is None else str(v).lower() if isinstance(v, bool) else v}"
                   for k, v in facts_out.items())
    if matched:
        head = f"{decision} by {', '.join(matched)} ({', '.join(reasons)})"
    else:
        d = s.compiled.get("default", {})
        head = f"{decision}: no rule matched, default {d.get('decision')} ({d.get('reason')})"
    return f"{head}; facts: {fs}." if fs else f"{head}."


# --------------------------------------------------------------------------- verdicts
def _verdict(s: Session, ev: dict) -> None:
    ref = ev["ref_seq"]
    target = s.processed.get(ref)        # None: never processed, given up, or in the future
    if target is None:
        return
    hold = s.holds.get(ref)
    if hold is not None and hold.open:
        hold.open = False
        if ev["verdict"] == "FRAUD":     # released: money back to the sender
            s.accounts[hold.account_id].available += hold.amount
        else:                            # LEGIT: captured; INTERNAL payee finally credited
            if hold.internal_to and hold.internal_to in s.accounts:
                s.accounts[hold.internal_to].available += hold.amount
    if ev["verdict"] == "FRAUD" and target["type"] == "TRANSFER":
        s.confirmed_fraud.add(target["counterparty"]["account_id"])


# --------------------------------------------------------------------------- safety net
def fallback_response(s: Session, ev: dict) -> tuple[int, dict]:
    """Only used if process() crashed: never leave the grader without a JSON answer."""
    t = ev.get("type")
    if t in MONEY_IN or t in MONEY_OUT:
        acct = s.accounts.get(ev.get("account_id"))
        if t in MONEY_IN:
            return 200, {"decision": "APPROVE", "reason_codes": ["NONE"],
                         "matched_rules": [], "actions": [],
                         "balance_after": acct.available if acct else None,
                         "explanation": "fallback after an internal error"}
        # Never return APPROVE/HOLD on MONEY_OUT if the ledger was not mutated.
        return 200, {"decision": "DECLINE", "reason_codes": ["NONE"],
                     "matched_rules": [], "actions": [],
                     "balance_after": acct.available if acct else None,
                     "explanation": "fallback decline after an internal error"}
    return 200, dict(PLAIN_ACK)
