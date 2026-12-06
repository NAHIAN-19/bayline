"""Project constants. Every tunable is read from the environment with a default (docs/03, docs/06)."""

import environ

env = environ.Env()

ASGI_THREADS = env.int("ASGI_THREADS", default=8)
RUN_TICKER = env.bool("RUN_TICKER", default=True)
TICKER_INTERVAL_SECONDS = env.float("TICKER_INTERVAL_SECONDS", default=0.25)

# Scoring constants (docs/04). Passed into the pure engine via JunctionConfig; not per-junction columns.
SCORING_WEIGHTS = {"EMERGENCY": 1000, "TRUCK": 5, "FORKLIFT": 3, "EMPLOYEE_VEHICLE": 1}
SCORING_WAIT_COEFF = 0.5
SCORING_STARVATION_RATE = 5.0
SCORING_HYSTERESIS = 1.25

# Rate limits are token buckets (app/shared/ratelimit.py): scope -> (sustained requests per minute, burst size).
# A client may burst up to `burst` calls at once, then is held to the sustained rate. Buckets live in process memory, so with
# WEB_CONCURRENCY workers each worker enforces 1/N of these numbers (the total stays about the same).
THROTTLE_BUCKETS = {
    "login": (5, 5),
    "refresh": (30, 10),
    "auth": (60, 20),
    "read": (300, 60),
    "command": (30, 10),
    "telemetry": (600, 100),
    "ack": (120, 30),
    "junction_create": (10, 5),
    "admin_read": (120, 30),
    "admin_write": (30, 10),
    "anon": (30, 10),
}
WEB_CONCURRENCY = env.int("WEB_CONCURRENCY", default=1)  # uvicorn worker processes (also read by uvicorn itself)
# With several workers each one must tell the others about a change (PostgreSQL NOTIFY, ADR-019). Off for a single worker.
REALTIME_PEER_NOTIFY = env.bool("REALTIME_PEER_NOTIFY", default=WEB_CONCURRENCY > 1)

# Request body cap (docs/07): 16 KB.
DATA_UPLOAD_MAX_MEMORY_SIZE = 16 * 1024

# Auth cookie + proxies
AUTH_COOKIE_SECURE = env.bool("AUTH_COOKIE_SECURE", default=False)  # prod.py forces True
TRUSTED_PROXY_COUNT = env.int("TRUSTED_PROXY_COUNT", default=0)  # proxies in front of us that append to X-Forwarded-For


# WebSocket stream
WS_HEARTBEAT_SECONDS = env.float(
    "WS_HEARTBEAT_SECONDS", default=15.0
)  # the console treats 2 missed beats as a dead stream
WS_MAX_CONNECTIONS_PER_USER = env.int("WS_MAX_CONNECTIONS_PER_USER", default=5)
WS_MAX_MESSAGE_BYTES = 1024  # the stream is read-only; clients have nothing legitimate to send

# Supabase's REST "Data API" roles. After every migrate they are shut out of our tables (app/shared/dataapi.py); no-op elsewhere.
DATA_API_ROLES = ("anon", "authenticated")
