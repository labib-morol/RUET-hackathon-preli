# NIGHT WATCH — Team Plan (6:10 PM → 10:00 PM)

Source of truth: `problem/problem_set/*.pdf` (statement + Rule Language). This plan gives
section numbers so you can check every claim. **PS** = Problem Statement, **RL** = Rule Language.

---

## 1. What we're building, in one paragraph

A single service with `GET /health` → `{"status":"ok"}` and `POST /decide`. The grader streams
"nights" (sessions) of banking events. For each event we: (1) validate it, (2) put it in
`seq` order (events arrive late, twice, out of order, or never), (3) keep each night's bank state
(balances, holds, freezes, history), (4) for money-out events, run the live fraud rules. The
rules arrive as **English sentences** that we compile into condition trees, using an **LLM** plus
our own deterministic checks. (5) We return the one correct JSON response. Each night is
scored on 9 dimensions (PS §11):

| Dimension | Marks | Owner |
|---|---|---|
| Facts & features | **18** | P3 |
| Rule engine (compile + evaluate) | **14** | P2 |
| Concurrency | 12 | P1 |
| Out-of-order handling | 12 | P1 |
| Consequences (Taka) | 12 | everyone: it falls out of applying the rules exactly |
| Ledger | 10 | P1 |
| Idempotency | 9 | P1 |
| Validation | 7 | P4 |
| Isolation | 6 | P1 |

---

## 2. UPDATE 6:25 PM: status and new assignments (replaces the old table below)

**Already built and tested** (Night 0 = 7/7, 23/23 edge cases): `sequencer.py`,
`pipeline.py`, `session.py`, `facts.py` (every keyword in the table), `rules/evaluator.py`,
`validation.py`, `tests/harness/replay.py`. **Still a stub: `rules/compiler.py`.** It only
knows the two Night 0 rules, and every other rule never matches.

| Person | NEW job |
|---|---|
| **P1 Lead** | Deploy now. Then build the LLM compiler with Claude Code, because the compiler decides the score now |
| **P2 Backend** | The compiler with P1: own the **prompt + deterministic checks** (regex for the outcome, numbers and quoted strings must match). Then review `evaluator.py` against RL §1.4 |
| **P3 Tester** | **Test `facts.py` independently.** Read the PDF row, write the expected value by hand, then run `pytest tests/test_facts.py`. Don't copy from the code. Write scenario nights in Night 0 format (`tests/nights/*.json`) for: verdicts (FRAUD/LEGIT), hold capacity per hour, freeze, INTERNAL transfers, confirmed_fraud |
| **P4 Docs** | The golden set: **40+ rule texts** in the desk's style, each with its expected compiled JSON (`tests/golden_rules.json`). Then try to break `validation.py` with one bad field per request. Then README + video |

## 2b. (old) Who does what

