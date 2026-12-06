from django.db import connection
from drf_spectacular.utils import extend_schema
from rest_framework import serializers

from app.shared.apis import PublicApi
from app.shared.docs import errors


class HealthApi(PublicApi):
    throttle_scope = "anon"

    class OutputSerializer(serializers.Serializer):
        status = serializers.CharField(help_text="Always `ok` while the process is up.")

    @extend_schema(
        tags=["Health"],
        summary="Liveness (no auth, no database)",
        description="Trivially cheap. Point an uptime pinger or keep-alive cron here. It never touches the database, so it "
        "stays green even when the database is down; use `/api/health/ready` to check the database.",
        responses={200: OutputSerializer, **errors(429)},
    )
    def get(self, request):
        return self.respond({"status": "ok"})


class ReadyApi(PublicApi):
    throttle_scope = "anon"

    class OutputSerializer(serializers.Serializer):
        status = serializers.CharField()
        db = serializers.CharField()

    @extend_schema(
        tags=["Health"],
        summary="Readiness (checks the database)",
        description="Runs one `SELECT 1`. Returns 503 when the database is unreachable.",
        responses={200: OutputSerializer, **errors(429, 503)},
    )
    def get(self, request):
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
        return self.respond({"status": "ok", "db": "ok"})
