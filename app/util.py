"""Shared helpers: timestamps on the Dhaka clock, JSON type checks, event-type groups."""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone

DHAKA = timezone(timedelta(hours=6))

TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+06:00$")  # PS §7.2: always +06:00

MONEY_IN = {"SALARY_CREDIT", "REMITTANCE_IN"}
MONEY_OUT = {"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"}
MONEY = MONEY_IN | MONEY_OUT
EVENT_TYPES = {
    "ANALYST_VERDICT", "BENEFICIARY_ADD", "BILL_PAY", "CARD_TXN", "DEVICE_CHANGE", "LOGIN",
    "MFS_CASHOUT", "PASSWORD_RESET", "REMITTANCE_IN", "RULES_UPDATE", "SALARY_CREDIT",
    "SESSION_END", "SESSION_START", "SIM_SWAP", "TRANSFER",
}

PLAIN_ACK = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}


def parse_ts(s: str) -> datetime | None:
    """Strict 'YYYY-MM-DDTHH:MM:SS+06:00'. Returns an aware datetime or None if malformed."""
    if not isinstance(s, str) or not TS_RE.match(s):
        return None
    try:
        return datetime.fromisoformat(s)
    except ValueError:
        return None


def dhaka(dt: datetime) -> datetime:
    return dt.astimezone(DHAKA)


def is_int(x) -> bool:
    """A JSON integer. bool is NOT an int (Python says it is; the spec says it isn't)."""
    return isinstance(x, int) and not isinstance(x, bool)


def is_num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def json_kind(x) -> str:
    """JSON type name, used for strict equality (RL §1.4: booleans are not numbers)."""
    if x is None:
        return "null"
    if isinstance(x, bool):
        return "bool"
    if isinstance(x, (int, float)):
        return "number"
    if isinstance(x, str):
        return "string"
    if isinstance(x, list):
        return "array"
    return "object"


def fingerprint(event: dict) -> str:
    """Payload identity for duplicate / PAYLOAD_MISMATCH checks. received_at is network noise
    (PS §7.2: nothing uses it), so it is excluded. Decision A2 in PLAN.md."""
    return json.dumps({k: v for k, v in event.items() if k != "received_at"},
                      sort_keys=True, ensure_ascii=False, separators=(",", ":"))
