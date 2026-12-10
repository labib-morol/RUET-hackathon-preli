# Contest Playbook — read fully before 6 PM

## 0. How this contest is actually scored

The score comes from an automated grader that sends HTTP requests and compares
what comes back. It does not read your code or care about style or how original
the idea is. Points come from three things:

1. **Spec conformance**: the exact status code, the exact JSON keys, types and
   values, the exact error format.
2. **Hidden edge cases**: the practice set shows the happy path. The hidden
   tests are mostly the inputs the practice set *doesn't* show.
3. **Availability and speed**: a request that times out or hits a sleeping
   server scores 0, and so does a service that is down while the grader runs.

The video only breaks ties.

So "being unique" means one thing here: **pass the edge cases the other 700
teams' AI-written code gets wrong.** Every team has the same AI tools. Most will
paste the spec into one, get a FastAPI or Express app, check it against the
practice set, see it pass, and submit. Their AI uses framework defaults, and
those defaults lose points (section 6). This kit removes those defaults before
the contest starts, and our tester's job is to hunt what's left.

---

## 1. Before 6 PM (do it now, not at 6:05)

| # | Task | Who |
|---|------|-----|
| 1 | Make a hosting account and **pay for an always-on instance** (Render Starter or Railway Hobby; check current prices). Free tiers sleep when idle, the first grader request then waits about a minute for a cold start, and you lose those tests. A few dollars is the cheapest insurance you'll ever buy. Pick a **Singapore** region: it's closest to Bangladesh, if that's where the grader runs. | Lead |
| 2 | **Deploy this skeleton now**, get the HTTPS URL, and check `GET /health` → 200 from a phone on mobile data. Then the 6 PM deploy is just a redeploy. | Lead |
| 3 | Set up a free uptime monitor (e.g. UptimeRobot) on `<URL>/health` every 5 min, with email or phone alerts. Leave it running after 10 PM. | Docs/Demo |
| 4 | Every member: install Python 3.10+, clone or copy this kit, run section 7's commands against the deployed URL. Fix setup problems now. | All |
| 5 | Test screen recording (OBS / Windows Game Bar), with mic. | Docs/Demo |
| 6 | Agree on one chat channel just for the contest. Leave the AI conversation where the lead can paste the spec in at 6:00. | All |

**Is a prepared template allowed?** Generic boilerplate (error handling, test
tools) is normal, but read the rules pack at 6 PM to be sure. Create the repo
after kickoff as planned, copy the kit in, and commit it as "project scaffold".

---

## 2. Roles

| Role | Person | Owns |
|------|--------|------|
| **Lead / core logic** | you | Spec → contract table, the main algorithm or business logic, final say on ambiguity, deploys. |
| **Backend 2** | — | Routes, validation and error paths from the contract table; persistence; anything the lead splits off. Never touches the same file as the lead at the same time. |
| **Tester / QA** | — | Converts the practice set into `tests/practice/*.json`, writes extra hidden-style cases, runs `fuzz.py` and `load.py` against the **deployed** URL every time it changes, reports failures as one-liners: `POST /x with {..} → got 422, spec says 400`. |
| **Docs / Demo / Ops** | — | README (from `README_TEMPLATE.md`), video (`VIDEO_SCRIPT.md`), the submission form, the uptime monitor, the clock. Second reader of the spec: hunts ambiguities and edge cases in the text. |

The tester never fixes code, and the coders never decide whether a test passes.
That separation catches what "it works on my machine" misses.

---

## 3. Timeline (6:00 → 10:00)

