"""Services: the ONLY code that locks, reads, writes and commits for a junction (hard rules 1-4).

Every mutation is: transaction.atomic -> lock the junction's JunctionState row (SELECT ... FOR NO KEY UPDATE) ->
run the pure engine with `now` -> persist state, outbox command and audit rows -> after commit: dispatch to the
controller and broadcast. One lock per transaction, so there are no deadlocks (ADR-003).
"""

from __future__ import annotations

import functools
import logging
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from django.db import IntegrityError, OperationalError, transaction
from django.db.models import Q
from django.utils import timezone

from app.audit.models import AdminAction, AdminTarget, AuditLog
from app.audit.services import admin_action_record
from app.shared.exceptions import Conflict, NotFound, ServiceBusy, ValidationFailed
from app.shared.permissions import Principal

from . import realtime, selectors
from .controller.port import DispatchedCommand
from .controller.registry import get_controller
from .domain.errors import DomainRejection, TopologyError
from .domain.scoring import build_queues
from .domain.state_machine import (
    Ack,
    Command,
    StepResult,
    bind_command_id,
    initial_state,
    on_ack,
    on_command,
    on_out_of_service,
    on_recover,
    on_tick,
)
from .domain.topology import all_directions, validate_topology
from .domain.types import (
    AckOutcome,
    AckResult,
    AuditEvent,
    CommandOutcome,
    CommandStatus,
    CommandType,
    JunctionConfig,
    PhaseGroup,
    RecordAudit,
    RedispatchCommand,
    ResolveCommand,
    SendControllerCommand,
    Signal,
)
from .domain.types import JunctionState as DomainState
from .mapping import config_from_junction, state_from_model, state_to_fields
from .models import (
    CommandOutcomeChoice,
    ControllerCommand,
    Junction,
    JunctionState,
    JunctionStatus,
    OperatorCommand,
)

logger = logging.getLogger("bayline.junctions")

_LOCK_TIMEOUT, _STATEMENT_TIMEOUT = "55P03", "57014"


# --------------------------------------------------------------------------------------------- plumbing
def busy_on_lock_timeout(fn):
    """A lock or statement timeout is a clean 503 with Retry-After: nothing was changed, the client retries."""

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except OperationalError as exc:
            if getattr(exc.__cause__, "sqlstate", None) in (_LOCK_TIMEOUT, _STATEMENT_TIMEOUT):
                raise ServiceBusy() from exc
            raise

    return wrapper


@dataclass
class Locked:
    junction: Junction
    row: JunctionState
    config: JunctionConfig
    state: DomainState


def lock_junction(junction_id, *, skip_locked: bool = False) -> Locked | None:
    """Must be called inside transaction.atomic(). `skip_locked` is for the ticker: never wait on a busy junction."""
    qs = JunctionState.objects.select_for_update(no_key=True, of=("self",), skip_locked=skip_locked).select_related(
        "junction"
    )
    try:
        row = qs.exclude(junction__status=JunctionStatus.RETIRED).get(pk=junction_id)
    except (JunctionState.DoesNotExist, ValueError):
        return None
    return Locked(row.junction, row, config_from_junction(row.junction), state_from_model(row))


def queues_for(lk: Locked, now: datetime):
    return build_queues(
        lk.config, selectors.queue_rows(lk.junction.pk, selectors.presence_cutoff(lk.junction, lk.row, now))
    )


@dataclass(frozen=True)
class AuditSpec:
    event_type: AuditEvent
    direction: str | None = None
    payload: dict | None = None
    dedupe_key: str | None = None


def _actor_fields(actor: Principal | None) -> tuple[str, str | None]:
    return ("SYSTEM", None) if actor is None else (actor.actor_type, actor.key)


@dataclass(frozen=True)
class Applied:
    state: DomainState
    audit_rows: list[AuditLog]


