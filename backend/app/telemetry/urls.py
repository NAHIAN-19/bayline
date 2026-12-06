from django.urls import path

from .apis.telemetry_apis import TelemetryEventApi

urlpatterns = [path("telemetry/events", TelemetryEventApi.as_view())]
