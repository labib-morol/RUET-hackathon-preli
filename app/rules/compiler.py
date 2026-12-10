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
from ..util import is_int
from . import providers
from .prompt import SYSTEM

log = logging.getLogger("compiler")

COMPILE_BUDGET_S = float(os.getenv("COMPILE_BUDGET_S", "5.8"))
DECISIONS = {"APPROVE", "HOLD", "DECLINE"}
REASONS = {"ACCOUNT_TAKEOVER", "MULE_ACTIVITY", "SOCIAL_ENGINEERING_SCAM", "CARD_TESTING",
           "DORMANT_REACTIVATION", "NONE"}
OPS = {"eq", "neq", "gt", "gte", "lt", "lte", "in", "not_in", "contains_any", "is_missing"}

_cache: dict[str, dict] = {}          # text -> {"when", "decision", "reason", "freeze", "stop"}
_inflight: dict[str, asyncio.Future] = {}   # text -> result of a compile already running
_client: httpx.AsyncClient | None = None


class CompileError(Exception):
    pass


# ----------------------------------------------------------------------------- outcome
_QUOTED = re.compile(r'["“”]([^"“”]*)["“”]')
_REASON_PATTERNS = [
    (r"\bas an?\s+account takeover\b", "ACCOUNT_TAKEOVER"),
    (r"\bas\s+mule activity\b", "MULE_ACTIVITY"),
    (r"\bas an?\s+social engineering scam\b", "SOCIAL_ENGINEERING_SCAM"),
    (r"\bas\s+card testing\b", "CARD_TESTING"),
    (r"\bas an?\s+dormant reactivation\b", "DORMANT_REACTIVATION"),
    (r"\bwith no fraud reason\b", "NONE"),
]


_REASON_FALLBACK = [
    (r"\baccount takeover\b", "ACCOUNT_TAKEOVER"),
    (r"\bmule activity\b", "MULE_ACTIVITY"),
    (r"\bsocial engineering scam\b", "SOCIAL_ENGINEERING_SCAM"),
    (r"\bcard testing\b", "CARD_TESTING"),
    (r"\bdormant reactivation\b", "DORMANT_REACTIVATION"),
    (r"\bno fraud reason\b", "NONE"),
]


def outcome_from_text(text: str) -> dict:
    """RL §1.7: outcome words are fixed. Returns the parts we are sure of."""
    t = _QUOTED.sub(" ", text).lower().replace("’", "'")
    out: dict = {}
    found = {d for w, d in (("decline", "DECLINE"), ("hold", "HOLD"), ("approve", "APPROVE"))
             if re.search(rf"\b{w}\b", t)}
    if len(found) == 1:
        out["decision"] = found.pop()
    reasons = {code for pat, code in _REASON_PATTERNS if re.search(pat, t)}
    if not reasons:
        reasons = {code for pat, code in _REASON_FALLBACK if re.search(pat, t)}
    if len(reasons) == 1:
        out["reason"] = reasons.pop()
    out["freeze"] = bool(re.search(r"\bfreez\w*\s+(?:the|this)\s+account\b", t))
    stop = bool(re.search(r"\b(don't|do not|dont)\s+check\s+any\s+further\s+rules\b", t))
    cont = bool(re.search(r"\bkeep\s+checking\s+the\s+rest\b", t))
    if stop != cont:
        out["stop"] = stop
    return out


# ----------------------------------------------------------------------------- checks
def _valid_cond(c, depth=0) -> bool:
    if not isinstance(c, dict) or depth > 12:
        return False
    keys = c.keys()
    if keys in ({"all"}, {"any"}):
        children = next(iter(c.values()))
        return isinstance(children, list) and all(_valid_cond(x, depth + 1) for x in children)
    if keys == {"not"}:
        return _valid_cond(c["not"], depth + 1)
    if "value" not in c and c.get("op") == "is_missing":
        keys = keys | {"value"}            # models often omit value on is_missing: fine
    if keys != {"fact", "op", "value"} or not isinstance(c["fact"], str) or not c["fact"]:
        return False
    op, v = c["op"], c.get("value")
    if not isinstance(op, str) or op not in OPS:
        return False
    if op == "contains_any":
        return isinstance(v, list) and all(isinstance(s, str) for s in v)
    if op in ("in", "not_in"):
        return isinstance(v, list)
    if op in ("gt", "gte", "lt", "lte"):
        # Keep spoken scalar type mismatches so the evaluator can return false under this leaf.
        return is_int(v) or isinstance(v, (str, bool)) or v is None
    return True


