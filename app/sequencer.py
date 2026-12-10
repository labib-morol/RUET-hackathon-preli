"""
Puts each night back in seq order (P1). Out-of-order 12, Idempotency 9, Concurrency 12.

Model, per session:
  * next_seq      the seq we must process next
  * waiting       seq -> parked HTTP request (event, fingerprint, Future, arrival time)
  * responses     seq -> (status, body) we already answered: duplicates get it back verbatim
  * given_up      seqs we skipped after the gap timeout: a late copy gets 409 STALE_SEQ

One drain loop per session processes events strictly in seq order; requests that arrive
early just await their Future. Gap timeout (decision A3): when the head seq is missing and
the OLDEST parked request has waited gap_timeout_ms, give the head up. That bounds every
request's wait to ~gap_timeout (1.5 s) -- far inside the 8 s limit.

RULES_UPDATE / SESSION_START start compiling the moment they ARRIVE (not when their turn
comes), so events queued behind a ruleset don't wait for the LLM.
"""
from __future__ import annotations

import asyncio
import logging
import time
import traceback
from dataclasses import dataclass

from . import pipeline
from .rules.compiler import compile_ruleset
from .session import Session
from .util import fingerprint

log = logging.getLogger("seq")


@dataclass
class Parked:
    event: dict
    fp: str
    future: asyncio.Future
    arrived: float
    compile_task: asyncio.Task | None


class Sequencer:
    def __init__(self, session: Session, first_seq: int = 1):
        self.session = session
        self.next_seq = first_seq
        self.waiting: dict[int, Parked] = {}
        self.responses: dict[int, tuple[int, dict]] = {}
        self.fingerprints: dict[int, str] = {}
        self.given_up: set[int] = set()
        self.draining = False
        self.drain_task: asyncio.Task | None = None
        self.timer: asyncio.TimerHandle | None = None
        self.last_active = time.monotonic()
        self.end_seen = False

    def cancel_timer(self) -> None:
        if self.timer is not None:
            self.timer.cancel()
            self.timer = None

    def evictable(self, now: float, ended_ttl: float, idle_ttl: float) -> bool:
        if self.waiting or self.draining:
            return False
        idle = now - self.last_active
        return idle > idle_ttl or (self.end_seen and idle > ended_ttl)

    # ------------------------------------------------------------------ entry
    async def submit(self, event: dict) -> tuple[int, dict]:
        seq = event["seq"]
        fp = fingerprint(event)
        self.last_active = time.monotonic()
        if event["type"] == "SESSION_END":
            self.end_seen = True

        if seq in self.responses:                       # duplicate of an answered event
            if self.fingerprints[seq] != fp:
                return 409, {"error": "PAYLOAD_MISMATCH"}
            return self.responses[seq]
        if seq in self.waiting:                         # duplicate of a parked event
            p = self.waiting[seq]
            if p.fp != fp:
                return 409, {"error": "PAYLOAD_MISMATCH"}
            return await asyncio.shield(p.future)
        if seq in self.given_up or seq < self.next_seq:  # night moved past it
            return 409, {"error": "STALE_SEQ"}

        loop = asyncio.get_running_loop()
        task = None
        if event["type"] == "RULES_UPDATE":
            task = asyncio.create_task(compile_ruleset(event["rules"]))
        elif event["type"] == "SESSION_START":
            task = asyncio.create_task(compile_ruleset(event["config"]["rules"]))
        p = Parked(event, fp, loop.create_future(), time.monotonic(), task)
        self.waiting[seq] = p
        self._kick()
        return await asyncio.shield(p.future)

    def _kick(self) -> None:
        """Run the drain loop as its own task, so THIS request's answer never waits for a
        later event's processing (e.g. a RULES_UPDATE compile)."""
        if not self.draining:
            self.drain_task = asyncio.get_running_loop().create_task(self._drain())

    # ------------------------------------------------------------------ ordering
    async def _drain(self) -> None:
        if self.draining:
            return
        self.draining = True
        try:
            while self.next_seq in self.waiting:
                seq = self.next_seq
                p = self.waiting[seq]
                try:
                    status, body = await pipeline.process(self.session, p.event, p.compile_task)
                except Exception:
                    log.error("pipeline crashed on %s seq=%s\n%s", self.session.session_id, seq,
                              traceback.format_exc())
                    status, body = pipeline.fallback_response(self.session, p.event)
                del self.waiting[seq]
                self.responses[seq] = (status, body)
                self.fingerprints[seq] = p.fp
                self.next_seq = seq + 1
                if not p.future.done():
                    p.future.set_result((status, body))
        finally:
            self.draining = False
        if not self.waiting:
            self.cancel_timer()
        else:
            self._arm_timer()

    def _blocked(self) -> bool:
        return bool(self.waiting) and self.next_seq not in self.waiting and not self.draining

    def _arm_timer(self) -> None:
        if self.timer is not None or not self.waiting:
            return
        oldest = min(p.arrived for p in self.waiting.values())
        delay = max(0.0, oldest + self.session.gap_timeout_s - time.monotonic())
        if self.draining:          # head is being processed (maybe compiling): look again soon
            delay = max(delay, 0.05)
        self.timer = asyncio.get_running_loop().call_later(delay, self._on_timer)

    def _on_timer(self) -> None:
        self.timer = None
        asyncio.get_running_loop().create_task(self._timeout_check())

    async def _timeout_check(self) -> None:
        now = time.monotonic()
        while self._blocked():
            oldest = min(p.arrived for p in self.waiting.values())
            if now - oldest + 1e-3 < self.session.gap_timeout_s:
                break
            lost = self.next_seq
            self.given_up.add(lost)
            self.next_seq = lost + 1
            log.info("%s: gave up seq %s after gap timeout", self.session.session_id, lost)
            await self._drain()
            now = time.monotonic()
        self._arm_timer()
