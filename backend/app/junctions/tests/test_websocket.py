"""The live stream: ticket auth, origin check, per-user cap, snapshot on connect, push after commit. Driven through the real
routing with Channels' communicator. Rows are committed (transaction=True) because the consumer reads on its own thread."""

import asyncio
import json

import pytest
from asgiref.sync import sync_to_async

from app.accounts.models import User, UserSession
from app.accounts.services import user_sign_out_everywhere, ws_ticket_issue
from app.junctions import realtime, services
from app.junctions.domain.types import CommandType
from app.junctions.tests.factories import make_junction
from app.junctions.tests.helpers import settle_green
from app.junctions.tests.ws_client import WebsocketCommunicator
from app.shared.permissions import Principal
from backend.routing import websocket_application

pytestmark = pytest.mark.django_db(transaction=True)

ORIGIN = b"http://localhost:5173"


@pytest.fixture(autouse=True)
def _allowed_origin(settings):
    settings.CORS_ALLOWED_ORIGINS = ["http://localhost:5173"]


def run(coro):
    return asyncio.run(coro)


def principal(role="VIEWER", email=None):
    user = User.objects.create_user(email=email or f"{role.lower()}-ws@example.com", password="x" * 12, role=role)
    session = UserSession.objects.create(user=user)  # a ticket is only ever issued to a live sign-in
    return Principal("user", user.pk, role=role, session_id=str(session.pk))


def communicator(junction_id, ticket, origin=ORIGIN, proto=None):
    headers = [(b"origin", origin)] if origin else []
    if proto:
        headers.append((b"x-forwarded-proto", proto))
    path = f"/ws/junctions/{junction_id}/" + (f"?ticket={ticket}" if ticket is not None else "")
    return WebsocketCommunicator(websocket_application, path, headers=headers)


async def close_code(comm):
    """For a refused connection: the close code the client sees."""
    connected, code = await comm.connect()
    if connected:  # accepted then closed with an application code
        out = await comm.receive_output(timeout=15)
        assert out["type"] == "websocket.close", out
        return out["code"]
    return code


def test_a_valid_ticket_gets_the_snapshot_immediately():
    junction = make_junction("A")
    ticket = ws_ticket_issue(principal())

    async def go():
        comm = communicator(junction.pk, ticket)
        connected, _ = await comm.connect()
        assert connected
        message = json.loads(await comm.receive_from(timeout=15))
        await comm.disconnect()
        return message

    message = run(go())
    assert message["type"] == "snapshot" and message["data"]["code"] == "A"
    assert message["version"] == message["data"]["state"]["version"]
    assert set(message["data"]["state"]["desired_signals"]) == {"N", "S", "E", "W"}


def test_changes_are_pushed_after_commit_with_a_newer_version(make_user):
    junction = make_junction("A", controller_mode="MANUAL")
    settle_green(junction)
    ticket = ws_ticket_issue(principal())
    operator = Principal("user", make_user("OPERATOR").pk, role="OPERATOR")

    async def go():
        comm = communicator(junction.pk, ticket)
        await comm.connect()
        first = json.loads(await comm.receive_from(timeout=15))
        await sync_to_async(services.junction_command_submit, thread_sensitive=True)(
            actor=operator,
            junction_id=junction.pk,
            command_type=CommandType.MANUAL_GREEN_REQUEST,
            direction="E",
            ttl_seconds=60,
            idempotency_key=None,
            correlation_id=None,
        )
        seen = []
        while not await comm.receive_nothing(timeout=0.5):  # drain until the stream goes quiet
            seen.append(json.loads(await comm.receive_from()))
        await comm.disconnect()
        return first, seen

    first, seen = run(go())
    snapshots = [m for m in seen if m["type"] == "snapshot"]
    assert snapshots and snapshots[-1]["version"] > first["version"]
    assert snapshots[-1]["data"]["state"]["mode"] == "MANUAL"
    assert any(m["type"] == "audit" and m["data"]["event_type"] == "COMMAND_ACCEPTED" for m in seen), (
        "the audit feed is pushed too"
    )


@pytest.mark.parametrize("ticket", [None, "", "garbage", "a.b.c"])
def test_missing_or_forged_tickets_are_refused(ticket):
    junction = make_junction("A")
    assert run(close_code(communicator(junction.pk, ticket))) == 4401


def test_an_expired_ticket_is_refused(monkeypatch):
    from app.accounts import services as accounts

    junction = make_junction("A")
    ticket = ws_ticket_issue(principal())
    monkeypatch.setattr(accounts, "WS_TICKET_MAX_AGE", -1)
    assert run(close_code(communicator(junction.pk, ticket))) == 4401


def test_a_device_style_or_tampered_ticket_cannot_claim_a_role():
    from django.core import signing

    junction = make_junction("A")
    forged = signing.dumps({"u": 1, "r": "ADMIN"}, salt="not-the-ws-salt")
    assert run(close_code(communicator(junction.pk, forged))) == 4401


def test_unknown_junction_is_4404():
    import uuid

    assert run(close_code(communicator(uuid.uuid4(), ws_ticket_issue(principal())))) == 4404


