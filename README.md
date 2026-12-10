# Night Watch: a real-time fraud rule engine for a bank's risk desk

**Live API:** https://night-watch-2r3v.onrender.com · `GET /health` → 200
**Team:** du_deadpoets: Labib Morol, Nabil Hasan Jami, Jannatul Adon, Badhan Shaha

## What it does
The risk desk writes fraud rules in plain English. Night Watch turns each rule into an exact,
typed condition tree with an LLM, then decides every event of a night (logins, transfers,
cash-outs, card payments, salary credits, analyst verdicts…) in strict sequence order. It
keeps each account's ledger, holds, freezes and per-hour hold capacity correct even when
events arrive out of order, duplicated, or not at all.

The LLM is used **only** to translate English into a condition tree. Every decision, fact and
taka is computed by deterministic code.

## Endpoints
| Method | Path | Purpose | Success | Errors |
|--------|------|---------|---------|--------|
| GET | `/health` | liveness | 200 | none |
| POST | `/decide` | one event of a night | 200 decision / ACK | 400 `MALFORMED_JSON` `MISSING_FIELD` `INVALID_FIELD` `UNKNOWN_TYPE` `UNKNOWN_SESSION` `UNKNOWN_ACCOUNT` · 409 `PAYLOAD_MISMATCH` `STALE_SEQ` · 422 `COMPILATION_FAILED` (only on fatal compiler crash; rate-limited rules use best-effort + background repair) |

## How a request flows
```
POST /decide ─► validation.py ─► Sequencer (per session) ─► pipeline.py ─► JSON answer
                 strict types,     duplicate / mismatch /      money-in → frozen →
                 fixed check       stale checks; parks          funds → rules → hold
                 order             out-of-order events          capacity → freeze → ledger
```
| File | Responsibility |
|---|---|
| `app/validation.py` | Envelope → type → session → per-type fields → accounts. A bool is never a number, `"5"` is never `5`, timestamps must carry an offset. |
| `app/sequencer.py` | One per night. Processes seq 1, 2, 3… in order. Parks early arrivals, gives up on a missing seq after the gap timeout (measured from the oldest parked arrival), answers `STALE_SEQ` for late copies. Duplicates get the **exact first answer**. A changed payload gets `PAYLOAD_MISMATCH`. |
| `app/pipeline.py` | The decision pipeline and the ledger: available balance, holds (reserve → capture on LEGIT / release on FRAUD), INTERNAL transfers credit the receiver, frozen accounts still receive money. |
| `app/facts.py` | Every keyword of the rule language: event fields, built-ins (`account.balance`, `txn.hour` on the Dhaka clock, `counterparty.*`…) and all `f.*` features (windows, include/exclude current event, distinct counts). Never raises: a missing fact is `MISSING` and makes its leaf false. |
| `app/rules/evaluator.py` | Priority then id order, `stop` only when the rule matches, strict-typed operators (`contains_any` is NFC + case-folded). |
| `app/rules/compiler.py` | English → condition tree (see below). |
| `app/rules/providers.py` | Pool of LLM targets (several keys × models on Groq and Gemini) with per-target rate-limit tracking. |

## Design decisions
- **The LLM's answer is checked, never trusted.** After the model compiles a rule, the
  compiler checks that every keyword exists, that every quoted string and every number in the
  English text appears in the condition (window minutes must match the feature name), and that
  the outcome agrees with the outcome phrases. Decision, reason, freeze and stop are also read by
  regex from the fixed desk phrases and override the model. Any failure is sent back to the
  model as feedback for a retry.
