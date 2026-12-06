"""The in-process ticker (ADR-004). No Celery, no Redis: timers are persisted deadlines (`next_wakeup_at`) and this loop
advances whatever is due. It owns no logic; it calls the same services as the API, so there is one set of rules.

Safety properties
* Never dies: every iteration is wrapped; errors are counted, logged and retried with backoff.
* Recovery first: on boot the engine assumes nothing about the controller (docs/04) before any tick runs. A failed
  recovery is retried, never skipped.
* Several workers may each run a ticker: due junctions are taken with SKIP LOCKED, so they never double-process.
* If this thread stalls, reading a junction advances an overdue deadline anyway (services.junction_snapshot).
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timedelta

from django.conf import settings
from django.db import close_old_connections, connections
from django.utils import timezone

logger = logging.getLogger("bayline.ticker")

MAX_BACKOFF_SECONDS = 5.0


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
        self._recovered = not recover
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

    def _loop(self) -> None:
        try:
            while not self._stop.is_set():
                self.run_once()
                close_old_connections()  # thread-owned hygiene; run_once itself must not touch the connection
                delay = (
                    min(MAX_BACKOFF_SECONDS, self.interval * 2 ** min(self._errors, 6))
                    if self._errors
                    else self.interval
                )
                self._stop.wait(delay)
        finally:
            connections.close_all()  # this thread's own connections

    def status(self) -> dict:
        age = None if self._last_ok is None else round(time.monotonic() - self._last_ok, 3)
        return {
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
