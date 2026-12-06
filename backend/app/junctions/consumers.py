"""Read-only live stream of one junction. Auth is a short-lived signed ticket (browsers cannot set headers on a WebSocket).

Nothing a client sends changes anything: all mutations go through the REST API, where authorization, validation and the
junction lock live. Close codes: 4401 bad/expired ticket, 4404 unknown junction, 4429 too many connections, 1009 too big.
"""

from __future__ import annotations

import asyncio
import logging
from urllib.parse import parse_qs

import orjson
from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncWebsocketConsumer
from django.conf import settings
from django.utils import timezone

from app.accounts import services as accounts
from app.junctions import realtime, selectors, services

logger = logging.getLogger("bayline.realtime")

CLOSE_UNAUTHENTICATED, CLOSE_NOT_FOUND, CLOSE_TOO_MANY = 4401, 4404, 4429


def encode(payload) -> str:
    return orjson.dumps(payload).decode()


class JunctionConsumer(AsyncWebsocketConsumer):
    async def connect(self):
        self.junction_id = self.scope["url_route"]["kwargs"]["junction_id"]
        self.user_id: int | None = None
        self.principal = None
        self.joined = False
        self.beat: asyncio.Task | None = None
        try:
            if not await self._admit():
                return
            await self.channel_layer.group_add(realtime.group_name(self.junction_id), self.channel_name)
            self.joined = True
            realtime.listener_added(self.junction_id)
            snapshot = await database_sync_to_async(services.junction_snapshot)(junction_id=self.junction_id)
            await self.send(encode({"type": "snapshot", "version": snapshot["state"]["version"], "data": snapshot}))
            self.beat = asyncio.create_task(self._heartbeat())
        except Exception:  # noqa: BLE001 - never leak a reserved slot or a half-registered listener
            logger.error("ws_connect_failed", exc_info=True)
            await self._cleanup()
            await self.close(code=1011)

    async def _admit(self) -> bool:
        """Authenticate, check the junction, reserve a slot, accept. Refusals are accepted-then-closed so a browser can read the
        close code (a pre-accept rejection is an opaque 1006 to JavaScript)."""
        query = parse_qs(self.scope.get("query_string", b"").decode("latin-1"))
        ticket = (query.get("ticket") or [""])[0]
        principal = accounts.ws_ticket_verify(ticket) if ticket and len(ticket) < 512 else None
        if principal is None or not await database_sync_to_async(accounts.session_alive)(principal):
            await self._refuse(CLOSE_UNAUTHENTICATED)
            return False
        self.principal = principal
        if not await database_sync_to_async(selectors.junction_exists)(self.junction_id):
            await self._refuse(CLOSE_NOT_FOUND)
            return False
        if not realtime.connection_reserve(principal.id, settings.WS_MAX_CONNECTIONS_PER_USER):
            await self._refuse(CLOSE_TOO_MANY)
            return False
        self.user_id = principal.id
        await self.accept()
        return True

    async def _refuse(self, code: int) -> None:
        await self.accept()
        await self.close(code=code)

    async def _heartbeat(self) -> None:
        while True:
            await asyncio.sleep(settings.WS_HEARTBEAT_SECONDS)
            # Revocation reaches an open stream within one beat: signed out, signed out everywhere, or account deactivated.
            if not await database_sync_to_async(accounts.session_alive)(self.principal):
                await self.close(code=CLOSE_UNAUTHENTICATED)
                return
            await self.send(encode({"type": "heartbeat", "server_time": timezone.now()}))

    async def junction_message(self, event) -> None:
        await self.send(encode(event["payload"]))

    async def receive(self, text_data=None, bytes_data=None):
        size = len(text_data) if text_data is not None else len(bytes_data or b"")
        if size > settings.WS_MAX_MESSAGE_BYTES:
            await self.close(code=1009)
        # Otherwise ignored on purpose: this stream is read-only.

    async def disconnect(self, code):
        await self._cleanup()

    async def _cleanup(self) -> None:
        if self.beat is not None:
            self.beat.cancel()
            self.beat = None
        if self.joined:
            self.joined = False
            realtime.listener_removed(self.junction_id)
            await self.channel_layer.group_discard(realtime.group_name(self.junction_id), self.channel_name)
        if self.user_id is not None:
            realtime.connection_release(self.user_id)
            self.user_id = None