- **Unknown concepts stay unknown.** If a rule mentions something the language doesn't define
  (e.g. a window that doesn't exist), the model must write `undefined.<name>`. That reads as
  missing, so the leaf is false. It must not substitute a lookalike keyword.
- **Compiling fits inside the 8 s limit.** The compile starts the moment
  `SESSION_START`/`RULES_UPDATE` arrives (even if it is parked out of order). It has a 5.8 s
  budget, rotates targets across providers, keys and models on 429s, caches compiled rule texts,
  shares one in-flight compile between nights that send the same rules at the same time, and
  batches the rules of nights that start together into shared LLM calls (the free quota is
  ~7 calls/min, each paying a ~3500-token prompt).
- **Rate limits don't cost correctness for long.** If every target is rate-limited, the rule
  is temporarily `{"any": []}` (never matches) and the night continues. A background task keeps
  retrying for 90 s and patches the real rule into the live ruleset in place.
- **Single worker, all state in memory.** Each night is an asyncio sequencer, so there are
  no locks across processes and no lost updates. 12 shuffled parallel nights give results
  identical to an in-order reference run.
- **Ambiguities we resolved:**
  | # | Question | Our choice |
  |---|---|---|
  | A1 | Several rules match with different decisions | **Confirmed by the organizers:** strictest decision wins (DECLINE > HOLD > APPROVE); `reason_codes` only from matched rules whose decision is the winning one, in evaluation order, de-duplicated |
  | A2 | Duplicate with a different `received_at` | **Confirmed by the organizers:** still a duplicate (fingerprint ignores `received_at`), not a mismatch |
  | A3 | Gap timeout start | Arrival of the oldest parked event |
  | A4 | `facts` for rules skipped by an earlier `stop` | Still listed: every fact any enabled rule reads; missing → `null` |
  | A5 | Money-in answer | APPROVE, `["NONE"]`, no matched rules, `balance_after`, no facts |

## Testing
| Command | What it checks | Result |
|---|---|---|
| `pytest tests/test_facts.py tests/test_edge_scenarios.py tests/test_compiler.py tests/test_evaluator.py` | Unit tests: every one of the 93 keywords (window edges `[t−W, t]`, include/exclude current event, key isolation, Dhaka midnight, `""` vs `null`), every operator and combining rule, compiler checks, and ASGI edge scenarios. No LLM quota used | 88/88 (+38 subtests) |
| `tests/test_scenarios.py` | 43 end-to-end checks in-process (fake compiler): verdict FRAUD/LEGIT, hold capacity per Dhaka hour, freeze, insufficient funds, INTERNAL, severity/stop/priority, facts shape, 422 + duplicate, features, 12 shuffled parallel nights vs in-order reference | 43/43 |
| `tests/harness/replay.py URL tests/nights/night0.json` | Night 0 sent exactly like the grader (concurrent waves, out of order) | 7/7 local and live |
| `tests/harness/golden.py` | Real LLM compiler vs 32 hand-written golden condition trees (empty lists, string-vs-number, negative and huge numbers, `not` over one condition vs a group, opposing boundary pairs, include/exclude twins, undefined windows, Bangla) | 32/32 |
| `tests/harness/load_nights.py URL -n 20` | 20 parallel nights with different random rule texts (real LLM) | 0 requests over 8 s; rate-limited rules repaired in background |
| edge script | duplicates, mismatch, gap timeout (1.5 s), STALE, every validation code, 20 concurrent transfers on one account | 23/23 live |

## Run locally
```bash
python -m venv .venv && .venv/Scripts/pip install -r requirements.txt
# .env: GROQ_API_KEY=...  (optional: GROQ_API_KEY_2, GEMINI_API_KEY, GEMINI_API_KEY_2)
.venv/Scripts/python -m uvicorn app.main:app --port 8000
.venv/Scripts/python tests/test_scenarios.py
.venv/Scripts/pip install pytest && .venv/Scripts/python -m pytest -q tests
.venv/Scripts/python tests/harness/replay.py http://127.0.0.1:8000 tests/nights/night0.json
```

## Stack & deployment
Python 3.12 · FastAPI · Uvicorn (single worker) · httpx · Docker · Render (Singapore).
LLMs: Groq (`qwen/qwen3.8-27b`, `openai/gpt-oss-120b`, `openai/gpt-oss-20b`) and Google Gemini
(`gemini-3.5-flash`, `gemini-3.5-flash-lite`) through their OpenAI-compatible endpoints.

## AI assistants used
- **Claude Code (Anthropic)**: planning, implementation, test harnesses, code review.
- **OpenAI ChatGPT / Codex**: rule-compiler hardening, unit tests, reviewing the spec.
- **Google Gemini**: reviewing the spec and test ideas.
- **Groq and Google Gemini LLMs**: at runtime, only to compile English rules into condition trees.
