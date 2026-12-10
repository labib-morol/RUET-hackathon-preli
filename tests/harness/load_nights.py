#!/usr/bin/env python3
"""
Live load test: N nights in parallel, each with its OWN rule text (random threshold, varied
wording -> no cache hits), checking the decisions are right and every answer is < 8 s.

    python tests/harness/load_nights.py https://night-watch-2r3v.onrender.com -n 10

Each night: SESSION_START (1 rule: HOLD when amount >= T), transfer of T (expect HOLD),
transfer of T-1 (expect APPROVE), RULES_UPDATE (new wording, DECLINE when amount >= U),
transfer of U (expect DECLINE), SESSION_END. All nights start at the same moment, like the
grader's "several nights at once". Stdlib only.
"""
from __future__ import annotations

import argparse
import random
import sys
import threading
import time
import uuid

from run_practice import http, GREEN, RED, RST

HOLD_TEXTS = [
    "Hold it for the analysts as mule activity when the amount is at least {T} Taka, and keep checking the rest.",
    "If the amount is {T} Taka or more, hold it as mule activity and keep checking the rest.",
    "When this payment is for {T} Taka or more, hold it for the analysts as mule activity; keep checking the rest.",
    "Keep checking the rest after you hold it as mule activity, which you do if the amount is at least {T}.",
]
DECLINE_TEXTS = [
    "Decline it as a social engineering scam if the amount is at least {U} Taka, and don't check any further rules.",
    "If the amount is {U} Taka or more, decline it as a social engineering scam and don't check any further rules.",
    "Decline it as a social engineering scam when the payment amount is {U} or more. Don't check any further rules.",
]
CUST = {"id": "C-1", "segment": "SALARIED", "age_band": "26-35", "account_age_days": 900,
        "last_active_days": 1, "avg_monthly_out": 30000, "home_geo": "Dhaka"}


def ts(m):
    return f"2026-12-10T22:{m:02d}:00+06:00"


def night(base, idx, out):
    sid = f"LOAD-{uuid.uuid4().hex[:8]}"
    T = random.randint(2000, 40000)
    U = random.randint(41000, 60000)
    rules1 = {"version": "L1", "default": {"decision": "APPROVE", "reason": "NONE"},
              "rules": [{"id": "R-H", "priority": 10, "enabled": True,
                         "text": random.choice(HOLD_TEXTS).format(T=T)}]}
    rules2 = {"version": "L2", "default": {"decision": "APPROVE", "reason": "NONE"},
              "rules": [{"id": "R-D", "priority": 10, "enabled": True,
                         "text": random.choice(DECLINE_TEXTS).format(U=U)}]}

    def ev(seq, typ, m, **f):
        return {"session_id": sid, "seq": seq, "type": typ, "ts": ts(m), "received_at": ts(m), **f}

    def tr(seq, m, amount):
        return ev(seq, "TRANSFER", m, customer=CUST, account_id="A-1", amount=amount, rail="NPSB",
                  device_id="D-1", geo="Dhaka",
                  counterparty={"account_id": "X-1", "bank": "B", "name": "N", "first_seen": "2026-01-01"})

    plan = [
        (ev(1, "SESSION_START", 0, config={"night_start": ts(0), "night_end": ts(59),
                                           "hold_capacity_per_hour": 10, "gap_timeout_ms": 1500,
                                           "accounts": [{"account_id": "A-1", "customer_id": "C-1",
                                                         "balance": 500000}],
                                           "rules": rules1}), "ACK"),
        (tr(2, 1, T), "HOLD"),
        (tr(3, 2, T - 1), "APPROVE"),
        (ev(4, "RULES_UPDATE", 3, rules=rules2), "ACK"),
        (tr(5, 4, U), "DECLINE"),
        (ev(6, "SESSION_END", 5), "ACK"),
    ]
    res = []
    for e, want in plan:
        try:
            s, h, b, j, ms = http(base, "POST", "/decide", body=e, timeout=10)
            got = b.get("decision") if isinstance(b, dict) else None
            res.append((e["type"], want, s, got, ms))
        except Exception as ex:
            res.append((e["type"], want, 0, repr(ex)[:60], 10000))
    out[idx] = res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("base_url")
    ap.add_argument("-n", type=int, default=8)
    a = ap.parse_args()
    out: dict = {}
    th = [threading.Thread(target=night, args=(a.base_url, i, out)) for i in range(a.n)]
    t0 = time.time()
    [t.start() for t in th]
    [t.join() for t in th]
    wall = time.time() - t0
    bad = slow = 0
    worst = 0.0
    for i in range(a.n):
        for typ, want, s, got, ms in out[i]:
            worst = max(worst, ms)
            if ms > 8000:
                slow += 1
            if s != 200 or got != want:
                bad += 1
                print(f"{RED}night {i}: {typ} expected {want} got {s} {got} ({ms:.0f}ms){RST}")
    total = sum(len(v) for v in out.values())
    compiles = [ms for v in out.values() for typ, _, _, _, ms in v if typ in ("SESSION_START", "RULES_UPDATE")]
    print(f"{a.n} nights in {wall:.1f}s; {total - bad}/{total} answers right; over 8 s: {slow}; "
          f"worst {worst:.0f} ms; compile requests avg {sum(compiles) / len(compiles):.0f} ms, "
          f"max {max(compiles):.0f} ms")
    print((GREEN + "OK" if bad == 0 and slow == 0 else RED + "PROBLEMS") + RST)
    return 0 if bad == 0 and slow == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