| Time | Everyone |
|------|----------|
| **6:00–6:20** | **All four read the whole problem pack, silently.** Don't touch code. Each person writes down every rule, number, limit, and "must/should". |
| 6:20–6:35 | Fill in `SPEC_TEMPLATE.md` together: endpoints, schemas, status codes, error format, limits. List every ambiguity, decide it, and write the decision down. |
| 6:35–6:50 | Lead sets `errors.py::error_body()` to the spec's format and stubs **all** endpoints (correct paths and methods, fixed placeholder responses). **Deploy.** The submitted URL is live from here on. |
| 6:50–8:30 | Build. Lead: core logic. Backend 2: validation and error paths. Tester: practice set → JSON cases, then extra edge cases. Docs: README skeleton, form, monitor. Deploy at least every 30 min. Tester runs everything against the live URL after each deploy. |
| 8:30–9:15 | Hardening: zero failures in the practice set, then go through the fuzz output line by line. Re-read the spec start to finish **against the code**. Check every response key. |
| 9:15–9:30 | Last code change. Final deploy. |
| **9:30** | **CODE FREEZE.** Only fixes for something critically broken, and only with the lead's approval. |
| 9:30–9:45 | Tester: full run against the live URL, twice. Docs: record the video from the live URL. |
| 9:45–9:55 | **Submit the form**: base URL, repo link, video. Don't leave it for 9:59. |
| 10:00–10:05 | **Make the repo public.** Check it from a logged-out browser. |
| After 10 | Change nothing (section 8). |

---

## 4. How to use the AI without getting a generic answer

* Paste the **entire** spec, not a summary. Then: *"List every endpoint, field,
  type, status code, error and limit as a table. Mark anything ambiguous. Don't
  write code yet."* Check that table against the spec yourself.
* Generate one endpoint at a time, inside this skeleton: *"Using app/validate.py
  helpers and raising ApiError from app/errors.py, implement POST /x exactly per
  this contract row: …"*. Otherwise the AI brings back FastAPI defaults (Pydantic
  coercion, 422s) that this kit removed on purpose.
* Never let the AI invent a field name, an error message or a status code. If
  the spec doesn't say, it's an ambiguity: decide it as a team and log it.
* Ask the AI to *attack* your code too: *"Here is the spec and my handler. List
  inputs where my response differs from the spec."*
* Everyone must be able to explain the code (it's a rule). The person who
  merges a change explains it to one teammate in 30 seconds.

---

## 5. Spec-reading rules

* **Copy names exactly**: `userId` ≠ `user_id` ≠ `userid`. Copy-paste keys from
  the spec, never retype them.
* **Types are values**: `"5"` ≠ `5`, `5` ≠ `5.0` for strict comparators, `null` ≠
  missing key ≠ `""`. Match the examples character for character.
* **Every number in the spec is a test**: a max length of 100 means hidden
  tests at 100 (OK) and 101 (rejected). Test both sides of every boundary.
* **Every "must" is a 4xx test.** Every listed error code is at least one hidden test.
* **Ordering**: if a list's order is specified, follow it exactly, including how
  ties break. If it isn't specified, use a stable, deterministic order (insertion or id).
* **Rounding**: if the spec rounds (e.g. 2 decimals), find out which rounding.
  Python's `round(2.675, 2)` gives 2.67, and `round(0.5)` gives 0 (banker's
  rounding). Use `decimal.Decimal` with `ROUND_HALF_UP` if the spec means
  school rounding.
* **Time**: ISO-8601 with `Z` or `+00:00`? Milliseconds? Use UTC on the server,
  always. The host's clock is UTC, while your laptop's is +06:00.
* **Error precedence**: when a request has two problems (e.g. 404 resource and
  invalid body), which wins? The spec may say. If not, decide and log it.
  Usually it's auth → 404 path resource → 400 body validation → 409 business rule.

---

## 6. Where other teams will lose points (our checklist)

Each item marked ✅ is already handled by this kit. ⚠️ means we have to check it
once the spec is out.

**Framework defaults**
- ✅ FastAPI sends **422** with `{"detail":[...]}` for bad input. Specs almost
  always want 400 and their own format. Fixed in `main.py` and `errors.py`.
- ✅ Pydantic **coerces** `"5"`→5, `1`→`true`, `5.9`→error. `validate.py` is strict.
- ✅ `True` passes `isinstance(x, int)` in Python. Handled.
- ✅ `NaN`/`Infinity` are accepted by Python's JSON parser. Rejected.
- ✅ The trailing slash `/items/` gives a **307 redirect** that graders don't follow. Normalized.
- ✅ Unknown routes and wrong methods return HTML or plain text in some frameworks. All JSON here.
- ✅ An uncaught exception gives a raw 500. Caught, logged, returned as JSON.
- ✅ Malformed or empty JSON gives a framework error. Clean 400.
- ⚠️ Query params like `?limit=abc`: use `validate.query_int`, not FastAPI's typed params (those give a 422).
- ⚠️ Path ids typed `int` in the route signature give a 422 for `/items/abc`. Type them `str` and use `validate.path_int`.