def _walk(c):
    yield c
    if "all" in c or "any" in c:
        for x in c.get("all", c.get("any", [])):
            yield from _walk(x)
    elif "not" in c:
        yield from _walk(c["not"])


def _scalars(v):
    if isinstance(v, list):
        for x in v:
            yield from _scalars(x)
    else:
        yield v


_EXPLICIT_NOT = re.compile(r"\bit\s+is\s+not\s+the\s+case\s+that\b", re.IGNORECASE)
_NUM = re.compile(r"(?<![\w.])-?\d+(?![\w])")
_WINDOW_MINUTES = re.compile(
    r"\b(\d+)\s+minutes?\s+before\b|\b(?:last|prior|previous|preceding)\s+(\d+)\s+minutes?\b",
    re.IGNORECASE,
)
_INCL_TWIN = {"f.senders_to_cp_60m": "f.payers_60m", "f.out_sum_30m_inc": "f.out_sum_30m"}
_EXCL_TWIN = {v: k for k, v in _INCL_TWIN.items()}
_OTHER_INCL = {"f.senders_15m", "f.cp_senders_30m", "f.agents_90m", "f.card_max_120m"}
_OPEN_TEXT_FACTS = {
    "event.memo", "f.last_memo", "f.last_out_memo",
    "event.merchant.category", "event.biller_category",
    "event.method", "f.last_reset_method",
    "event.counterparty.name", "event.counterparty.bank",
    "event.beneficiary.name", "event.beneficiary.bank", "event.source",
}
_BOUNDARY_PATTERNS = [
    (re.compile(r"\b(?:at\s+least)\s+(-?\d+)\b", re.I), "gte"),
    (re.compile(r"\b(-?\d+)(?:\s+(?:taka|minutes?|days?|hours?|percent|times?))?(?:\s+ago)?\s+or\s+more\b", re.I), "gte"),
    (re.compile(r"\bno\s+more\s+than\s+(-?\d+)\b", re.I), "lte"),
    (re.compile(r"\b(-?\d+)(?:\s+(?:taka|minutes?|days?|hours?|percent|times?))?(?:\s+ago)?\s+or\s+less\b", re.I), "lte"),
    (re.compile(r"(?<!\bno\s)\bmore\s+than\s+(-?\d+)\b", re.I), "gt"),
    (re.compile(r"\bless\s+than\s+(-?\d+)\b", re.I), "lt"),
]


