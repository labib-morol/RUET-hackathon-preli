#!/usr/bin/env python3
"""
Replay a night file (Night 0 format, PS §14) against a base URL, the way the grader sends it,
and compare every graded field (PS §11): status/error, decision, reason_codes, matched_rules,
actions, balance_after, and each value inside facts. `explanation` is not graded.

    python tests/harness/replay.py http://127.0.0.1:8000 tests/nights/night0.json
    python tests/harness/replay.py https://OUR-URL tests/nights/*.json -v

Waves: deliveries with wave "seq" go one at a time (wait for the answer). Consecutive
deliveries of any other wave with the same "block" go CONCURRENTLY, in the order given by
waves[block]["order"] if present, with a small stagger (PS §6.2: at most 100 ms).
Each run rewrites session_id with a random suffix so a night can be replayed many times.
Stdlib only.
"""
from __future__ import annotations

import argparse
import copy
import json
import sys
import threading
import time
import uuid

from run_practice import http, GREEN, RED, YEL, DIM, RST

GRADED = ["decision", "reason_codes", "matched_rules", "actions", "balance_after"]


def compare(exp_status, exp_body, status, body) -> list[str]:
    errs = []
    if status != exp_status:
        errs.append(f"status: expected {exp_status} got {status}")
    if not isinstance(body, dict):
        return errs + [f"body not JSON object: {str(body)[:120]}"]
    if exp_status != 200:
        if body.get("error") != exp_body.get("error"):
            errs.append(f"error: expected {exp_body.get('error')} got {body.get('error')}")
        return errs
    for k in GRADED:
        if k not in exp_body:
            continue
        e, a = exp_body[k], body.get(k)
        if json.dumps(e) != json.dumps(a):
            errs.append(f"{k}: expected {json.dumps(e)} got {json.dumps(a)}")
    for fk, fv in (exp_body.get("facts") or {}).items():
        got = (body.get("facts") or {}).get(fk, "<absent>")
        if json.dumps(fv) != json.dumps(got):
            errs.append(f"facts.{fk}: expected {json.dumps(fv)} got {json.dumps(got)}")
    if "facts" in exp_body and isinstance(body.get("facts"), dict):
        for fk in body["facts"]:
            if fk.startswith("event."):
                errs.append(f"facts.{fk}: must not echo event.* fields")
    if "explanation" in exp_body:
        expl = body.get("explanation")
        if not isinstance(expl, str) or not expl.strip():
            errs.append(f"explanation: expected non-empty string got {expl!r}")
    return errs


def run_night(base: str, path: str, verbose: bool, stagger: float) -> tuple[int, int]:
    night = json.load(open(path, encoding="utf-8"))
    suffix = uuid.uuid4().hex[:6]
    waves = night.get("waves", [])
    dels = night["deliveries"]
    print(f"{YEL}== {path}  night={night.get('night')}  ({len(dels)} deliveries){RST}")

    groups: list[list[dict]] = []
    for d in dels:
        if d.get("wave", "seq") != "seq" and groups and groups[-1][0].get("wave") == d.get("wave") \
                and groups[-1][0].get("block") == d.get("block"):
            groups[-1].append(d)
        else:
            groups.append([d])

    ok = bad = 0

    def send(d, out, idx):
        ev = copy.deepcopy(d["event"])
        ev["session_id"] = f"{ev.get('session_id', 'S')}-{suffix}"
        s, h, b, j, ms = http(base, "POST", "/decide", body=ev, timeout=10)
        out[idx] = (s, b, ms)

    for g in groups:
        if len(g) > 1 or g[0].get("wave", "seq") != "seq":
            blk = g[0].get("block")
            order = None
            if isinstance(blk, int) and blk < len(waves):
                order = waves[blk].get("order")
            if order:
                by_seq = {d["event"]["seq"]: d for d in g}
                g = [by_seq[s] for s in order if s in by_seq] + \
                    [d for d in g if d["event"]["seq"] not in order]
        results: dict[int, tuple] = {}
        threads = []
        for i, d in enumerate(g):
            th = threading.Thread(target=send, args=(d, results, i))
            th.start()
            threads.append(th)
            if len(g) > 1:
                time.sleep(stagger)
        for th in threads:
            th.join()
        for i, d in enumerate(g):
            s, b, ms = results[i]
            errs = compare(d["status"], d["body"], s, b)
            tag = f"seq={d['event'].get('seq')} {d['event'].get('type')} [{d.get('wave')}]"
            if errs:
                bad += 1
                print(f"  {RED}FAIL{RST} {tag} {DIM}({ms:.0f}ms){RST}")
                for e in errs:
                    print(f"       - {e}")
                if verbose:
                    print(f"       got: {json.dumps(b)[:500]}")
            else:
                ok += 1
                print(f"  {GREEN}ok{RST}   {tag} {DIM}({ms:.0f}ms){RST}")
    return ok, bad


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("base_url")
    ap.add_argument("nights", nargs="+")
    ap.add_argument("-v", "--verbose", action="store_true")
    ap.add_argument("--stagger", type=float, default=0.03, help="seconds between concurrent sends")
    a = ap.parse_args()
    tot_ok = tot_bad = 0
    for n in a.nights:
        ok, bad = run_night(a.base_url, n, a.verbose, a.stagger)
        tot_ok += ok
        tot_bad += bad
    c = GREEN if tot_bad == 0 else RED
    print(f"\n{c}{tot_ok}/{tot_ok + tot_bad} deliveries correct{RST}")
    return 0 if tot_bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
