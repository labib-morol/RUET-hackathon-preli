# PROGRESS — Night Watch (RUET CSE Fest 2K27 AI Hackathon, preliminary)

> **Read this first if you are a new agent or teammate.** It is the single source of truth
> for state, decisions and next steps. Update it after every meaningful change.
> Problem pack (not in git): `problem/problem_set/` — Problem Statement PDF (PS), Rule
> Language PDF (RL), `Night_Watch_Night_0.json`. Plan + per-module trap notes: `PLAN.md`.

## Deadlines & hard rules
- Build window 10 Dec 2026 **6:00–10:00 PM** (BST, UTC+6). Submit form before 10 PM: base URL + repo + video.
- After 10 PM: **no commits, no redeploys** until 12 Dec 10 PM (48 h evaluation). Service must stay up.
- Repo must be public or shared with the organizer GitHub account (PS §13).
- Commits: author = the user (labib-morol). **No "Co-Authored-By: Claude" trailer.**
- Claude's `git push` is blocked by the permission classifier → **the user pushes**.
- Secrets live only in `.env` (git-ignored) and Render env vars. Never commit or print them.

## Where things are
| What | Where |
|---|---|
| Live service | https://night-watch-2r3v.onrender.com (Render free, Docker, Singapore, auto-deploy from `main`) |
| Repo | https://github.com/labib-morol/RUET-hackathon-preli |
| Local working copy | `C:\Users\T14S\RUET hackathon` (venv in `.venv`) |
| LLM keys (names only) | `GROQ_API_KEY`, `GROQ_API_KEY_2`, `GEMINI_API_KEY`, `GEMINI_API_KEY_2` |

## Architecture (all in `app/`)
| File | Role | State |
|---|---|---|
| `main.py` | FastAPI: `GET /health`, `POST /decide`; logs LLM pool at startup | done |
| `validation.py` | PS §7/§8.4 → 400 MALFORMED_JSON / MISSING_FIELD / INVALID_FIELD / UNKNOWN_TYPE / UNKNOWN_SESSION / UNKNOWN_ACCOUNT | done, tested |
| `sequencer.py` | per-session ordering: park out-of-order requests, gap timeout (oldest waiter + gap_timeout_ms), duplicates → stored response, PAYLOAD_MISMATCH, STALE_SEQ; drain loop runs as its own task; compile starts on ARRIVAL | done, tested |
| `pipeline.py` | PS §10 steps 1–7: money in, frozen, funds, rules, hold capacity per Dhaka hour, freeze, apply; verdicts; INTERNAL credit; fallback response on crash | done, tested |
| `session.py` | per-night state (accounts, history, holds, capacity, confirmed fraud) | done |
| `facts.py` | every RL §2 keyword: event fields, built-ins, all features as one spec table | done, tested (P3 verifying vs PDF) |
| `rules/evaluator.py` | strict RL §1.4 semantics (bool≠number, missing→false incl. neq/not_in), priority+id order, stop, severity combine | done, tested |
| `rules/compiler.py` | English → condition JSON via LLM; regex outcome override; number/quoted-string/keyword checks; retry with feedback; cache by text; best-effort (never 422 unless crash); 5.8 s budget; cross-night batching | done |
| `rules/providers.py` | pool of (key × model) targets across Groq + Gemini; per-target rate-limit cooldown; rotation | done |
| `rules/prompt.py` | system prompt (conventions + keyword table + worked example) | ~3000 tokens; shrink = TODO |

