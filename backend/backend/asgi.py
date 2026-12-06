import os

from django.core.asgi import get_asgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "backend.settings")
django_asgi = get_asgi_application()  # initialises Django before anything imports models

from channels.routing import ProtocolTypeRouter  # noqa: E402

from app.junctions.ticker import start_ticker, ticker  # noqa: E402 - needs Django set up first
from backend.lifespan import with_lifespan  # noqa: E402
from backend.routing import websocket_application  # noqa: E402

router = ProtocolTypeRouter({"http": django_asgi, "websocket": websocket_application})
application = with_lifespan(router, on_startup=start_ticker, on_shutdown=ticker.stop)
