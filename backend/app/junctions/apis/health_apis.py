from django.conf import settings
from django.db import connection
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers

from app.junctions import ticker as ticker_module
from app.shared.apis import PublicApi
from app.shared.docs import errors
from app.shared.exceptions import ValidationFailed

TICKER_STALE_SECONDS = 10.0
TICKER_MAX_ERRORS = 3


def ticker_degraded(status: dict, *, leader_exists) -> bool:
    """The leader is judged on its own ticking. A standby is fine as long as SOME process leads (`leader_exists` is a callable so
    the catalog is only read when it matters)."""
    if not settings.RUN_TICKER:
        return False
    if status.get("role", "leader") == "standby":
        return not leader_exists()
    age = status["last_tick_age_seconds"]
    return (
        (not status["running"])
        or status["consecutive_errors"] >= TICKER_MAX_ERRORS
        or (age is not None and age > TICKER_STALE_SECONDS)
    )


TICKER_ROLES = ["leader", "standby"]


class TickerOut(serializers.Serializer):
    role = serializers.ChoiceField(
        choices=TICKER_ROLES,
        help_text="With several workers exactly one process (the leader) runs the timers.",
    )
    leader_present = serializers.BooleanField(help_text="Some process currently holds the ticker lock.")
    running = serializers.BooleanField()
    recovered = serializers.BooleanField(help_text="Boot recovery finished.")
    ticks = serializers.IntegerField()
    last_tick_age_seconds = serializers.FloatField(allow_null=True)
    consecutive_errors = serializers.IntegerField()
    last_error = serializers.CharField(allow_null=True, help_text="Exception class only.")


class HealthApi(PublicApi):
    """One endpoint, two depths: liveness by default, readiness with `?check=ready`."""

    throttle_scope = "anon"

    def get_throttles(self):
        """Liveness does no work and is what the platform probes, so strangers sharing the probe's address must not be able to
        starve it (a failed probe restarts the service). Readiness queries the database, so it stays rate limited."""
        if self.request.query_params.get("check", "live") == "live":
            return []
        return super().get_throttles()

    class OutputSerializer(serializers.Serializer):
        status = serializers.ChoiceField(
            choices=["ok", "degraded"],
            help_text="`ok`, or `degraded` (ready check only; still 200) when the ticker is unhealthy.",
        )
        db = serializers.CharField(required=False, help_text="`ok`. Only present with `check=ready`.")
        ticker = TickerOut(required=False, help_text="Only present with `check=ready`.")

    @extend_schema(
        tags=["Health"],
        summary="Liveness or readiness (no auth)",
        description="`GET /api/health` is liveness: trivially cheap, never touches the database, so an uptime pinger or keep-alive "
        "cron stays green even when the database is down, and it is exempt from rate limits so a probe cannot be starved. `GET /api/health?check=ready` is readiness: it runs one `SELECT 1` "
        "(503 when the database is unreachable) and reports the background ticker that advances timers. `status: degraded` "
        "(still 200) means the ticker is stopped, stalled for over 10 s, or failing: junction reads still advance overdue "
        "deadlines, but someone should look. Unknown query parameters (cache busters) are ignored.",
        parameters=[OpenApiParameter("check", str, enum=["live", "ready"], description="Default `live`.")],
        responses={200: OutputSerializer, **errors(400, 429, 503)},
    )
    def get(self, request):
        check = request.query_params.get("check", "live")
        if check not in ("live", "ready"):
            raise ValidationFailed(fields={"check": ["Use live or ready."]})
        if check == "live":
            return self.respond({"status": "ok"})
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
        status = ticker_module.ticker.status()
        degraded = ticker_degraded(status, leader_exists=ticker_module.leader_present)
        status = {**status, "role": status.get("role", "leader"), "leader_present": ticker_module.leader_present()}
        return self.respond({"status": "degraded" if degraded else "ok", "db": "ok", "ticker": status})
