"""
Request validation: PS §7 (schema) and §8.4 (error codes). Validation = 7 marks.

validate(raw, sessions) -> (event, None) | (None, (status, code))

Order: JSON -> envelope -> type -> session -> type fields -> accounts.
Each invalid test event has exactly one problem (PS §8.4), so the order only matters for
keeping e.g. an unknown type from being reported as a missing field.
Duplicate / mismatch / stale (409) are NOT decided here; the sequencer does that.
"""
from __future__ import annotations

import json
import re
from datetime import date

from .util import EVENT_TYPES, MONEY, is_int, parse_ts

SEGMENTS = {"STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL"}
AGE_BANDS = {"18-25", "26-35", "36-45", "46-59", "60+"}
RAILS = {"NPSB", "BEFTN", "RTGS", "INTERNAL"}
ENTRY_MODES = {"ONLINE", "POS"}
VERDICTS = {"FRAUD", "LEGIT"}
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class Invalid(Exception):
    def __init__(self, code: str, status: int = 400):
        self.code, self.status = code, status


def _reject_constant(name):
    raise ValueError(name)


# ---------------------------------------------------------------- field checkers
def _get(d: dict, key: str):
    if key not in d or d[key] is None:
        raise Invalid("MISSING_FIELD")
    return d[key]


def s_(d, key):
    v = _get(d, key)
    if not isinstance(v, str):
        raise Invalid("INVALID_FIELD")
    return v


def i_(d, key, lo=None):
    v = _get(d, key)
    if not is_int(v) or (lo is not None and v < lo):
        raise Invalid("INVALID_FIELD")
    return v


def b_(d, key):
    v = _get(d, key)
    if not isinstance(v, bool):
        raise Invalid("INVALID_FIELD")
    return v


def e_(d, key, allowed):
    v = _get(d, key)
    if not isinstance(v, str) or v not in allowed:
        raise Invalid("INVALID_FIELD")
    return v


def ts_(d, key):
    v = _get(d, key)
    if parse_ts(v) is None:
        raise Invalid("INVALID_FIELD")
    return v


def o_(d, key) -> dict:
    v = _get(d, key)
    if not isinstance(v, dict):
        raise Invalid("INVALID_FIELD")
    return v


def a_(d, key) -> list:
    v = _get(d, key)
    if not isinstance(v, list):
        raise Invalid("INVALID_FIELD")
    return v


def opt_str(d, key):
    if key in d and d[key] is not None and not isinstance(d[key], str):
        raise Invalid("INVALID_FIELD")


def customer(ev):
    c = o_(ev, "customer")
    s_(c, "id")
    e_(c, "segment", SEGMENTS)
    e_(c, "age_band", AGE_BANDS)
    i_(c, "account_age_days", 0)
    i_(c, "last_active_days", 0)
    i_(c, "avg_monthly_out", 0)
    s_(c, "home_geo")


def money(ev):
    customer(ev)
    s_(ev, "account_id")
    i_(ev, "amount", 1)              # positive whole Taka


# ---------------------------------------------------------------- per type
def _transfer(ev):
    money(ev)
    e_(ev, "rail", RAILS)
    s_(ev, "device_id")
    s_(ev, "geo")
    cp = o_(ev, "counterparty")
    s_(cp, "account_id")
    s_(cp, "bank")
    s_(cp, "name")
    if "first_seen" not in cp:                     # key required, value may be null
        raise Invalid("MISSING_FIELD")
    fs = cp["first_seen"]
    if fs is not None:
        if not isinstance(fs, str) or not DATE_RE.match(fs):
            raise Invalid("INVALID_FIELD")
        try:
            date.fromisoformat(fs)
        except ValueError:
            raise Invalid("INVALID_FIELD")
    opt_str(ev, "memo")


def _cashout(ev):
    money(ev)
    s_(ev, "agent_id")
    s_(ev, "geo")
    opt_str(ev, "memo")


def _card(ev):
    money(ev)
    s_(ev, "card_id")
    m = o_(ev, "merchant")
    s_(m, "id")
    s_(m, "category")
    s_(m, "country")
    e_(ev, "entry_mode", ENTRY_MODES)


def _bill(ev):
    money(ev)
    s_(ev, "biller_category")


def _salary(ev):
    money(ev)
    s_(ev, "source")


def _remit(ev):
    money(ev)
    s_(ev, "source_country")


def _login(ev):
    customer(ev)
    s_(ev, "device_id")
    s_(ev, "geo")
    b_(ev, "success")


def _device_change(ev):
    customer(ev)
    s_(ev, "old_device_id")
    s_(ev, "new_device_id")


def _reset(ev):
    customer(ev)
    s_(ev, "device_id")
    s_(ev, "method")


def _benef(ev):
    customer(ev)
    b = o_(ev, "beneficiary")
    s_(b, "account_id")
    s_(b, "bank")
    s_(b, "name")


def _verdict(ev):
    i_(ev, "ref_seq", 1)
    e_(ev, "verdict", VERDICTS)


