"""Drive a junction through the real services (no shortcuts around the engine)."""

from datetime import timedelta

from django.utils import timezone

from app.junctions import services
from app.junctions.models import ControllerCommand, JunctionState


def pending_command(junction):
    return ControllerCommand.objects.filter(junction=junction, status="PENDING").first()


def ack_pending(junction, *, now=None, result="ACK", reported=None):
    cmd = pending_command(junction)
    assert cmd is not None, "no pending command to acknowledge"
    return services.controller_ack_apply(
        actor=None,
        junction_id=junction.pk,
        command_id=cmd.pk,
        result=result,
        reported_signals=reported,
        correlation_id=None,
        now=now,
    )


def age(junction, seconds):
    """Time travel for tests: pretend the current phase started `seconds` earlier (the engine takes `now` as an argument,
    so shifting stored timestamps is equivalent to the clock moving forward)."""
    delta = timedelta(seconds=seconds)
    state = JunctionState.objects.get(pk=junction.pk)
    state.phase_started_at -= delta
    if state.next_wakeup_at:
        state.next_wakeup_at -= delta
    state.save(update_fields=["phase_started_at", "next_wakeup_at"])


def settle_green(junction, *, aged=30):
    """A fresh junction starts ALL_RED. Let the clearance elapse, tick, ack the controller command: first GREEN, then
    `aged` seconds into it so minimum-green no longer defers operator requests."""
    age(junction, 60)
    now = timezone.now()
    services.tick_due_junctions(now=now)
    ack_pending(junction, now=now)
    age(junction, aged)
    return JunctionState.objects.get(pk=junction.pk)
