"""A minimal WebSocket test client. `channels.testing` imports daphne (not an approved dependency), so we build on asgiref."""

from urllib.parse import unquote, urlparse

from asgiref.testing import ApplicationCommunicator


class WebsocketCommunicator(ApplicationCommunicator):
    def __init__(self, application, path, headers=None):
        parsed = urlparse(path)
        super().__init__(
            application,
            {
                "type": "websocket",
                "path": unquote(parsed.path),
                "raw_path": parsed.path.encode(),
                "query_string": parsed.query.encode(),
                "headers": headers or [],
                "subprotocols": [],
            },
        )

    async def connect(self, timeout=15):
        await self.send_input({"type": "websocket.connect"})
        response = await self.receive_output(timeout)
        if response["type"] == "websocket.close":
            return False, response.get("code", 1000)
        assert response["type"] == "websocket.accept", response
        return True, response.get("subprotocol")

    async def send_to(self, text_data=None, bytes_data=None):
        await self.send_input({"type": "websocket.receive", "text": text_data, "bytes": bytes_data})

    async def receive_from(self, timeout=15):
        response = await self.receive_output(timeout)
        assert response["type"] == "websocket.send", response
        return response["text"] if response.get("text") is not None else response["bytes"]

    async def disconnect(self, code=1000, timeout=15):
        await self.send_input({"type": "websocket.disconnect", "code": code})
        await self.wait(timeout)
