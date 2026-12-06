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

# Throttle scopes (docs/06)
THROTTLE_RATES = {
    "login": "5/min",
    "refresh": "30/min",
    "auth": "60/min",
    "read": "300/min",
    "command": "30/min",
    "telemetry": "600/min",
    "ack": "120/min",
    "junction_create": "10/min",
    "anon": "30/min",
}

# Request body cap (docs/07): 16 KB.
DATA_UPLOAD_MAX_MEMORY_SIZE = 16 * 1024

# Auth cookie + proxies
AUTH_COOKIE_SECURE = env.bool("AUTH_COOKIE_SECURE", default=False)  # prod.py forces True
TRUSTED_PROXY_COUNT = env.int("TRUSTED_PROXY_COUNT", default=0)  # proxies in front of us that append to X-Forwarded-For

# Sensor-fault protection: a vehicle 'present' longer than this is a ghost (CLEARED never arrived) and is expired.
VEHICLE_PRESENCE_MAX_SECONDS = env.int("VEHICLE_PRESENCE_MAX_SECONDS", default=900)

# WebSocket stream
WS_HEARTBEAT_SECONDS = env.float(
    "WS_HEARTBEAT_SECONDS", default=15.0
)  # the console treats 2 missed beats as a dead stream
WS_MAX_CONNECTIONS_PER_USER = env.int("WS_MAX_CONNECTIONS_PER_USER", default=5)
WS_MAX_MESSAGE_BYTES = 1024  # the stream is read-only; clients have nothing legitimate to send
