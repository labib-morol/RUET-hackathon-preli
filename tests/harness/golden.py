#!/usr/bin/env python3
"""
Compile every rule in tests/golden_rules.json with the real compiler (Groq) and compare
with the expected JSON. Order inside all/any is compared as a set (it does not change the
result); everything else must match exactly.

    python tests/harness/golden.py                  # all
    python tests/harness/golden.py G-03 G-11        # some
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import time

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
sys.path.insert(0, ROOT)
from app.rules import compiler  # noqa: E402

GREEN, RED, DIM, RST = "\033[32m", "\033[31m", "\033[2m", "\033[0m"


def canon(c):
    if isinstance(c, dict):
        if "all" in c or "any" in c:
            k = "all" if "all" in c else "any"
            return {k: sorted(json.dumps(canon(x), sort_keys=True) for x in c[k])}
        if "not" in c:
            return {"not": canon(c["not"])}
        v = c.get("value")
        fact = "undefined.*" if c["fact"].startswith("undefined.") else c["fact"]
        return {"fact": fact, "op": c["op"], "value": None if c["op"] == "is_missing" else v}
    return c


async def main(ids):
    gold = json.load(open(os.path.join(ROOT, "tests", "golden_rules.json"), encoding="utf-8"))
    if ids:
        gold = [g for g in gold if g["id"] in ids]
    rs = {"version": "golden", "default": {"decision": "APPROVE", "reason": "NONE"},
          "rules": [{"id": g["id"], "priority": i, "enabled": True, "text": g["text"]}
                    for i, g in enumerate(gold)]}
    t = time.time()
    out = await compiler.compile_ruleset(rs)
    print(f"{DIM}compiled {len(gold)} rules in {time.time() - t:.2f}s{RST}")
    got = {r["id"]: r for r in out["rules"]}
    ok = 0
    for g in gold:
        r = got[g["id"]]
        exp_then = {"decision": g["decision"], "reason": g["reason"], "freeze": g["freeze"]}
        errs = []
        if json.dumps(canon(r["when"]), sort_keys=True) != json.dumps(canon(g["when"]), sort_keys=True):
            errs.append(f"when:\n      exp {json.dumps(g['when'], ensure_ascii=False)}\n      got {json.dumps(r['when'], ensure_ascii=False)}")
        if r["then"] != exp_then:
            errs.append(f"then: exp {exp_then} got {r['then']}")
        if r["stop"] != g["stop"]:
            errs.append(f"stop: exp {g['stop']} got {r['stop']}")
        if errs:
            print(f"{RED}FAIL{RST} {g['id']}")
            for e in errs:
                print("    " + e)
        else:
            ok += 1
            print(f"{GREEN}ok{RST}   {g['id']}")
    print(f"\n{ok}/{len(gold)} golden rules exact")
    return 0 if ok == len(gold) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1:])))
