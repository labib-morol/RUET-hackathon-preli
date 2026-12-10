"""
Rule evaluator (P2 owns; first version written by P1). RL §1.2–§1.4 exactly.

compiled = {"default": {"decision", "reason"},
            "rules": [ {"id", "priority", "when", "then": {"decision","reason","freeze"}, "stop"} ]}
            -- ENABLED rules only, already sorted by (priority, id).
"""
from __future__ import annotations

import unicodedata
from typing import Any, Callable

from ..facts import MISSING
from ..util import is_num, json_kind

SEVERITY = {"APPROVE": 0, "HOLD": 1, "DECLINE": 2}


def evaluate(compiled: dict, get_fact: Callable[[str], Any]) -> dict:
    matched = []
    for rule in compiled.get("rules", []):
        if holds(rule["when"], get_fact):
            matched.append(rule)
            if rule.get("stop"):
                break
    if not matched:
        d = compiled.get("default") or {"decision": "APPROVE", "reason": "NONE"}
        return {"decision": d["decision"], "reason_codes": [d["reason"]],
                "matched_rules": [], "freeze": False}

    # Decision A1: the most severe matched outcome wins.
    decision = max((r["then"]["decision"] for r in matched), key=lambda d: SEVERITY[d])
    reasons: list[str] = []
    for r in matched:
        code = r["then"]["reason"]
        if code not in reasons:
            reasons.append(code)
    if len(reasons) > 1 and "NONE" in reasons:
        reasons.remove("NONE")
    freeze = decision == "DECLINE" and any(
        r["then"]["decision"] == "DECLINE" and r["then"].get("freeze") for r in matched)
    return {"decision": decision, "reason_codes": reasons,
            "matched_rules": [r["id"] for r in matched], "freeze": freeze}


def holds(cond: dict, get_fact) -> bool:
    if "all" in cond:
        return all(holds(c, get_fact) for c in cond["all"])     # empty all -> True
    if "any" in cond:
        return any(holds(c, get_fact) for c in cond["any"])     # empty any -> False
    if "not" in cond:
        return not holds(cond["not"], get_fact)
    return leaf(get_fact(cond.get("fact", "")), cond.get("op"), cond.get("value"))


def _nfc_lower(s: str) -> str:
    return unicodedata.normalize("NFC", s).lower()


def _same(a, b) -> bool:
    """Strict JSON equality: True != 1, 1 == 1.0 (both numbers)."""
    return json_kind(a) == json_kind(b) and a == b


def leaf(v, op: str, value) -> bool:
    if op == "is_missing":
        return v is MISSING or v is None
    if v is MISSING or v is None:
        return False                    # also for neq / not_in (RL §1.4 box)
    if op in ("eq", "neq"):
        if json_kind(v) != json_kind(value):
            return False
        return (v == value) if op == "eq" else (v != value)
    if op in ("gt", "gte", "lt", "lte"):
        if not is_num(v) or not is_num(value):
            return False
        return {"gt": v > value, "gte": v >= value, "lt": v < value, "lte": v <= value}[op]
    if op in ("in", "not_in"):
        if not isinstance(value, list):
            return False
        hit = any(_same(v, e) for e in value)
        return hit if op == "in" else not hit
    if op == "contains_any":
        if not isinstance(v, str) or not isinstance(value, list):
            return False
        hay = _nfc_lower(v)
        return any(isinstance(e, str) and _nfc_lower(e) in hay for e in value)
    return False


def facts_read(compiled: dict) -> list[str]:
    """Every fact name an enabled rule reads, in first-seen order (decision A4: all enabled
    rules, not only those evaluated before a stop)."""
    out: list[str] = []

    def walk(c):
        if "all" in c:
            for x in c["all"]:
                walk(x)
        elif "any" in c:
            for x in c["any"]:
                walk(x)
        elif "not" in c:
            walk(c["not"])
        elif "fact" in c and c["fact"] not in out:
            out.append(c["fact"])

    for r in compiled.get("rules", []):
        walk(r["when"])
    return out