def apply_result(
    lk: Locked,
    result: StepResult,
    *,
    now: datetime,
    actor: Principal | None,
    correlation_id: str | None,
    audit: Sequence[AuditSpec] = (),
    force_bump: bool = False,
) -> Applied:
    """Persist what the engine decided. Runs inside the caller's transaction; side effects are deferred to commit."""
    new = result.state
    changed = new != lk.state
    version = lk.state.version + (1 if changed or force_bump else 0)
    dispatch: list[DispatchedCommand] = []
    specs: list[AuditSpec] = list(audit)
    jid = lk.junction.pk

    for effect in result.effects:
        if isinstance(effect, ResolveCommand):
            ControllerCommand.objects.filter(pk=effect.command_id, junction_id=jid).update(
                status=effect.status.value, resolved_at=now
            )
        elif isinstance(effect, SendControllerCommand):
            if effect.supersedes_command_id is not None:
                ControllerCommand.objects.filter(
                    pk=effect.supersedes_command_id, junction_id=jid, status=CommandStatus.PENDING.value
                ).update(status=CommandStatus.SUPERSEDED.value, resolved_at=now)
            row = ControllerCommand.objects.create(
                junction_id=jid,
                desired_signals={d: str(v) for d, v in effect.desired_signals.items()},
                desired_phase=str(effect.desired_phase),
                desired_group=effect.desired_group,
                issued_at=now,
                ack_deadline=effect.ack_deadline,
                state_version=version,
            )
            new = bind_command_id(new, row.pk)
            dispatch.append(_dto(lk, row))
        elif isinstance(effect, RedispatchCommand):
            row = ControllerCommand.objects.get(pk=effect.command_id, junction_id=jid)
            dispatch.append(_dto(lk, row))
        elif isinstance(effect, RecordAudit):
            specs.append(AuditSpec(effect.event_type, effect.direction, dict(effect.payload)))

    if changed or force_bump:
        new = replace(new, version=version)
        JunctionState.objects.filter(pk=jid).update(**state_to_fields(new), updated_at=now)

    actor_type, actor_id = _actor_fields(actor)
    rows = [
        AuditLog(
            junction_id=jid,
            event_type=str(spec.event_type),
            direction=spec.direction,
            mode=str(new.mode),
            actor_type=actor_type,
            actor_id=actor_id,
            correlation_id=correlation_id,
            dedupe_key=spec.dedupe_key,
            state_version=new.version,
            payload=_bounded(spec.payload or {}),
        )
        for spec in specs
    ]
    if rows:
        rows = AuditLog.objects.bulk_create(rows)
    transaction.on_commit(lambda: _after_commit(jid, dispatch, rows, new.version))
    return Applied(new, rows)


def _bounded(payload: dict, limit: int = 2000) -> dict:
    """Audit payloads are small by design; anything bigger is a bug or an attack, so it is truncated, never stored whole."""
    import json

    text = json.dumps(payload, default=str)
    return payload if len(text) <= limit else {"truncated": True, "preview": text[:limit]}


def _dto(lk: Locked, row: ControllerCommand) -> DispatchedCommand:
    return DispatchedCommand(
        command_id=row.pk,
        junction_id=str(lk.junction.pk),
        desired_phase=row.desired_phase,
        desired_group=row.desired_group,
        desired_signals=row.desired_signals,
        ack_deadline=row.ack_deadline,
        controller_mode=lk.junction.controller_mode,
        ack_latency_ms=lk.junction.ack_latency_ms,
    )


def audit_message(row: AuditLog) -> dict:
    return {
        "id": row.pk,
        "occurred_at": row.occurred_at,
        "event_type": row.event_type,
        "direction": row.direction,
        "mode": row.mode,
        "actor_type": row.actor_type,
        "actor_id": row.actor_id,
        "correlation_id": row.correlation_id,
        "state_version": row.state_version,
        "payload": row.payload,
    }


def _after_commit(junction_id, dispatch: list[DispatchedCommand], rows: list[AuditLog], version: int) -> None:
    """Only after the database commit: commands never leave for a state that was rolled back (ADR-005)."""
    controller = get_controller()
    for command in dispatch:
        try:
            controller.dispatch(command)
        except Exception:  # noqa: BLE001 - an undelivered command is a missing ACK, which the engine already handles
            logger.error("controller_dispatch_failed", extra={"command_id": command.command_id}, exc_info=True)
    if realtime.has_listeners(junction_id):
        try:
            snapshot = selectors.junction_snapshot_get(junction_id, timezone.now())
            messages = [{"type": "snapshot", "version": snapshot["state"]["version"], "data": snapshot}]
            messages += [{"type": "audit", "data": audit_message(r)} for r in rows]
            realtime.broadcast(junction_id, messages)
        except Exception:  # noqa: BLE001
            logger.warning("snapshot_broadcast_failed", extra={"junction_id": str(junction_id)}, exc_info=True)
    realtime.notify_peers(junction_id, version, [r.pk for r in rows])  # other workers' sockets (no-op with one worker)


