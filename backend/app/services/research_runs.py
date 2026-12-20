"""
Deep Research runs (08 §13, C3).

A research turn runs as a task of the API process, apart from the request
that started it: it writes every stream event, already formatted for SSE,
into the run's log, and each client connection only reads that log. So a
client can reconnect and replay the run, and a run the person moved to the
background keeps going after the tab closes; when it ends they get a
notification.

Runs live in this process's memory: an API restart ends the ones running
(the question stays in the chat without an answer), and with several API
processes a client must reach the one holding its run. A finished run's log
is kept ``KEEP_FINISHED`` so a client that reconnects late can still read
how it ended.
"""
from __future__ import annotations

import asyncio
import logging
import time
import uuid
from dataclasses import dataclass, field
from typing import AsyncGenerator, Awaitable, Callable

from app.services.research import ResearchControl

logger = logging.getLogger(__name__)

KEEP_FINISHED = 600.0  # seconds a finished run stays readable
MAX_EVENTS = 20000     # the log of one run (tokens are many small events)


@dataclass
class Run:
    user_id: int | None
    workspace_id: int
    chat_id: int
    question: str
    control: ResearchControl
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    started: float = field(default_factory=time.time)
    status: str = "running"  # running | done | failed | stopped
    finished_at: float | None = None
    events: list[str] = field(default_factory=list)
    watchers: int = 0
    task: asyncio.Task | None = None
    _wake: asyncio.Event = field(default_factory=asyncio.Event)

    @property
    def finished(self) -> bool:
        return self.finished_at is not None

    def public(self) -> dict:
        return {
            "id": self.id, "workspace_id": self.workspace_id, "chat_id": self.chat_id,
            "question": self.question[:300], "status": self.status, "phase": self.control.phase,
            "background": self.control.background, "started_at": int(self.started * 1000),
            "finished": self.finished,
        }

    def append(self, sse: str) -> None:
        if len(self.events) < MAX_EVENTS:
            self.events.append(sse)
        self._wake.set()

    def finish(self, status: str) -> None:
        if self.finished_at is None:
            self.status = status
            self.finished_at = time.time()
        self._wake.set()

    async def follow(self, after: int = 0) -> AsyncGenerator[str, None]:
        """Every event from ``after`` on, then the new ones until the run ends."""
        i = max(0, after)
        while True:
            while i < len(self.events):
                yield self.events[i]
                i += 1
            if self.finished:
                return
            self._wake.clear()
            if i < len(self.events) or self.finished:
                continue
            await self._wake.wait()


_runs: dict[str, Run] = {}


def _prune() -> None:
    now = time.time()
    for rid in [r.id for r in _runs.values() if r.finished and now - (r.finished_at or now) > KEEP_FINISHED]:
        _runs.pop(rid, None)


def start(run: Run, drive: Callable[[Run], Awaitable[None]]) -> Run:
    """Register ``run`` and start ``drive(run)``, which fills its log."""
    _prune()
    _runs[run.id] = run

    async def _main() -> None:
        try:
            await drive(run)
            run.finish("done" if run.status == "running" else run.status)
        except asyncio.CancelledError:
            run.finish("stopped")
        except Exception as e:  # logged; the run ends as failed
            logger.error("Research run %s failed: %s", run.id, e, exc_info=True)
            run.finish("failed")
        finally:
            run.control.phase = "done"

    run.task = asyncio.create_task(_main())
    return run


def get(run_id: str, user_id: int | None) -> Run | None:
    """The run, if this person started it."""
    run = _runs.get(run_id)
    if run is None or run.user_id != user_id:
        return None
    return run


def active_for(user_id: int | None, workspace_id: int, chat_id: int | None = None) -> list[Run]:
    _prune()
    return [r for r in _runs.values()
            if r.user_id == user_id and r.workspace_id == workspace_id and not r.finished
            and (chat_id is None or r.chat_id == chat_id)]


def stop(run: Run) -> bool:
    if run.finished or run.task is None:
        return False
    run.task.cancel()
    return True


async def watch(run: Run, after: int = 0) -> AsyncGenerator[str, None]:
    """A client connection reading the run. When the last watcher of a run
    that is not in the background goes away, the run stops (closing the
    tab stops a research, as before C3)."""
    run.watchers += 1
    try:
        async for ev in run.follow(after):
            yield ev
    finally:
        run.watchers -= 1
        if run.watchers <= 0 and not run.control.background and not run.finished:
            logger.info("Research run %s: client gone, stopping", run.id)
            stop(run)


def _reset_for_tests() -> None:
    _runs.clear()
