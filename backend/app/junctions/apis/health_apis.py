from django.conf import settings
from django.db import connection
from drf_spectacular.utils import extend_schema
from rest_framework import serializers

from app.junctions.ticker import ticker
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


TICKER_STALE_SECONDS = 10.0
TICKER_MAX_ERRORS = 3


def ticker_degraded(status: dict) -> bool:
    if not settings.RUN_TICKER:
        return False
    age = status["last_tick_age_seconds"]
    return (
        (not status["running"])
        or status["consecutive_errors"] >= TICKER_MAX_ERRORS
        or (age is not None and age > TICKER_STALE_SECONDS)
    )


class TickerOut(serializers.Serializer):
    running = serializers.BooleanField()
    recovered = serializers.BooleanField(help_text="Boot recovery finished.")
    ticks = serializers.IntegerField()
    last_tick_age_seconds = serializers.FloatField(allow_null=True)
    consecutive_errors = serializers.IntegerField()
    last_error = serializers.CharField(allow_null=True, help_text="Exception class only.")


class ReadyApi(PublicApi):
    throttle_scope = "anon"

    class OutputSerializer(serializers.Serializer):
        status = serializers.ChoiceField(choices=["ok", "degraded"])
        db = serializers.CharField()
        ticker = TickerOut()

    @extend_schema(
        tags=["Health"],
        summary="Readiness (checks the database)",
        description="Runs one `SELECT 1` and reports the background ticker that advances timers. 503 when the database is unreachable. "
        "`status: degraded` (still 200) means the ticker is stopped, stalled for over 10 s, or failing: junction reads still "
        "advance overdue deadlines, but someone should look.",
        responses={200: OutputSerializer, **errors(429, 503)},
    )
    def get(self, request):
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
        status = ticker.status()
        return self.respond({"status": "degraded" if ticker_degraded(status) else "ok", "db": "ok", "ticker": status})