| Person | Module(s) | Files | Done when |
|---|---|---|---|
| **P1 — Lead (you + Claude Code)** | App skeleton and interfaces (first!), **sequencer** (order, gap timeout, duplicates, stale), **session state + pipeline + ledger** (balances, holds, capacity, freeze, verdicts, INTERNAL credit), integration, deploy | `app/main.py`, `app/session.py`, `app/sequencer.py`, `app/pipeline.py` | Night 0 replays green against the live URL; scenario nights for ledger and out-of-order handling pass |
| **P2 — Backend** | **Rule compiler** (English → condition JSON via LLM, with deterministic cross-checks, cache, timeout → 422) + **rule evaluator** (strict operator semantics, priority, stop, combining outcomes) | `app/rules/compiler.py`, `app/rules/prompt.py`, `app/rules/evaluator.py` | Every text in P4's golden set compiles to exactly the expected JSON; the evaluator unit tests pass |
| **P3 — Tester** | **Facts engine**: every built-in fact and feature in RL §2, table-driven, with a unit test per keyword. Then the **night replayer** and hand-built scenario nights | `app/facts.py`, `tests/test_facts.py`, `tests/harness/replay.py`, `tests/nights/*.json` | One test per keyword (window edges, inclusive vs exclusive, missing vs 0); replayer runs Night 0 with its waves |
| **P4 — Docs/Demo** | **Validation** (small and exact, PS §8.4). Then the **golden rule set** (rule texts written in the desk's style, with the compiled JSON expected for each), the ambiguity log, README, video, submission | `app/validation.py`, `tests/golden_rules.json`, `README.md`, video | All 6 error codes behave per §8.4; 40+ golden texts; form submitted by 9:50 |

Rule: **one owner per file.** Need a change in someone else's file? Ask them. Interfaces
(section 4) are fixed at 6:50 and don't change without telling everyone.

---

## 3. Timeline

| Time | P1 Lead | P2 Backend | P3 Tester | P4 Docs |
|---|---|---|---|---|
| **6:10–6:35** | Everyone reads **PS §5–§10 and RL §1, §1.7, §2**. P1 creates the repo, copies in the kit, adds `problem/` to `.gitignore` | read | read | read + ask the organizers for the *Participant Guidelines* PDF |
| 6:35–6:50 | Push the skeleton: stubs with the section 4 interfaces, `/decide` returns the plain ACK. **Deploy** and check `/health` over HTTPS | Get an **LLM API key**, set it as an env var on the host. Never commit it | Set up the venv, run the kit | Set up the venv, start `validation.py` |
| 6:50–8:00 | Sequencer + session state + pipeline/ledger | Compiler prompt (keyword table + conventions) → JSON. Evaluator | `facts.py`: built-ins, then features, then tests | Validation done by ~7:30 → golden rule texts |
| **8:00** | **INTEGRATION**: merge, deploy, replay Night 0 against the live URL | — | — | — |
| 8:00–9:00 | Out-of-order, duplicate and concurrency scenarios; fix | Run the golden set, fix prompt or checks; measure compile latency | Replayer + scenario nights (ledger, verdicts, freeze, capacity) | README draft, ambiguity log |
| 9:00–9:20 | Last fixes. **Final deploy by 9:20** | Last fixes | Full regression on the live URL | Video script ready |
| **9:30** | **CODE FREEZE** | | Final run ×2 against the live URL | Record the video from the live URL |
| 9:45 | Submit: base URL + repo + video | | | Check the video link in incognito |
| 10:00 | Repo public, or shared with the organizers' GitHub account (PS §13). **No commits or deploys after this, up to 12 Dec 10 PM.** | | | |

---

## 4. Interfaces (fixed at 6:50)

```python
# ---- app/validation.py  (P4) -------------------------------------------
def validate(raw: bytes, sessions: dict) -> tuple[dict | None, tuple[int, str] | None]:
    """Returns (event, None) or (None, (status, code)). Codes per PS §8.4:
    400 MALFORMED_JSON | MISSING_FIELD | INVALID_FIELD | UNKNOWN_TYPE | UNKNOWN_SESSION | UNKNOWN_ACCOUNT.
    Duplicate, mismatch and stale checks (409) are NOT here: the sequencer does them."""

# ---- app/rules/compiler.py  (P2) ---------------------------------------
async def compile_ruleset(ruleset: dict) -> "Compiled":   # raises CompileError -> 422
# Compiled = {"default": {"decision","reason"},
#             "rules": [ {id, priority, when, then:{decision,reason,freeze}, stop} ]}
#   enabled rules only, sorted by (priority, id) — id order by codepoint (plain str sort)
# `when` is exactly the RL §1.1 condition language: {"fact","op","value"} | {"all":[..]} | {"any":[..]} | {"not":c}

# ---- app/rules/evaluator.py  (P2) --------------------------------------
def facts_read(compiled) -> list[str]          # every fact/feature an enabled rule reads (no event.*)
def evaluate(compiled, get_fact) -> dict        # {decision, reason_codes, matched_rules, freeze}

# ---- app/facts.py  (P3) ------------------------------------------------
MISSING = object()                              # sentinel; becomes null in the response `facts`
KNOWN = {...}                                    # every keyword of RL §2 (expand the {N} variants)
def get_fact(name: str, event: dict, s: "Session") -> object   # value or MISSING; never raises
# s.history: list of processed events in seq order (dicts as received, plus "_ts" parsed datetime)
# s.available(account_id) -> int ; s.confirmed_fraud_payees: set ; event["_ts"] parsed

# ---- app/session.py / sequencer.py / pipeline.py  (P1) ------------------
async def submit(event) -> tuple[int, dict]     # waits for its turn, returns (status, body)
```

---

## 5. Exact behaviour per module: the traps (read your section twice)

### P1 — Sequencer (Out-of-order 12, Idempotency 9, Concurrency 12, Isolation 6)
- Per session: `next_seq`, a buffer of waiting events, stored `responses[seq]`, a payload
  fingerprint per seq, and the set of given-up seqs. **One asyncio lock per session**, a single
  uvicorn worker, all state in the event loop. Sessions never share anything.
- The event at `next_seq` arrives → process it, then drain the buffer in order.
- An event with a higher seq arrives → **park the HTTP request** (an asyncio Future) until its turn.
- **Gap timeout** (`config.gap_timeout_ms`, 1500): if the head seq is missing while something
  waits behind it, give it up once the *oldest waiting request* has waited that long. That keeps
  every request's wait ≈1.5 s, safely inside the 8 s limit. Mark the seq **given up**, move on.
- A **duplicate** (seq already answered, same payload) → return the **stored** response
  byte-for-byte, even if the rules have changed since. A duplicate of a seq that's still
  waiting → attach to the same Future.
- Same seq, **different payload** → `409 PAYLOAD_MISMATCH`. Fingerprint = canonical JSON
  **without `received_at`** (PS §7.2: nothing uses it). *(Ambiguity A2.)*
- A seq that was **given up** (or that the night moved past) arrives late → `409 STALE_SEQ`.
- A 400-invalid event takes **no turn**: it isn't stored and changes nothing (PS §8.4).
  **A 422 does take its turn**, and its duplicate gets the same 422 (RL §1.8).
- **Start compiling a RULES_UPDATE as soon as it arrives**, before its turn, so the events
  queued behind it don't wait on the LLM.

### P1 — Pipeline & ledger (Ledger 10, Taka 12) — PS §10, in this exact order
- Money-in = `SALARY_CREDIT`, `REMITTANCE_IN`. Money-out = `TRANSFER`, `MFS_CASHOUT`,
  `CARD_TXN`, `BILL_PAY`. Everything else gets the plain ACK:
  `{"decision":"ACK","reason_codes":["NONE"],"matched_rules":[],"actions":[]}`.
- The steps:
  1. Money-in: credit it (even into a frozen account) → APPROVE `["NONE"]`.
  2. Frozen account → DECLINE `["ACCOUNT_FROZEN"]`.
  3. `available < amount` → DECLINE `["INSUFFICIENT_FUNDS"]`. Steps 2 and 3 return `matched_rules: []`, `actions: []`, no facts.
  4. Run the rules.
  5. The decision is HOLD but this **Dhaka clock hour** (bucketed by the event's `ts`) is at
     capacity → APPROVE, `reason_codes` becomes `["HOLD_CAPACITY_EXCEEDED"]`, matched_rules
     stays the same. Only *final* HOLDs use capacity, and capacity never comes back within
     the hour.
  6. The final decision is DECLINE and any matched DECLINE rule has `freeze` → `actions:[{"type":"FREEZE","account_id":…}]`, and the account stays frozen for the rest of the night.
  7. Apply the money: APPROVE debits, HOLD reserves (lowers what's available), DECLINE does nothing. Set `balance_after` = the **available** balance of `account_id`. Store the response.
- An **INTERNAL** transfer that's approved credits the receiving A- account immediately; a held one credits it only on a LEGIT verdict.
- **ANALYST_VERDICT** (ACK response): if the referenced seq's *stored final* decision was HOLD
  and is still open, FRAUD releases the reserved amount and LEGIT captures it (plus the
  INTERNAL credit). Any other case has no money effect. A FRAUD verdict on any *processed*
  TRANSFER adds its `counterparty.account_id` to `confirmed_fraud`, whatever we decided.
- Every money event needs an `explanation` string (not scored). Use the Night 0 style:
  `"HOLD by R-ATO-03 (ACCOUNT_TAKEOVER); facts: …"`.

### P2 — Compiler (Rule engine 14, and it feeds Facts 18)
- **Compile each rule separately, all in parallel**, with temperature 0. **Cache by exact
  text** (hidden nights will repeat texts). Give the whole compile a hard **6 s timeout** →
  `422 COMPILATION_FAILED`. Compiling counts toward the 8 s request limit.
- The prompt = RL §1.1–§1.7 conventions + the **full keyword table** + the 2 worked examples
  from RL §1.7, and it asks for JSON only. The outcome (decision, reason, freeze, stop) is in
  the text too.
- **Deterministic checks after the LLM (our edge over teams that trust it blindly):**
  - Outcome words are fixed (RL §1.7): find decline/hold/approve, "as a(n) <family>",
    "freeze the account", "don't check any further rules" / "keep checking the rest" by regex,
    and **override** the LLM's outcome with them.
  - **Numbers:** every number in the text must appear in the compiled JSON, and vice versa.
    **Quoted strings:** the same. A mismatch → retry once → otherwise use the regex outcome and still try.
  - Every `fact` must be a keyword of RL §2 **or** be explicitly unknown. If a rule mentions
    something the table doesn't define (a "risk score", a window that isn't listed, like
    "failed logins in 50 minutes"), the leaf reads a **missing** fact, so it's false and `not`
    flips it to true. Never compute it yourself (RL §1.6 item 5).
- Lookalike features the LLM *will* mix up: `f.out_count_{10,15,20,25,30}m` vs
  `f.out_cnt_60m`; `f.failed_25m` vs `f.failed_logins_{20,30,45,60}m`; `f.card_30m`,
  `f.card_txn_15m`, `f.card_cnt_5m`, `f.card_count_10m`; **"including this one"**:
  `f.senders_15m`, `f.senders_to_cp_60m`, `f.cp_senders_30m`, `f.out_sum_30m_inc`,
  `f.agents_90m`, `f.card_max_120m` vs `f.payers_60m` (60 min, *excluding* this one).
  The window **and** whether the current event counts decide which keyword fits.
- Typed values: "the number 1" → `1`, "the string \"7000\"" → `"7000"`, `true`/`false`/`null`.
  Enum words: "elderly customers" → `"ELDERLY"`, "aged 60 or more" → `"60+"`, "sent by RTGS" →
  `"RTGS"`. Boundaries: "X or more"/"at least" = gte, "more than" = gt, "or less"/"no more
  than" = lte, "less than" = lt.

### P2 — Evaluator
- Leaf is **false** if the fact is missing/null or has the wrong type — **including `neq` and
  `not_in`**. Only `is_missing` is true on a missing fact (RL §1.4).
- **Python trap:** `True == 1` and `isinstance(True, int)` are both true in Python. Compare
  *types* first: a bool is never equal to a number, and a number op (gt/gte/lt/lte) needs a
  real int (not a bool). `in`/`not_in`: an element of another type never matches.
- `contains_any`: apply `unicodedata.normalize("NFC", s).lower()` to both sides, then a
  substring test; an empty list → false; an empty-string element matches any present string;
  a fact that isn't a string → false.
- Empty `all` → true, empty `any` → false.
- Rules in order of (priority, id); `stop` takes effect only when the rule matches. No match
  → `default.decision` with `[default.reason]`.
- **Ambiguity A1 (most important):** the spec never says how several matched rules combine.
  Our choice: **most severe wins (DECLINE > HOLD > APPROVE)**. `reason_codes` = reasons of the
  matched rules in evaluation order, de-duplicated, with `NONE` dropped if any other reason is
  present. PS §10.2 step 6 ("any matched DECLINE rule has freeze") supports this. *If the
  organizers have a Q&A channel, ask them this one question.*

### P3 — Facts engine (Facts & features 18)
- Response `facts` = **every** fact/feature read by **any enabled rule** of the live ruleset
  (not only the rules that got evaluated before a stop), with `null` for missing. **Never
  `event.*`**. Leave out unknown names. Facts are only computed for events that reach step 4.
- History = valid, non-duplicate events already processed, **whatever their decision**
  (declined payments still count as outgoing payments). Given-up, invalid and duplicate events are not in it.
- Window: `ts` within `[t−W, t]`, both ends included. "Minutes since" = floor of seconds ÷ 60.
- A past event counts only if it has the **same key** as the current event (account, customer,
  card, device or payee). If the **current** event has no value for the key (e.g. no
  `device_id` on an MFS cash-out) → the feature is **missing**.
- "0 if none" (counts and sums) vs **"Missing if none"** (max, last, mins_since) — follow
  each row of the table.
- Distinct counts: values of different types differ → count `(type, value)` pairs.
- Built-ins: `txn.hour` comes from `ts` on the Dhaka clock (0–23).
  `txn.amount_pct_of_monthly_avg = amount*100 // max(1, avg_monthly_out)`.
  `txn.geo_is_home` only on money-out events that carry `geo` (TRANSFER, MFS_CASHOUT).
  `counterparty.*` only on TRANSFER (missing elsewhere). `first_seen_days` = Dhaka calendar
  days from `first_seen` to the event's date. `confirmed_fraud` is a real boolean on every
  TRANSFER. `mins_since_beneficiary_add` matches the same customer **and**
  `beneficiary.account_id == counterparty.account_id`. `account.balance` = available
  *before* this event.
- Cleanest design: one generic spec table
  `{name: (kind=count|sum|max|distinct|last|mins_since, types, key, filter, window, include_current, empty_value)}`
  and one function that reads it. Every row of RL §2 becomes one line, so a slip is easy to see.

### P4 — Validation (Validation 7) — PS §7, §8.4
- Not JSON, or not an object → `MALFORMED_JSON`. A missing required field **or a null one** →
  `MISSING_FIELD` (`memo` alone is optional/nullable; `counterparty.first_seen` must be
  *present* but may be null).
- Wrong type or impossible value → `INVALID_FIELD`. That covers an amount that isn't an int,
  is a bool, or is ≤ 0; an unknown `rail`/`entry_mode`/`verdict`/`segment`/`age_band`; a
  timestamp that doesn't match `YYYY-MM-DDTHH:MM:SS±HH:MM`; a non-int `seq`/`ref_seq`;
  `success` that isn't a bool.
- `type` not in the 15 event types → `UNKNOWN_TYPE`. No SESSION_START for this session →
  `UNKNOWN_SESSION`. A money `account_id` (or the INTERNAL counterparty) not in
  `config.accounts` → `UNKNOWN_ACCOUNT`.
- Check order: JSON → envelope → type → session → type-specific fields → accounts. (Each
  invalid test event has exactly one problem, so the order rarely matters.)
- Ignore unknown extra fields. Never validate the ruleset itself (RL §1.1: always well-formed).

---

## 6. Ambiguity log (decided; don't re-argue)
| # | Question | Decision |
|---|---|---|
| A1 | Several rules match with different decisions | Most severe wins. Reasons in evaluation order, de-duplicated, NONE dropped when others are present |
| A2 | Does a duplicate with a different `received_at` count as a PAYLOAD_MISMATCH? | No: compare the payload without `received_at` |
| A3 | Gap timeout measured from? | When the oldest waiting request arrived |
| A4 | `facts` for rules skipped by an earlier `stop` | Still included: "every fact … an enabled rule … reads" |
| A5 | Money-in response | APPROVE, `["NONE"]`, `[]`, `[]`, `balance_after`, explanation, no facts |

## 7. Decisions needed right now
1. **LLM API key** (Claude recommended, or any provider). Without one, P2 must hand-write an English parser, which is far riskier. Keep it in the host's env vars only.
2. **Hosting**: always-on, Singapore region, one worker. The grader runs for **48 hours** (until 12 Dec, 10 PM). Our service must not go down or be changed during that time.
3. **The organizers' Q&A channel**: ask about A1 if one exists.
