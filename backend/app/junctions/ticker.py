"""The in-process ticker (ADR-004). No Celery, no Redis: timers are persisted deadlines (`next_wakeup_at`) and this loop
advances whatever is due. It owns no logic; it calls the same services as the API, so there is one set of rules.

Safety properties
* Never dies: every iteration is wrapped; errors are counted, logged and retried with backoff.
* Recovery first: on boot the engine assumes nothing about the controller (docs/04) before any tick runs. A failed
  recovery is retried, never skipped.
* Several workers: each starts a ticker thread but only the holder of a PostgreSQL advisory lock (`LeaderLock`) runs it; the others
  wait as standbys and take over, running boot recovery first, if the leader dies (ADR-019). SKIP LOCKED still guards every junction.
* If this thread stalls, reading a junction advances an overdue deadline anyway (services.junction_snapshot).
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timedelta

import psycopg
from django.conf import settings
from django.db import close_old_connections, connections
from django.utils import timezone

from app.shared.db import raw_conninfo

logger = logging.getLogger("bayline.ticker")

MAX_BACKOFF_SECONDS = 5.0
STANDBY_POLL_SECONDS = 2.0  # how often a standby tries to take over
LEADER_CHECK_SECONDS = 2.0  # how often the leader proves it still holds the lock
LOCK_KEYS = (0x42414C49, 0x4E454C31)  # two int4s ("BALI", "NEL1"): the advisory-lock key for "I run the timers"


class LeaderLock:
    """A session-level advisory lock on its own connection. Held for as long as that connection lives: if the process dies, or the
    network drops, PostgreSQL releases it and a standby can take over. Never use a pooled connection for this."""

    def __init__(self) -> None:
        self._conn: psycopg.Connection | None = None

    def _connection(self) -> psycopg.Connection:
        if self._conn is None or self._conn.closed:
            self._conn = psycopg.connect(raw_conninfo(), autocommit=True)
        return self._conn

    def try_acquire(self) -> bool:
        try:
            row = self._connection().execute("SELECT pg_try_advisory_lock(%s, %s)", LOCK_KEYS).fetchone()
            return bool(row and row[0])
        except psycopg.Error:
            self.release()
            return False

    def held(self) -> bool:
        """Is our connection (and so the lock) still alive?"""
        try:
            self._connection().execute("SELECT 1")
            return True
        except psycopg.Error:
            self.release()
            return False

    def release(self) -> None:
        conn, self._conn = self._conn, None
        if conn is not None:
            try:
                conn.close()  # closing the session drops the lock
            except psycopg.Error:
                pass


def leader_present() -> bool:
    """Does ANY process hold the ticker lock right now? (Asked through the normal connection: one cheap catalog read.)"""
    with connections["default"].cursor() as cursor:
        cursor.execute(
            "SELECT EXISTS (SELECT 1 FROM pg_locks WHERE locktype = 'advisory' AND granted AND classid = %s AND objid = %s "
            "AND objsubid = 2)",
            LOCK_KEYS,
        )
        return bool(cursor.fetchone()[0])


class Ticker:
    def __init__(
        self,
        *,
        interval: float | None = None,
        housekeeping_every: timedelta = timedelta(seconds=30),
        recover: bool = True,
    ) -> None:
        self.interval = interval if interval is not None else settings.TICKER_INTERVAL_SECONDS
        self.housekeeping_every = housekeeping_every
        self._recover = recover
        self._recovered = not recover
        self._leader = False
        self._last_leader_check = 0.0
        self.standby_poll: float | None = None  # tests shorten it
        self._last_housekeeping: datetime | None = None
        self._last_ok: float | None = None  # monotonic
        self._last_error: str | None = None
        self._errors = 0
        self._ticks = 0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # ------------------------------------------------------------------ one iteration (unit-testable, never raises)
    def run_once(self, now: datetime | None = None) -> None:
        from app.junctions import services  # late: avoids import cycles at startup
        from app.telemetry import services as telemetry_services

        now = now or timezone.now()
        try:
            if not self._recovered:
                recovered = services.junction_recover_all(now=now)
                self._recovered = True  # only after success: a failed recovery is retried on the next iteration
                logger.info("boot_recovery_done", extra={"junctions": recovered})
            services.tick_due_junctions(now=now)
            if self._last_housekeeping is None or now - self._last_housekeeping >= self.housekeeping_every:
                telemetry_services.telemetry_expire_stale(now=now)
                self._last_housekeeping = now
            self._last_ok, self._errors, self._last_error = time.monotonic(), 0, None
            self._ticks += 1
        except Exception as exc:  # noqa: BLE001 - the ticker must outlive any single failure
            self._errors += 1
            self._last_error = type(exc).__name__  # class only: never leak messages or SQL into the status endpoint
            logger.error("ticker_iteration_failed", extra={"consecutive_errors": self._errors}, exc_info=True)

    # ------------------------------------------------------------------ thread lifecycle
    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="bayline-ticker", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)

    def _lead(self, lock: LeaderLock, now: float) -> bool:
        """True while this process may run the timers. Acquiring leadership re-arms boot recovery: whoever takes over assumes
        nothing about the controller (docs/04), exactly as after a crash."""
        if self._leader:
            if now - self._last_leader_check < LEADER_CHECK_SECONDS:
                return True
            self._last_leader_check = now
            if lock.held():
                return True
            self._leader = False
            logger.warning("ticker_leadership_lost")
        if lock.try_acquire():
            self._leader, self._last_leader_check = True, now
            self._recovered = not self._recover
            logger.info("ticker_leadership_acquired")
            return True
        return False

    def _loop(self) -> None:
        lock = LeaderLock()
        try:
            while not self._stop.is_set():
                if not self._lead(lock, time.monotonic()):
                    self._stop.wait(STANDBY_POLL_SECONDS if self.standby_poll is None else self.standby_poll)
                    continue
                self.run_once()
                close_old_connections()  # thread-owned hygiene; run_once itself must not touch the connection
                delay = (
                    min(MAX_BACKOFF_SECONDS, self.interval * 2 ** min(self._errors, 6))
                    if self._errors
                    else self.interval
                )
                self._stop.wait(delay)
        finally:
            self._leader = False
            lock.release()  # lets a standby take over at once instead of waiting for the connection to time out
            connections.close_all()  # this thread's own connections

    def status(self) -> dict:
        age = None if self._last_ok is None else round(time.monotonic() - self._last_ok, 3)
        return {
            "role": "leader" if self._leader else "standby",
            "running": self._thread is not None and self._thread.is_alive(),
            "recovered": self._recovered,
            "ticks": self._ticks,
            "last_tick_age_seconds": age,
            "consecutive_errors": self._errors,
            "last_error": self._last_error,
        }


ticker = Ticker()


def start_ticker() -> None:
    if settings.RUN_TICKER:
        ticker.start()
