"""After-commit fan-out to WebSocket clients.

One worker: the committing process pushes to its own sockets through the in-memory channel layer.
Several workers (ADR-019): that still happens, and the committing process also sends a PostgreSQL NOTIFY. Every other worker
runs `peer_listener`, which LISTENs, and for a junction it has sockets on reads the fresh state from the database and pushes it
locally. NOTIFY is delivered only if the transaction committed, and carries ids and a version, never the data itself (8 kB cap).
Process-local connection counts let us skip all work when nobody here is listening.
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import uuid
from collections import Counter

import psycopg
from asgiref.sync import async_to_sync, sync_to_async
from channels.layers import get_channel_layer
from django.conf import settings
from django.db import connection

from app.shared.db import raw_conninfo

logger = logging.getLogger("bayline.realtime")

PROCESS_ID = uuid.uuid4().hex  # who sent a NOTIFY, so a worker can ignore its own
PEER_CHANNEL = "bayline_junction"
MAX_AUDIT_IDS = 50  # keeps the NOTIFY payload far below PostgreSQL's 8000-byte limit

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


# ----------------------------------------------------------------------------------------------- between workers
def notify_peers(junction_id, version: int, audit_ids: list[int], *, origin: str | None = None) -> None:
    """Tell the other workers a junction changed. Never raises. A no-op for a single worker (no extra query)."""
    if not settings.REALTIME_PEER_NOTIFY:
        return
    payload = json.dumps(
        {"o": origin or PROCESS_ID, "j": str(junction_id), "v": version, "a": audit_ids[:MAX_AUDIT_IDS]},
        separators=(",", ":"),
    )
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_notify(%s, %s)", [PEER_CHANNEL, payload])
    except Exception:  # noqa: BLE001 - a failed NOTIFY must not fail a committed mutation; peers resync on reconnect/poll
        logger.warning("peer_notify_failed", extra={"junction_id": str(junction_id)}, exc_info=True)


_last_pushed: dict[str, int] = {}  # junction -> newest snapshot version pushed because of a peer's NOTIFY


def _watched() -> list[str]:
    with _lock:
        return [j for j, n in _listeners.items() if n > 0]


def _load_for_push(junction_id: str, audit_ids: list[int], want_snapshot: bool, notified: int = -1) -> list[dict]:
    from django.utils import timezone

    from app.audit.models import AuditLog

    from . import selectors
    from .services import audit_message

    messages: list[dict] = []
    if want_snapshot:
        snapshot = selectors.junction_snapshot_get(junction_id, timezone.now())
        _last_pushed[junction_id] = max(_last_pushed.get(junction_id, -1), notified, snapshot["state"]["version"])
        messages.append({"type": "snapshot", "version": snapshot["state"]["version"], "data": snapshot})
    if audit_ids:
        rows = AuditLog.objects.filter(junction_id=junction_id, pk__in=audit_ids).order_by("id")
        messages += [{"type": "audit", "data": audit_message(r)} for r in rows]
    return messages


async def _push_local(junction_id: str, messages: list[dict]) -> None:
    layer = get_channel_layer()
    for message in messages:
        await layer.group_send(group_name(junction_id), {"type": "junction.message", "payload": message})


async def handle_peer_message(raw: str) -> None:
    """One NOTIFY from another worker. Cheap when nobody here watches the junction; coalesces bursts by version."""
    try:
        data = json.loads(raw)
        origin, junction_id, version = data["o"], str(uuid.UUID(str(data["j"]))), int(data["v"])
        audit_ids = [int(i) for i in data.get("a", [])][:MAX_AUDIT_IDS]
    except (ValueError, KeyError, TypeError, AttributeError):
        return  # not ours / garbled: ignore
    if origin == PROCESS_ID or not has_listeners(junction_id):
        return
    want_snapshot = version > _last_pushed.get(junction_id, -1)  # a burst of 10 changes costs one read, not ten
    if not want_snapshot and not audit_ids:
        return
    messages = await sync_to_async(_load_for_push)(junction_id, audit_ids, want_snapshot, version)
    await _push_local(junction_id, messages)


async def resync_listeners() -> None:
    """After (re)connecting we may have missed notifications: push the current state of every junction we have sockets on."""
    for junction_id in _watched():
        try:
            messages = await sync_to_async(_load_for_push)(junction_id, [], True)
            await _push_local(junction_id, messages)
        except Exception:  # noqa: BLE001
            logger.warning("peer_resync_failed", extra={"junction_id": junction_id}, exc_info=True)


async def peer_listener() -> None:
    """Runs for the life of the worker (an asyncio task on the server's event loop). Reconnects with backoff, forever."""
    backoff = 1.0
    while True:
        try:
            async with await psycopg.AsyncConnection.connect(raw_conninfo(), autocommit=True) as conn:
                await conn.execute(f"LISTEN {PEER_CHANNEL}")
                await resync_listeners()
                backoff = 1.0
                async for notification in conn.notifies():
                    try:
                        await handle_peer_message(notification.payload)
                    except Exception:  # noqa: BLE001 - one bad message must not end the listener
                        logger.warning("peer_message_failed", exc_info=True)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            logger.warning("peer_listener_lost", exc_info=True)
        await asyncio.sleep(backoff)
        backoff = min(backoff * 2, 15.0)
