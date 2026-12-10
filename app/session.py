"""
Per-night state (P1). Everything for one session_id lives in one Session object;
sessions share nothing (Isolation). All mutation happens on the single asyncio event
loop, one event at a time per session (see sequencer.py), so there are no data races.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class Account:
    account_id: str
    customer_id: str
    available: int          # PS §10.1: after approved debits, reserved holds and credits
    frozen: bool = False


@dataclass
class Hold:
    seq: int
    account_id: str
    amount: int
    internal_to: str | None  # receiving A- account of an INTERNAL transfer
    open: bool = True


@dataclass
class Session:
    session_id: str
    config: dict
    accounts: dict[str, Account]
    # rules: compiled ruleset (see rules/compiler.py), default-only until compiled
    compiled: dict
    # processed, valid, non-duplicate events in seq order (RL §1.6 "history").
    # Each is the event dict as received plus "_ts" (aware datetime).
    history: list[dict] = field(default_factory=list)
    processed: dict[int, dict] = field(default_factory=dict)       # seq -> event
    decisions: dict[int, str] = field(default_factory=dict)        # seq -> final decision
    holds: dict[int, Hold] = field(default_factory=dict)           # seq -> open/closed hold
    holds_per_hour: dict[str, int] = field(default_factory=dict)   # "YYYY-MM-DDTHH" Dhaka
    confirmed_fraud: set = field(default_factory=set)              # payee account ids

    def available(self, account_id: str) -> int | None:
        a = self.accounts.get(account_id)
        return a.available if a else None

    @property
    def hold_capacity(self) -> int:
        return self.config.get("hold_capacity_per_hour", 0)

    @property
    def gap_timeout_s(self) -> float:
        return self.config.get("gap_timeout_ms", 1500) / 1000.0


def new_session(event: dict) -> Session:
    cfg = event["config"]
    accounts = {a["account_id"]: Account(a["account_id"], a["customer_id"], a["balance"])
                for a in cfg["accounts"]}
    rules = cfg.get("rules") or {}
    default = rules.get("default") or {"decision": "APPROVE", "reason": "NONE"}
    return Session(session_id=event["session_id"], config=cfg, accounts=accounts,
                   compiled={"default": default, "rules": []})


# The registry. One process, one dict (single uvicorn worker!).
SESSIONS: dict[str, Any] = {}   # session_id -> Sequencer (which owns .session)
