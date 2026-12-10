"""
Facts engine: every built-in fact and feature of RL §2. Facts & features = 18 marks.

Interface:  get_fact(name, event, session) -> value | MISSING   (never raises)
            KNOWN = every keyword the table defines (anything else reads as MISSING)

Features are one line each in FEATURES below, so each can be checked against the PDF
row by row. Generic semantics (RL §1.6):
  * history = valid, non-duplicate events already processed, in seq order, any decision
  * a past event counts only if it has the SAME value at the feature's key; if the CURRENT
    event has no value at the key, the feature is MISSING; past events lacking it never count
  * window W: past ts in [t - W min, t], both ends included
  * "current event also counts if it qualifies": include_current=True
  * "mins since": whole minutes, rounded down, from the LATEST earlier matching event
  * "last X": X of the latest earlier matching event; MISSING if that event has no X
    (do NOT look further back)
"""
from __future__ import annotations

from datetime import date, timedelta
import logging
from typing import Any, Callable

from .util import MONEY_OUT, dhaka, is_int, json_kind

log = logging.getLogger("facts")


class _Missing:
    def __repr__(self):
        return "MISSING"


MISSING = _Missing()

OUT4 = ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY")

KEYS = {
    "account": "account_id",
    "customer": "customer.id",
    "card": "card_id",
    "device": "device_id",
    "payee": "counterparty.account_id",
}


def path(ev: dict, p: str):
    """Dotted lookup. Absent or null -> MISSING. ("" is present.)"""
    cur: Any = ev
    for part in p.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return MISSING
        cur = cur[part]
    return MISSING if cur is None else cur


def _amount(e):
    a = path(e, "amount")
    return a if is_int(a) else MISSING


def _fails(e):
    return path(e, "success") is False


