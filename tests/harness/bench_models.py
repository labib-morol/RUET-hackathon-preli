#!/usr/bin/env python3
"""
Benchmark LLM models on the golden rules: accuracy + latency, one model at a time.

    python tests/harness/bench_models.py gemini:gemini-3.8-flash groq:qwen/qwen3.8-27b
    python tests/harness/bench_models.py gemini:gemini-flash-latest --key 2

Uses key #1 of the provider unless --key N. Prints exact-match score per model.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(__file__))
from app.rules import compiler, providers  # noqa: E402
from golden import canon  # noqa: E402


async def bench(spec: str, key_no: int, gold: list[dict]) -> None:
    provider, model = spec.split(":", 1)
    src = [t for t in providers.pool() if t.provider == provider and t.key_no == key_no]
    if not src:
        print(f"{spec}: no key #{key_no} for {provider}")
        return
    t = providers.Target(provider, key_no, src[0].key, model, 0)
    rules = [{"id": g["id"], "text": g["text"]} for g in gold]
    t0 = time.monotonic()
    try:
        got = await compiler._llm(t, rules, None, timeout=30)
    except Exception as e:
        print(f"{spec}: FAILED {type(e).__name__}: {str(e)[:200]}")
        return
    dt = time.monotonic() - t0
    ok, misses = 0, []
    for g in gold:
        parts, probs = compiler._finish(g["text"], got.get(g["id"]))
        same = (json.dumps(canon(parts["when"]), sort_keys=True) == json.dumps(canon(g["when"]), sort_keys=True)
                and parts["decision"] == g["decision"] and parts["reason"] == g["reason"]
                and parts["freeze"] == g["freeze"] and parts["stop"] == g["stop"])
        ok += same
        if not same:
            misses.append(g["id"])
    print(f"{spec:<40} {ok}/{len(gold)} exact  {dt:5.2f}s  misses={misses}")


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("models", nargs="+", help="provider:model")
    ap.add_argument("--key", type=int, default=1)
    a = ap.parse_args()
    gold = json.load(open(os.path.join(ROOT, "tests", "golden_rules.json"), encoding="utf-8"))
    for m in a.models:
        await bench(m, a.key, gold)


if __name__ == "__main__":
    asyncio.run(main())
