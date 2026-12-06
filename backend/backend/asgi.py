import os

from django.core.asgi import get_asgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "backend.settings")
django_asgi = get_asgi_application()  # initialises Django before anything imports models

from app.junctions.ticker import start_ticker, ticker  # noqa: E402 - needs Django set up first
from backend.lifespan import with_lifespan  # noqa: E402

# Channels routing (WebSocket) is added in the realtime step.
application = with_lifespan(django_asgi, on_startup=start_ticker, on_shutdown=ticker.stop)