# ------------------------------------------------------------------------------------------ junctions
_TIMING_KEYS = (
    "yellow_seconds",
    "all_red_seconds",
    "min_green_seconds",
    "max_green_seconds",
    "ack_timeout_seconds",
    "recall_seconds",
    "presence_max_seconds",
)


@busy_on_lock_timeout
def junction_create(
    *, actor: Principal, payload: dict, correlation_id: str | None, now: datetime | None = None
) -> dict:
    now = now or timezone.now()
    groups = tuple(PhaseGroup(g["name"], tuple(g["directions"])) for g in payload["phase_groups"])
    try:
        validate_topology(groups)
    except TopologyError as exc:
        raise ValidationFailed(fields={"phase_groups": [str(exc)]}) from None
    timings = payload.get("timings") or {}
    min_g = timings.get("min_green_seconds", Junction._meta.get_field("min_green_seconds").default)
    max_g = timings.get("max_green_seconds", Junction._meta.get_field("max_green_seconds").default)
    if max_g <= min_g:
        raise ValidationFailed(fields={"timings": ["max_green_seconds must be greater than min_green_seconds."]})
    try:
        with transaction.atomic():
            junction = Junction.objects.create(
                code=payload["code"],
                name=payload["name"],
                phase_groups=[{"name": g.name, "directions": list(g.directions)} for g in groups],
                controller_mode=payload.get("controller_mode", "AUTO"),
                **{k: timings[k] for k in _TIMING_KEYS if k in timings},
            )
            state = initial_state(config_from_junction(junction), now)
            JunctionState.objects.create(junction=junction, **state_to_fields(state))
            actor_type, actor_id = _actor_fields(actor)
            AuditLog.objects.create(
                junction=junction,
                event_type=str(AuditEvent.JUNCTION_CREATED),
                mode=str(state.mode),
                actor_type=actor_type,
                actor_id=actor_id,
                correlation_id=correlation_id,
                state_version=0,
                payload={"code": junction.code, "groups": [g.name for g in groups]},
            )
            admin_action_record(
                actor=actor,
                action=AdminAction.JUNCTION_CREATED,
                target_type=AdminTarget.JUNCTION,
                target_id=junction.pk,
                target_label=junction.code,
                detail={"name": junction.name, "groups": [g.name for g in groups]},
                correlation_id=correlation_id,
            )
    except IntegrityError:
        raise ValidationFailed(fields={"code": ["A junction with this code already exists."]}) from None
    return selectors.snapshot_build(junction, JunctionState.objects.get(pk=junction.pk), [], now)


