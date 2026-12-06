import asyncio

from backend.lifespan import with_lifespan


class Recorder:
    def __init__(self):
        self.events = []

    def start(self):
        self.events.append("start")

    def stop(self):
        self.events.append("stop")


def run_lifespan(app, *, fail_start=False):
    sent, inbox = [], asyncio.Queue()

    async def receive():
        return await inbox.get()

    async def send(message):
        sent.append(message["type"])

    async def main():
        task = asyncio.create_task(app({"type": "lifespan"}, receive, send))
        await inbox.put({"type": "lifespan.startup"})
        await asyncio.sleep(0.05)
        await inbox.put({"type": "lifespan.shutdown"})
        await task

    asyncio.run(main())
    return sent


def test_ticker_starts_on_startup_and_stops_on_shutdown():
    rec = Recorder()
    sent = run_lifespan(with_lifespan(None, on_startup=rec.start, on_shutdown=rec.stop))
    assert rec.events == ["start", "stop"]
    assert sent == ["lifespan.startup.complete", "lifespan.shutdown.complete"]


def test_a_failing_startup_hook_does_not_stop_the_server_from_serving():
    """The API must still come up (and fail safe on its own) if the ticker cannot start."""

    def boom():
        raise RuntimeError("x")

    sent = run_lifespan(with_lifespan(None, on_startup=boom, on_shutdown=lambda: None))
    assert sent[0] == "lifespan.startup.complete"


def test_other_scopes_pass_through_untouched():
    calls = []

    async def inner(scope, receive, send):
        calls.append(scope["type"])

    asyncio.run(with_lifespan(inner, on_startup=lambda: None, on_shutdown=lambda: None)({"type": "http"}, None, None))
    assert calls == ["http"]
