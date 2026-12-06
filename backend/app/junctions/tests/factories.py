"""Small builders used by DB tests. Plain functions beat heavy factories for this size."""

from __future__ import annotations

from django.utils import timezone

from app.junctions.domain.state_machine import initial_state
from app.junctions.mapping import config_from_junction, state_to_fields
from app.junctions.models import Junction, JunctionState

DEFAULT_GROUPS = [{"name": "NS", "directions": ["N", "S"]}, {"name": "EW", "directions": ["E", "W"]}]


def make_junction(code="A", groups=None, **overrides) -> Junction:
    junction = Junction.objects.create(
        **{"code": code, "name": f"Junction {code}", "phase_groups": groups or DEFAULT_GROUPS, **overrides}
    )
    state = initial_state(config_from_junction(junction), timezone.now())
    JunctionState.objects.create(junction=junction, **state_to_fields(state))
    return junction