@busy_on_lock_timeout
def junction_update(
    *, actor: Principal, junction_id, payload: dict, correlation_id: str | None, now: datetime | None = None
) -> dict:
    """ADMIN tuning of an existing junction: name, timings, controller mode. The topology (phase groups, directions) is NOT
    editable: re-wiring a live junction is a new junction. The clearance minimums are enforced here and by CHECK constraints."""
    now = now or timezone.now()
    timings = payload.get("timings") or {}
    changes = {k: timings[k] for k in _TIMING_KEYS if k in timings}
    for k in ("name", "controller_mode"):
        if k in payload:
            changes[k] = payload[k]
    with transaction.atomic():
        lk = lock_junction(junction_id)
        if lk is None:
            raise NotFound("Junction not found.")
        merged_min = changes.get("min_green_seconds", lk.junction.min_green_seconds)
        merged_max = changes.get("max_green_seconds", lk.junction.max_green_seconds)
        if merged_max <= merged_min:
            raise ValidationFailed(fields={"timings": ["max_green_seconds must be greater than min_green_seconds."]})
        before = {k: getattr(lk.junction, k) for k in changes}
        diff = {k: {"from": before[k], "to": v} for k, v in changes.items() if before[k] != v}
        if not diff:
            return selectors.junction_snapshot_get(lk.junction.pk, now)
        Junction.objects.filter(pk=lk.junction.pk).update(**changes, updated_at=now)
        if "presence_max_seconds" in diff:
            # A new limit must not retroactively turn a queue that has really been waiting into ghosts: restart everyone's window
            # now (domain/presence.py treats a past queue_hold_until as a restart point). An active hold is left alone.
            JunctionState.objects.filter(pk=lk.junction.pk).filter(
                Q(queue_hold_until__isnull=True) | Q(queue_hold_until__lt=now)
            ).update(queue_hold_until=now)
        admin_action_record(
            actor=actor,
            action=AdminAction.JUNCTION_UPDATED,
            target_type=AdminTarget.JUNCTION,
            target_id=lk.junction.pk,
            target_label=lk.junction.code,
            detail={"changes": diff},
            correlation_id=correlation_id,
        )
        apply_result(
            lk,
            StepResult(lk.state, (), None),
            now=now,
            actor=actor,
            correlation_id=correlation_id,
            audit=[AuditSpec(AuditEvent.JUNCTION_UPDATED, None, {"changes": diff})],
            force_bump=True,
        )
        return selectors.junction_snapshot_get(lk.junction.pk, now)


@busy_on_lock_timeout
def junction_queue_hold_set(
    *, actor: Principal, junction_id, ttl_seconds: int, correlation_id: str | None, now: datetime | None = None
) -> dict:
    """Operator says "the detectors are right, keep the queues" (accident, roadworks). Pauses the ghost sweep until it ends.
    It never touches signals, so it does not go through the engine; it still takes the junction lock, bumps the version so
    open consoles update, and is audited."""
    now = now or timezone.now()
    until = now + timedelta(seconds=ttl_seconds)
    spec = AuditSpec(AuditEvent.QUEUE_HOLD_SET, None, {"ttl_seconds": ttl_seconds, "until": until.isoformat()})
    return _queue_hold_write(junction_id, until, spec, actor=actor, correlation_id=correlation_id, now=now)


@busy_on_lock_timeout
def junction_queue_hold_release(
    *, actor: Principal, junction_id, correlation_id: str | None, now: datetime | None = None
) -> dict:
    """End a hold now. Everyone then gets a fresh window rather than being written off at once (domain/presence.py)."""
    now = now or timezone.now()
    spec = AuditSpec(AuditEvent.QUEUE_HOLD_RELEASED, None, {})
    return _queue_hold_write(
        junction_id, now, spec, actor=actor, correlation_id=correlation_id, now=now, only_if_active=True
    )


def _queue_hold_write(junction_id, until, spec, *, actor, correlation_id, now, only_if_active=False) -> dict:
    with transaction.atomic():
        lk = lock_junction(junction_id)
        if lk is None:
            raise NotFound("Junction not found.")
        held = lk.row.queue_hold_until is not None and lk.row.queue_hold_until > now
        if only_if_active and not held:
            return selectors.junction_snapshot_get(
                lk.junction.pk, now
            )  # nothing to release: idempotent, no audit noise
        JunctionState.objects.filter(pk=lk.junction.pk).update(queue_hold_until=until)
        apply_result(
            lk,
            StepResult(lk.state, (), None),
            now=now,
            actor=actor,
            correlation_id=correlation_id,
            audit=[spec],
            force_bump=True,
        )
        return selectors.junction_snapshot_get(lk.junction.pk, now)