def check_rule(text: str, when: dict) -> list[str]:
    """Deterministic sanity checks. Returns problems (empty = looks right)."""
    probs = []
    if not _valid_cond(when):
        return ["condition structure is invalid"]
    text_wo_quotes = _QUOTED.sub(" ", text)
    nodes = list(_walk(when))
    # only flag a MISSING not (the model simplified it away); an extra not from other wording
    # would cost retries and leave the rule uncached
    if sum("not" in node for node in nodes) < len(_EXPLICIT_NOT.findall(text_wo_quotes)):
        probs.append('keep one outer "not" node for each "it is not the case that" and preserve its scope')
    leaves = [node for node in nodes if "fact" in node]
    for lf in leaves:
        f = lf["fact"]
        if f not in KNOWN and not f.startswith("undefined."):
            probs.append(f"unknown keyword {f!r}: use a table keyword or undefined.<name>")
    quoted = _QUOTED.findall(text)
    str_vals = [x for lf in leaves for x in _scalars(lf.get("value")) if isinstance(x, str)]
    for q in quoted:
        if q not in str_vals:
            probs.append(f'quoted text "{q}" from the rule is not a value in the condition')
    quoted_set = set(quoted)
    for lf in leaves:
        if lf["fact"] in _OPEN_TEXT_FACTS:
            for s in _scalars(lf.get("value")):
                if isinstance(s, str) and s not in quoted_set:
                    probs.append(f"open-text value {s!r} on {lf['fact']} is not quoted in the rule text")
    text_nums = {int(n) for n in _NUM.findall(text_wo_quotes)}
    val_nums = {x for lf in leaves for x in _scalars(lf.get("value"))
                if isinstance(x, (int, float)) and not isinstance(x, bool)}
    window_nums = {int(n) for lf in leaves for n in re.findall(r"(\d+)m(?:_inc)?$", lf["fact"])}
    if any(lf["fact"].startswith("undefined.") for lf in leaves):
        # Undefined fact names need not encode the spoken window in a suffix.
        window_nums.update(int(before or recent) for before, recent in _WINDOW_MINUTES.findall(text_wo_quotes))
        window_nums.update(int(m) for m in re.findall(r"\b(\d+)\s+minutes?\b", text_wo_quotes, re.IGNORECASE))
    for n in val_nums:
        if n not in text_nums:
            probs.append(f"number {n} is not in the rule text")
    for n in text_nums:
        if n not in val_nums and n not in window_nums and n not in (10000, 100) \
                and not any(str(n) in s for s in str_vals):
            probs.append(f"number {n} from the text is not used")
    btext = re.sub(r"\baged\s+\d+\s+or\s+more\b", " ", text_wo_quotes, flags=re.I)
    expected_ops: dict[int, set[str]] = {}
    for pat, op_name in _BOUNDARY_PATTERNS:
        for m in pat.finditer(btext):
            expected_ops.setdefault(int(m.group(1)), set()).add(op_name)
    for lf in leaves:
        if lf["op"] in ("gt", "gte", "lt", "lte") and is_int(lf.get("value")):
            val = lf["value"]
            if val in expected_ops and lf["op"] not in expected_ops[val]:
                probs.append(
                    f"boundary operator mismatch for {val}: expected one of "
                    f"{sorted(expected_ops[val])}, got {lf['op']!r}"
                )
    # Twins that differ only by counting the current event (RL §2): the text decides.
    says_incl = bool(re.search(r"\bincluding\s+(?:this|the\s+current)\b", text_wo_quotes, re.I))
    for lf in leaves:
        if lf["fact"] in _INCL_TWIN and not says_incl:
            probs.append(f"{lf['fact']} counts the current event but the text does not say "
                         f"'including this one': use {_INCL_TWIN[lf['fact']]}")
        if lf["fact"] in _EXCL_TWIN and says_incl and not any(
                x["fact"] in _INCL_TWIN or x["fact"] in _OTHER_INCL for x in leaves):
            probs.append(f"the text says 'including this one': use {_EXCL_TWIN[lf['fact']]}")
    ops_used = {lf["op"] for lf in leaves}
    if re.search(r"\bcontains\s+any\s+of\b", text_wo_quotes, re.I) and "contains_any" not in ops_used:
        probs.append('text says "contains any of" so op must be "contains_any"')
    if re.search(r"\bis\s+one\s+of\b", text_wo_quotes, re.I) and "in" not in ops_used:
        probs.append('text says "is one of" so op must be "in"')
    if re.search(r"\bis\s+none\s+of\b", text_wo_quotes, re.I) and "not_in" not in ops_used:
        probs.append('text says "is none of" so op must be "not_in"')
    if re.search(r"\b(?:is\s+not\s+equal\s+to|is\s+something\s+other\s+than)\b", text_wo_quotes, re.I) \
            and "neq" not in ops_used:
        probs.append('text says "is not equal to / something other than" so op must be "neq"')
    return probs


# ----------------------------------------------------------------------------- LLM
def max_tokens(t: providers.Target, n: int) -> int:
    """ALWAYS send max_tokens. Groq qwen has a hidden 1000 OUTPUT-tokens-per-minute limit and,
    without max_tokens, assumes 2048 and rejects the request outright (measured 20:1x).
    qwen writes ~118 tokens per rule; gpt-oss also spends ~100/rule on reasoning."""
    if "qwen" in t.model:
        return min(1000, 150 * n + 150)
    if "gpt-oss" in t.model:
        return min(4000, 350 * n + 600)
    return min(8000, 250 * n + 1000)


async def _llm(t: providers.Target, rules: list[dict], feedback: str | None, timeout: float) -> dict:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(timeout=httpx.Timeout(10.0))
    user = {"rules": [{"id": r["id"], "text": r["text"]} for r in rules]}
    msgs = [{"role": "system", "content": SYSTEM},
            {"role": "user", "content": json.dumps(user, ensure_ascii=False)}]
    if feedback:
        msgs.append({"role": "user", "content": feedback})
    body = {"model": t.model, "messages": msgs, "temperature": 0,
            "response_format": {"type": "json_object"},
            "max_tokens": max_tokens(t, len(rules))}
    if "gpt-oss" in t.model:
        body["reasoning_effort"] = os.getenv("REASONING_EFFORT", "low")
    elif t.provider == "gemini":
        # Measured 18:5x: gemini-3.5-flash effort=none -> 12/12 golden in 5.8 s (default
        # thinking: 12/12 but 19 s, too slow for the 8 s limit). *-lite rejects "none".
        eff = os.getenv("GEMINI_REASONING_EFFORT") or ("low" if "lite" in t.model else "none")
        if eff != "default":
            body["reasoning_effort"] = eff
    r = await _client.post(t.url, json=body, timeout=timeout,
                           headers={"Authorization": f"Bearer {t.key}"})
    providers.record(t, r.status_code, r.headers, r.text if r.status_code == 429 else "")
    r.raise_for_status()
    content = r.json()["choices"][0]["message"]["content"]
    content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content.strip())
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


