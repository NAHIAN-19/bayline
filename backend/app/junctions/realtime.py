"""After-commit fan-out to WebSocket clients. Process-local connection counts let us skip all work when nobody listens."""

from __future__ import annotations

import logging
import threading
from collections import Counter

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer

logger = logging.getLogger("bayline.realtime")

_lock = threading.Lock()
_listeners: Counter[str] = Counter()


def group_name(junction_id) -> str:
    return f"junction.{junction_id}"


def listener_added(junction_id) -> None:
    with _lock:
        _listeners[str(junction_id)] += 1


def listener_removed(junction_id) -> None:
    with _lock:
        _listeners[str(junction_id)] = max(0, _listeners[str(junction_id)] - 1)


def has_listeners(junction_id) -> bool:
    return _listeners[str(junction_id)] > 0


def broadcast(junction_id, messages: list[dict]) -> None:
    """Never raises: a broken socket must not fail a committed mutation. Clients resync from the next snapshot."""
    layer = get_channel_layer()
    if layer is None:
        return
    try:
        for message in messages:
            async_to_sync(layer.group_send)(group_name(junction_id), {"type": "junction.message", "payload": message})
    except Exception:  # noqa: BLE001 - includes ChannelFull
        logger.warning("broadcast_failed", extra={"junction_id": str(junction_id)}, exc_info=True)


_connections: Counter[int] = Counter()


def connection_reserve(user_id: int, limit: int) -> bool:
    """Per-user cap on open sockets (process-local). Returns False when the user is already at the limit."""
    with _lock:
        if _connections[user_id] >= limit:
            return False
        _connections[user_id] += 1
        return True


def connection_release(user_id: int) -> None:
    with _lock:
        _connections[user_id] = max(0, _connections[user_id] - 1)
