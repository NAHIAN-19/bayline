from django.urls import re_path

from .consumers import JunctionConsumer

websocket_urlpatterns = [
    re_path(
        r"\Aws/junctions/(?P<junction_id>[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})/\Z",
        JunctionConsumer.as_asgi(),
    ),
]
