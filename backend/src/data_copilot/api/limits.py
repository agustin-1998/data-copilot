"""Guards for the public API: daily question limits and paused-question expiry (issue #30, ADR 0012).

Both keep their data in this process's memory, like InMemorySaver: one worker,
and a restart starts them from zero. For a demo that is fine; at worst a restart
gives every visitor a fresh day.

Requests run at the same time, so each class guards its data with a lock.
"""

import threading
import time
from collections import Counter
from collections.abc import Callable
from datetime import UTC, date, datetime

VISITOR_LIMIT_REACHED = "You reached today's question limit. It resets at midnight UTC."
DAILY_LIMIT_REACHED = "The demo reached today's question limit. It resets at midnight UTC."


class LimitReached(Exception):
    """A new question would go over a daily limit. The message says which one."""


def utc_today() -> date:
    return datetime.now(UTC).date()


class DailyLimits:
    """Counts the new questions of the current UTC day: per visitor and in total.

    take() counts a question only when there is room for it. A refused question does
    not count, so a visitor who keeps asking after their limit does not use up the
    questions of everyone else.
    """

    def __init__(self, per_visitor: int, per_day: int, today: Callable[[], date] = utc_today) -> None:
        self.per_visitor = per_visitor
        self.per_day = per_day
        self._today = today  # the tests pass a fake calendar
        self._day = today()
        self._by_visitor: Counter[str] = Counter()
        self._total = 0
        self._lock = threading.Lock()

    def take(self, visitor: str) -> None:
        """Count one new question for this visitor, or raise LimitReached."""
        with self._lock:
            today = self._today()
            if today != self._day:
                # A new UTC day: everyone starts again.
                self._day = today
                self._by_visitor.clear()
                self._total = 0
            if self._by_visitor[visitor] >= self.per_visitor:
                raise LimitReached(VISITOR_LIMIT_REACHED)
            if self._total >= self.per_day:
                raise LimitReached(DAILY_LIMIT_REACHED)
            self._by_visitor[visitor] += 1
            self._total += 1


class PausedQuestions:
    """When each question paused, so the API can drop the pauses nobody approved in time.

    The pause itself lives in the graph's checkpointer; this class records only its
    age. An approval claims its pause (removes it from here) before it runs, and the
    sweep removes the expired ones. Both happen under one lock, so whichever comes
    first wins: the sweep never deletes a question while it is being approved.

    The ages use time.monotonic(), not the wall clock: the wall clock can jump when
    the server corrects its time, and a monotonic clock never goes back.
    """

    def __init__(self, max_age_seconds: float) -> None:
        self.max_age_seconds = max_age_seconds
        self._paused_at: dict[str, float] = {}
        self._lock = threading.Lock()

    def add(self, thread_id: str) -> None:
        with self._lock:
            self._paused_at[thread_id] = time.monotonic()

    def claim(self, thread_id: str) -> bool:
        """Remove this pause for its approval. False if there is none (unknown, expired or already claimed)."""
        with self._lock:
            return self._paused_at.pop(thread_id, None) is not None

    def pop_expired(self) -> list[str]:
        """Remove the pauses older than the maximum age and return their thread_ids."""
        with self._lock:
            now = time.monotonic()
            expired = [
                thread_id
                for thread_id, paused_at in self._paused_at.items()
                if now - paused_at > self.max_age_seconds
            ]
            for thread_id in expired:
                del self._paused_at[thread_id]
            return expired
