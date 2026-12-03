"""`Gateway`: handshake, heartbeat, dispatch, resume and the close codes."""

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING

import pytest

from dispyre import Client, Gateway, GatewayClosed, Resolver
from dispyre.discord.events.gateway import GatewayIntents
from dispyre.discord.events.gateway_events import (
    MessageDelete,
    Ready,
    RequestChannelInfo,
    RequestGuildMembers,
    RequestSoundboardSounds,
    UpdatePresence,
    UpdateVoiceState,
)
from dispyre.discord.resources import Guild
from dispyre.discord.resources._types import Snowflake
from dispyre.discord.topics import GatewayOpcodes
from tests.conftest import Recorder
from tests.test_resolve import guild_json

if TYPE_CHECKING:
    from collections.abc import Awaitable

    from dispyre.jsontypes import JsonObject, JsonValue
    from dispyre.protocols import EventHandler
    from dispyre.resolve import ResolverKey

HELLO: JsonObject = {"op": GatewayOpcodes.HELLO, "d": {"heartbeat_interval": 50}}
READY: JsonObject = {
    "op": GatewayOpcodes.DISPATCH,
    "s": 1,
    "t": "READY",
    "d": {
        "v": 10,
        "user": {
            "id": "1",
            "username": "bot",
            "discriminator": "0",
            "global_name": None,
            "avatar": None,
        },
        "guilds": [],
        "session_id": "abc",
        "resume_gateway_url": "wss://resume.example",
        "application": {},
    },
}
DELETE: JsonObject = {
    "op": GatewayOpcodes.DISPATCH,
    "s": 2,
    "t": "MESSAGE_DELETE",
    "d": {"id": "7", "channel_id": "8"},
}


class FakeTransport:
    """Plays one scripted list of frames per connection. `close` ends the open connection."""

    def __init__(self, *connections: list[str | GatewayClosed], ack: bool = False) -> None:
        self.script = list(connections)
        self.ack = ack
        self.changed = asyncio.Event()
        self.urls: list[str] = []
        self.sent: list[JsonObject] = []
        self.closes: list[int] = []
        self.queue: asyncio.Queue[str | GatewayClosed] = asyncio.Queue()

    async def connect(self, url: str) -> None:
        self.urls.append(url)
        self.queue = asyncio.Queue()
        for item in self.script.pop(0):
            self.queue.put_nowait(item)

    async def send(self, data: str) -> None:
        self.sent.append(json.loads(data))
        self.changed.set()
        if self.ack and self.sent[-1]["op"] == GatewayOpcodes.HEARTBEAT:
            self.queue.put_nowait(frame({"op": GatewayOpcodes.HEARTBEAT_ACK}))

    async def receive(self) -> str:
        item = await self.queue.get()
        if isinstance(item, GatewayClosed):
            raise item
        return item

    async def close(self, code: int = 1000) -> None:
        self.closes.append(code)
        self.queue.put_nowait(GatewayClosed(code))

    async def beats(self, count: int) -> None:
        """Wait until `count` heartbeats have been sent."""
        while self.ops().count(GatewayOpcodes.HEARTBEAT) < count:
            self.changed.clear()
            await self.changed.wait()

    def ops(self) -> list[JsonValue]:
        return [sent["op"] for sent in self.sent]


def data_of(sent: JsonObject) -> JsonObject:
    """Return the `d` of a frame the gateway sent, which is an object for IDENTIFY."""
    data = sent["d"]
    assert isinstance(data, dict)
    return data


def frame(data: JsonObject) -> str:
    return json.dumps(data)


async def no_wait(_: float) -> None:
    await asyncio.sleep(0)


async def short_sleep(_: float) -> None:
    await asyncio.sleep(0.01)