# name: (kind, types, key, filter, window_min, include_current, field)
#   kind: count | sum | max | distinct | last | since
#   count/sum/distinct -> 0 if none; max/last/since -> MISSING if none
FEATURES: dict[str, tuple] = {
    "f.agents_90m":      ("distinct", ("MFS_CASHOUT",), "account", None, 90, True, "agent_id"),
    "f.bills_20m":       ("count", ("BILL_PAY",), "account", None, 20, False, None),
    "f.card_30m":        ("count", ("CARD_TXN",), "card", None, 30, False, None),
    "f.card_cnt_5m":     ("count", ("CARD_TXN",), "card", None, 5, False, None),
    "f.card_count_10m":  ("count", ("CARD_TXN",), "card", None, 10, False, None),
    "f.card_max_120m":   ("max", ("CARD_TXN",), "card", None, 120, True, "amount"),
    "f.card_max_30m":    ("max", ("CARD_TXN",), "card", None, 30, False, "amount"),
    "f.card_txn_15m":    ("count", ("CARD_TXN",), "card", None, 15, False, None),
    "f.cash_count_60m":  ("count", ("MFS_CASHOUT",), "customer", None, 60, False, None),
    "f.cash_max_45m":    ("max", ("MFS_CASHOUT",), "account", None, 45, False, "amount"),
    "f.cashouts_10m":    ("count", ("MFS_CASHOUT",), "account", None, 10, False, None),
    "f.cp_senders_30m":  ("distinct", ("TRANSFER",), "payee", None, 30, True, "account_id"),
    "f.cust_amt_60m":    ("sum", ("TRANSFER", "LOGIN"), "customer", None, 60, False, "amount"),
    "f.dev_big_60m":     ("count", ("TRANSFER", "MFS_CASHOUT"), "device",
                          lambda e: is_int(path(e, "amount")) and e["amount"] >= 10000, 60, False, None),
    "f.dev_fail_30m":    ("count", ("LOGIN",), "device", _fails, 30, False, None),
    "f.dev_people_60m":  ("distinct", ("LOGIN", "TRANSFER"), "device", None, 60, False, "customer.id"),
    "f.devices_60m":     ("distinct", ("LOGIN",), "customer", None, 60, False, "device_id"),
    "f.failed_25m":      ("count", ("LOGIN",), "customer", _fails, 25, False, None),
    "f.last_memo":       ("last", ("TRANSFER",), "account", None, None, False, "memo"),
    "f.last_out_memo":   ("last", ("TRANSFER", "MFS_CASHOUT"), "account", None, None, False, "memo"),
    "f.last_reset_method": ("last", ("PASSWORD_RESET",), "customer", None, None, False, "method"),
    "f.mins_since_device_change": ("since", ("DEVICE_CHANGE",), "customer", None, None, False, None),
    "f.mins_since_fail": ("since", ("LOGIN",), "customer", _fails, None, False, None),
    "f.mins_since_login": ("since", ("LOGIN",), "customer",
                           lambda e: path(e, "success") is True, None, False, None),
    "f.mins_since_out":  ("since", OUT4, "account", None, None, False, None),
    "f.mins_since_reset": ("since", ("PASSWORD_RESET",), "customer", None, None, False, None),
    "f.mins_since_sim_swap": ("since", ("SIM_SWAP",), "customer", None, None, False, None),
    "f.new_device":      ("last", ("DEVICE_CHANGE",), "customer", None, None, False, "new_device_id"),
    "f.out_cnt_60m":     ("count", OUT4, "account", None, 60, False, None),
    "f.out_new_sum_90m": ("sum", ("TRANSFER",), "account",
                          lambda e: path(e, "counterparty.first_seen") is MISSING, 90, False, "amount"),
    "f.out_sum_30m_inc": ("sum", OUT4, "account", None, 30, True, "amount"),
    "f.payers_60m":      ("distinct", ("TRANSFER",), "payee", None, 60, False, "account_id"),
    "f.senders_15m":     ("distinct", ("TRANSFER",), "payee", None, 15, True, "account_id"),
    "f.senders_to_cp_60m": ("distinct", ("TRANSFER",), "payee", None, 60, True, "account_id"),
    "f.small_card_10m":  ("count", ("CARD_TXN",), "card",
                          lambda e: is_int(path(e, "amount")) and e["amount"] <= 100, 10, False, None),
    "f.tr_max_60m":      ("max", ("TRANSFER",), "account", None, 60, False, "amount"),
}
for _n in (20, 30, 45, 60):
    FEATURES[f"f.failed_logins_{_n}m"] = ("count", ("LOGIN",), "customer", _fails, _n, False, None)
for _n in (10, 15, 20, 25, 30):
    FEATURES[f"f.out_count_{_n}m"] = ("count", OUT4, "account", None, _n, False, None)
for _n in (15, 30, 60, 90):
    FEATURES[f"f.out_sum_{_n}m"] = ("sum", OUT4, "account", None, _n, False, "amount")

EVENT_FIELDS = {
    "event.type", "event.amount", "event.account_id", "event.customer.id",
    "event.customer.segment", "event.customer.age_band", "event.customer.account_age_days",
    "event.customer.last_active_days", "event.customer.avg_monthly_out",
    "event.customer.home_geo", "event.geo", "event.device_id", "event.rail", "event.memo",
    "event.counterparty.account_id", "event.counterparty.bank", "event.counterparty.name",
    "event.counterparty.first_seen", "event.agent_id", "event.card_id", "event.merchant.id",
    "event.merchant.category", "event.merchant.country", "event.entry_mode",
    "event.biller_category", "event.source", "event.source_country", "event.success",
    "event.old_device_id", "event.new_device_id", "event.method",
    "event.beneficiary.account_id", "event.beneficiary.bank", "event.beneficiary.name",
    "event.ref_seq", "event.verdict",
}

BUILTINS = {
    "account.balance", "txn.hour", "txn.geo_is_home", "txn.amount_pct_of_monthly_avg",
    "counterparty.is_new", "counterparty.first_seen_days", "counterparty.confirmed_fraud",
    "counterparty.mins_since_beneficiary_add",
}

KNOWN = set(FEATURES) | EVENT_FIELDS | BUILTINS


