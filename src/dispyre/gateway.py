"""`Gateway`: the gateway protocol on top of a `GatewayTransport` you provide."""

from __future__ import annotations

import asyncio
import json
import random
import sys
import time
from collections import deque
from contextlib import ExitStack
from dataclasses import KW_ONLY, dataclass, field
from typing import TYPE_CHECKING, NotRequired, TypedDict

from dispyre.decode import decode, encode
from dispyre.discord.events.gateway_events import (
    Hello,
    Identify,
    IdentifyConnectionProperties,
    Ready,
    Resume,
)
from dispyre.discord.events.registry import RECEIVE_EVENTS, SEND_EVENTS, ReceiveEvent, SendEvent
from dispyre.discord.rest.route import API_VERSION
from dispyre.discord.topics import GatewayCloseEventCodes, GatewayOpcodes
from dispyre.protocols import GatewayClosed

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Sequence

    from dispyre.discord.events.gateway import GatewayIntents
    from dispyre.discord.events.gateway_events import (
        RequestChannelInfo,
        RequestGuildMembers,
        RequestSoundboardSounds,
        UpdatePresence,
        UpdateVoiceState,
    )
    from dispyre.jsontypes import JsonValue
    from dispyre.protocols import EventHandler, GatewayTransport, Tracer
    from dispyre.sharding import IdentifyLimiter

__all__ = ["GATEWAY_URL", "Gateway", "gateway_url"]


def gateway_url(base: str) -> str:
    """Add the API version and JSON encoding to a gateway address such as `info.url`."""
    return f"{base}/?v={API_VERSION}&encoding=json"


GATEWAY_URL = gateway_url("wss://gateway.discord.gg")

_FATAL = frozenset(
    {
        GatewayCloseEventCodes.AUTHENTICATION_FAILED,
        GatewayCloseEventCodes.INVALID_SHARD,
        GatewayCloseEventCodes.SHARDING_REQUIRED,
        GatewayCloseEventCodes.INVALID_API_VERSION,
        GatewayCloseEventCodes.INVALID_INTENT_S,
        GatewayCloseEventCodes.DISALLOWED_INTENT_S,
    }
)
"""Close codes where reconnecting would fail the same way."""

_NEW_SESSION = frozenset(
    {GatewayCloseEventCodes.INVALID_SEQ, GatewayCloseEventCodes.SESSION_TIMED_OUT}
)
"""Close codes after which the session can't be resumed."""

_KNOWN_EVENTS = frozenset(ReceiveEvent)

SEND_LIMIT = 110
"""Sends per `SEND_WINDOW`. Discord allows 120, the rest is headroom for heartbeats."""
SEND_WINDOW = 60.0
"""Seconds."""


def _default_properties() -> IdentifyConnectionProperties:
    return IdentifyConnectionProperties(os=sys.platform, browser="dispyre", device="dispyre")


class _Frame(TypedDict):
    """A payload before `d` is decoded. `s` and `t` come with dispatches only."""

    op: int
    d: JsonValue
    s: NotRequired[int | None]
    t: NotRequired[str | None]


class _Reconnect(Exception):  # noqa: N818 - control flow inside `Gateway`, never leaves it
    """Control flow inside `Gateway`."""