@busy_on_lock_timeout
def junction_status_set(
    *,
    actor: Principal,
    junction_id,
    status: str,
    reason: str | None,
    correlation_id: str | None,
    now: datetime | None = None,
) -> dict:
    """Take a junction out of service (accident, roadworks) or put it back.

    Out: the engine drives it to the safe all red (FAIL_SAFE behaviour) and it stays there; only a person brings it back.
    Back: the flag is cleared, then the junction resumes AUTOMATIC if the controller confirms all red, otherwise it stays in
    FAIL_SAFE and an operator finishes with RETURN_TO_AUTOMATIC. Asking for the status it already has changes nothing."""
    now = now or timezone.now()
    with transaction.atomic():
        lk = lock_junction(junction_id)
        if lk is None:
            raise NotFound("Junction not found.")
        if lk.junction.status == status:
            return selectors.junction_snapshot_get(lk.junction.pk, now)
        was = lk.junction.status
        if status == JunctionStatus.OUT_OF_SERVICE:
            Junction.objects.filter(pk=lk.junction.pk).update(
                status=status, status_reason=reason, status_changed_at=now, updated_at=now
            )
            result = on_out_of_service(lk.state, lk.config, queues_for(lk, now), now)
            spec = AuditSpec(AuditEvent.JUNCTION_OUT_OF_SERVICE, None, {"reason": reason})
        else:
            Junction.objects.filter(pk=lk.junction.pk).update(
                status=status, status_reason=None, status_changed_at=now, updated_at=now
            )
            try:
                result = on_command(
                    lk.state, lk.config, queues_for(lk, now), Command(CommandType.RETURN_TO_AUTOMATIC), now
                )
            except DomainRejection:
                result = StepResult(
                    lk.state
                )  # not safe to resume yet: an operator does it once the controller confirms
            spec = AuditSpec(AuditEvent.JUNCTION_IN_SERVICE, None, {})
        admin_action_record(
            actor=actor,
            action=AdminAction.JUNCTION_STATUS_CHANGED,
            target_type=AdminTarget.JUNCTION,
            target_id=lk.junction.pk,
            target_label=lk.junction.code,
            detail={"from": was, "to": status, **({"reason": reason} if reason else {})},
            correlation_id=correlation_id,
        )
        apply_result(lk, result, now=now, actor=actor, correlation_id=correlation_id, audit=[spec], force_bump=True)
        return selectors.junction_snapshot_get(lk.junction.pk, now)


@busy_on_lock_timeout
def junction_retire(*, actor: Principal, junction_id, correlation_id: str | None, now: datetime | None = None) -> dict:
    """ADMIN "deletes" a junction. Its audit history is immutable (ADR-012), so it is retired: nothing can operate it any more,
    the ticker and boot recovery skip it, lists hide it, history stays readable and its code stays reserved. It must be
    OUT_OF_SERVICE first, so a junction that is still running can never disappear from under the people using it."""
    now = now or timezone.now()
    with transaction.atomic():
        lk = lock_junction(junction_id)
        if lk is None:
            raise NotFound("Junction not found.")
        if lk.junction.status != JunctionStatus.OUT_OF_SERVICE:
            raise Conflict(
                "Take the junction out of service first (PUT /api/junctions/{id}/status), then retire it.",
                code="JUNCTION_NOT_OUT_OF_SERVICE",
            )
        Junction.objects.filter(pk=lk.junction.pk).update(
            status=JunctionStatus.RETIRED, status_changed_at=now, updated_at=now
        )
        admin_action_record(
            actor=actor,
            action=AdminAction.JUNCTION_RETIRED,
            target_type=AdminTarget.JUNCTION,
            target_id=lk.junction.pk,
            target_label=lk.junction.code,
            detail={"reason_was": lk.junction.status_reason},
            correlation_id=correlation_id,
        )
        apply_result(
            lk,
            StepResult(lk.state, (), None),
            now=now,
            actor=actor,
            correlation_id=correlation_id,
            audit=[AuditSpec(AuditEvent.JUNCTION_RETIRED, None, {})],
            force_bump=True,
        )
        return selectors.junction_snapshot_get(lk.junction.pk, now)


def junction_snapshot(*, junction_id, now: datetime | None = None) -> dict:
    """Read the snapshot; if a deadline is overdue (the ticker stalled), advance it first so a stall self-corrects (ADR-004)."""
    now = now or timezone.now()
    snapshot = selectors.junction_snapshot_get(junction_id, now)
    due = snapshot["state"]["next_wakeup_at"]
    if due is not None and due <= now and junction_tick_if_due(junction_id=junction_id, now=now):
        snapshot = selectors.junction_snapshot_get(junction_id, now)
    return snapshot


# ------------------------------------------------------------------------------------------- commands
def _state_brief(state: DomainState) -> dict:
    return {"version": state.version, "mode": str(state.mode), "phase": str(state.phase)}