# --------------------------------------------------------------------------- entry
def get_fact(name: str, ev: dict, s) -> Any:
    try:
        if name in EVENT_FIELDS:
            return path(ev, name[len("event."):])
        if name in BUILTINS:
            return _builtin(name, ev, s)
        if name in FEATURES:
            return _feature(FEATURES[name], ev, s)
    except Exception:  # a bad fact must never crash the night
        log.exception("fact %s failed on %s", name, ev.get("type"))
        return MISSING
    return MISSING     # RL §1.6 item 5: undefined -> missing


def _mins(later, earlier) -> int:
    return (later - earlier) // timedelta(minutes=1)      # exact integer math, floor


def _builtin(name: str, ev: dict, s) -> Any:
    t = ev["type"]
    if name == "account.balance":
        if t not in MONEY_OUT:
            return MISSING
        bal = s.available(ev["account_id"])
        return MISSING if bal is None else bal
    if name == "txn.hour":
        return dhaka(ev["_ts"]).hour if t in MONEY_OUT else MISSING
    if name == "txn.geo_is_home":
        # only TRANSFER / MFS_CASHOUT carry geo (PS §7); an unlisted extra "geo" on another
        # type must be ignored (PS §7.2)
        home = path(ev, "customer.home_geo")
        if t not in ("TRANSFER", "MFS_CASHOUT") or path(ev, "geo") is MISSING or home is MISSING:
            return MISSING
        return ev["geo"] == home
    if name == "txn.amount_pct_of_monthly_avg":
        if t not in MONEY_OUT:
            return MISSING
        avg = path(ev, "customer.avg_monthly_out")
        avg = avg if is_int(avg) else 0
        return ev["amount"] * 100 // max(1, avg)
    if t != "TRANSFER":
        return MISSING                    # all counterparty.* facts are TRANSFER only
    cp = ev["counterparty"]
    if name == "counterparty.is_new":
        return cp.get("first_seen") is None
    if name == "counterparty.first_seen_days":
        fs = cp.get("first_seen")
        if fs is None:
            return MISSING
        return (dhaka(ev["_ts"]).date() - date.fromisoformat(fs)).days
    if name == "counterparty.confirmed_fraud":
        return cp.get("account_id") in s.confirmed_fraud
    if name == "counterparty.mins_since_beneficiary_add":
        cust, payee = path(ev, "customer.id"), cp.get("account_id")
        if cust is MISSING or payee is None:
            return MISSING
        for e in reversed(s.history):
            if (e["type"] == "BENEFICIARY_ADD" and path(e, "customer.id") == cust
                    and path(e, "beneficiary.account_id") == payee):
                return _mins(ev["_ts"], e["_ts"])
        return MISSING
    return MISSING


def _feature(spec: tuple, ev: dict, s) -> Any:
    kind, types, key, filt, window, include_current, field = spec
    kpath = KEYS[key]
    kval = path(ev, kpath)
    if kval is MISSING:
        return MISSING
    t = ev["_ts"]

    def qualifies(e) -> bool:
        if e["type"] not in types:
            return False
        kv = path(e, kpath)
        if kv is MISSING or json_kind(kv) != json_kind(kval) or kv != kval:
            return False
        return filt is None or filt(e)

    if kind in ("last", "since"):
        for e in reversed(s.history):
            if qualifies(e):
                if kind == "since":
                    return _mins(t, e["_ts"])
                return path(e, field)        # MISSING if that latest event lacks it
        return MISSING

    lo = t - timedelta(minutes=window)
    pool = [e for e in s.history if lo <= e["_ts"] <= t and qualifies(e)]
    if include_current and qualifies(ev):
        pool.append(ev)

    if kind == "count":
        return len(pool)
    if kind == "sum":
        return sum(a for a in (_amount(e) for e in pool) if a is not MISSING)
    if kind == "max":
        vals = [a for a in (_amount(e) for e in pool) if a is not MISSING]
        return max(vals) if vals else MISSING
    if kind == "distinct":
        vals = {(json_kind(v), v) for v in (path(e, field) for e in pool) if v is not MISSING}
        return len(vals)
    return MISSING