**Deployment**
- ⚠️ **Multiple workers or serverless + in-memory state** = data vanishes between
  requests. Keep one worker (the Dockerfile does), or use a real DB. Vercel/Lambda
  only suit a fully stateless spec.
- ⚠️ Free tier sleeping, cold starts, or trial credits running out before the
  finalist announcement. Pay, and keep the monitor running.
- ⚠️ Auto-deploy on git push: after 10 PM a teammate's "README typo fix" counts
  as a change and **zeroes the score**. Turn auto-deploy **off** in the host
  dashboard once the final deploy is out (`render.yaml` sets `autoDeploy: false`).
- ⚠️ Secrets committed to the repo, which then becomes public. Use host env vars only.
- ⚠️ Testing only on localhost. **The tester tests the deployed URL**: TLS,
  proxy and region problems only show up there.

**Correctness**
- ⚠️ Race conditions when the grader runs tests in parallel: every
  read-modify-write goes under `collection.lock` / `update()`. Run `load.py` on
  the write endpoints.
- ⚠️ Tests may assume a fresh state, or may share it. If the spec seeds data,
  load it deterministically at startup from a file in the repo.
- ⚠️ Slow algorithms: if inputs can be large, the time limit is a hidden test.
  Know your O(n), and fuzz with big inputs.
- ⚠️ Floating point: `0.1+0.2` gives `0.30000000000000004`. Round exactly where the spec rounds.
- ⚠️ Case and whitespace: should `"  Alice "` be trimmed, and are emails
  case-insensitive? Decide per spec.
- ⚠️ Empty collections: `[]`, not `null` and not 404 (unless the spec says so).
- ⚠️ `Content-Type: application/json` on **every** response, including errors.
  204 means **no body**.
- ⚠️ IDs: are they ints or strings? Does the spec say UUID? Do they start at 1?

---

## 7. Tools in this kit

```bash
python -m venv .venv && .venv/Scripts/pip install -r requirements.txt   # mac/linux: .venv/bin/pip
.venv/Scripts/python -m uvicorn app.main:app --port 8000 --reload

cd tests/harness
# 1. practice set vs expected answers (diffs every field, checks latency)
python run_practice.py https://OUR-URL ../practice/cases.json -v
# 2. edge-case attack on each endpoint (edit fuzz_targets.json per spec)
python fuzz.py https://OUR-URL fuzz_targets.json
# 3. concurrency + latency  (Git Bash: prefix with MSYS_NO_PATHCONV=1)
python load.py https://OUR-URL --method POST --path /x --body '{"a":1}' -n 300 -c 30 --limit-ms 2000
```

`run_practice.py` supports `{{variables}}` captured from earlier responses,
`ignore` paths for ids and timestamps, `subset` matching, `unordered` lists, a
float tolerance, and `max_ms`. Its docstring explains the case format. If the
official practice set comes in another shape, have the AI write a small
converter instead of hand-copying it.

Notes for Windows users:
* Use `127.0.0.1`, not `localhost`. The tools rewrite it automatically, but
  curl and Postman don't: `localhost` adds about 2 seconds per request on Windows.
* Git Bash turns `/items` arguments into `C:/Program Files/Git/items`. Prefix
  with `MSYS_NO_PATHCONV=1`, or use PowerShell.

Skeleton map: `app/errors.py` (error format, one place) · `app/validate.py`
(strict input checks) · `app/store.py` (thread-safe in-memory store) ·
`app/main.py` (hardening, /health) · `app/routes/example.py` (patterns to copy,
then delete).

---

## 8. After 10 PM: the rules that can zero us

- No commits, no redeploys, no environment variable edits, no "restart to be safe".
- Auto-deploy is **off**. Check this in the dashboard at 9:50.
- The repo is public by **10:05**. Check it from incognito.
- Keep the hosting plan paid and running until **finalists are announced**.
  Leave the uptime monitor on.
- If the monitor shows the service is down: check whether the *host* is down
  (status page) before doing anything. Restarting an unchanged deploy is not a
  code change, but ask the organizers before touching anything.