@busy_on_lock_timeout
def junction_command_submit(
    *,
    actor: Principal,
    junction_id,
    command_type: CommandType,
    direction: str | None,
    ttl_seconds: int | None,
    idempotency_key: str | None,
    correlation_id: str | None,
    now: datetime | None = None,
) -> tuple[dict, int]:
    """Operator intent. Returns (response data, http status). Raises Conflict with a stable code when not allowed."""
    now = now or timezone.now()
    fingerprint = {"type": str(command_type), "direction": direction, "ttl_seconds": ttl_seconds}
    rejection: DomainRejection | None = None
    try:
        with transaction.atomic():
            lk = lock_junction(junction_id)
            if lk is None:
                raise NotFound("Junction not found.")
            if idempotency_key:
                stored = OperatorCommand.objects.filter(user_id=actor.id, idempotency_key=idempotency_key).first()
                if stored is not None:
                    if stored.payload != fingerprint or str(stored.junction_id) != str(lk.junction.pk):
                        raise Conflict(
                            "This Idempotency-Key was already used for a different request.",
                            code="IDEMPOTENCY_KEY_REUSED",
                        )
                    if stored.outcome == CommandOutcomeChoice.REJECTED:
                        raise Conflict(
                            stored.response["message"], code=stored.reject_code, extra=stored.response.get("extra")
                        )
                    return {**stored.response, "replayed": True}, (202 if stored.outcome == "ACCEPTED" else 200)
            if direction is not None and direction not in all_directions(lk.config):
                raise ValidationFailed(
                    fields={
                        "direction": [f"Unknown direction. This junction has: {', '.join(all_directions(lk.config))}."]
                    }
                )
            queues = queues_for(lk, now)
            try:
                if (
                    lk.junction.status == JunctionStatus.OUT_OF_SERVICE
                    and command_type is CommandType.RETURN_TO_AUTOMATIC
                ):
                    raise DomainRejection(
                        "JUNCTION_OUT_OF_SERVICE",
                        "This junction was taken out of service. Return it to service first (PUT /api/junctions/{id}/status).",
                    )
                result = on_command(lk.state, lk.config, queues, Command(command_type, direction, ttl_seconds), now)
            except DomainRejection as exc:
                rejection = exc
                result = StepResult(lk.state)
            specs = []
            if rejection is not None:
                specs.append(
                    AuditSpec(
                        AuditEvent.COMMAND_REJECTED,
                        direction,
                        {"type": str(command_type), "code": rejection.code, "reason": rejection.reason},
                    )
                )
            applied = apply_result(lk, result, now=now, actor=actor, correlation_id=correlation_id, audit=specs)
            brief = _state_brief(applied.state)
            if rejection is not None:
                extra = {"mode": brief["mode"], "phase": brief["phase"], "version": brief["version"]}
                OperatorCommand.objects.create(
                    junction_id=lk.junction.pk,
                    user_id=actor.id,
                    type=str(command_type),
                    payload=fingerprint,
                    idempotency_key=idempotency_key,
                    outcome=CommandOutcomeChoice.REJECTED,
                    reject_code=rejection.code,
                    response={"message": rejection.reason, "extra": extra},
                )
            else:
                outcome = CommandOutcomeChoice(str(result.outcome))
                record = OperatorCommand.objects.create(
                    junction_id=lk.junction.pk,
                    user_id=actor.id,
                    type=str(command_type),
                    payload=fingerprint,
                    idempotency_key=idempotency_key,
                    outcome=outcome,
                    response={},
                )
                data = {"command_id": record.pk, "outcome": str(result.outcome), "replayed": False, "state": brief}
                OperatorCommand.objects.filter(pk=record.pk).update(response=data)
    except IntegrityError as exc:
        if "opcmd_unique_idempotency_key" not in str(exc):
            raise  # anything else is a bug, not a client mistake: let it surface as a 500 with a log line
        raise Conflict(
            "This Idempotency-Key is being used by another request.", code="IDEMPOTENCY_KEY_REUSED"
        ) from None
    if rejection is not None:
        raise Conflict(rejection.reason, code=rejection.code, extra=extra)
    return data, (202 if result.outcome is CommandOutcome.ACCEPTED else 200)