def test_a_foreign_origin_is_refused_even_with_a_valid_ticket():
    junction = make_junction("A")
    ticket = ws_ticket_issue(principal())
    assert run(close_code(communicator(junction.pk, ticket, origin=b"https://evil.example"))) == 403


def test_a_missing_origin_is_refused():
    junction = make_junction("A")
    assert run(close_code(communicator(junction.pk, ws_ticket_issue(principal()), origin=None))) == 403


@pytest.mark.parametrize(("proto", "expected"), [(None, 403), (b"http", 403), (b"https", None)])
def test_in_production_the_stream_only_opens_over_tls(settings, proto, expected):
    """TLS ends at the platform's proxy, which tells us what the browser used. A plain ws:// handshake would carry the ticket
    in clear text, so it is refused (the dev server has no proxy and is exempt)."""
    settings.IS_PROD = True
    junction = make_junction("A")
    comm = communicator(junction.pk, ws_ticket_issue(principal()), proto=proto)
    if expected is None:
        assert run(comm.connect())[0] is True
    else:
        assert run(close_code(comm)) == expected


def test_a_sixth_connection_for_one_user_is_refused():
    junction = make_junction("A")
    ticket = ws_ticket_issue(principal())

    async def go():
        comms = []
        for _ in range(5):
            c = communicator(junction.pk, ticket)
            connected, _ = await c.connect()
            assert connected
            await c.receive_from(timeout=15)
            comms.append(c)
        sixth = await close_code(communicator(junction.pk, ticket))
        for c in comms:
            await c.disconnect()
        return sixth

    assert run(go()) == 4429


def test_listeners_are_released_on_disconnect_so_the_cap_does_not_leak():
    junction = make_junction("A")
    ticket = ws_ticket_issue(principal())

    async def go():
        for _ in range(8):  # more than the cap, one after another
            c = communicator(junction.pk, ticket)
            connected, _ = await c.connect()
            assert connected
            await c.receive_from(timeout=15)
            await c.disconnect()

    run(go())
    assert not realtime.has_listeners(junction.pk)


def test_the_stream_is_read_only_client_messages_are_ignored():
    junction = make_junction("A", controller_mode="MANUAL")
    ticket = ws_ticket_issue(principal())

    async def go():
        c = communicator(junction.pk, ticket)
        await c.connect()
        first = json.loads(await c.receive_from(timeout=15))
        await c.send_to(text_data=json.dumps({"type": "command", "direction": "E", "desired_signals": {"E": "GREEN"}}))
        assert await c.receive_nothing(timeout=0.5), "nothing comes back"
        await c.disconnect()
        return first

    first = run(go())
    from app.junctions.models import JunctionState

    assert JunctionState.objects.get(pk=junction.pk).version == first["version"]


def test_an_oversized_client_message_closes_the_socket():
    junction = make_junction("A")
    ticket = ws_ticket_issue(principal())

    async def go():
        c = communicator(junction.pk, ticket)
        await c.connect()
        await c.receive_from(timeout=15)
        await c.send_to(text_data="x" * 5000)
        out = await c.receive_output(timeout=15)
        return out

    out = run(go())
    assert out["type"] == "websocket.close" and out["code"] == 1009


def test_a_heartbeat_lets_the_client_notice_a_dead_stream(settings):
    settings.WS_HEARTBEAT_SECONDS = 0.1
    junction = make_junction("A")
    ticket = ws_ticket_issue(principal())

    async def go():
        c = communicator(junction.pk, ticket)
        await c.connect()
        await c.receive_from(timeout=15)
        beat = json.loads(await c.receive_from(timeout=15))
        await c.disconnect()
        return beat

    beat = run(go())
    assert beat["type"] == "heartbeat" and beat["server_time"]


def test_a_ticket_from_a_session_that_has_since_ended_is_refused():
    """The ticket is valid for 30 s; signing out in that window must not still open a stream."""
    junction = make_junction("A")
    who = principal()
    ticket = ws_ticket_issue(who)
    user_sign_out_everywhere(user_id=who.id)
    assert run(close_code(communicator(junction.pk, ticket))) == 4401


def _closes_after(settings, end_session):
    """Open a stream, end the sign-in, and return the close code the client sees (or None if it stays open)."""
    settings.WS_HEARTBEAT_SECONDS = 0.05
    junction = make_junction("A")
    who = principal()
    ticket = ws_ticket_issue(who)

    async def go():
        comm = communicator(junction.pk, ticket)
        connected, _ = await comm.connect()
        assert connected
        await comm.receive_from(timeout=15)  # the snapshot
        await sync_to_async(end_session, thread_sensitive=True)(who)
        for _ in range(40):
            out = await comm.receive_output(timeout=2)
            if out["type"] == "websocket.close":
                return out["code"]
        return None

    return run(go())


def test_an_open_stream_is_closed_when_the_user_signs_out_everywhere(settings):
    assert _closes_after(settings, lambda who: user_sign_out_everywhere(user_id=who.id)) == 4401


def test_an_open_stream_is_closed_when_the_account_is_deactivated(settings):
    assert _closes_after(settings, lambda who: User.objects.filter(pk=who.id).update(is_active=False)) == 4401
