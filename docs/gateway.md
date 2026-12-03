# Gateway

The gateway delivers events live. Dispyre runs the protocol, which is the handshake,
heartbeats, resuming a dropped session and decoding each event into its model. You provide
the websocket and the handlers.

## The transport

A `GatewayTransport` is a websocket connection with four methods. If the connection closes,
`send` and `receive` raise `GatewayClosed` with the close code, because dispyre uses the code
to decide between reconnecting and stopping.

```python
# not run
import websockets

from dispyre import GatewayClosed


class WebsocketsTransport:
    """A GatewayTransport on the `websockets` library."""

    def __init__(self):
        self.socket = None

    async def connect(self, url):
        self.socket = await websockets.connect(url)

    async def send(self, data):
        try:
            await self.socket.send(data)
        except websockets.ConnectionClosed as closed:
            raise GatewayClosed(closed.rcvd.code if closed.rcvd else None) from closed

    async def receive(self):
        try:
            return await self.socket.recv()
        except websockets.ConnectionClosed as closed:
            raise GatewayClosed(closed.rcvd.code if closed.rcvd else None) from closed

    async def close(self, code=1000):
        if self.socket is not None:
            await self.socket.close(code)


transport = WebsocketsTransport()
```

`close` must make a waiting `receive` raise `GatewayClosed`, and closing a closed connection
must do nothing. Any websocket library that can do those works.

## Handlers

A handler is an async function of the event name and its payload. The payload is the decoded
model, or the raw data for an event Discord added after this release of dispyre.

```python
from dispyre import Client, GatewayIntents

client = Client(requester)


async def log(event, payload):
    print(event, payload)


gateway = client.gateway(
    transport,
    token=token,
    intents=GatewayIntents.GUILDS | GatewayIntents.GUILD_MESSAGES,
    handlers=[log],
)
```

```python
# not run
await gateway.run()
```

`run` connects, identifies, and passes each event to the handlers in the order listed. It
reconnects when the connection drops and resumes the session when Discord allows it. It stops
when you call `await gateway.close()`.

It raises `GatewayClosed` for a close code that reconnecting can't fix, such as an invalid
token (4004) or intents that are invalid or not approved for your application (4013, 4014).
An exception from a handler also ends `run`, so catch the errors you expect inside the handler.

## Intents

`intents` tells Discord which events to send. `GatewayIntents` is an `IntFlag`, and each
member's docstring lists the events it enables. Message content, members and presences are
privileged, so enable them in the developer portal first.

## Without a Client

`Gateway` doesn't need a `Client`. Build one directly when you have no REST side.

```python
from dispyre import Gateway

gateway = Gateway(transport, token, GatewayIntents.GUILDS, handlers=[log])
```

`gateway.send(opcode, data)` sends your own payload. It encodes a model for you and takes a
`GatewayOpcodes` member or a plain int.

## Sending events

`update_presence`, `request_guild_members`, `update_voice_state`, `request_soundboard_sounds`
and `request_channel_info` each take that event's payload model.

```python
# not run
from dispyre.discord.events.gateway_events import UpdatePresence

await gateway.update_presence(UpdatePresence(since=None, activities=[], status="idle", afk=False))
```

Discord closes a connection that sends more than 120 frames in 60 seconds. The gateway waits
instead once 110 frames other than heartbeats went out in the last 60 seconds, which leaves
room for heartbeats. Pass `presence=` to `Gateway` to set the presence in IDENTIFY.

## Sharding

Discord sends a guild's events to shard `(guild_id >> 22) % shard_count`, and requires
sharding once a bot is in 2,500 guilds. `client.shards` returns a `ShardManager` that runs one
`Gateway` per shard. `transports` is a function that returns a new transport on each call.

```python
# not run
manager = client.shards(
    WebsocketsTransport,
    token=token,
    intents=GatewayIntents.GUILDS,
    handlers=[log],
)
await manager.run()
```

`run` reads `GET /gateway/bot`, starts the number of shards Discord recommends, and stops all of
them when one hits a fatal error. It raises `RuntimeError` instead of starting when the session
start limit is lower than the number of shards, because using it all resets your token.

- `shard_count` sets the count yourself. Keep it the same in every process.
- `shard_ids` runs a subset, so several processes can split the shards.
- `manager.shard_for(guild_id)` returns the gateway that holds a guild, for `request_guild_members`
  and `update_voice_state`. It raises `KeyError` when another process runs that shard.

Discord allows one IDENTIFY per 5 seconds for each bucket `shard_id % max_concurrency`. The
manager shares one `IdentifyLimiter` between its shards, and every IDENTIFY waits on it,
including a new session after an invalid session. A RESUME doesn't. `shard_for_guild` does the
guild math without a manager.

## Tracing

A `Tracer` has one method, `trace(kind, name)`, that returns a context manager. Pass a list as
`tracers=` to `Client`. Dispyre enters each one around every REST request that reaches the
requester, and around the handlers of every gateway dispatch. Cache hits aren't traced.

`kind` is `"rest"` or `"dispatch"`. `name` is the route and path template for REST, such as
`GET /channels/{channel_id}`, and the event name for a dispatch, such as `MESSAGE_CREATE`.
Neither holds ids or user input, so both are safe as span names. An exception from the traced
work passes through the context manager's `__exit__`, which is how a tracer sees a failure.

```python
import time
from contextlib import contextmanager


class Timer:
    @contextmanager
    def trace(self, kind, name):
        start = time.perf_counter()
        try:
            yield
        finally:
            print(kind, name, time.perf_counter() - start)


client = Client(requester, tracers=[Timer()])
```

`client.gateway` and `client.shards` pass the tracers on. Building a `Gateway` or
`ShardManager` directly takes the same `tracers=` argument, for dispatches only.
