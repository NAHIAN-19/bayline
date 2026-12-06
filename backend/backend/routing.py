"""WebSocket entry point: Origin allow-list first, then the URL router. Authentication (the ticket) is in the consumer."""

import logging

from channels.routing import URLRouter
from django.conf import settings

from app.junctions.routing import websocket_urlpatterns

logger = logging.getLogger("bayline.realtime")


class OriginCheck:
    """Browsers always send Origin on a WebSocket handshake and cannot forge it from a page, so an allow-list stops another
    site from opening a socket with a ticket it obtained. A missing Origin is refused too (a ticket never leaves the console).
    The allow-list is read per connection from CORS_ALLOWED_ORIGINS, so there is one list to maintain."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "websocket":
            return await self.app(scope, receive, send)
        origin = dict(scope.get("headers", [])).get(b"origin", b"").decode("latin-1")
        if origin and origin in settings.CORS_ALLOWED_ORIGINS:
            return await self.app(scope, receive, send)
        logger.warning("ws_origin_refused", extra={"origin": origin[:100]})
        await receive()  # the websocket.connect event
        await send({"type": "websocket.close", "code": 403})


websocket_application = OriginCheck(URLRouter(websocket_urlpatterns))