def _rules(ev):
    o_(ev, "rules")      # rulesets are always well-formed (RL §1.1); only presence/type


def _start(ev):
    c = o_(ev, "config")
    ts_(c, "night_start")
    ts_(c, "night_end")
    i_(c, "hold_capacity_per_hour", 0)
    i_(c, "gap_timeout_ms", 0)
    seen: set[str] = set()
    for a in a_(c, "accounts"):
        if not isinstance(a, dict):
            raise Invalid("INVALID_FIELD")
        aid = s_(a, "account_id")
        s_(a, "customer_id")
        i_(a, "balance", 0)                 # an opening balance cannot be negative
        if aid in seen:                     # duplicate id would silently overwrite
            raise Invalid("INVALID_FIELD")
        seen.add(aid)
    o_(c, "rules")


CHECKS = {
    "TRANSFER": _transfer, "MFS_CASHOUT": _cashout, "CARD_TXN": _card, "BILL_PAY": _bill,
    "SALARY_CREDIT": _salary, "REMITTANCE_IN": _remit, "LOGIN": _login,
    "DEVICE_CHANGE": _device_change, "PASSWORD_RESET": _reset, "BENEFICIARY_ADD": _benef,
    "SIM_SWAP": customer, "ANALYST_VERDICT": _verdict, "RULES_UPDATE": _rules,
    "SESSION_START": _start, "SESSION_END": lambda ev: None,
}


# PS §7.3: the fields of each type. PS §7.2: "Fields that are not listed in this document may
# appear on any event. Ignore them." Dropping them here means no fact, feature or fingerprint
# can see them: e.g. an extra "amount" on a LOGIN must not enter f.cust_amt_60m, an extra
# "geo" on a CARD_TXN must not make txn.geo_is_home / event.geo present.
ENVELOPE = {"session_id", "seq", "type", "ts", "received_at"}
TYPE_FIELDS = {
    "ANALYST_VERDICT": {"ref_seq", "verdict"},
    "BENEFICIARY_ADD": {"customer", "beneficiary"},
    "BILL_PAY": {"customer", "account_id", "amount", "biller_category"},
    "CARD_TXN": {"customer", "account_id", "amount", "card_id", "merchant", "entry_mode"},
    "DEVICE_CHANGE": {"customer", "old_device_id", "new_device_id"},
    "LOGIN": {"customer", "device_id", "geo", "success"},
    "MFS_CASHOUT": {"customer", "account_id", "amount", "agent_id", "geo", "memo"},
    "PASSWORD_RESET": {"customer", "device_id", "method"},
    "REMITTANCE_IN": {"customer", "account_id", "amount", "source_country"},
    "RULES_UPDATE": {"rules"},
    "SALARY_CREDIT": {"customer", "account_id", "amount", "source"},
    "SESSION_END": set(),
    "SESSION_START": {"config"},
    "SIM_SWAP": {"customer"},
    "TRANSFER": {"customer", "account_id", "amount", "rail", "device_id", "geo", "counterparty", "memo"},
}


NESTED_FIELDS = {
    "customer": {"id", "segment", "age_band", "account_age_days", "last_active_days",
                 "avg_monthly_out", "home_geo"},
    "counterparty": {"account_id", "bank", "name", "first_seen"},
    "beneficiary": {"account_id", "bank", "name"},
    "merchant": {"id", "category", "country"},
}


def _drop_unlisted(ev: dict) -> None:
    keep = ENVELOPE | TYPE_FIELDS[ev["type"]]
    for k in [k for k in ev if k not in keep]:
        del ev[k]
    for block, allowed in NESTED_FIELDS.items():
        sub = ev.get(block)
        if isinstance(sub, dict):
            for k in [k for k in sub if k not in allowed]:
                del sub[k]


def validate(raw: bytes, sessions: dict):
    try:
        try:
            ev = json.loads(raw, parse_constant=_reject_constant)
        except (ValueError, UnicodeDecodeError):
            raise Invalid("MALFORMED_JSON")
        if not isinstance(ev, dict):
            raise Invalid("MALFORMED_JSON")

        s_(ev, "session_id")
        i_(ev, "seq", 1)
        typ = s_(ev, "type")
        ts_(ev, "ts")
        ts_(ev, "received_at")
        if typ not in EVENT_TYPES:
            raise Invalid("UNKNOWN_TYPE")
        if typ != "SESSION_START" and ev["session_id"] not in sessions:
            raise Invalid("UNKNOWN_SESSION")

        CHECKS[typ](ev)

        if typ in MONEY:
            accounts = sessions[ev["session_id"]].session.accounts
            if ev["account_id"] not in accounts:
                raise Invalid("UNKNOWN_ACCOUNT")
            if typ == "TRANSFER" and ev["rail"] == "INTERNAL" \
                    and ev["counterparty"]["account_id"] not in accounts:
                raise Invalid("UNKNOWN_ACCOUNT")
        _drop_unlisted(ev)
        return ev, None
    except Invalid as e:
        return None, (e.status, e.code)
