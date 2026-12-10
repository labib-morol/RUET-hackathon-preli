#!/usr/bin/env python3
"""
Concurrency + latency check. Graders often fire tests in parallel; this shows
races (duplicate ids, lost updates), 5xx under load, and tail latency against
the spec's time limit.

    python tests/harness/load.py http://localhost:8000 --method POST --path /items \
        --body '{"name":"x","price":1}' -n 200 -c 20
    python tests/harness/load.py https://our-api.example.com --path /health -n 300 -c 30

After a POST burst it checks that every returned "id" is unique.
"""
from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor

from run_practice import http, GREEN, RED, RST


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("base_url")
    ap.add_argument("--method", default="GET")
    ap.add_argument("--path", default="/health")
    ap.add_argument("--body", help="JSON string")
    ap.add_argument("-n", type=int, default=200, help="total requests")
    ap.add_argument("-c", type=int, default=20, help="concurrency")
    ap.add_argument("--limit-ms", type=float, default=None, help="spec time limit")
    a = ap.parse_args()
    body = json.loads(a.body) if a.body else None

    def one(_):
        try:
            return http(a.base_url, a.method, a.path, body=body)
        except Exception as e:
            return (0, {}, str(e), False, 0.0)

    with ThreadPoolExecutor(a.c) as ex:
        res = list(ex.map(one, range(a.n)))

    statuses: dict[int, int] = {}
    for r in res:
        statuses[r[0]] = statuses.get(r[0], 0) + 1
    ms = sorted(r[4] for r in res)
    pct = lambda p: ms[min(len(ms) - 1, int(len(ms) * p))]
    print(f"statuses: {statuses}")
    print(f"latency ms  p50={pct(.5):.1f}  p95={pct(.95):.1f}  p99={pct(.99):.1f}  max={ms[-1]:.1f}")

    errs = [r[2] for r in res if r[0] == 0]
    if errs:
        print(f"{RED}connection errors: {len(errs)}; first: {errs[0]}{RST}")
    if not a.path.startswith("/") or ":" in a.path:
        print(f"{RED}path looks mangled: {a.path!r}. In Git Bash run with MSYS_NO_PATHCONV=1{RST}")
    bad = sum(v for k, v in statuses.items() if k == 0 or k >= 500)
    ids = [r[2].get("id") for r in res if isinstance(r[2], dict) and "id" in r[2]]
    dup = len(ids) - len(set(map(str, ids)))
    if ids:
        print(f"ids returned: {len(ids)}, duplicates: {dup}")
    over = sum(1 for x in ms if a.limit_ms and x > a.limit_ms)
    if a.limit_ms:
        print(f"over {a.limit_ms}ms limit: {over}")
    ok = bad == 0 and dup == 0 and over == 0
    print(f"{GREEN + 'OK' if ok else RED + 'PROBLEMS'}{RST}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
