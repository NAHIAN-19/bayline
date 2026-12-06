"""DRF, SimpleJWT, Channels, CORS, spectacular. Compression is wired in M7."""

from datetime import timedelta

import environ

from .api_docs import DESCRIPTION

env = environ.Env()

REST_FRAMEWORK = {
    "DEFAULT_SCHEMA_CLASS": "app.shared.schema.BaylineAutoSchema",
    "DEFAULT_PARSER_CLASSES": ["rest_framework.parsers.JSONParser"],
    "DEFAULT_RENDERER_CLASSES": ["app.shared.renderers.ORJSONRenderer"],
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "app.accounts.authentication.BaylineJWTAuthentication",
        "app.accounts.authentication.DeviceKeyAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [],  # every API declares its own through BaseApi (hard rule 8)
    "EXCEPTION_HANDLER": "app.shared.exception_handler.api_exception_handler",
    "UNAUTHENTICATED_USER": None,
}

# Pinned algorithm, issuer and audience; separate signing key (JWT checklist). We rotate refresh tokens ourselves
# (app.accounts.services) so the account is re-checked on every refresh.
SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=10),
    "REFRESH_TOKEN_LIFETIME": timedelta(hours=24),
    "ROTATE_REFRESH_TOKENS": False,
    "BLACKLIST_AFTER_ROTATION": False,
    "UPDATE_LAST_LOGIN": False,
    "ALGORITHM": "HS256",
    "SIGNING_KEY": env("JWT_SIGNING_KEY"),  # never the Django SECRET_KEY
    "ISSUER": "bayline",
    "AUDIENCE": "bayline-api",
    "AUTH_HEADER_TYPES": ("Bearer",),
    "USER_ID_FIELD": "id",
    "USER_ID_CLAIM": "user_id",
}

# Token-bucket state lives here (per process). Big enough that a flood of distinct clients cannot evict a limited one.
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "OPTIONS": {"MAX_ENTRIES": 50_000, "CULL_FREQUENCY": 4},
    }
}

# In-memory channel layer: no Redis in v1 (ADR-004/006). Small capacity: a slow client loses messages and resyncs.
CHANNEL_LAYERS = {
    "default": {"BACKEND": "channels.layers.InMemoryChannelLayer", "CONFIG": {"capacity": 20, "expiry": 5}}
}

CORS_ALLOWED_ORIGINS = env.list("CORS_ALLOWED_ORIGINS", default=[])
CORS_ALLOW_CREDENTIALS = True
CORS_ALLOW_HEADERS = [
    "accept",
    "authorization",
    "content-type",
    "idempotency-key",
    "x-requested-with",
    "x-token-delivery",
    "x-request-id",
]
CORS_EXPOSE_HEADERS = ["Retry-After", "X-Request-ID"]

SPECTACULAR_SETTINGS = {
    "TITLE": "Bayline API",
    "VERSION": "1.0.0",
    "DESCRIPTION": DESCRIPTION,
    "SERVE_INCLUDE_SCHEMA": False,
    "SCHEMA_PATH_PREFIX": r"/api",
    "COMPONENT_SPLIT_REQUEST": True,
    "ENUM_NAME_OVERRIDES": {
        "RoleEnum": "app.accounts.models.Role",
        "TickerRoleEnum": "app.junctions.apis.health_apis.TICKER_ROLES",
        "JunctionStatusEnum": "app.junctions.models.JunctionStatus",
    },
    "TAGS": [
        {"name": "Auth", "description": "Sign in, refresh, sign out, WebSocket tickets."},
        {"name": "Junctions", "description": "List, create and read junctions; the live snapshot."},
        {"name": "Commands", "description": "Operator intents: manual green request, return to automatic."},
        {"name": "Telemetry", "description": "Vehicle arrival / clearance events from sensors."},
        {"name": "Controller", "description": "Simulated signal controller: ACK, NACK, OFFLINE, delayed ACK."},
        {"name": "Audit", "description": "Immutable, filterable event history."},
        {"name": "Health", "description": "Liveness and readiness."},
    ],
    "SWAGGER_UI_SETTINGS": {"persistAuthorization": True, "displayRequestDuration": True},
}