def run_until(gateway: Gateway, condition: Awaitable[None]) -> None:
    """Run the gateway in the background until `condition` is met, then close it."""

    async def main() -> None:
        task = asyncio.create_task(gateway.run())
        await asyncio.wait_for(condition, timeout=5)
        await gateway.close()
        await asyncio.wait_for(task, timeout=5)

    asyncio.run(main())


def run(gateway: Gateway) -> None:
    asyncio.run(asyncio.wait_for(gateway.run(), timeout=5))


def stop_after(gateway: Gateway, count: int, seen: list[tuple[str, object]]) -> EventHandler:
    """A handler that records events and closes the gateway after `count` of them."""

    async def handler(event: str, payload: object, /) -> None:
        seen.append((event, payload))
        if len(seen) == count:
            await gateway.close()

    return handler


def make(transport: FakeTransport, *, count: int, seen: list[tuple[str, object]]) -> Gateway:
    gateway = Gateway(
        transport,
        "token",
        GatewayIntents.GUILDS | GatewayIntents.GUILD_MEMBERS,
        jitter=lambda: 0,
        sleep=no_wait,
    )
    gateway.handlers = [stop_after(gateway, count, seen)]
    return gateway


def test_it_identifies_and_decodes_events() -> None:
    transport = FakeTransport([frame(HELLO), frame(READY), frame(DELETE)])
    seen: list[tuple[str, object]] = []
    gateway = make(transport, count=2, seen=seen)
    run(gateway)
    identify = next(sent for sent in transport.sent if sent["op"] == GatewayOpcodes.IDENTIFY)
    assert data_of(identify)["token"] == "token"  # noqa: S105
    assert data_of(identify)["intents"] == 3  # noqa: PLR2004
    assert [name for name, _ in seen] == ["READY", "MESSAGE_DELETE"]
    assert isinstance(seen[0][1], Ready)
    assert seen[1][1] == MessageDelete(id=Snowflake("7"), channel_id=Snowflake("8"))
    assert (gateway.session_id, gateway.sequence) == ("abc", 2)


def test_it_heartbeats_with_the_last_sequence() -> None:
    transport = FakeTransport([frame(HELLO), frame(READY)])
    gateway = make(transport, count=99, seen=[])
    run_until(gateway, transport.beats(1))
    beat = next(sent for sent in transport.sent if sent["op"] == GatewayOpcodes.HEARTBEAT)
    assert beat["d"] == 1


def test_a_missing_heartbeat_ack_closes_the_connection_and_resumes() -> None:
    transport = FakeTransport([frame(HELLO), frame(READY)], [frame(HELLO), frame(DELETE)])
    seen: list[tuple[str, object]] = []
    gateway = make(transport, count=2, seen=seen)
    gateway.sleep = short_sleep
    run(gateway)
    assert transport.closes[0] == 4000  # noqa: PLR2004
    assert GatewayOpcodes.RESUME in transport.ops()


def test_an_acked_heartbeat_keeps_the_connection() -> None:
    transport = FakeTransport([frame(HELLO), frame(READY)], ack=True)
    gateway = make(transport, count=99, seen=[])
    gateway.sleep = short_sleep
    run_until(gateway, transport.beats(3))
    assert 4000 not in transport.closes  # noqa: PLR2004
    assert len(transport.urls) == 1


def test_a_dropped_connection_resumes_the_session() -> None:
    transport = FakeTransport(
        [frame(HELLO), frame(READY), frame(DELETE), GatewayClosed(1006)],
        [frame(HELLO), frame({**DELETE, "s": 3})],
    )
    seen: list[tuple[str, object]] = []
    gateway = make(transport, count=3, seen=seen)
    run(gateway)
    assert transport.urls == [
        "wss://gateway.discord.gg/?v=10&encoding=json",
        "wss://resume.example",
    ]
    resume = next(sent for sent in transport.sent if sent["op"] == GatewayOpcodes.RESUME)
    assert resume["d"] == {"token": "token", "session_id": "abc", "seq": 2}
    assert transport.ops().count(GatewayOpcodes.IDENTIFY) == 1