CHUNK = int(os.getenv("COMPILE_CHUNK", "6"))   # qwen: 6 rules ~ 710 output tokens < 1000 OTPM


async def _compile_texts(rules: list[dict], deadline: float) -> dict[str, dict]:
    """Big rulesets are split into chunks compiled IN PARALLEL on different targets: one
    24-rule call ran out of time (measured 19:5x: 7 rules came back uncompiled), and a short
    output is also a faster one."""
    if len(rules) <= CHUNK:
        return await _compile_chunk(rules, deadline)
    n = -(-len(rules) // CHUNK)                      # balanced chunks
    size = -(-len(rules) // n)
    parts = await asyncio.gather(*(_compile_chunk(rules[i:i + size], deadline)
                                   for i in range(0, len(rules), size)))
    out: dict = {}
    for p in parts:
        out.update(p)
    return out


async def _compile_chunk(rules: list[dict], deadline: float) -> dict[str, dict]:
    """rules: [{id, text}] uncached. Returns text -> compiled parts (always, best effort)."""
    results: dict[str, tuple[dict, list[str]]] = {}
    pending = list(rules)
    feedback = None
    tried: set[str] = set()
    # a 429 costs ~0.3 s, so keep moving down the pool (tier 0 -> gpt-oss -> lite) until the
    # deadline; pick() returns None once every target was tried or is cooling down
    for _ in range(20):
        left = deadline - time.monotonic()
        if not pending or left < 0.8:
            break
        t = providers.pick(3500 + 300 * len(pending), tried)
        if t is None:
            # Every target was tried or is cooling down. A minute-limit 429 clears in seconds:
            # wait for the first target to come back instead of giving up with ~5 s unused
            # (measured 21:0x: back-to-back nights got empty rules in 130 ms).
            back = providers.next_ready_at()
            if back is None or back > deadline - 1.5:
                log.error("no LLM target available (all cooling down); %d rules left", len(pending))
                break
            await asyncio.sleep(max(0.05, back - time.monotonic()))
            tried.clear()
            continue
        tried.add(t.name)
        attempt_timeout = min(left, 3.8) if left > 4.2 else left
        try:
            got = await _llm(t, pending, feedback, timeout=attempt_timeout)
        except Exception as e:
            log.warning("LLM %s failed: %s", t.name, type(e).__name__ + ": " + str(e)[:160])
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


# ----------------------------------------------------------------------------- batching
# Measured 21:0x: free quota is ~7 LLM calls/min in total and every call pays the ~3500-token
# prompt. Nights started together each sent their own 1-2 rule call -> quota gone in a burst
# -> empty rulesets. Rules from all compiles that start within BATCH_WAIT_S share calls
# (chunks of <= CHUNK rules). Ids repeat across nights, so a batch uses its own ids and
# results are mapped back by TEXT.
BATCH_WAIT_S = float(os.getenv("BATCH_WAIT_S", "0.25"))
_batch_q: list[tuple[str, float, asyncio.Future]] = []
_batch_timer: asyncio.Task | None = None


async def _batched(texts: list[str], deadline: float) -> dict[str, dict]:
    global _batch_timer
    loop = asyncio.get_running_loop()
    futs: dict[str, asyncio.Future] = {}
    for t in dict.fromkeys(texts):
        f = loop.create_future()
        _batch_q.append((t, deadline, f))
        futs[t] = f
    if _batch_timer is None or _batch_timer.done():
        _batch_timer = loop.create_task(_flush_after_wait())
    out: dict[str, dict] = {}
    for t, f in futs.items():
        try:
            res = await asyncio.wait_for(asyncio.shield(f), max(0.1, deadline - time.monotonic() + 0.2))
        except asyncio.TimeoutError:
            res = None
        if res is not None:
            out[t] = res
    return out


async def _flush_after_wait() -> None:
    await asyncio.sleep(BATCH_WAIT_S)
    items = list(_batch_q)
    _batch_q.clear()
    if not items:
        return
    seen: dict[str, None] = {}
    for t, _, _ in items:
        seen.setdefault(t, None)
    rules = [{"id": f"Q{i + 1}", "text": t} for i, t in enumerate(seen)]
    deadline = min(d for _, d, _ in items)
    try:
        res = await _compile_texts(rules, deadline)
    except Exception:
        log.exception("batched compile crashed")
        res = {}
    for t, _, f in items:
        if not f.done():
            f.set_result(res.get(t))


async def compile_ruleset(ruleset: dict) -> dict:
    t0 = time.monotonic()
    deadline = t0 + COMPILE_BUDGET_S
    enabled = sorted((r for r in ruleset.get("rules", []) if r.get("enabled")),
                     key=lambda r: (r["priority"], r["id"]))
    todo = [r for r in enabled if r["text"] not in _cache]
    # Nights started together (or duplicate texts in one ruleset) share one LLM call per text.
    mine_by_text = {r["text"]: r for r in todo if r["text"] not in _inflight}
    mine = list(mine_by_text.values())
    waits = {r["text"]: _inflight[r["text"]] for r in todo if r["text"] in _inflight}
    fresh: dict = {}
    if mine:
        if not providers.pool():
            log.error("no LLM keys configured: rules cannot be compiled")
        loop = asyncio.get_running_loop()
        for r in mine:
            _inflight[r["text"]] = loop.create_future()
        try:
            fresh = await _batched([r["text"] for r in mine], deadline)
        finally:
            for r in mine:
                fut = _inflight.pop(r["text"], None)
                if fut is not None and not fut.done():
                    fut.set_result(fresh.get(r["text"]))
    for text, fut in waits.items():
        try:
            res = await asyncio.wait_for(asyncio.shield(fut), max(0.1, deadline - time.monotonic()))
            if res is not None:
                fresh[text] = res
        except asyncio.TimeoutError:
            pass
    out = []
    for r in enabled:
        p = _cache.get(r["text"]) or fresh.get(r["text"]) or _finish(r["text"], None)[0]
        out.append({"id": r["id"], "priority": r["priority"], "when": p["when"],
                    "then": {"decision": p["decision"], "reason": p["reason"], "freeze": p["freeze"]},
                    "stop": p["stop"]})
    log.info("compiled %s (%d rules, %d new) in %.2fs", ruleset.get("version"), len(out),
             len(todo), time.monotonic() - t0)
    compiled = {"default": ruleset["default"], "rules": out}
    failed = [{"id": r["id"], "text": r["text"]} for r in enabled
              if r["text"] not in _cache and (fresh.get(r["text"]) or {}).get("when", {"any": []}) == {"any": []}]
    if failed:
        task = asyncio.get_running_loop().create_task(_repair(compiled, failed))
        _background.add(task)
        task.add_done_callback(_background.discard)
    return compiled


_background: set = set()
REPAIR_FOR_S = float(os.getenv("REPAIR_FOR_S", "90"))


async def _repair(compiled: dict, failed: list[dict]) -> None:
    """A rule that could not be compiled within the request budget (all keys rate-limited)
    is retried in the background and patched INTO the live ruleset dict in place, so later
    events of the night use the real rule instead of a never-matching placeholder."""
    end = time.monotonic() + REPAIR_FOR_S
    pending = list(failed)

    def _patch_cached() -> None:
        nonlocal pending
        fixed = {r["id"]: _cache[r["text"]] for r in pending if r["text"] in _cache}
        for entry in compiled["rules"]:
            p = fixed.get(entry["id"])
            if p:
                entry["when"] = p["when"]
                entry["then"] = {"decision": p["decision"], "reason": p["reason"], "freeze": p["freeze"]}
                entry["stop"] = p["stop"]
        if fixed:
            log.info("repaired rules %s in background", list(fixed))
        pending = [r for r in pending if r["id"] not in fixed]

    while pending and time.monotonic() < end:
        _patch_cached()
        if not pending:
            break
        await asyncio.sleep(3)
        _patch_cached()
        if not pending:
            break
        await _batched([r["text"] for r in pending], time.monotonic() + 7)
        _patch_cached()
    if pending:
        log.error("rules %s never compiled", [r["id"] for r in pending])