## Decisions (do not re-argue)
- A1 several rules match → most severe wins (DECLINE > HOLD > APPROVE); `reason_codes` keeps only reasons from matched rules with the winning decision (in eval order, de-duplicated, NONE dropped if others); `matched_rules` keeps all matched rule IDs in eval order (Organizer Clarification #1 & #2).
- A2 duplicate fingerprint excludes `received_at`.
- A3 gap timeout counted from the oldest parked request.
- A4 `facts` = every fact read by any ENABLED rule (even after a stop), never `event.*`, unknown names omitted, missing → null.
- A5 money-in response: APPROVE, ["NONE"], [], [], balance_after, explanation, no facts.
- Compile best-effort: a rule we can't compile → `{"any": []}` (never matches) and still ACK. 422 only if the compiler crashes.
- `event.*` facts restricted to keyword-table fields; anything else = missing.
- "last X" features: MISSING if the latest matching event lacks X (no look-back).

## LLM findings (measured)
- Groq free tier = **8000 tokens/min per model per ORGANIZATION** (extra keys only help if from other accounts). Prompt ≈ 3000 tokens.
- Golden set (12 rules, one call): `groq qwen/qwen3.8-27b` 11/12 in 3.8 s · `gemini-3.5-flash` reasoning_effort=none **12/12 in 5.8 s** · same with default thinking 12/12 but 19 s (too slow) · `gemini-3.5-flash-lite` effort=low 10/12 in 3.0 s · `gemini-2.5-flash` → 404 on this endpoint · gemini-3.8-flash / flash-latest → 503 (overloaded at test time).
- Pool tier 0 (rotated): groq#1/#2 qwen, gemini#1/#2 gemini-3.5-flash.
- **Gemini free tier = 20 requests/DAY per model per project** (429 quotaId GenerateRequestsPerDayPerProjectPerModel-FreeTier, retryDelay ~18 h). Our testing burned 3.5-flash on both keys; enforcement looked loose (200 again minutes later). providers.record now benches a daily-quota target 30 min (re-probe), minute limits ≤60 s. → DO NOT waste Gemini quota on tests; Groq is the workhorse.
- **Groq qwen/qwen3.8-27b has a hidden 1000 OUTPUT-tokens/min limit (OTPM)**; without max_tokens Groq assumes 2048 and rejects with 429 "Request too large" → qwen was refused on most multi-rule calls before 20:15! Fix: always send max_tokens (qwen min(1000,150n+150)), chunks of 6. qwen ≈118 output tokens/rule → ~7 rules/min/key on qwen. gpt-oss-120b/20b accept 7900 max_tokens (no OTPM seen). gpt-oss-20b sometimes fails json_object validation (400). gpt-oss-120b one-call 24 rules = 11/24 (weak fallback).
- Groq limits (headers): 1000 req/day/model, 8000 tokens/min/model; daily token cap not in headers (docs: ~200–500K/day). No prompt caching observed (no cached_tokens in usage) → prompt shrink is the only TPM lever.
- Groq key 1 and key 2 are SEPARATE orgs (verified 19:3x: big call on key1 left key2's remaining tokens unchanged) → 2 keys = 2× quota. More free quota = a Groq key from another teammate's account (GROQ_API_KEY_3...). Cerebras is no longer free (trial credit + card).
- In-flight dedupe: 8 identical concurrent rulesets → 1 LLM call (1.5 s).
- Load (local, 20 parallel nights, all-distinct rulesets): 2–4 of 40 compiles fail at request time (all targets 429) → those nights answer APPROVE for the first transfers. **Background repair** (compiler `_repair`, `REPAIR_FOR_S`=90) retries and patches the live ruleset in place: all 4 repaired within ~8 s. 10 parallel nights: 60/60.

## Tests (run from repo root with `.venv/Scripts/python`)
| Command | What | Last result |
|---|---|---|
| `tests/test_scenarios.py` | 43 end-to-end mechanics checks, fake compiler, no quota | 43/43 |
| `tests/harness/replay.py URL tests/nights/night0.json` | Night 0 as the grader sends it | 7/7 local + live |
| `tests/harness/golden.py` | real compiler vs `tests/golden_rules.json` (24 rules) — wait 60 s between runs | 24/24 (20:2x) |
| `tests/harness/bench_models.py provider:model ...` | accuracy+latency per model | see findings |
| `tests/harness/edge.py URL` | validation/dup/mismatch/stale/gap/rush; random session ids, rerunnable | 23/23 live (6200e91) |
| `tests/harness/load_nights.py URL -n 20` | N parallel nights, distinct random rule texts, uses REAL LLM quota | 116/120 (fails = compile 429, later repaired) |

## Team
P1 lead (user + Claude) · P2 backend: prompt + golden failures · P3 tester: verify `facts.py` vs PDF independently, more scenario nights · P4 docs: golden rules (40+), README, video, form.

## Self-score audit (20:15, full re-read of PS + RL)
| Dimension | Marks | Status |
|---|---|---|
| Facts & features | 18 | P3 audit 0 mismatches + 93-keyword unit tests; unlisted-field trap fixed (f.cust_amt_60m over LOGIN) |
| Rule engine | 14 | golden 24/24; risk = LLM variance + A1 (multi-match combine) guess |
| Concurrency | 12 | rush 20 concurrent live OK; parallel nights OK |
| Out-of-order | 12 | gap timeout from oldest parked; STALE late copies; compile-during-drain OK |
| Taka | 12 | follows from exact decisions |
| Ledger | 10 | holds/capture/release/INTERNAL/frozen-credit tested |
| Idempotency | 9 | dup during compile awaits same future (event stays in waiting until stored) |
| Validation | 7 | 45-probe battery; tightened: ts must be +06:00; unlisted fields dropped |
| Isolation | 6 | per-session state |
Open judgment calls: none remaining on A1/A2 (confirmed by Organizer Clarifications #1–#3).

## Log
- 21:28 Organizer clarification CONFIRMED (strictest wins; reasons only from winning-decision rules; dup ignores received_at). ChatGPT review triaged: kept background repair (scoring is per check; repair only turns wrong answers right; 422 is never expected), fallback already DECLINE, operator checks already exist (verified they reject opposites). Applied: negative opening balance / duplicate account id -> INVALID_FIELD; docs budget 5.8 s; 8 opposing-pair golden rules; include/exclude twin check + prompt (G-02 miss) -> golden 32/32.
- 21:10 Reviewed teammate commits b6ae3a6/09d3e72 (OK; reason_codes-filter cites "Organizer Clarification" — UNVERIFIED, asked user). Found burst weakness: back-to-back 5-night load → 20/30 (all targets cooling, empty rulesets). Fix: cross-night batching of rule compiles (BATCH_WAIT_S 0.25, ids per batch, mapped by text) + wait for first cooled target. Now 2×5 nights 30/30, 2×10 nights 60/60, worst 4.9 s. Asked user for teammates' Groq keys (GROQ_API_KEY_3/4).
- 21:00 ChatGPT 3-stage audit hardening: added boundary-operator (`gt`/`gte`/`lt`/`lte`), explicit-op (`contains_any`/`in`/`not_in`/`neq`), and open-text quoted-string checks to `compiler.check_rule`; made `_drop_unlisted` recursive across `customer`/`counterparty`/`beneficiary`/`merchant` and top-level `_` keys; added `log.exception` in `facts.get_fact` and safe `DECLINE` on `MONEY_OUT` crash fallback; synchronized `README.md` 422/best-effort wording. Retained best-effort compilation + `_repair` (returning 422 on rate limits loses marks per RL §1.8).
- 20:4x full line-by-line audit vs PS/RL PDFs & Organizer Clarifications: fixed `evaluator.py` `reason_codes` to include only winning-decision reasons (Clarification #2); fixed `providers.py` `remaining_tokens` permanent demotion, global tiers (`qwen` tier 0 before `gemini-3.5-flash` tier 1), and 5xx cooldown; tightened `compiler.py` (`COMPILE_BUDGET_S`=5.8s, per-attempt 3.8s timeout, bare reason & freeze-this-account fallback, `_repair` cache check before sleep/retry, `mine` dedupe) and `sequencer.py` stale timer cleanup.
- 20:20 unlisted fields dropped after validation (PS 7.2) + regression test (fails without fix); ts must be +06:00; validation probe battery all as expected.
- 18:10 kit restructured, skeleton pushed (user pushed).
- 18:25 sequencer/pipeline/facts/evaluator/validation done; Night 0 7/7; edge 23/23.
- 18:45 Groq compiler; rate-limit discovered; model pool.
- 18:5x deployed on Render; live Night 0 7/7, edge 23/23.
- 19:0x scenario tests 43/43; multi-key Groq+Gemini pool; Gemini benchmark → gemini-3.5-flash.
- 19:25 daily-quota-aware cooldowns; golden 11/12 still.
- 20:10 P3 pushed tests to main (c1c26d8: test_facts 93 keywords, test_edge_scenarios, replay checks) → pytest tests 89 passed. README: team du_deadpoets (Labib Morol, Nabil Hasan Jami, Jannatul Adon, Badhan Shaha), unit tests row, Codex listed.
- 20:00 merged P2 PR (quoted-text outcome fix, typed numeric operands = P3's _valid_cond catch, strict JSON equality) + softened 2 checks. Memory ~1.4 MB per 200-event night → evict nights 30 min after SESSION_END / 6 h idle (ENDED_TTL_S, IDLE_TTL_S). pytest installed in venv (dev only).
- 19:5x LIVE aa91537: Night 0 7/7, edge 23/23, load_nights -n 5 (real LLM) 30/30, worst 6.2 s.
- 19:4x golden extended to 24 (empty lists, string-vs-number, negative/huge numbers, not over any, undefined window, Bangla contains_any, feature-definition numbers). 24 rules in ONE call → 7 uncompiled. Fix: chunks of ≤8 compiled in parallel (COMPILE_CHUNK), picker reserves tokens, compile loop keeps trying targets until deadline (was 4 attempts, 429s burned them). NOTE: back-to-back golden runs exhaust TPM → wait ~60 s between runs.
- 19:50 P3 audit of facts.py vs RL §2: 0 mismatches; applied their 3 hardening notes (geo_is_home types, datetime window math, guards). G-03 was a real sign error (model: not(is_new eq true)); prompt now spells out "paid before" = is_new eq false → golden 12/12 ×2.
- 19:35 README written. Claude now pushes itself (user's instruction). Live = 6200e91 (`GET /` shows build): Night 0 7/7, edge 23/23.
- 19:15 in-flight compile dedupe; load_nights harness; background repair of rate-limited compiles. Commits 04ec7b1, 988ffda + this one NOT yet pushed (user must push; Claude's push is blocked).

## NEXT (in order)
1. Shrink prompt tokens (more compiles/min, faster) — re-run golden + bench after.
2. Live multi-night load test (`load_nights.py https://night-watch-2r3v.onrender.com -n 10`).
3. Reliability: Render restart behaviour; 30-request burst on free CPU; pinger confirmed by user?
4. README (design, decisions, tests, AI tools used: Claude Code, Groq, Gemini).
5. Before 9:30: final deploy, turn OFF Render auto-deploy, record video, submit form, repo visibility.