def test_a_reconnect_request_resumes() -> None:
    transport = FakeTransport(
        [frame(HELLO), frame(READY), frame({"op": GatewayOpcodes.RECONNECT, "d": None})],
        [frame(HELLO), frame(DELETE)],
    )
    seen: list[tuple[str, object]] = []
    run(make(transport, count=2, seen=seen))
    assert GatewayOpcodes.RESUME in transport.ops()


def test_an_invalid_session_that_cannot_resume_identifies_again() -> None:
    transport = FakeTransport(
        [frame(HELLO), frame(READY), frame({"op": GatewayOpcodes.INVALID_SESSION, "d": False})],
        [frame(HELLO), frame(READY)],
    )
    seen: list[tuple[str, object]] = []
    run(make(transport, count=2, seen=seen))
    assert transport.ops().count(GatewayOpcodes.IDENTIFY) == 2  # noqa: PLR2004
    assert GatewayOpcodes.RESUME not in transport.ops()


def test_an_invalid_session_that_can_resume_resumes() -> None:
    transport = FakeTransport(
        [frame(HELLO), frame(READY), frame({"op": GatewayOpcodes.INVALID_SESSION, "d": True})],
        [frame(HELLO), frame(DELETE)],
    )
    seen: list[tuple[str, object]] = []
    run(make(transport, count=2, seen=seen))
    assert GatewayOpcodes.RESUME in transport.ops()


def test_a_session_timeout_code_starts_a_new_session() -> None:
    transport = FakeTransport(
        [frame(HELLO), frame(READY), GatewayClosed(4009)],
        [frame(HELLO), frame(READY)],
    )
    seen: list[tuple[str, object]] = []
    run(make(transport, count=2, seen=seen))
    assert transport.ops().count(GatewayOpcodes.IDENTIFY) == 2  # noqa: PLR2004


@pytest.mark.parametrize("code", [4004, 4010, 4011, 4012, 4013, 4014])
def test_a_fatal_close_code_is_raised(code: int) -> None:
    transport = FakeTransport([frame(HELLO), GatewayClosed(code)])
    gateway = Gateway(transport, "token", 0, jitter=lambda: 0, sleep=no_wait)
    with pytest.raises(GatewayClosed) as raised:
        run(gateway)
    assert raised.value.code == code
    assert len(transport.urls) == 1


def test_an_event_dispyre_has_no_model_for_stays_raw() -> None:
    unknown: JsonObject = {
        "op": GatewayOpcodes.DISPATCH,
        "s": 5,
        "t": "BRAND_NEW_EVENT",
        "d": {"x": 1},
    }
    transport = FakeTransport([frame(HELLO), frame(unknown)])
    seen: list[tuple[str, object]] = []
    run(make(transport, count=1, seen=seen))
    assert seen == [("BRAND_NEW_EVENT", {"x": 1})]


def test_send_encodes_a_payload() -> None:
    transport = FakeTransport()
    gateway = Gateway(transport, "token", 0)
    asyncio.run(gateway.send(GatewayOpcodes.PRESENCE_UPDATE, {"status": "idle"}))
    assert transport.sent == [{"op": GatewayOpcodes.PRESENCE_UPDATE, "d": {"status": "idle"}}]


def test_send_takes_a_raw_opcode() -> None:
    transport = FakeTransport()
    asyncio.run(Gateway(transport, "token", 0).send(43, {"x": 1}))
    assert transport.sent == [{"op": 43, "d": {"x": 1}}]


