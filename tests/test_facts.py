"""Unit tests for app/facts.py covering all 93 keywords of Rule Language §2 (zero LLM calls)."""
from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.facts import BUILTINS, EVENT_FIELDS, FEATURES, KNOWN, MISSING, get_fact
from app.session import Account, Session
from app.util import parse_ts

BASE = datetime.fromisoformat("2026-12-10T22:00:00+06:00")


def make_session(accounts=None, confirmed_fraud=None) -> Session:
    accts = accounts or {"A-1": 100_000, "A-2": 50_000}
    acc_objs = {
        aid: Account(aid, f"C-{aid.split('-')[1]}", bal)
        for aid, bal in accts.items()
    }
    return Session(
        session_id="S-TEST",
        config={},
        accounts=acc_objs,
        compiled={"default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []},
        confirmed_fraud=set(confirmed_fraud or ()),
    )


def ts_at(dt: datetime) -> dict:
    return {"_ts": dt, "ts": dt.isoformat()}


def ev(
    typ: str,
    dt: datetime | None = None,
    *,
    cust_id="C-1",
    account_id="A-1",
    amount=1000,
    payee="X-1",
    first_seen=None,
    card_id="CARD-1",
    device_id="D-1",
    agent_id="AG-1",
    geo="Dhaka",
    home_geo="Rajshahi",
    avg_monthly_out=30_000,
    success=True,
    memo="rent",
    method="SMS_OTP",
    new_device_id="D-2",
    old_device_id="D-1",
    beneficiary_id="X-1",
    **extra,
) -> dict:
    dt = dt or BASE
    base = {
        "session_id": "S-TEST",
        "seq": 1,
        "type": typ,
        "ts": dt.isoformat(),
        "received_at": dt.isoformat(),
        "_ts": dt,
        "customer": {
            "id": cust_id,
            "segment": "SALARIED",
            "age_band": "26-35",
            "account_age_days": 400,
            "last_active_days": 3,
            "avg_monthly_out": avg_monthly_out,
            "home_geo": home_geo,
        },
    }
    if typ in ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY", "SALARY_CREDIT", "REMITTANCE_IN"):
        base["account_id"] = account_id
        base["amount"] = amount
    if typ == "TRANSFER":
        base["rail"] = "NPSB"
        base["device_id"] = device_id
        base["geo"] = geo
        base["counterparty"] = {
            "account_id": payee,
            "bank": "Bank B",
            "name": "Payee",
            "first_seen": first_seen,
        }
        if memo is not None:
            base["memo"] = memo
    elif typ == "MFS_CASHOUT":
        base["agent_id"] = agent_id
        base["geo"] = geo
        if memo is not None:
            base["memo"] = memo
        if "device_id" in extra:
            base["device_id"] = extra.pop("device_id")
    elif typ == "CARD_TXN":
        base["card_id"] = card_id
        base["merchant"] = {"id": "M-1", "category": "GROCERY", "country": "BD"}
        base["entry_mode"] = "POS"
    elif typ == "BILL_PAY":
        base["biller_category"] = "ELECTRICITY"
    elif typ == "SALARY_CREDIT":
        base["source"] = "ACME"
    elif typ == "REMITTANCE_IN":
        base["source_country"] = "MY"
    elif typ == "LOGIN":
        base["device_id"] = device_id
        base["geo"] = geo
        base["success"] = success
    elif typ == "DEVICE_CHANGE":
        base["old_device_id"] = old_device_id
        base["new_device_id"] = new_device_id
    elif typ == "PASSWORD_RESET":
        base["device_id"] = device_id
        base["method"] = method
    elif typ == "BENEFICIARY_ADD":
        base["beneficiary"] = {"account_id": beneficiary_id, "bank": "Bank B", "name": "Ben"}
    elif typ == "ANALYST_VERDICT":
        base.pop("customer")
        base["ref_seq"] = 2
        base["verdict"] = "FRAUD"
    elif typ in ("SESSION_START", "SESSION_END", "RULES_UPDATE"):
        base.pop("customer")
    base.update(extra)
    return base


# --------------------------------------------------------------------------- inventory & unknowns
def test_keyword_inventory_exact():
    assert len(FEATURES) == 49
    assert len(BUILTINS) == 8
    assert len(EVENT_FIELDS) == 36
    assert KNOWN == set(FEATURES) | BUILTINS | EVENT_FIELDS
    assert len(KNOWN) == 93


@pytest.mark.parametrize(
    "unknown_name",
    [
        "risk.score",
        "undefined.risk_score",
        "f.failed_logins_50m",
        "f.out_count_60m",
        "f.out_sum_10m",
        "event.received_at",
        "event.ts",
        "event.seq",
        "event.session_id",
        "event.extra",
        "customer.id",
    ],
)
def test_unknown_keywords_return_missing(unknown_name):
    s = make_session()
    cur = ev("TRANSFER", extra="abc", received_at=BASE.isoformat())
    assert get_fact(unknown_name, cur, s) is MISSING


# --------------------------------------------------------------------------- 36 event fields
def test_all_36_event_fields():
    s = make_session()
    # Combine fields onto synthetic event dicts to test every EVENT_FIELDS path
    t_ev = ev("TRANSFER", memo="")
    assert get_fact("event.type", t_ev, s) == "TRANSFER"
    assert get_fact("event.amount", t_ev, s) == 1000
    assert get_fact("event.account_id", t_ev, s) == "A-1"
    assert get_fact("event.customer.id", t_ev, s) == "C-1"
    assert get_fact("event.customer.segment", t_ev, s) == "SALARIED"
    assert get_fact("event.customer.age_band", t_ev, s) == "26-35"
    assert get_fact("event.customer.account_age_days", t_ev, s) == 400
    assert get_fact("event.customer.last_active_days", t_ev, s) == 3
    assert get_fact("event.customer.avg_monthly_out", t_ev, s) == 30_000
    assert get_fact("event.customer.home_geo", t_ev, s) == "Rajshahi"
    assert get_fact("event.geo", t_ev, s) == "Dhaka"
    assert get_fact("event.device_id", t_ev, s) == "D-1"
    assert get_fact("event.rail", t_ev, s) == "NPSB"
    assert get_fact("event.memo", t_ev, s) == ""  # empty string is present
    assert get_fact("event.counterparty.account_id", t_ev, s) == "X-1"
    assert get_fact("event.counterparty.bank", t_ev, s) == "Bank B"
    assert get_fact("event.counterparty.name", t_ev, s) == "Payee"
    assert get_fact("event.counterparty.first_seen", t_ev, s) is MISSING  # null -> MISSING

    c_ev = ev("CARD_TXN")
    assert get_fact("event.card_id", c_ev, s) == "CARD-1"
    assert get_fact("event.merchant.id", c_ev, s) == "M-1"
    assert get_fact("event.merchant.category", c_ev, s) == "GROCERY"
    assert get_fact("event.merchant.country", c_ev, s) == "BD"
    assert get_fact("event.entry_mode", c_ev, s) == "POS"
    assert get_fact("event.memo", c_ev, s) is MISSING  # absent -> MISSING

    assert get_fact("event.agent_id", ev("MFS_CASHOUT"), s) == "AG-1"
    assert get_fact("event.biller_category", ev("BILL_PAY"), s) == "ELECTRICITY"
    assert get_fact("event.source", ev("SALARY_CREDIT"), s) == "ACME"
    assert get_fact("event.source_country", ev("REMITTANCE_IN"), s) == "MY"
    assert get_fact("event.success", ev("LOGIN", success=False), s) is False
    dc = ev("DEVICE_CHANGE")
    assert get_fact("event.old_device_id", dc, s) == "D-1"
    assert get_fact("event.new_device_id", dc, s) == "D-2"
    assert get_fact("event.method", ev("PASSWORD_RESET"), s) == "SMS_OTP"
    ba = ev("BENEFICIARY_ADD")
    assert get_fact("event.beneficiary.account_id", ba, s) == "X-1"
    assert get_fact("event.beneficiary.bank", ba, s) == "Bank B"
    assert get_fact("event.beneficiary.name", ba, s) == "Ben"
    av = ev("ANALYST_VERDICT")
    assert get_fact("event.ref_seq", av, s) == 2
    assert get_fact("event.verdict", av, s) == "FRAUD"


# --------------------------------------------------------------------------- 8 built-in facts
def test_builtin_account_balance():
    s = make_session({"A-1": 42_500})
    for t in ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"):
        assert get_fact("account.balance", ev(t), s) == 42_500
    for t in ("SALARY_CREDIT", "REMITTANCE_IN", "LOGIN"):
        assert get_fact("account.balance", ev(t), s) is MISSING


def test_builtin_txn_hour_dhaka():
    s = make_session()
    # 18:30 UTC is 00:30 next day in Dhaka (UTC+06:00)
    utc_dt = datetime.fromisoformat("2026-12-10T18:30:00+00:00")  # non-+06:00 offsets are rejected by validation; test the conversion directly
    assert get_fact("txn.hour", ev("CARD_TXN", utc_dt), s) == 0
    dhaka_dt = parse_ts("2026-12-10T23:59:59+06:00")
    assert get_fact("txn.hour", ev("BILL_PAY", dhaka_dt), s) == 23
    assert get_fact("txn.hour", ev("SALARY_CREDIT", dhaka_dt), s) is MISSING
    assert get_fact("txn.hour", ev("LOGIN", dhaka_dt), s) is MISSING


def test_builtin_txn_geo_is_home():
    s = make_session()
    assert get_fact("txn.geo_is_home", ev("TRANSFER", geo="Rajshahi", home_geo="Rajshahi"), s) is True
    assert get_fact("txn.geo_is_home", ev("TRANSFER", geo="rajshahi", home_geo="Rajshahi"), s) is False
    assert get_fact("txn.geo_is_home", ev("MFS_CASHOUT", geo="Dhaka", home_geo="Rajshahi"), s) is False
    assert get_fact("txn.geo_is_home", ev("CARD_TXN"), s) is MISSING
    assert get_fact("txn.geo_is_home", ev("BILL_PAY"), s) is MISSING
    # Unlisted extra geo field on CARD_TXN / BILL_PAY must still be MISSING
    assert get_fact("txn.geo_is_home", ev("CARD_TXN", geo="Rajshahi"), s) is MISSING
    assert get_fact("txn.geo_is_home", ev("BILL_PAY", geo="Rajshahi"), s) is MISSING
    assert get_fact("txn.geo_is_home", ev("LOGIN", geo="Rajshahi"), s) is MISSING


def test_builtin_amount_pct_of_monthly_avg():
    s = make_session()
    assert get_fact("txn.amount_pct_of_monthly_avg", ev("TRANSFER", amount=4000, avg_monthly_out=30_000), s) == 13
    assert get_fact("txn.amount_pct_of_monthly_avg", ev("CARD_TXN", amount=500, avg_monthly_out=0), s) == 50_000
    huge = 10**13
    assert get_fact("txn.amount_pct_of_monthly_avg", ev("BILL_PAY", amount=huge, avg_monthly_out=100), s) == huge
    assert get_fact("txn.amount_pct_of_monthly_avg", ev("SALARY_CREDIT", amount=1000, avg_monthly_out=100), s) is MISSING


def test_builtin_counterparty_facts():
    s = make_session(confirmed_fraud={"X-BAD"})
    # Non-transfer -> all counterparty.* MISSING
    for f in (
        "counterparty.is_new",
        "counterparty.first_seen_days",
        "counterparty.confirmed_fraud",
        "counterparty.mins_since_beneficiary_add",
    ):
        assert get_fact(f, ev("MFS_CASHOUT"), s) is MISSING
        assert get_fact(f, ev("CARD_TXN"), s) is MISSING

    t_new = ev("TRANSFER", payee="X-BAD", first_seen=None)
    assert get_fact("counterparty.is_new", t_new, s) is True
    assert get_fact("counterparty.first_seen_days", t_new, s) is MISSING
    assert get_fact("counterparty.confirmed_fraud", t_new, s) is True

    # 18:30+00:00 on 2026-12-10 is 2026-12-11 in Dhaka -> 10 days after 2026-12-01
    utc_dt = datetime.fromisoformat("2026-12-10T18:30:00+00:00")  # non-+06:00 offsets are rejected by validation; test the conversion directly
    t_old = ev("TRANSFER", utc_dt, payee="X-GOOD", first_seen="2026-12-01")
    assert get_fact("counterparty.is_new", t_old, s) is False
    assert get_fact("counterparty.first_seen_days", t_old, s) == 10
    assert get_fact("counterparty.confirmed_fraud", t_old, s) is False

    # Same Dhaka date -> 0 days
    t_same = ev("TRANSFER", parse_ts("2026-12-10T23:59:00+06:00"), first_seen="2026-12-10")
    assert get_fact("counterparty.first_seen_days", t_same, s) == 0


def test_builtin_mins_since_beneficiary_add():
    s = make_session()
    s.history = [
        ev("BENEFICIARY_ADD", BASE - timedelta(minutes=20), cust_id="C-1", beneficiary_id="X-1"),
        ev("BENEFICIARY_ADD", BASE - timedelta(minutes=10), cust_id="C-2", beneficiary_id="X-1"),  # wrong cust
        ev("BENEFICIARY_ADD", BASE - timedelta(minutes=8), cust_id="C-1", beneficiary_id="X-2"),   # wrong payee
        ev("BENEFICIARY_ADD", BASE - timedelta(seconds=119), cust_id="C-1", beneficiary_id="X-1"),  # latest: 1m 59s -> 1
    ]
    assert get_fact("counterparty.mins_since_beneficiary_add", ev("TRANSFER", BASE, cust_id="C-1", payee="X-1"), s) == 1
    assert get_fact("counterparty.mins_since_beneficiary_add", ev("TRANSFER", BASE, cust_id="C-1", payee="X-NONE"), s) is MISSING


# --------------------------------------------------------------------------- All 49 features parametrized
# Independent specification table for all 49 features:
# (name, window_min_or_None, include_current, kind, empty_val,
#  match_event_fn, wrong_key_event_fn, current_event_fn, alt_current_lacks_key_fn)
def _feat_specs():
    W = lambda m: BASE - timedelta(minutes=m)
    specs = []

    def add(name, win, inc, kind, empty, mk_match, mk_wrong_key, mk_cur, mk_no_key):
        specs.append((name, win, inc, kind, empty, mk_match, mk_wrong_key, mk_cur, mk_no_key))

    # Outgoing 4 counts (account_id)
    for n in (10, 15, 20, 25, 30):
        add(
            f"f.out_count_{n}m", n, False, "count", 0,
            lambda dt, a=100: ev("CARD_TXN", dt, account_id="A-1", amount=a),
            lambda dt: ev("TRANSFER", dt, account_id="A-2", amount=100),
            lambda: ev("TRANSFER", BASE, account_id="A-1", amount=500),
            lambda: ev("LOGIN", BASE, account_id=None),
        )
    add(
        "f.out_cnt_60m", 60, False, "count", 0,
        lambda dt, a=100: ev("BILL_PAY", dt, account_id="A-1", amount=a),
        lambda dt: ev("BILL_PAY", dt, account_id="A-2", amount=100),
        lambda: ev("TRANSFER", BASE, account_id="A-1", amount=500),
        lambda: ev("LOGIN", BASE),
    )

    # Outgoing sums (account_id)
    for n in (15, 30, 60, 90):
        add(
            f"f.out_sum_{n}m", n, False, "sum", 0,
            lambda dt, a=250: ev("MFS_CASHOUT", dt, account_id="A-1", amount=a),
            lambda dt: ev("MFS_CASHOUT", dt, account_id="A-2", amount=250),
            lambda: ev("TRANSFER", BASE, account_id="A-1", amount=500),
            lambda: ev("LOGIN", BASE),
        )
    add(
        "f.out_sum_30m_inc", 30, True, "sum", 0,
        lambda dt, a=250: ev("BILL_PAY", dt, account_id="A-1", amount=a),
        lambda dt: ev("BILL_PAY", dt, account_id="A-2", amount=250),
        lambda: ev("TRANSFER", BASE, account_id="A-1", amount=500),
        lambda: ev("LOGIN", BASE),
    )
    add(
        "f.out_new_sum_90m", 90, False, "sum", 0,
        lambda dt, a=300: ev("TRANSFER", dt, account_id="A-1", amount=a, first_seen=None),
        lambda dt: ev("TRANSFER", dt, account_id="A-2", amount=300, first_seen=None),
        lambda: ev("TRANSFER", BASE, account_id="A-1", amount=500, first_seen=None),
        lambda: ev("LOGIN", BASE),
    )

    # Bills, cashouts, MFS
    add(
        "f.bills_20m", 20, False, "count", 0,
        lambda dt, a=100: ev("BILL_PAY", dt, account_id="A-1", amount=a),
        lambda dt: ev("BILL_PAY", dt, account_id="A-2", amount=100),
        lambda: ev("BILL_PAY", BASE, account_id="A-1", amount=500),
        lambda: ev("LOGIN", BASE),
    )
    add(
        "f.cashouts_10m", 10, False, "count", 0,
        lambda dt, a=100: ev("MFS_CASHOUT", dt, account_id="A-1", amount=a),
        lambda dt: ev("MFS_CASHOUT", dt, account_id="A-2", amount=100),
        lambda: ev("MFS_CASHOUT", BASE, account_id="A-1", amount=500),
        lambda: ev("LOGIN", BASE),
    )
    add(
        "f.cash_count_60m", 60, False, "count", 0,
        lambda dt, a=100: ev("MFS_CASHOUT", dt, cust_id="C-1", account_id="A-9", amount=a),
        lambda dt: ev("MFS_CASHOUT", dt, cust_id="C-2", account_id="A-1", amount=100),
        lambda: ev("MFS_CASHOUT", BASE, cust_id="C-1", account_id="A-1", amount=500),
        lambda: ev("SESSION_END", BASE),
    )
    add(
        "f.cash_max_45m", 45, False, "max", MISSING,
        lambda dt, a=700: ev("MFS_CASHOUT", dt, account_id="A-1", amount=a),
        lambda dt: ev("MFS_CASHOUT", dt, account_id="A-2", amount=9999),
        lambda: ev("MFS_CASHOUT", BASE, account_id="A-1", amount=1200),
        lambda: ev("LOGIN", BASE),
    )
    add(
        "f.agents_90m", 90, True, "distinct", 0,
        lambda dt, ag="AG-1": ev("MFS_CASHOUT", dt, account_id="A-1", agent_id=ag),
        lambda dt: ev("MFS_CASHOUT", dt, account_id="A-2", agent_id="AG-OTHER"),
        lambda: ev("MFS_CASHOUT", BASE, account_id="A-1", agent_id="AG-CUR"),
        lambda: ev("LOGIN", BASE),
    )

    # Card features (card_id)
    for cname, win in (("f.card_cnt_5m", 5), ("f.card_count_10m", 10), ("f.card_txn_15m", 15), ("f.card_30m", 30)):
        add(
            cname, win, False, "count", 0,
            lambda dt, a=200: ev("CARD_TXN", dt, card_id="CARD-1", amount=a),
            lambda dt: ev("CARD_TXN", dt, card_id="CARD-2", amount=200),
            lambda: ev("CARD_TXN", BASE, card_id="CARD-1", amount=500),
            lambda: ev("TRANSFER", BASE),
        )
    add(
        "f.small_card_10m", 10, False, "count", 0,
        lambda dt, a=100: ev("CARD_TXN", dt, card_id="CARD-1", amount=a),
        lambda dt: ev("CARD_TXN", dt, card_id="CARD-2", amount=50),
        lambda: ev("CARD_TXN", BASE, card_id="CARD-1", amount=50),
        lambda: ev("TRANSFER", BASE),
    )
    add(
        "f.card_max_30m", 30, False, "max", MISSING,
        lambda dt, a=800: ev("CARD_TXN", dt, card_id="CARD-1", amount=a),
        lambda dt: ev("CARD_TXN", dt, card_id="CARD-2", amount=9999),
        lambda: ev("CARD_TXN", BASE, card_id="CARD-1", amount=2000),
        lambda: ev("TRANSFER", BASE),
    )
    add(
        "f.card_max_120m", 120, True, "max", MISSING,
        lambda dt, a=800: ev("CARD_TXN", dt, card_id="CARD-1", amount=a),
        lambda dt: ev("CARD_TXN", dt, card_id="CARD-2", amount=9999),
        lambda: ev("CARD_TXN", BASE, card_id="CARD-1", amount=2000),
        lambda: ev("TRANSFER", BASE),
    )

    # Transfer max
    add(
        "f.tr_max_60m", 60, False, "max", MISSING,
        lambda dt, a=650: ev("TRANSFER", dt, account_id="A-1", amount=a),
        lambda dt: ev("TRANSFER", dt, account_id="A-2", amount=9999),
        lambda: ev("TRANSFER", BASE, account_id="A-1", amount=2000),
        lambda: ev("LOGIN", BASE),
    )

    # Payee-keyed (counterparty.account_id)
    add(
        "f.payers_60m", 60, False, "distinct", 0,
        lambda dt, acc="A-9": ev("TRANSFER", dt, account_id=acc, payee="X-1"),
        lambda dt: ev("TRANSFER", dt, account_id="A-8", payee="X-2"),
        lambda: ev("TRANSFER", BASE, account_id="A-1", payee="X-1"),
        lambda: ev("BILL_PAY", BASE),
    )
    for pname, win in (("f.senders_15m", 15), ("f.cp_senders_30m", 30), ("f.senders_to_cp_60m", 60)):
        add(
            pname, win, True, "distinct", 0,
            lambda dt, acc="A-9": ev("TRANSFER", dt, account_id=acc, payee="X-1"),
            lambda dt: ev("TRANSFER", dt, account_id="A-8", payee="X-2"),
            lambda: ev("TRANSFER", BASE, account_id="A-1", payee="X-1"),
            lambda: ev("CARD_TXN", BASE),
        )

    # Customer logins & customer amount
    for lname, win in (
        ("f.failed_25m", 25),
        ("f.failed_logins_20m", 20),
        ("f.failed_logins_30m", 30),
        ("f.failed_logins_45m", 45),
        ("f.failed_logins_60m", 60),
    ):
        add(
            lname, win, False, "count", 0,
            lambda dt: ev("LOGIN", dt, cust_id="C-1", success=False),
            lambda dt: ev("LOGIN", dt, cust_id="C-2", success=False),
            lambda: ev("LOGIN", BASE, cust_id="C-1", success=False),
            lambda: ev("SESSION_END", BASE),
        )
    add(
        "f.devices_60m", 60, False, "distinct", 0,
        lambda dt, d="D-9": ev("LOGIN", dt, cust_id="C-1", device_id=d),
        lambda dt: ev("LOGIN", dt, cust_id="C-2", device_id="D-8"),
        lambda: ev("LOGIN", BASE, cust_id="C-1", device_id="D-1"),
        lambda: ev("SESSION_END", BASE),
    )
    add(
        "f.cust_amt_60m", 60, False, "sum", 0,
        lambda dt, a=400: ev("TRANSFER", dt, cust_id="C-1", amount=a),
        lambda dt: ev("TRANSFER", dt, cust_id="C-2", amount=999),
        lambda: ev("TRANSFER", BASE, cust_id="C-1", amount=500),
        lambda: ev("SESSION_END", BASE),
    )

    # Device-keyed
    add(
        "f.dev_fail_30m", 30, False, "count", 0,
        lambda dt: ev("LOGIN", dt, device_id="D-1", success=False),
        lambda dt: ev("LOGIN", dt, device_id="D-2", success=False),
        lambda: ev("LOGIN", BASE, device_id="D-1", success=False),
        lambda: ev("MFS_CASHOUT", BASE),
    )
    add(
        "f.dev_big_60m", 60, False, "count", 0,
        lambda dt: ev("TRANSFER", dt, device_id="D-1", amount=10_000),
        lambda dt: ev("TRANSFER", dt, device_id="D-2", amount=10_000),
        lambda: ev("TRANSFER", BASE, device_id="D-1", amount=20_000),
        lambda: ev("BILL_PAY", BASE),
    )
    add(
        "f.dev_people_60m", 60, False, "distinct", 0,
        lambda dt, cid="C-9": ev("LOGIN", dt, device_id="D-1", cust_id=cid),
        lambda dt: ev("LOGIN", dt, device_id="D-2", cust_id="C-8"),
        lambda: ev("TRANSFER", BASE, device_id="D-1", cust_id="C-1"),
        lambda: ev("MFS_CASHOUT", BASE),
    )

    # Last-* (no window)
    add(
        "f.last_memo", None, False, "last", MISSING,
        lambda dt: ev("TRANSFER", dt, account_id="A-1", memo="hello"),
        lambda dt: ev("TRANSFER", dt, account_id="A-2", memo="other"),
        lambda: ev("TRANSFER", BASE, account_id="A-1", memo="cur"),
        lambda: ev("LOGIN", BASE),
    )
    add(
        "f.last_out_memo", None, False, "last", MISSING,
        lambda dt: ev("MFS_CASHOUT", dt, account_id="A-1", memo="cash"),
        lambda dt: ev("MFS_CASHOUT", dt, account_id="A-2", memo="other"),
        lambda: ev("TRANSFER", BASE, account_id="A-1", memo="cur"),
        lambda: ev("LOGIN", BASE),
    )
    add(
        "f.last_reset_method", None, False, "last", MISSING,
        lambda dt: ev("PASSWORD_RESET", dt, cust_id="C-1", method="CALL_CENTER"),
        lambda dt: ev("PASSWORD_RESET", dt, cust_id="C-2", method="SMS_OTP"),
        lambda: ev("TRANSFER", BASE, cust_id="C-1"),
        lambda: ev("SESSION_END", BASE),
    )
    add(
        "f.new_device", None, False, "last", MISSING,
        lambda dt: ev("DEVICE_CHANGE", dt, cust_id="C-1", new_device_id="D-NEW"),
        lambda dt: ev("DEVICE_CHANGE", dt, cust_id="C-2", new_device_id="D-OTHER"),
        lambda: ev("TRANSFER", BASE, cust_id="C-1"),
        lambda: ev("SESSION_END", BASE),
    )

    # Mins-since (no window)
    add(
        "f.mins_since_device_change", None, False, "since", MISSING,
        lambda dt: ev("DEVICE_CHANGE", dt, cust_id="C-1"),
        lambda dt: ev("DEVICE_CHANGE", dt, cust_id="C-2"),
        lambda: ev("TRANSFER", BASE, cust_id="C-1"),
        lambda: ev("SESSION_END", BASE),
    )
    add(
        "f.mins_since_fail", None, False, "since", MISSING,
        lambda dt: ev("LOGIN", dt, cust_id="C-1", success=False),
        lambda dt: ev("LOGIN", dt, cust_id="C-2", success=False),
        lambda: ev("TRANSFER", BASE, cust_id="C-1"),
        lambda: ev("SESSION_END", BASE),
    )
    add(
        "f.mins_since_login", None, False, "since", MISSING,
        lambda dt: ev("LOGIN", dt, cust_id="C-1", success=True),
        lambda dt: ev("LOGIN", dt, cust_id="C-2", success=True),
        lambda: ev("TRANSFER", BASE, cust_id="C-1"),
        lambda: ev("SESSION_END", BASE),
    )
    add(
        "f.mins_since_out", None, False, "since", MISSING,
        lambda dt: ev("CARD_TXN", dt, account_id="A-1"),
        lambda dt: ev("CARD_TXN", dt, account_id="A-2"),
        lambda: ev("TRANSFER", BASE, account_id="A-1"),
        lambda: ev("LOGIN", BASE),
    )
    add(
        "f.mins_since_reset", None, False, "since", MISSING,
        lambda dt: ev("PASSWORD_RESET", dt, cust_id="C-1"),
        lambda dt: ev("PASSWORD_RESET", dt, cust_id="C-2"),
        lambda: ev("TRANSFER", BASE, cust_id="C-1"),
        lambda: ev("SESSION_END", BASE),
    )
    add(
        "f.mins_since_sim_swap", None, False, "since", MISSING,
        lambda dt: ev("SIM_SWAP", dt, cust_id="C-1"),
        lambda dt: ev("SIM_SWAP", dt, cust_id="C-2"),
        lambda: ev("TRANSFER", BASE, cust_id="C-1"),
        lambda: ev("SESSION_END", BASE),
    )
    return specs


FEAT_SPECS = _feat_specs()


def test_parametrized_table_covers_all_49_features():
    assert {s[0] for s in FEAT_SPECS} == set(FEATURES)


@pytest.mark.parametrize("spec", FEAT_SPECS, ids=lambda s: s[0])
def test_every_feature_semantics(spec):
    name, win, inc, kind, empty, mk_match, mk_wrong_key, mk_cur, mk_no_key = spec
    cur = mk_cur()

    # 1. Empty history (and current does not count unless include_current=True)
    s_empty = make_session()
    val_empty = get_fact(name, cur, s_empty)
    if inc:
        assert val_empty != empty or kind in ("sum", "max", "distinct")
        if kind == "distinct":
            assert val_empty == 1
        elif kind == "sum":
            assert val_empty == cur["amount"]
        elif kind == "max":
            assert val_empty == cur["amount"]
    else:
        assert val_empty is empty if empty is MISSING else val_empty == empty

    # 2. Missing key on current event -> always MISSING
    assert get_fact(name, mk_no_key(), s_empty) is MISSING

    # 3. Window edges & key isolation
    if win is not None:
        s = make_session()
        s.history = [
            mk_match(BASE - timedelta(minutes=win, seconds=1)),  # 1s outside window -> excluded
            mk_wrong_key(BASE - timedelta(minutes=1)),           # wrong key -> excluded
            mk_match(BASE - timedelta(minutes=win)),             # exact lower bound -> included
            mk_match(BASE),                                      # exact upper bound -> included
        ]
        got = get_fact(name, cur, s)
        if kind == "count":
            assert got == 2
        elif kind == "sum":
            expected_past = mk_match(BASE)["amount"] * 2
            assert got == (expected_past + cur["amount"] if inc else expected_past)
        elif kind == "max":
            expected_past = mk_match(BASE)["amount"]
            assert got == (max(expected_past, cur["amount"]) if inc else expected_past)
        elif kind == "distinct":
            # Two identical past matches -> 1 distinct; if inc=True, cur has a distinct value -> 2
            assert got == (2 if inc else 1)
    else:
        s = make_session()
        s.history = [
            mk_match(BASE - timedelta(minutes=10)),
            mk_match(BASE - timedelta(seconds=119)),             # latest: 1 min 59s -> floor 1
            mk_wrong_key(BASE - timedelta(seconds=10)),
        ]
        got = get_fact(name, cur, s)
        if kind == "since":
            assert got == 1
        else:
            assert got == get_fact(name, cur, s) and got is not MISSING


# --------------------------------------------------------------------------- Tricky feature edge cases
def test_feature_filters_and_special_cases():
    s = make_session()
    s.history = [
        # f.dev_big_60m: 9999 excluded, 10000 included; MFS_CASHOUT with device_id included, without skipped
        ev("TRANSFER", BASE - timedelta(minutes=5), device_id="D-1", amount=9999),
        ev("TRANSFER", BASE - timedelta(minutes=4), device_id="D-1", amount=10_000),
        {**ev("MFS_CASHOUT", BASE - timedelta(minutes=3), amount=10_000), "device_id": "D-1"},
        ev("MFS_CASHOUT", BASE - timedelta(minutes=2), amount=50_000),
        # f.small_card_10m: 100 included, 101 excluded
        ev("CARD_TXN", BASE - timedelta(minutes=2), card_id="CARD-1", amount=100),
        ev("CARD_TXN", BASE - timedelta(minutes=1), card_id="CARD-1", amount=101),
        # f.out_new_sum_90m: only TRANSFER with first_seen=None
        ev("TRANSFER", BASE - timedelta(minutes=10), account_id="A-1", amount=400, first_seen=None),
        ev("TRANSFER", BASE - timedelta(minutes=9), account_id="A-1", amount=900, first_seen="2026-11-01"),
        ev("CARD_TXN", BASE - timedelta(minutes=8), account_id="A-1", amount=700),
        # f.cust_amt_60m: sums TRANSFER amounts, skips LOGIN (no amount)
        ev("LOGIN", BASE - timedelta(minutes=3), cust_id="C-1", success=True),
        # f.mins_since_login vs f.mins_since_fail
        ev("LOGIN", BASE - timedelta(minutes=7), cust_id="C-1", success=False),
    ]
    cur = ev("TRANSFER", BASE, account_id="A-1", cust_id="C-1", device_id="D-1", card_id="CARD-1")
    # Also test card_id on CARD_TXN
    cur_card = ev("CARD_TXN", BASE, account_id="A-1", cust_id="C-1", card_id="CARD-1")

    assert get_fact("f.dev_big_60m", cur, s) == 2
    assert get_fact("f.small_card_10m", cur_card, s) == 1
    assert get_fact("f.out_new_sum_90m", cur, s) == 9999 + 10_000 + 400
    assert get_fact("f.cust_amt_60m", cur, s) == 9999 + 10_000 + 400 + 900
    assert get_fact("f.mins_since_login", cur, s) == 3
    assert get_fact("f.mins_since_fail", cur, s) == 7
    assert get_fact("f.failed_25m", cur, s) == 1


def test_last_features_no_lookback_and_empty_string():
    s = make_session()
    s.history = [
        ev("TRANSFER", BASE - timedelta(minutes=10), account_id="A-1", memo="first"),
        ev("TRANSFER", BASE - timedelta(minutes=5), account_id="A-1", memo=None),  # latest has no memo
        ev("MFS_CASHOUT", BASE - timedelta(minutes=2), account_id="A-1", memo=""),  # empty string IS present
    ]
    cur = ev("TRANSFER", BASE, account_id="A-1")
    # f.last_memo ignores MFS_CASHOUT -> sees TRANSFER at -5m with no memo -> MISSING (no lookback to -10m)
    assert get_fact("f.last_memo", cur, s) is MISSING
    # f.last_out_memo sees MFS_CASHOUT at -2m with "" -> ""
    assert get_fact("f.last_out_memo", cur, s) == ""


def test_distinct_type_strictness():
    s = make_session()
    # Different JSON types count separately (RL §2): "A-1", 1, True are 3 distinct values; 1 and 1.0 are both number 1
    e1 = ev("TRANSFER", BASE - timedelta(minutes=5), account_id="1", payee="X-1")
    e2 = ev("TRANSFER", BASE - timedelta(minutes=4), account_id=1, payee="X-1")
    e3 = ev("TRANSFER", BASE - timedelta(minutes=3), account_id=True, payee="X-1")
    e4 = ev("TRANSFER", BASE - timedelta(minutes=2), account_id=1.0, payee="X-1")
    s.history = [e1, e2, e3, e4]
    cur = ev("TRANSFER", BASE, account_id="A-9", payee="X-1")
    assert get_fact("f.payers_60m", cur, s) == 3
    assert get_fact("f.senders_15m", cur, s) == 4  # includes "A-9"