# ---------------------------------------------------------------------------------------- controller ack
_ACK_STATUS = {
    AckOutcome.CONFIRMED: "ACKED",
    AckOutcome.DIVERGED: "ACKED",
    AckOutcome.NACKED: "NACKED",
    AckOutcome.OFFLINE_REPORTED: "PENDING",
    AckOutcome.LATE_CONFIRMED: "TIMED_OUT",
    AckOutcome.LATE_IGNORED: "TIMED_OUT",
}


@busy_on_lock_timeout
def controller_ack_apply(
    *,
    actor: Principal | None,
    junction_id,
    command_id: int,
    result: str,
    reported_signals: dict | None,
    correlation_id: str | None = None,
    now: datetime | None = None,
) -> dict:
    now = now or timezone.now()
    with transaction.atomic():
        lk = lock_junction(junction_id)
        if lk is None:
            raise NotFound("Junction not found.")
        # IDOR guard: the command must belong to THIS junction (same request), never just any id.
        command = ControllerCommand.objects.filter(pk=command_id, junction_id=lk.junction.pk).values("status").first()
        if command is None:
            raise NotFound("Command not found for this junction.")
        reported = None
        if reported_signals is not None:
            expected = set(all_directions(lk.config))
            if set(reported_signals) != expected:
                raise ValidationFailed(
                    fields={"reported_signals": [f"Report exactly these directions: {', '.join(sorted(expected))}."]}
                )
            reported = {d: Signal(v) for d, v in reported_signals.items()}
        outcome = on_ack(lk.state, lk.config, queues_for(lk, now), Ack(command_id, AckResult(result), reported), now)
        applied = apply_result(lk, outcome, now=now, actor=actor, correlation_id=correlation_id)
    status = _ACK_STATUS.get(outcome.outcome, command["status"])
    return {
        "command_id": command_id,
        "status": status,
        "outcome": str(outcome.outcome),
        "mode": str(applied.state.mode),
        "version": applied.state.version,
        "late": outcome.outcome in (AckOutcome.LATE_CONFIRMED, AckOutcome.LATE_IGNORED),
    }


# --------------------------------------------------------------------------------- ticker and recovery
def _tick_locked(lk: Locked, now: datetime) -> bool:
    result = on_tick(lk.state, lk.config, queues_for(lk, now), now)
    applied = apply_result(lk, result, now=now, actor=None, correlation_id=None)
    return applied.state != lk.state


def tick_due_junctions(*, now: datetime | None = None, limit: int = 50) -> int:
    """Advance every junction whose persisted deadline passed. Same code path as an API mutation (one set of rules)."""
    now = now or timezone.now()
    due = list(
        JunctionState.objects.filter(next_wakeup_at__lte=now)
        .exclude(junction__status=JunctionStatus.RETIRED)
        .order_by("next_wakeup_at")
        .values_list("pk", flat=True)[:limit]
    )
    return sum(1 for jid in due if junction_tick_if_due(junction_id=jid, now=now))


def junction_tick_if_due(*, junction_id, now: datetime | None = None) -> bool:
    """Try-lock: if a request holds the junction, skip it (it is already being served) and come back next loop."""
    now = now or timezone.now()
    try:
        with transaction.atomic():
            lk = lock_junction(junction_id, skip_locked=True)
            if lk is None or lk.state.next_wakeup_at is None or lk.state.next_wakeup_at > now:
                return False
            return _tick_locked(lk, now)
    except OperationalError as exc:
        if getattr(exc.__cause__, "sqlstate", None) in (_LOCK_TIMEOUT, _STATEMENT_TIMEOUT):
            return False
        raise


def junction_recover_all(*, now: datetime | None = None) -> int:
    """Boot recovery (docs/04): assume nothing about the controller. Idempotent; one junction per transaction."""
    now = now or timezone.now()
    count = 0
    for jid in list(Junction.objects.exclude(status=JunctionStatus.RETIRED).values_list("pk", flat=True)):
        with transaction.atomic():
            lk = lock_junction(jid)
            if lk is None:
                continue
            apply_result(
                lk, on_recover(lk.state, lk.config, now), now=now, actor=None, correlation_id=None, force_bump=True
            )
            count += 1
    return count