def test_each_send_helper_sends_its_opcode_and_payload() -> None:
    transport = FakeTransport()
    gateway = Gateway(transport, "token", 0)
    guild = Snowflake("1")

    async def main() -> None:
        await gateway.update_presence(
            UpdatePresence(since=None, activities=[], status="idle", afk=False)
        )
        await gateway.request_guild_members(RequestGuildMembers(guild_id=guild, limit=0))
        await gateway.update_voice_state(
            UpdateVoiceState(guild_id=guild, channel_id=None, self_mute=False, self_deaf=True)
        )
        await gateway.request_soundboard_sounds(RequestSoundboardSounds(guild_ids=[guild]))
        await gateway.request_channel_info(RequestChannelInfo(guild_id=guild, fields=["status"]))

    asyncio.run(main())
    assert transport.ops() == [3, 8, 4, 31, 43]
    assert transport.sent[0]["d"] == {
        "since": None,
        "activities": [],
        "status": "idle",
        "afk": False,
    }
    assert data_of(transport.sent[1])["guild_id"] == "1"
    assert data_of(transport.sent[2])["self_deaf"] is True
    assert transport.sent[3]["d"] == {"guild_ids": ["1"]}
    assert transport.sent[4]["d"] == {"guild_id": "1", "fields": ["status"]}


def test_the_111th_send_in_a_window_waits_but_heartbeats_do_not() -> None:
    transport = FakeTransport()
    now = [100.0]
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)
        now[0] += seconds

    gateway = Gateway(transport, "token", 0, sleep=sleep, clock=lambda: now[0])

    async def main() -> None:
        for _ in range(110):
            await gateway.send(GatewayOpcodes.PRESENCE_UPDATE, None)
        for _ in range(5):
            await gateway.send(GatewayOpcodes.HEARTBEAT, None)
        assert waits == []
        now[0] += 10
        await gateway.send(GatewayOpcodes.PRESENCE_UPDATE, None)

    asyncio.run(main())
    assert waits == [50]
    assert len(transport.sent) == 116  # noqa: PLR2004


def test_a_new_connection_resets_the_send_window() -> None:
    transport = FakeTransport([frame(HELLO), frame(READY)])
    gateway = make(transport, count=1, seen=[])
    gateway._sent_at.extend([0.0] * 110)  # noqa: SLF001
    gateway.clock = lambda: 0.0
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    gateway.sleep = sleep
    run(gateway)
    assert waits == []
    assert GatewayOpcodes.IDENTIFY in transport.ops()


def test_the_presence_is_sent_in_identify() -> None:
    transport = FakeTransport([frame(HELLO), frame(READY)])
    gateway = make(transport, count=1, seen=[])
    gateway.presence = UpdatePresence(since=None, activities=[], status="dnd", afk=False)
    run(gateway)
    identify = next(sent for sent in transport.sent if sent["op"] == GatewayOpcodes.IDENTIFY)
    presence = data_of(identify)["presence"]
    assert isinstance(presence, dict)
    assert presence["status"] == "dnd"


def test_the_client_feeds_resolvers_before_the_handlers() -> None:
    requester = Recorder(answer=guild_json("5", "Full"))
    cache: dict[ResolverKey, object] = {}
    client = Client(requester, resolvers=[Resolver(cache=cache)])
    created: JsonObject = {
        "op": GatewayOpcodes.DISPATCH,
        "s": 1,
        "t": "GUILD_UPDATE",
        "d": guild_json("5", "Updated"),
    }
    transport = FakeTransport([frame(HELLO), frame(created)])
    seen_in_cache: list[bool] = []

    async def handler(event: str, payload: object, /) -> None:  # noqa: ARG001
        seen_in_cache.append(bool(cache))
        await gateway.close()

    gateway = client.gateway(transport, token="token", intents=1, handlers=[handler])  # noqa: S106
    gateway.jitter = lambda: 0
    run(gateway)
    assert seen_in_cache == [True]
    assert any(isinstance(entry, Guild) for entry in cache.values())


def test_a_client_without_resolvers_adds_no_feeding_handler() -> None:
    client = Client(Recorder())
    gateway = client.gateway(FakeTransport(), token="token", intents=1)  # noqa: S106
    assert list(gateway.handlers) == []
