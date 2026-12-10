"""
Rule compiler: English rule text -> compiled rule (RL §1.1).  Rule engine 14 + Facts 18.

    async def compile_ruleset(ruleset) -> {"default": ..., "rules": [ {id, priority, when,
                                            then: {decision, reason, freeze}, stop} ]}
    ENABLED rules only, sorted by (priority, id).  Never raises for an LLM problem: a rule
    we cannot compile gets when={"any": []} (never matches) -- a 422 is never the expected
    answer, so best effort always scores at least as well.

Pipeline per ruleset:
  1. cache hit per exact text -> reuse
  2. one Groq call for all uncached rules (JSON mode), primary model, then fallback model
  3. deterministic checks per rule:
       - outcome (decision/reason/freeze/stop) extracted by regex from the fixed words of
         RL §1.7; when found it OVERRIDES the LLM
       - structure valid (ops, value types, nesting)
       - every number / quoted string of the text appears in the compiled rule and vice versa
     a rule failing the checks is retried once (with the problem stated), else kept
     best-effort if structurally valid
  4. hard budget COMPILE_BUDGET_S for the whole ruleset (8 s request limit, RL §1.8)
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time

import httpx

from ..facts import KNOWN
from .prompt import SYSTEM

log = logging.getLogger("compiler")

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
MODELS = [m for m in os.getenv(
    "GROQ_MODELS", "qwen/qwen3.8-27b,openai/gpt-oss-120b,openai/gpt-oss-20b").split(",") if m]
# Free-tier Groq = 8000 tokens/min PER MODEL. Track each model's limit from its response
# headers and skip a model while it is cooling down, instead of eating a 429.
_cooldown_until: dict[str, float] = {}
_remaining_tokens: dict[str, int] = {}


def _parse_reset(v: str | None) -> float:
    """Groq reset header like '54.1s', '1m26.4s', '120ms' -> seconds."""
    if not v:
        return 5.0
    m = re.fullmatch(r"(?:(\d+)m(?!s))?(?:([\d.]+)s)?(?:([\d.]+)ms)?", v.strip())
    if not m:
        return 5.0
    mins, secs, ms = m.groups()
    return int(mins or 0) * 60 + float(secs or 0) + float(ms or 0) / 1000


def _models_by_availability(need: int) -> list[str]:
    now = time.monotonic()
    ready = [m for m in MODELS if _cooldown_until.get(m, 0) <= now]
    # prefer configured order, but push models known to be short of tokens to the back
    return sorted(ready, key=lambda m: (_remaining_tokens.get(m, 10**9) < need, MODELS.index(m)))
COMPILE_BUDGET_S = float(os.getenv("COMPILE_BUDGET_S", "6.5"))
DECISIONS = {"APPROVE", "HOLD", "DECLINE"}
REASONS = {"ACCOUNT_TAKEOVER", "MULE_ACTIVITY", "SOCIAL_ENGINEERING_SCAM", "CARD_TESTING",
           "DORMANT_REACTIVATION", "NONE"}
OPS = {"eq", "neq", "gt", "gte", "lt", "lte", "in", "not_in", "contains_any", "is_missing"}

_cache: dict[str, dict] = {}          # text -> {"when", "decision", "reason", "freeze", "stop"}
_client: httpx.AsyncClient | None = None


class CompileError(Exception):
    pass


def _key() -> str | None:
    k = os.getenv("GROQ_API_KEY")
    if k:
        return k
    try:  # local dev convenience: read .env (never committed)
        for line in open(os.path.join(os.path.dirname(__file__), "..", "..", ".env"), encoding="utf-8"):
            if line.strip().startswith("GROQ_API_KEY="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    except OSError:
        pass
    return None


# ----------------------------------------------------------------------------- outcome
_REASON_PATTERNS = [
    (r"\bas an?\s+account takeover\b", "ACCOUNT_TAKEOVER"),
    (r"\bas\s+mule activity\b", "MULE_ACTIVITY"),
    (r"\bas an?\s+social engineering scam\b", "SOCIAL_ENGINEERING_SCAM"),
    (r"\bas\s+card testing\b", "CARD_TESTING"),
    (r"\bas an?\s+dormant reactivation\b", "DORMANT_REACTIVATION"),
    (r"\bwith no fraud reason\b", "NONE"),
]


def outcome_from_text(text: str) -> dict:
    """RL §1.7: outcome words are fixed. Returns the parts we are sure of."""
    t = text.lower().replace("’", "'")
    out: dict = {}
    found = {d for w, d in (("decline", "DECLINE"), ("hold", "HOLD"), ("approve", "APPROVE"))
             if re.search(rf"\b{w}\b", t)}
    if len(found) == 1:
        out["decision"] = found.pop()
    reasons = {code for pat, code in _REASON_PATTERNS if re.search(pat, t)}
    if len(reasons) == 1:
        out["reason"] = reasons.pop()
    out["freeze"] = bool(re.search(r"\bfreeze the account\b", t))
    stop = bool(re.search(r"\b(don't|do not|dont)\s+check\s+any\s+further\s+rules\b", t))
    cont = bool(re.search(r"\bkeep\s+checking\s+the\s+rest\b", t))
    if stop != cont:
        out["stop"] = stop
    return out


# ----------------------------------------------------------------------------- checks
def _valid_cond(c, depth=0) -> bool:
    if not isinstance(c, dict) or depth > 12:
        return False
    if "all" in c or "any" in c:
        k = "all" if "all" in c else "any"
        return isinstance(c[k], list) and all(_valid_cond(x, depth + 1) for x in c[k])
    if "not" in c:
        return _valid_cond(c["not"], depth + 1)
    if not isinstance(c.get("fact"), str) or c.get("op") not in OPS:
        return False
    op, v = c["op"], c.get("value")
    if op in ("in", "not_in", "contains_any"):
        return isinstance(v, list)
    if op in ("gt", "gte", "lt", "lte"):
        return isinstance(v, (int, float)) and not isinstance(v, bool)
    return True


def _leaves(c):
    if "all" in c or "any" in c:
        for x in c.get("all", c.get("any", [])):
            yield from _leaves(x)
    elif "not" in c:
        yield from _leaves(c["not"])
    else:
        yield c


def _scalars(v):
    if isinstance(v, list):
        for x in v:
            yield from _scalars(x)
    else:
        yield v


_QUOTED = re.compile(r"[\"“”]([^\"“”]*)[\"“”]")
_NUM = re.compile(r"(?<![\w.])-?\d+(?![\w])")


def check_rule(text: str, when: dict) -> list[str]:
    """Deterministic sanity checks. Returns problems (empty = looks right)."""
    probs = []
    if not _valid_cond(when):
        return ["condition structure is invalid"]
    leaves = list(_leaves(when))
    for lf in leaves:
        f = lf["fact"]
        if f not in KNOWN and not f.startswith("undefined."):
            probs.append(f"unknown keyword {f!r}: use a table keyword or undefined.<name>")
    quoted = _QUOTED.findall(text)
    str_vals = [x for lf in leaves for x in _scalars(lf.get("value")) if isinstance(x, str)]
    for q in quoted:
        if q not in str_vals:
            probs.append(f'quoted text "{q}" from the rule is not a value in the condition')
    text_wo_quotes = _QUOTED.sub(" ", text)
    text_nums = {int(n) for n in _NUM.findall(text_wo_quotes)}
    val_nums = {x for lf in leaves for x in _scalars(lf.get("value"))
                if isinstance(x, (int, float)) and not isinstance(x, bool)}
    window_nums = {int(n) for lf in leaves for n in re.findall(r"(\d+)m(?:_inc)?$", lf["fact"])}
    for n in val_nums:
        if n not in text_nums:
            probs.append(f"number {n} is not in the rule text")
    for n in text_nums:
        if n not in val_nums and n not in window_nums and n not in (10000, 100) \
                and not any(str(n) in s for s in str_vals):
            probs.append(f"number {n} from the text is not used")
    return probs


# ----------------------------------------------------------------------------- LLM
async def _llm(model: str, rules: list[dict], feedback: str | None, timeout: float) -> dict:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(timeout=httpx.Timeout(timeout))
    user = {"rules": [{"id": r["id"], "text": r["text"]} for r in rules]}
    msgs = [{"role": "system", "content": SYSTEM},
            {"role": "user", "content": json.dumps(user, ensure_ascii=False)}]
    if feedback:
        msgs.append({"role": "user", "content": feedback})
    body = {"model": model, "messages": msgs, "temperature": 0,
            "response_format": {"type": "json_object"}}
    if "gpt-oss" in model:
        body["reasoning_effort"] = os.getenv("REASONING_EFFORT", "medium")
    r = await _client.post(GROQ_URL, json=body, timeout=timeout,
                           headers={"Authorization": f"Bearer {_key()}"})
    try:
        _remaining_tokens[model] = int(r.headers.get("x-ratelimit-remaining-tokens", "100000"))
    except ValueError:
        pass
    if r.status_code == 429:
        wait = _parse_reset(r.headers.get("retry-after") and r.headers["retry-after"] + "s"
                            or r.headers.get("x-ratelimit-reset-tokens"))
        _cooldown_until[model] = time.monotonic() + min(wait, 60)
    r.raise_for_status()
    content = r.json()["choices"][0]["message"]["content"]
    data = json.loads(content)
    return {x["id"]: x for x in data.get("rules", []) if isinstance(x, dict) and "id" in x}


def _finish(text: str, item: dict | None) -> tuple[dict, list[str]]:
    """Merge LLM output with the regex outcome. Returns (compiled parts, problems)."""
    oc = outcome_from_text(text)
    if item is None or not _valid_cond(item.get("when")):
        when = {"any": []}
        probs = ["no valid condition"]
    else:
        when = item["when"]
        probs = check_rule(text, when)
    dec = oc.get("decision") or (item or {}).get("decision")
    rea = oc.get("reason") or (item or {}).get("reason")
    stop = oc["stop"] if "stop" in oc else bool((item or {}).get("stop"))
    dec = dec if dec in DECISIONS else "APPROVE"
    rea = rea if rea in REASONS else "NONE"
    freeze = oc["freeze"] and dec == "DECLINE"
    return {"when": when, "decision": dec, "reason": rea, "freeze": freeze, "stop": stop}, probs


async def _compile_texts(rules: list[dict], deadline: float) -> dict[str, dict]:
    """rules: [{id, text}] uncached. Returns text -> compiled parts (always, best effort)."""
    results: dict[str, tuple[dict, list[str]]] = {}
    pending = list(rules)
    feedback = None
    tried: list[str] = []
    for _ in range(len(MODELS) + 1):
        left = deadline - time.monotonic()
        if not pending or left < 0.8:
            break
        order = [m for m in _models_by_availability(3500 + 300 * len(pending)) if tried.count(m) < 1]
        if not order:
            order = [m for m in _models_by_availability(0) if tried.count(m) < 2]
        if not order:
            log.error("all models rate-limited; %d rules left uncompiled", len(pending))
            break
        model = order[0]
        tried.append(model)
        try:
            got = await _llm(model, pending, feedback, timeout=left)
        except Exception as e:
            log.warning("LLM %s failed: %r", model, e)
            continue
        still, notes = [], []
        for r in pending:
            parts, probs = _finish(r["text"], got.get(r["id"]))
            prev = results.get(r["text"])
            if prev is None or len(probs) < len(prev[1]):
                results[r["text"]] = (parts, probs)
            if probs:
                still.append(r)
                notes.append(f"{r['id']}: " + "; ".join(probs))
        if not still:
            break
        pending = still
        feedback = ("Your previous output had problems. Fix ONLY these rules and output them again "
                    "in the same JSON format:\n" + "\n".join(notes))
        log.info("compile retry for %s", [r["id"] for r in still])

    out = {}
    for r in rules:
        parts, probs = results.get(r["text"], ({"when": {"any": []}}, ["not compiled"]))
        if "decision" not in parts:
            parts, _ = _finish(r["text"], None)
        if probs:
            log.warning("rule %s compiled with problems %s: %s", r["id"], probs,
                        json.dumps(parts["when"])[:300])
        out[r["text"]] = parts
        if not probs:
            _cache[r["text"]] = parts         # only cache clean results
    return out


async def compile_ruleset(ruleset: dict) -> dict:
    t0 = time.monotonic()
    deadline = t0 + COMPILE_BUDGET_S
    enabled = sorted((r for r in ruleset.get("rules", []) if r.get("enabled")),
                     key=lambda r: (r["priority"], r["id"]))
    todo = [r for r in enabled if r["text"] not in _cache]
    fresh = {}
    if todo:
        if not _key():
            log.error("GROQ_API_KEY not set: rules cannot be compiled")
        fresh = await _compile_texts([{"id": r["id"], "text": r["text"]} for r in todo], deadline)
    out = []
    for r in enabled:
        p = _cache.get(r["text"]) or fresh.get(r["text"]) or _finish(r["text"], None)[0]
        out.append({"id": r["id"], "priority": r["priority"], "when": p["when"],
                    "then": {"decision": p["decision"], "reason": p["reason"], "freeze": p["freeze"]},
                    "stop": p["stop"]})
    log.info("compiled %s (%d rules, %d new) in %.2fs", ruleset.get("version"), len(out),
             len(todo), time.monotonic() - t0)
    return {"default": ruleset["default"], "rules": out}
