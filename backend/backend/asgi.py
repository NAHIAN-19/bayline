import asyncio
import os

from django.core.asgi import get_asgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "backend.settings")
django_asgi = get_asgi_application()  # initialises Django before anything imports models

from channels.routing import ProtocolTypeRouter  # noqa: E402
from django.conf import settings  # noqa: E402

from app.junctions.realtime import peer_listener  # noqa: E402
from app.junctions.ticker import start_ticker, ticker  # noqa: E402 - needs Django set up first
from backend.lifespan import with_lifespan  # noqa: E402
from backend.routing import websocket_application  # noqa: E402

router = ProtocolTypeRouter({"http": django_asgi, "websocket": websocket_application})

_peer_task: asyncio.Task | None = None


async def start_peer_listener() -> None:
    """With several workers, listen for the others' changes on this server's own event loop (ADR-019)."""
    global _peer_task
    if settings.REALTIME_PEER_NOTIFY:
        _peer_task = asyncio.get_running_loop().create_task(peer_listener())


async def stop_peer_listener() -> None:
    if _peer_task is not None:
        _peer_task.cancel()
        await asyncio.gather(_peer_task, return_exceptions=True)


application = with_lifespan(
    router,
    on_startup=start_ticker,
    on_shutdown=ticker.stop,
    on_startup_async=start_peer_listener,
    on_shutdown_async=stop_peer_listener,
)
