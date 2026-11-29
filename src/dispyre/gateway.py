"""`Gateway`: the gateway protocol on top of a `GatewayTransport` you provide.

It does the parts that are the same for every websocket library: the handshake, heartbeats,
resuming a dropped session, and decoding each dispatched event into its model.

```python
gateway = Gateway(
    transport, token, GatewayIntents.GUILDS | GatewayIntents.GUILD_MESSAGES, handlers=[on_event]
)
await gateway.run()
```
"""

from __future__ import annotations

import asyncio
import json
import random
import sys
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
from dispyre.discord.events.registry import RECEIVE_EVENTS, ReceiveEvent
from dispyre.discord.topics import GatewayCloseEventCodes, GatewayOpcodes
from dispyre.protocols import GatewayClosed

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Sequence

    from dispyre.discord.events.gateway import GatewayIntents
    from dispyre.jsontypes import JsonValue
    from dispyre.protocols import EventHandler, GatewayTransport

__all__ = ["GATEWAY_URL", "Gateway"]

GATEWAY_URL = "wss://gateway.discord.gg/?v=10&encoding=json"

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


def _default_properties() -> IdentifyConnectionProperties:
    return IdentifyConnectionProperties(os=sys.platform, browser="dispyre", device="dispyre")


class _Frame(TypedDict):
    """One gateway payload as it arrives, before its `d` is decoded into a model."""

    op: int
    d: JsonValue
    s: NotRequired[int | None]
    """Sequence number, sent with dispatches only."""
    t: NotRequired[str | None]
    """Event name, sent with dispatches only."""


class _Reconnect(Exception):  # noqa: N818 - control flow inside `Gateway`, never leaves it
    """Leave the read loop and connect again."""


@dataclass
class Gateway:
    """Runs one gateway session, reconnecting and resuming until you close it.

    `run` connects, identifies, starts the heartbeat and passes each dispatched event to
    `handlers` in order. It reconnects after a dropped connection, resuming the session when
    Discord allows it. It stops when `close` is called, and raises `GatewayClosed` for a close
    code that reconnecting can't fix, such as an invalid token or intents.

    An exception from a handler ends `run`, so handle your own errors inside the handler.
    """

    transport: GatewayTransport
    token: str
    intents: GatewayIntents | int
    _: KW_ONLY
    handlers: Sequence[EventHandler] = ()
    url: str = GATEWAY_URL
    properties: IdentifyConnectionProperties = field(default_factory=_default_properties)
    jitter: Callable[[], float] = random.random
    """Returns a number from 0 to 1. Spreads the first heartbeat and the invalid-session wait."""
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
    """How to wait. Replace it in tests to run without delays."""
    session_id: str | None = field(default=None, init=False)
    resume_url: str | None = field(default=None, init=False)
    sequence: int | None = field(default=None, init=False)
    """The last sequence number received, which a resume starts after."""
    _stopped: bool = field(default=False, init=False)
    _awaiting_ack: bool = field(default=False, init=False)

    async def close(self) -> None:
        """Stop `run` and close the connection."""
        self._stopped = True
        await self.transport.close(1000)

    async def run(self) -> None:
        """Run until `close` is called. Raises `GatewayClosed` on a fatal close code."""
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

    async def send(self, op: GatewayOpcodes, data: object) -> None:
        """Send one gateway payload, such as `UPDATE_PRESENCE`. Models are encoded for you."""
        await self.transport.send(json.dumps({"op": int(op), "d": encode(data)}))

    async def _connection(self) -> None:
        """One connection: handshake, then read frames until it ends."""
        resuming = self.session_id is not None and self.sequence is not None
        await self.transport.connect(self.resume_url if resuming and self.resume_url else self.url)
        self._awaiting_ack = False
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
        await self.send(
            GatewayOpcodes.IDENTIFY,
            Identify(token=self.token, properties=self.properties, intents=int(self.intents)),
        )

    async def _heartbeat(self, interval: float) -> None:
        """Beat every `interval` seconds. Close the connection if Discord stops answering."""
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
        """Track the sequence and session, then pass the decoded event to every handler."""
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
        for handler in self.handlers:
            await handler(name, payload)

    def _reset(self) -> None:
        """Forget the session, so the next connection identifies instead of resuming."""
        self.session_id = None
        self.resume_url = None
        self.sequence = None

    @staticmethod
    def _payload(name: str, data: JsonValue) -> object:
        """Decode `data` into the event's model. Unknown events and empty ones stay raw."""
        if name not in _KNOWN_EVENTS:
            return data
        model = RECEIVE_EVENTS[ReceiveEvent(name)].payload
        return data if model is None else decode(model, data)
