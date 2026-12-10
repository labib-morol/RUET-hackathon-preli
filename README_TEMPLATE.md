# <Project name> — <one-line what it does>

**Live API:** https://<url>  ·  `GET /health` → 200
**Team:** <name> — <member 1>, <member 2>, <member 3>, <member 4>

## What it does
<2–3 sentences: the problem, and our approach in plain words.>

## Endpoints
| Method | Path | Purpose | Success | Errors |
|--------|------|---------|---------|--------|
| GET | /health | liveness | 200 | — |
| | | | | |

## Design decisions
<The part that wins tie-breaks. Short bullets, each with a *why*:>
- **Strict validation, no coercion**: `"5"` is not `5`. We reject wrong types with <status> per spec §<x>.
- **One error path**: every error, including framework errors, unknown routes and crashes, uses the spec's format (`app/errors.py`).
- **Concurrency-safe state**: atomic read-modify-write under a lock, unique ids under parallel load (tested with 400 concurrent requests).
- **Algorithm**: <the core logic, its complexity, why it meets the time limit>.
- **Ambiguities we resolved**: <spec said X, unclear about Y, we chose Z because …>

## Testing
- Practice set: <N>/<N> passing against the deployed URL (`tests/harness/run_practice.py`).
- <M> extra hidden-style cases: boundaries, wrong types, malformed JSON, not-found, concurrency.
- Fuzzing (`fuzz.py`) and load (`load.py`): no 5xx, p95 latency <x> ms.

## Run locally
```bash
python -m venv .venv && .venv/Scripts/pip install -r requirements.txt
.venv/Scripts/python -m uvicorn app.main:app --port 8000
python tests/harness/run_practice.py http://127.0.0.1:8000 tests/practice/cases.json
```

## Stack & deployment
Python 3.12 · FastAPI · Uvicorn (single worker) · Docker · <host, region>

## AI assistants used
- Claude Code (Anthropic): scaffolding, test harness, code review
- <any others>
All code was reviewed by the team, and every member can explain it.
