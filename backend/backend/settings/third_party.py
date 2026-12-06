"""DRF, Channels, CORS, spectacular. SimpleJWT, throttling and compression are wired in M3 / M7."""

import environ

env = environ.Env()

REST_FRAMEWORK = {
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_PARSER_CLASSES": ["rest_framework.parsers.JSONParser"],
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
}

SPECTACULAR_SETTINGS = {"TITLE": "Bayline API", "VERSION": "1.0.0", "SERVE_INCLUDE_SCHEMA": False}

# In-memory channel layer: no Redis in v1 (ADR-004/006). Small capacity: a slow client loses messages and resyncs.
CHANNEL_LAYERS = {
    "default": {"BACKEND": "channels.layers.InMemoryChannelLayer", "CONFIG": {"capacity": 20, "expiry": 5}}
}

CORS_ALLOWED_ORIGINS = env.list("CORS_ALLOWED_ORIGINS", default=[])
