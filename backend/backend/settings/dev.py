from .base import *  # noqa: F401,F403

DEBUG = False  # debug mode defaults OFF everywhere; opt in explicitly if ever needed
ALLOWED_HOSTS = env.list("ALLOWED_HOSTS", default=["localhost", "127.0.0.1"])  # noqa: F405
# The Vite dev server. The same list drives CORS and the WebSocket Origin check (prod must set it explicitly).
CORS_ALLOWED_ORIGINS = env.list(  # noqa: F405
    "CORS_ALLOWED_ORIGINS", default=["http://localhost:5173", "http://127.0.0.1:5173"]
)
