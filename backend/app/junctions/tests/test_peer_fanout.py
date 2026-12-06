"""More than one worker: a change committed by ANOTHER process must still reach this process's sockets.

Each worker keeps its in-memory channel layer for its own sockets; PostgreSQL LISTEN/NOTIFY tells the others (ADR-019). The
"other process" here is simulated by committing with a different process id and with this process's own local push switched
off, so the only way a frame can arrive is through NOTIFY -> listener -> local push.
"""

import asyncio
import json

import pytest
from asgiref.sync import sync_to_async

from app.accounts.services import ws_ticket_issue
from app.junctions import realtime, services
from app.junctions.domain.types import CommandType
from app.junctions.tests.factories import make_junction
from app.junctions.tests.helpers import settle_green
from app.junctions.tests.test_websocket import _allowed_origin, communicator, principal, run  # noqa: F401
from app.shared.permissions import Principal

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture(autouse=True)
def _peer_notify_on(settings):
    settings.REALTIME_PEER_NOTIFY = True


@pytest.fixture
def operator(make_user):
    return Principal("user", make_user("OPERATOR").pk, role="OPERATOR")


def manual_green(junction, operator):
    return services.junction_command_submit(
        actor=operator,
        junction_id=junction.pk,
        command_type=CommandType.MANUAL_GREEN_REQUEST,
        direction="E",
        ttl_seconds=60,
        idempotency_key=None,
        correlation_id=None,
    )


async def drain(comm):
    seen = []
    while not await comm.receive_nothing(timeout=0.7):
        seen.append(json.loads(await comm.receive_from()))
    return seen


def test_a_change_made_by_another_worker_reaches_this_workers_sockets(monkeypatch, operator):
    junction = make_junction("A", controller_mode="MANUAL")
    settle_green(junction)
    ticket = ws_ticket_issue(principal())

    async def go():
        listener = asyncio.create_task(realtime.peer_listener())
        comm = communicator(junction.pk, ticket)
        await comm.connect()
        first = json.loads(await comm.receive_from())
        await asyncio.sleep(0.5)  # LISTEN is registered
        with monkeypatch.context() as m:
            real_notify = realtime.notify_peers
            m.setattr(realtime, "notify_peers", lambda *a, **k: real_notify(*a, origin="some-other-worker", **k))
            m.setattr(realtime, "broadcast", lambda *a, **k: None)  # that worker pushes to ITS sockets, not ours
            await sync_to_async(manual_green)(junction, operator)
        seen = await drain(comm)
        listener.cancel()
        await comm.disconnect()
        return first, seen

    first, seen = run(go())
    snapshots = [m for m in seen if m["type"] == "snapshot"]
    assert snapshots and snapshots[-1]["version"] > first["version"]
    assert snapshots[-1]["data"]["state"]["mode"] == "MANUAL"
    assert any(m["type"] == "audit" and m["data"]["event_type"] == "COMMAND_ACCEPTED" for m in seen)


def test_our_own_changes_are_not_pushed_twice(operator):
    junction = make_junction("A", controller_mode="MANUAL")
    settle_green(junction)
    ticket = ws_ticket_issue(principal())

    async def go():
        listener = asyncio.create_task(realtime.peer_listener())
        comm = communicator(junction.pk, ticket)
        await comm.connect()
        await comm.receive_from()
        await asyncio.sleep(0.5)
        await sync_to_async(manual_green)(junction, operator)  # same process: local push AND a NOTIFY we must ignore
        seen = await drain(comm)
        listener.cancel()
        await comm.disconnect()
        return seen

    seen = run(go())
    audits = [m for m in seen if m["type"] == "audit" and m["data"]["event_type"] == "COMMAND_ACCEPTED"]
    assert len(audits) == 1, "the notification from our own commit must be recognised and skipped"


def test_nothing_is_read_for_junctions_nobody_here_is_watching(monkeypatch, operator):
    junction = make_junction("A", controller_mode="MANUAL")
    settle_green(junction)
    from app.junctions import selectors

    calls = []
    real = selectors.junction_snapshot_get
    monkeypatch.setattr(selectors, "junction_snapshot_get", lambda *a, **k: calls.append(1) or real(*a, **k))
    payload = json.dumps({"o": "other", "j": str(junction.pk), "v": 99, "a": []})
    run(realtime.handle_peer_message(payload))
    assert calls == [], "no local listener, so no database work"


def test_older_or_repeated_versions_are_not_pushed_again():
    junction = make_junction("A")
    ticket = ws_ticket_issue(principal())

    async def go():
        comm = communicator(junction.pk, ticket)
        await comm.connect()
        first = json.loads(await comm.receive_from())
        v = first["version"]
        for version in (v + 5, v + 5, v + 2):  # newest first, then a repeat and an older one (coalescing)
            await realtime.handle_peer_message(json.dumps({"o": "other", "j": str(junction.pk), "v": version, "a": []}))
        seen = await drain(comm)
        await comm.disconnect()
        return seen

    seen = run(go())
    assert len([m for m in seen if m["type"] == "snapshot"]) == 1


@pytest.mark.parametrize(
    "garbage", ["", "not json", "[]", '{"j": 1}', '{"o": "x"}', '{"o":"x","j":"not-a-uuid","v":"1"}']
)
def test_garbage_notifications_are_ignored(garbage):
    run(realtime.handle_peer_message(garbage))  # must not raise


def test_a_reconnect_resyncs_every_watched_junction():
    junction = make_junction("A")
    ticket = ws_ticket_issue(principal())

    async def go():
        comm = communicator(junction.pk, ticket)
        await comm.connect()
        await comm.receive_from()
        await realtime.resync_listeners()  # what the listener does after it lost its connection
        seen = await drain(comm)
        await comm.disconnect()
        return seen

    assert [m["type"] for m in run(go())] == ["snapshot"]


def test_notify_is_off_for_a_single_worker(settings, monkeypatch):
    settings.REALTIME_PEER_NOTIFY = False
    sent = []
    monkeypatch.setattr(realtime.connection, "cursor", lambda: sent.append(1))
    realtime.notify_peers("j", 1, [])
    assert sent == [], "one worker needs no NOTIFY (and no extra query)"
