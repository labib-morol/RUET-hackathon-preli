#!/usr/bin/env python3
"""
Run a practice set against a live base URL and diff every response.

    python tests/harness/run_practice.py http://localhost:8000 tests/practice/cases.json
    python tests/harness/run_practice.py https://our-api.example.com tests/practice/cases.json -v

Stdlib only: works on any teammate's laptop with no installs.

Case file: a JSON list (or {"cases": [...]}) of:
{
  "name": "create item",
  "request":  {"method": "POST", "path": "/items", "headers": {}, "query": {}, "body": {...}},
  "expected": {"status": 201, "body": {...}, "headers": {"content-type": "application/json"}},
  "capture":  {"item_id": "id"},          # save response field -> use later as {{item_id}}
  "ignore":   ["created_at", "data[*].id"],  # paths whose VALUE is not compared (must still exist)
  "match":    "exact" | "subset",         # subset: extra keys in actual are OK
  "unordered": ["data"],                   # lists compared as multisets
  "float_tol": 1e-6,
  "max_ms": 2000                            # fail if slower (spec time limits)
}
"body_raw": "..." in request sends a raw string (for malformed-JSON tests).
If the official practice set uses another shape, write a 20-line converter into this
shape rather than editing the comparator.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

GREEN, RED, YEL, DIM, RST = "\033[32m", "\033[31m", "\033[33m", "\033[2m", "\033[0m"


# ------------------------------------------------------------------ HTTP
def http(base: str, method: str, path: str, headers: dict | None = None,
         body: Any = None, body_raw: str | None = None, query: dict | None = None,
         timeout: float = 30.0):
    # Windows: "localhost" tries IPv6 first and adds ~2s per request. Use IPv4 directly.
    base = base.replace("://localhost", "://127.0.0.1")
    url = base.rstrip("/") + path
    if query:
        url += ("&" if "?" in url else "?") + urllib.parse.urlencode(query, doseq=True)
    hdrs = {"Accept": "application/json", **(headers or {})}
    data = None
    if body_raw is not None:
        data = body_raw.encode()
    elif body is not None:
        data = json.dumps(body).encode()
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, method=method.upper(), headers=hdrs)
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            status, rh, raw = r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        status, rh, raw = e.code, dict(e.headers), e.read()
    ms = (time.perf_counter() - t0) * 1000
    text = raw.decode("utf-8", "replace")
    try:
        parsed = json.loads(text) if text.strip() else None
        is_json = True
    except ValueError:
        parsed, is_json = text, False
    return status, {k.lower(): v for k, v in rh.items()}, parsed, is_json, ms


# ------------------------------------------------------------------ templating
VAR = re.compile(r"\{\{\s*([\w.]+)\s*\}\}")


def render(x: Any, env: dict) -> Any:
    if isinstance(x, str):
        m = VAR.fullmatch(x)
        if m and m.group(1) in env:
            return env[m.group(1)]  # keep type (int stays int)
        return VAR.sub(lambda mm: str(env.get(mm.group(1), mm.group(0))), x)
    if isinstance(x, list):
        return [render(i, env) for i in x]
    if isinstance(x, dict):
        return {k: render(val, env) for k, val in x.items()}
    return x


def dig(obj: Any, path: str) -> Any:
    for part in re.findall(r"[^.\[\]]+|\[\d+\]", path):
        if part.startswith("["):
            obj = obj[int(part[1:-1])]
        else:
            obj = obj[part]
    return obj


# ------------------------------------------------------------------ comparison
def path_matches(path: str, patterns: list[str]) -> bool:
    for p in patterns:
        rx = "^" + re.escape(p).replace(r"\[\*\]", r"\[\d+\]").replace(r"\*", r"[^.\[]+") + "$"
        if re.match(rx, path):
            return True
    return False


def compare(exp: Any, act: Any, path: str, opts: dict, out: list[str]) -> None:
    here = path or "<root>"
    if path_matches(path, opts["ignore"]):
        return
    if isinstance(exp, bool) or isinstance(act, bool):
        if type(exp) is not type(act) or exp != act:
            out.append(f"{here}: expected {json.dumps(exp)} got {json.dumps(act)}")
        return
    if isinstance(exp, (int, float)) and isinstance(act, (int, float)):
        if isinstance(exp, int) and isinstance(act, float) and not opts["lenient_numbers"]:
            out.append(f"{here}: expected int {exp} got float {act} (type matters to strict graders)")
            return
        if abs(exp - act) > opts["float_tol"] * max(1.0, abs(exp)):
            out.append(f"{here}: expected {exp} got {act}")
        return
    if type(exp) is not type(act):
        out.append(f"{here}: expected {type(exp).__name__} {json.dumps(exp)[:80]} "
                   f"got {type(act).__name__} {json.dumps(act)[:80]}")
        return
    if isinstance(exp, dict):
        for k in exp:
            sub = f"{path}.{k}" if path else k
            if k not in act:
                out.append(f"{sub}: MISSING in response")
            else:
                compare(exp[k], act[k], sub, opts, out)
        if opts["match"] == "exact":
            for k in act:
                if k not in exp:
                    out.append(f"{(path + '.' if path else '') + k}: EXTRA key in response "
                               f"({json.dumps(act[k])[:60]})")
        return
    if isinstance(exp, list):
        if len(exp) != len(act):
            out.append(f"{here}: expected {len(exp)} items got {len(act)}")
            return
        if path_matches(path, opts["unordered"]):
            remaining = list(act)
            for i, e in enumerate(exp):
                for j, a in enumerate(remaining):
                    tmp: list[str] = []
                    compare(e, a, f"{path}[{i}]", opts, tmp)
                    if not tmp:
                        remaining.pop(j)
                        break
                else:
                    out.append(f"{path}[{i}]: no matching element for {json.dumps(e)[:80]}")
            return
        for i, (e, a) in enumerate(zip(exp, act)):
            compare(e, a, f"{path}[{i}]", opts, out)
        return
    if exp != act:
        out.append(f"{here}: expected {json.dumps(exp)} got {json.dumps(act)}")


# ------------------------------------------------------------------ runner
def load_cases(path: str) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    return data["cases"] if isinstance(data, dict) and "cases" in data else data


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("base_url")
    ap.add_argument("cases", nargs="+")
    ap.add_argument("-v", "--verbose", action="store_true", help="print bodies of failures")
    ap.add_argument("-k", "--filter", help="only run cases whose name contains this")
    ap.add_argument("--match", default="exact", choices=["exact", "subset"])
    ap.add_argument("--lenient-numbers", action="store_true", help="treat 5 and 5.0 as equal")
    ap.add_argument("--stop", action="store_true", help="stop at first failure")
    args = ap.parse_args()

    cases: list[dict] = []
    for c in args.cases:
        cases += load_cases(c)
    env: dict[str, Any] = {}
    passed = failed = 0
    timings: dict[str, list[float]] = {}
    failures: list[str] = []

    for i, case in enumerate(cases, 1):
        name = case.get("name", f"case {i}")
        if args.filter and args.filter.lower() not in name.lower():
            continue
        req = render(case.get("request", {}), env)
        exp = render(case.get("expected", {}), env)
        try:
            status, headers, body, is_json, ms = http(
                args.base_url, req.get("method", "GET"), req.get("path", "/"),
                req.get("headers"), req.get("body"), req.get("body_raw"), req.get("query"))
        except Exception as e:  # connection refused, timeout, TLS...
            failed += 1
            failures.append(name)
            print(f"{RED}FAIL{RST} {name}: request error: {e}")
            if args.stop:
                break
            continue
        route_path = re.sub(r"/\d+", "/:id", req.get("path", "/"))
        route = f"{req.get('method', 'GET').upper()} {route_path}"
        timings.setdefault(route, []).append(ms)

        problems: list[str] = []
        if "status" in exp and status != exp["status"]:
            problems.append(f"status: expected {exp['status']} got {status}")
        for hk, hv in (exp.get("headers") or {}).items():
            if hv.lower() not in headers.get(hk.lower(), "").lower():
                problems.append(f"header {hk}: expected '{hv}' got '{headers.get(hk.lower())}'")
        if "body" in exp:
            if not is_json:
                problems.append(f"body is not JSON: {str(body)[:120]!r}")
            else:
                opts = {"ignore": case.get("ignore", []), "unordered": case.get("unordered", []),
                        "match": case.get("match", args.match),
                        "float_tol": case.get("float_tol", 1e-9),
                        "lenient_numbers": args.lenient_numbers}
                compare(exp["body"], body, "", opts, problems)
        if case.get("max_ms") and ms > case["max_ms"]:
            problems.append(f"too slow: {ms:.0f}ms > {case['max_ms']}ms")

        for var, p in (case.get("capture") or {}).items():
            try:
                env[var] = dig(body, p)
            except (KeyError, IndexError, TypeError):
                problems.append(f"capture {var}: path '{p}' not in response")

        if problems:
            failed += 1
            failures.append(name)
            print(f"{RED}FAIL{RST} {name} {DIM}({ms:.0f}ms){RST}")
            for p in problems[:15]:
                print(f"     - {p}")
            if args.verbose:
                print(f"     request : {json.dumps(req)[:400]}")
                print(f"     response: {status} {json.dumps(body)[:600]}")
            if args.stop:
                break
        else:
            passed += 1
            print(f"{GREEN}PASS{RST} {name} {DIM}({ms:.0f}ms){RST}")

    total = passed + failed
    color = GREEN if failed == 0 else RED
    print(f"\n{color}{passed}/{total} passed{RST}")
    if timings:
        print(f"\n{DIM}latency per route (ms): n / p50 / max{RST}")
        for route, ts in sorted(timings.items()):
            ts = sorted(ts)
            print(f"  {route:<40} {len(ts):>3} / {ts[len(ts) // 2]:>7.1f} / {ts[-1]:>7.1f}")
    if failures:
        print(f"\n{YEL}failed:{RST} " + ", ".join(failures))
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
