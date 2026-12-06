"""ASGI lifespan wrapper: start the ticker with the server, stop it on shutdown.

Channels' router does not handle the lifespan scope, so we do. A failing startup hook is logged and swallowed on purpose:
the API must still serve (reads self-correct overdue deadlines, ADR-004) and /api/health?check=ready reports the ticker as degraded.
"""

import logging

logger = logging.getLogger("bayline.lifespan")


def with_lifespan(app, *, on_startup, on_shutdown, on_startup_async=None, on_shutdown_async=None):
    async def wrapper(scope, receive, send):
        if scope["type"] != "lifespan":
            await app(scope, receive, send)
            return
        while True:
            message = await receive()
            if message["type"] == "lifespan.startup":
                try:
                    on_startup()
                    if on_startup_async is not None:
                        await on_startup_async()
                except Exception:  # noqa: BLE001
                    logger.error("startup_hook_failed", exc_info=True)
                await send({"type": "lifespan.startup.complete"})
            elif message["type"] == "lifespan.shutdown":
                try:
                    on_shutdown()
                    if on_shutdown_async is not None:
                        await on_shutdown_async()
                except Exception:  # noqa: BLE001
                    logger.error("shutdown_hook_failed", exc_info=True)
                await send({"type": "lifespan.shutdown.complete"})
                return

    return wrapper
