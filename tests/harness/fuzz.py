#!/usr/bin/env python3
"""
Edge-case attacker. Throws the inputs hidden tests love at every endpoint and
flags anything suspicious. The practice set shows the happy path; THIS finds
the hidden-test failures other teams will have.

    python tests/harness/fuzz.py http://localhost:8000 tests/harness/fuzz_targets.json

Targets file:
[
  {"method": "POST", "path": "/items",
   "valid": {"name": "pen", "price": 1.5},        # a body the spec says is valid
   "expect_invalid": 400}                           # status the spec wants for bad input
]

Flags:
  CRASH   5xx                                   -> always a bug
  NOTJSON non-JSON body on an error            -> grader can't parse it
  ACCEPT  2xx on clearly invalid input          -> missing validation
  STATUS  error status differs from expect_invalid
  SLOW    > --slow ms
"""
from __future__ import annotations

import argparse
import copy
import json
import sys

from run_practice import http, GREEN, RED, YEL, DIM, RST

WRONG_VALUES = {
    "null": None, "empty string": "", "whitespace": "   ", "string": "abc",
    "numeric string": "5", "zero": 0, "negative": -1, "float": 1.5, "huge int": 10**20,
    "true": True, "false": False, "array": [], "object": {},
    "unicode": "নাম 😀", "long string": "x" * 10000,
}


def mutations(valid: dict):
    yield "malformed JSON", None, '{"a": 1,,}'
    yield "truncated JSON", None, '{"a": '
    yield "empty body", None, ""
    yield "JSON null", None, "null"
    yield "JSON array", None, "[]"
    yield "JSON string", None, '"hello"'
    yield "NaN literal", None, '{"x": NaN}'
    yield "empty object", {}, None
    for k in valid:
        b = copy.deepcopy(valid)
        del b[k]
        yield f"missing '{k}'", b, None
        for label, val in WRONG_VALUES.items():
            if type(val) is type(valid[k]) and label not in ("negative", "zero", "empty string",
                                                             "whitespace", "long string", "huge int"):
                continue  # same type as valid -> not obviously invalid
            b = copy.deepcopy(valid)
            b[k] = val
            yield f"'{k}' = {label}", b, None
    b = copy.deepcopy(valid)
    b["__unexpected_field__"] = 1
    yield "extra field (spec decides)", b, None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("base_url")
    ap.add_argument("targets")
    ap.add_argument("--slow", type=float, default=1000)
    args = ap.parse_args()
    targets = json.load(open(args.targets, encoding="utf-8"))
    base = args.base_url
    issues = 0

    def report(tag, color, what, status, body, ms):
        nonlocal issues
        issues += 1
        print(f"  {color}{tag:<7}{RST} {what} -> {status} {DIM}{json.dumps(body)[:140]}{RST} ({ms:.0f}ms)")

    # global checks
    print(f"{YEL}== global{RST}")
    for method, path, want in [("GET", "/health", 200), ("GET", "/definitely-not-a-route", 404),
                               ("GET", "/health/", 200), ("HEAD", "/health", 200)]:
        s, h, b, j, ms = http(base, method, path)
        ok = s == want and (j or method == "HEAD")
        print(f"  {GREEN + 'ok' if ok else RED + 'BAD'}{RST}     {method} {path} -> {s}"
              f" {DIM}{h.get('content-type', '')}{RST} ({ms:.0f}ms)")
        issues += 0 if ok else 1

    for t in targets:
        method, path = t["method"].upper(), t["path"]
        want_bad = t.get("expect_invalid", 400)
        print(f"\n{YEL}== {method} {path}{RST}")
        s, h, b, j, ms = http(base, method, path, body=t.get("valid"))
        print(f"  {GREEN if s < 300 else RED}valid{RST}   -> {s} {DIM}{json.dumps(b)[:140]}{RST} ({ms:.0f}ms)")

        # routing edge cases
        for what, m, p in [("trailing slash", method, path + "/"),
                           ("wrong method", "PUT" if method != "PUT" else "PATCH", path),
                           ("uppercase path", method, path.upper())]:
            s, h, b, j, ms = http(base, m, p, body=t.get("valid"))
            if s >= 500 or not j:
                report("CRASH" if s >= 500 else "NOTJSON", RED, what, s, b, ms)
            else:
                print(f"  {DIM}info{RST}    {what} -> {s}")

        if method in ("POST", "PUT", "PATCH") and isinstance(t.get("valid"), dict):
            for what, body, raw in mutations(t["valid"]):
                s, h, b, j, ms = http(base, method, path, body=body, body_raw=raw,
                                      headers={"Content-Type": "application/json"})
                if s >= 500:
                    report("CRASH", RED, what, s, b, ms)
                elif not j:
                    report("NOTJSON", RED, what, s, b, ms)
                elif s < 300 and "spec decides" not in what:
                    report("ACCEPT", YEL, what, s, b, ms)
                elif s >= 400 and s != want_bad and "spec decides" not in what:
                    report("STATUS", YEL, f"{what} (want {want_bad})", s, b, ms)
                elif ms > args.slow:
                    report("SLOW", YEL, what, s, b, ms)
            # wrong content type with a valid body
            s, h, b, j, ms = http(base, method, path, body_raw=json.dumps(t["valid"]),
                                  headers={"Content-Type": "text/plain"})
            print(f"  {DIM}info{RST}    text/plain content-type with valid JSON -> {s}")

        if "{id}" in t.get("item_path", ""):
            ip = t["item_path"]
            for what, val in [("non-numeric id", "abc"), ("negative id", "-1"), ("zero id", "0"),
                              ("huge id", "99999999999999999999"), ("float id", "1.5"),
                              ("missing id", "424242")]:
                s, h, b, j, ms = http(base, "GET", ip.replace("{id}", val))
                tag = "CRASH" if s >= 500 else ("NOTJSON" if not j else None)
                if tag:
                    report(tag, RED, what, s, b, ms)
                else:
                    print(f"  {DIM}info{RST}    GET {what} -> {s}")

    print(f"\n{(GREEN + 'no issues') if issues == 0 else (RED + f'{issues} issue(s)')}{RST}"
          f"  (ACCEPT/STATUS lines need a human: check them against the spec)")
    return 0 if issues == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
