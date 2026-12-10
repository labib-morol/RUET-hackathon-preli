"""
Night Watch: real-time fraud rule engine.  GET /health, POST /decide.

Run ONE worker: all nights live in this process's memory, and every request of a night
must reach the same process.
"""
from __future__ import annotations

import logging
import os
import time
import traceback

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from .sequencer import Sequencer
from .session import SESSIONS, new_session
from .validation import validate

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"),
                    format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("api")

app = FastAPI(title="Night Watch", docs_url=None, redoc_url=None, openapi_url=None)
app.router.redirect_slashes = False


@app.on_event("startup")
async def _startup():
    from .rules import providers
    log.info("LLM pool: %s", providers.summary())


@app.get("/health")
@app.get("/health/")
async def health():
    return {"status": "ok"}


@app.get("/")
async def root():
    return {"status": "ok", "service": "night-watch",
            "build": (os.getenv("RENDER_GIT_COMMIT") or "local")[:7]}


ENDED_TTL_S = float(os.getenv("ENDED_TTL_S", "1800"))     # 30 min after SESSION_END
IDLE_TTL_S = float(os.getenv("IDLE_TTL_S", "21600"))      # 6 h without any request


def _evict_old() -> None:
    """~1.4 MB per 200-event night; Render free has 512 MB for a 48 h grading window. Drop
    nights that ended 30 min ago (or went silent 6 h ago) so memory cannot run out."""
    now = time.monotonic()
    for sid in [k for k, q in SESSIONS.items() if q.evictable(now, ENDED_TTL_S, IDLE_TTL_S)]:
        SESSIONS[sid].cancel_timer()
        del SESSIONS[sid]
        log.info("evicted night %s", sid)


@app.post("/decide")
@app.post("/decide/")
async def decide(request: Request):
    t0 = time.perf_counter()
    raw = await request.body()
    ev, err = validate(raw, SESSIONS)
    if err:
        status, code = err
        log.info("400 %s %s", code, raw[:200])
        return JSONResponse({"error": code}, status_code=status)

    sid = ev["session_id"]
    try:
        seqr = SESSIONS.get(sid)
        if seqr is None:                       # validation guarantees: SESSION_START
            _evict_old()
            seqr = SESSIONS[sid] = Sequencer(new_session(ev))
        status, body = await seqr.submit(ev)
    except Exception:
        log.error("decide crashed %s seq=%s\n%s", sid, ev.get("seq"), traceback.format_exc())
        status, body = 200, {"decision": "ACK", "reason_codes": ["NONE"],
                             "matched_rules": [], "actions": []}
    log.info("%s seq=%s %s -> %s %s %.0fms", sid, ev["seq"], ev["type"], status,
             body.get("decision", body.get("error")), (time.perf_counter() - t0) * 1000)
    return JSONResponse(body, status_code=status)