@dataclass
class Gateway:
    """`run` reconnects and resumes until `close`, or until a fatal close code.

    An exception from a handler ends `run`.
    """

    transport: GatewayTransport
    token: str
    intents: GatewayIntents | int
    _: KW_ONLY
    handlers: Sequence[EventHandler] = ()
    url: str = GATEWAY_URL
    properties: IdentifyConnectionProperties = field(default_factory=_default_properties)
    jitter: Callable[[], float] = random.random
    """Returns 0 to 1. Spreads the first heartbeat and the invalid-session wait."""
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
    """Replace in tests to run without delays."""
    presence: UpdatePresence | None = None
    """Sent in IDENTIFY."""
    clock: Callable[[], float] = time.monotonic
    """Times the send limit. Replace in tests."""
    shard: tuple[int, int] | None = None
    """`(shard_id, shard_count)`, sent in IDENTIFY."""
    tracers: Sequence[Tracer] = ()
    """Entered around the handlers of each dispatch."""
    identify_limiter: IdentifyLimiter | None = None
    """Awaited before each IDENTIFY, not before RESUME. `ShardManager` shares one."""
    session_id: str | None = field(default=None, init=False)
    resume_url: str | None = field(default=None, init=False)
    sequence: int | None = field(default=None, init=False)
    _stopped: bool = field(default=False, init=False)
    _awaiting_ack: bool = field(default=False, init=False)
    _sent_at: deque[float] = field(default_factory=deque, init=False)

    async def close(self) -> None:
        """Stop `run` and close the connection."""
        self._stopped = True
        await self.transport.close(1000)

    async def run(self) -> None:
        """Run until `close`. Raises `GatewayClosed` on a fatal close code."""
        self._stopped = False
        while not self._stopped:
            try:
                await self._connection()
            except _Reconnect:
                continue
            except GatewayClosed as closed:
                if self._stopped:
                    return
                if closed.code in _FATAL:
                    raise
                if closed.code in _NEW_SESSION:
                    self._reset()

    async def send(self, op: GatewayOpcodes | int, data: object) -> None:
        """Encode `data` if it is a model, and send it.

        Waits when 110 frames other than heartbeats went out in the last 60 seconds.
        """
        if op != GatewayOpcodes.HEARTBEAT:
            await self._reserve()
        await self.transport.send(json.dumps({"op": int(op), "d": encode(data)}))

    async def update_presence(self, presence: UpdatePresence) -> None:
        """Send `UPDATE_PRESENCE`."""
        await self._send_event(SendEvent.UPDATE_PRESENCE, presence)

    async def request_guild_members(self, request: RequestGuildMembers) -> None:
        """Send `REQUEST_GUILD_MEMBERS`."""
        await self._send_event(SendEvent.REQUEST_GUILD_MEMBERS, request)

    async def update_voice_state(self, state: UpdateVoiceState) -> None:
        """Send `UPDATE_VOICE_STATE`."""
        await self._send_event(SendEvent.UPDATE_VOICE_STATE, state)

    async def request_soundboard_sounds(self, request: RequestSoundboardSounds) -> None:
        """Send `REQUEST_SOUNDBOARD_SOUNDS`."""
        await self._send_event(SendEvent.REQUEST_SOUNDBOARD_SOUNDS, request)

    async def request_channel_info(self, request: RequestChannelInfo) -> None:
        """Send `REQUEST_CHANNEL_INFO`."""
        await self._send_event(SendEvent.REQUEST_CHANNEL_INFO, request)

    async def _send_event(self, event: SendEvent, data: object) -> None:
        op = SEND_EVENTS[event].op
        assert op is not None  # noqa: S101 - every send event has an opcode
        await self.send(op, data)

    async def _reserve(self) -> None:
        sent = self._sent_at
        while True:
            now = self.clock()
            while sent and now - sent[0] >= SEND_WINDOW:
                sent.popleft()
            if len(sent) < SEND_LIMIT:
                sent.append(now)
                return
            await self.sleep(sent[0] + SEND_WINDOW - now)

    async def _connection(self) -> None:
        resuming = self.session_id is not None and self.sequence is not None
        await self.transport.connect(self.resume_url if resuming and self.resume_url else self.url)
        self._awaiting_ack = False
        self._sent_at.clear()
        hello = await self._receive()
        if hello["op"] != GatewayOpcodes.HELLO:
            raise _Reconnect
        interval = decode(Hello, hello["d"]).heartbeat_interval / 1000
        heartbeat = asyncio.create_task(self._heartbeat(interval))
        try:
            await self._handshake(resuming=resuming)
            while True:
                await self._handle(await self._receive())
        finally:
            heartbeat.cancel()
            await asyncio.gather(heartbeat, return_exceptions=True)
            await self.transport.close(1000 if self._stopped else 4000)

    async def _handshake(self, *, resuming: bool) -> None:
        if resuming and self.session_id is not None and self.sequence is not None:
            await self.send(
                GatewayOpcodes.RESUME,
                Resume(token=self.token, session_id=self.session_id, seq=self.sequence),
            )
            return
        if self.identify_limiter is not None:
            await self.identify_limiter.wait(self.shard[0] if self.shard else 0)
        await self.send(
            GatewayOpcodes.IDENTIFY,
            Identify(
                token=self.token,
                properties=self.properties,
                shard=list(self.shard) if self.shard else None,
                presence=self.presence,
                intents=int(self.intents),
            ),
        )

    async def _heartbeat(self, interval: float) -> None:
        """Close the connection with 4000 if the previous beat got no ack."""
        await self.sleep(interval * self.jitter())
        while True:
            if self._awaiting_ack:
                await self.transport.close(4000)
                return
            self._awaiting_ack = True
            try:
                await self.send(GatewayOpcodes.HEARTBEAT, self.sequence)
            except GatewayClosed:
                return
            await self.sleep(interval)

    async def _receive(self) -> _Frame:
        return json.loads(await self.transport.receive())

    async def _handle(self, frame: _Frame) -> None:
        match frame["op"]:
            case GatewayOpcodes.DISPATCH:
                await self._dispatch(frame)
            case GatewayOpcodes.HEARTBEAT:
                await self.send(GatewayOpcodes.HEARTBEAT, self.sequence)
            case GatewayOpcodes.HEARTBEAT_ACK:
                self._awaiting_ack = False
            case GatewayOpcodes.RECONNECT:
                raise _Reconnect
            case GatewayOpcodes.INVALID_SESSION:
                if not frame.get("d"):
                    self._reset()
                await self.sleep(1 + 4 * self.jitter())
                raise _Reconnect

    async def _dispatch(self, frame: _Frame) -> None:
        sequence = frame.get("s")
        if isinstance(sequence, int):
            self.sequence = sequence
        name = frame.get("t")
        if name is None:
            return
        payload = self._payload(name, frame["d"])
        if isinstance(payload, Ready):
            self.session_id = payload.session_id
            self.resume_url = payload.resume_gateway_url
        with ExitStack() as stack:
            for tracer in self.tracers:
                stack.enter_context(tracer.trace("dispatch", name))
            for handler in self.handlers:
                await handler(name, payload)

    def _reset(self) -> None:
        self.session_id = None
        self.resume_url = None
        self.sequence = None

    @staticmethod
    def _payload(name: str, data: JsonValue) -> object:
        """Unknown events and events without a payload model stay raw."""
        if name not in _KNOWN_EVENTS:
            return data
        model = RECEIVE_EVENTS[ReceiveEvent(name)].payload
        return data if model is None else decode(model, data)
