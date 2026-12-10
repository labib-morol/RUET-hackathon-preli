"""
LLM provider pool for the rule compiler: several API keys x several models, across Groq and
Gemini (both via OpenAI-compatible chat endpoints).

Keys (any of these forms; values never logged):
    GROQ_API_KEY, GROQ_API_KEY_2, GROQ_API_KEY_3 ...   or  GROQ_API_KEYS=k1,k2
    GEMINI_API_KEY, GEMINI_API_KEY_2 ...                or  GEMINI_API_KEYS=k1,k2
Models (comma lists, best first; position = tier):
    GROQ_MODELS    default qwen/qwen3.8-27b,openai/gpt-oss-120b,openai/gpt-oss-20b
    GEMINI_MODELS  default gemini-3.5-flash,gemini-3.5-flash-lite
Every (key, model) pair is one Target with its own rate-limit state. pick() returns the
best-tier target that is not cooling down, rotating between equal-tier targets so load
spreads over all keys.
"""
from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass, field

ENDPOINTS = {
    "groq": "https://api.groq.com/openai/v1/chat/completions",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
}
DEFAULT_MODELS = {
    "groq": "qwen/qwen3.8-27b,openai/gpt-oss-120b,openai/gpt-oss-20b",
    "gemini": "gemini-3.5-flash,gemini-3.5-flash-lite",
}


@dataclass
class Target:
    provider: str
    key_no: int
    key: str = field(repr=False)
    model: str
    tier: int
    cooldown_until: float = 0.0
    remaining_tokens: int | None = None
    remaining_reset_at: float = 0.0
    last_used: float = 0.0

    @property
    def name(self) -> str:
        return f"{self.provider}#{self.key_no}:{self.model}"

    @property
    def url(self) -> str:
        return ENDPOINTS[self.provider]


def _dotenv() -> dict[str, str]:
    """Local dev convenience: read .env (never committed). Real env vars win."""
    out: dict[str, str] = {}
    path = os.path.join(os.path.dirname(__file__), "..", "..", ".env")
    try:
        for line in open(path, encoding="utf-8"):
            line = line.strip()
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip().strip('"').strip("'")
    except OSError:
        pass
    return out


def _keys(prefix: str, env: dict[str, str]) -> list[str]:
    keys: list[str] = []
    for name in sorted(env):
        if name == f"{prefix}_API_KEYS":
            keys += [k.strip() for k in env[name].split(",") if k.strip()]
        elif re.fullmatch(rf"{prefix}_API_KEY(_\d+)?", name) and env[name].strip():
            keys.append(env[name].strip())
    seen, uniq = set(), []
    for k in keys:
        if k not in seen:
            seen.add(k)
            uniq.append(k)
    return uniq


_POOL: list[Target] | None = None


def _tier(provider: str, model: str, idx: int) -> int:
    """Global tier order across providers: qwen (fast + accurate) -> gemini-flash (burst
    shield, 20/day) -> gpt-oss-120b -> gemini-flash-lite -> gpt-oss-20b."""
    if "qwen" in model:
        return 0
    if provider == "gemini" and "lite" not in model:
        return 1
    if "gpt-oss-120b" in model:
        return 2
    if provider == "gemini" and "lite" in model:
        return 3
    if "gpt-oss-20b" in model:
        return 4
    return idx + 2


def pool() -> list[Target]:
    global _POOL
    if _POOL is None:
        env = {**_dotenv(), **os.environ}
        targets: list[Target] = []
        for provider, prefix in (("groq", "GROQ"), ("gemini", "GEMINI")):
            models = [m.strip() for m in env.get(f"{prefix}_MODELS", DEFAULT_MODELS[provider]).split(",")
                      if m.strip()]
            for ki, key in enumerate(_keys(prefix, env), 1):
                for tier, model in enumerate(models):
                    targets.append(Target(provider, ki, key, model, _tier(provider, model, tier)))
        _POOL = targets
    return _POOL


def summary() -> str:
    return ", ".join(t.name for t in pool()) or "NO LLM KEYS CONFIGURED"


def next_ready_at() -> float | None:
    """Monotonic time at which the first cooling-down target is usable again (None: no pool).
    Daily-quota targets (cooldown >= 10 min) are ignored."""
    now = time.monotonic()
    soon = [t.cooldown_until for t in pool() if t.cooldown_until - now < 600]
    return max(now, min(soon)) if soon else None


def pick(need_tokens: int, exclude: set[str]) -> Target | None:
    now = time.monotonic()
    for t in pool():
        if t.remaining_tokens is not None and t.remaining_reset_at and now >= t.remaining_reset_at:
            t.remaining_tokens = None
            t.remaining_reset_at = 0.0
    ready = [t for t in pool() if t.cooldown_until <= now and t.name not in exclude]
    if not ready:
        return None
    # prefer: enough tokens left (when known) > better tier > least recently used
    ready.sort(key=lambda t: (t.remaining_tokens is not None and t.remaining_tokens < need_tokens,
                              t.tier, t.last_used))
    t = ready[0]
    t.last_used = now
    if t.remaining_tokens is not None:     # reserve now so parallel chunks spread out;
        t.remaining_tokens -= need_tokens  # the response headers overwrite it
        if t.remaining_reset_at <= now:
            t.remaining_reset_at = now + 60.0
    return t


def parse_reset(v: str | None, default: float = 20.0) -> float:
    """'54.1s', '1m26.4s', '120ms', '7' -> seconds."""
    if not v:
        return default
    v = v.strip()
    if re.fullmatch(r"[\d.]+", v):
        return float(v)
    m = re.fullmatch(r"(?:(\d+)m(?!s))?(?:([\d.]+)s)?(?:([\d.]+)ms)?", v)
    if not m or not any(m.groups()):
        return default
    mins, secs, ms = m.groups()
    return int(mins or 0) * 60 + float(secs or 0) + float(ms or 0) / 1000


def _body_delay(body: str) -> float:
    """Gemini puts the wait in the JSON body ("retryDelay": "67363s") and names the quota;
    a per-DAY quota means the target is gone for hours, not seconds (measured 19:2x: 3.5-flash
    free tier = 20 requests/day/model/project)."""
    m = re.search(r'"retryDelay"\s*:\s*"(\d+(?:\.\d+)?)s"', body or "")
    return float(m.group(1)) if m else 0.0


def record(t: Target, status: int, headers, body: str = "") -> None:
    rem = headers.get("x-ratelimit-remaining-tokens")
    if rem is not None:
        try:
            t.remaining_tokens = int(rem)
            t.remaining_reset_at = time.monotonic() + parse_reset(
                headers.get("x-ratelimit-reset-tokens"), 60.0)
        except ValueError:
            pass
    if status == 429:
        wait = parse_reset(headers.get("retry-after") or headers.get("x-ratelimit-reset-tokens"))
        wait = max(wait, _body_delay(body))
        daily = "PerDay" in (body or "") or "per day" in (body or "").lower()
        # minute limits: short bench; daily limits: re-probe every 30 min (cheap fast 429)
        t.cooldown_until = time.monotonic() + (min(wait or 1800, 1800.0) if daily else min(wait, 60.0))
    elif status in (401, 403):        # bad key: park it for a long time
        t.cooldown_until = time.monotonic() + 3600
    elif status >= 500:
        t.cooldown_until = time.monotonic() + 15.0
