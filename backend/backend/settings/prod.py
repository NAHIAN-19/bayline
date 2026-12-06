from .base import *  # noqa: F401,F403

DEBUG = False
# Required. Render also sets RENDER_EXTERNAL_HOSTNAME (the service's own onrender.com name): accepting it keeps the platform's
# health check working whatever Host it sends. Every other Host header is refused.
ALLOWED_HOSTS = [*env.list("ALLOWED_HOSTS"), *env.list("RENDER_EXTERNAL_HOSTNAME", default=[])]  # noqa: F405
SECURE_HSTS_SECONDS = 31536000
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = True
SECURE_REDIRECT_EXEMPT = [
    r"^api/health$"
]  # a probe without X-Forwarded-Proto gets its 200, not a redirect it may read as "down"
AUTH_COOKIE_SECURE = True
IS_PROD = True
