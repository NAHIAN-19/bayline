from django.urls import path

from .apis.command_apis import JunctionCommandApi
from .apis.controller_apis import ControllerAckApi
from .apis.junction_apis import (
    JunctionDetailApi,
    JunctionHistoryApi,
    JunctionQueueHoldApi,
    JunctionsApi,
    JunctionStatusApi,
)

urlpatterns = [
    path("junctions", JunctionsApi.as_view()),
    path("junctions/<uuid:junction_id>", JunctionDetailApi.as_view()),
    path("junctions/<uuid:junction_id>/commands", JunctionCommandApi.as_view()),
    path("junctions/<uuid:junction_id>/queue-hold", JunctionQueueHoldApi.as_view()),
    path("junctions/<uuid:junction_id>/status", JunctionStatusApi.as_view()),
    path("junctions/<uuid:junction_id>/history", JunctionHistoryApi.as_view()),
    path("controller/ack", ControllerAckApi.as_view()),
]
