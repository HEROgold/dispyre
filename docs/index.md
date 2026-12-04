# Dispyre

Dispyre is a typed wrapper for Discord's API. It has the models, every REST endpoint as an
async method, and the gateway protocol. It has no HTTP client, cache, rate limiter or
websocket of its own. Each of those is a `Protocol`, so you plug in the library you already
use, or a few lines of your own.

## Quick start

```bash
uv add dispyre
```

A `Requester` sends a request over HTTP. [Bring your own HTTP client](requester.md) shows one
in about 25 lines. With a requester, the client is one line:

```python
from dispyre import Client
from dispyre.discord.rest.schemas import MessageCreateRequest

client = Client(requester)
message = await client.rest.create_message(channel_id, body=MessageCreateRequest(content="Hello"))
print(message.id)
```

`client.rest` has one method per Discord endpoint, with typed arguments and a typed result.
Each method's docstring links to Discord's documentation for the endpoint.

## Optional parts

Everything past the requester is off until you pass it. Each part is a list argument of
`Client`, so you can pass several, and they run in the order you list them.

| Argument | Protocol | What it adds | Page |
| --- | --- | --- | --- |
| `caches=[...]` | `Cache` | Answers repeated `GET` requests without sending them | [Caching](caching.md) |
| `rate_limiters=[...]` | `RateLimiter` | Holds requests back until they may go out | [Rate limiting](rate-limiting.md) |
| `resolvers=[...]` | `PartialResolver` | Turns a partial model into the full one with `client.resolve(partial)`, or `partial.fetch()` after `dispyre.use(client.resolver)` | [Resolving partials](resolving.md) |
| `tracers=[...]` | `Tracer` | Runs around each REST request and gateway dispatch, for timing or tracing | [Tracing](gateway.md#tracing) |
| `client.gateway(transport, ...)` | `GatewayTransport`, `EventHandler` | Receives events live | [Gateway](gateway.md) |
| `client.shards(transports, ...)` | `GatewayTransport`, `EventHandler` | Runs one gateway per shard | [Sharding](gateway.md#sharding) |

```python
from dispyre import Client, Resolver

client = Client(
    requester,
    caches=[{}],
    resolvers=[Resolver(cache={})],
)
```

A plain object is enough for any Protocol. There is no base class to inherit, and the
[API reference](api.md) lists the methods each one needs.
