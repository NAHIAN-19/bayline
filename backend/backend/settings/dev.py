from .base import *  # noqa: F401,F403

DEBUG = False  # debug mode defaults OFF everywhere; opt in explicitly if ever needed
ALLOWED_HOSTS = env.list("ALLOWED_HOSTS", default=["localhost", "127.0.0.1"])  # noqa: F405
