"""A simulated PLC. AUTO acknowledges by itself after `ack_latency_ms`; MANUAL waits for POST /api/controller/ack
(the simulation panel plays the controller: ACK, NACK, OFFLINE, delayed ACK, divergent report)."""

from __future__ import annotations

import logging
import threading

from django.db import close_old_connections

from .port import DispatchedCommand

logger = logging.getLogger("bayline.controller")


class SimulatedController:
    def dispatch(self, command: DispatchedCommand) -> None:
        if command.controller_mode != "AUTO":
            return
        timer = threading.Timer(command.ack_latency_ms / 1000, self._auto_ack, args=(command,))
        timer.daemon = True  # a crash loses the timer; boot recovery re-sends the safe command (ADR-005)
        timer.start()

    @staticmethod
    def _auto_ack(command: DispatchedCommand) -> None:
        from app.junctions import services  # late import: avoids a cycle at startup

        try:
            services.controller_ack_apply(
                actor=None,
                junction_id=command.junction_id,
                command_id=command.command_id,
                result="ACK",
                reported_signals=None,
            )
        except Exception:  # noqa: BLE001 - a lost simulated ACK is exactly a timeout; the engine handles it
            logger.warning("simulated_ack_failed", extra={"command_id": command.command_id}, exc_info=True)
        finally:
            close_old_connections()
