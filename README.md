# Dispyre

Opinionated, personal discord api wrapper + framework

## Installation

```bash
git clone https://github.com/HEROgold/dispyre.git
cd dispyre
uv sync
```

## Usage

Dispyre has the models, every REST endpoint as an async method, and the gateway protocol. It
has no HTTP client, cache, rate limiter or websocket of its own. Each is a `Protocol`, so you
plug in the library you already use.

```python
from dispyre import Client
from dispyre.discord.rest.schemas import MessageCreateRequest

client = Client(requester)  # a Requester wraps your HTTP client
message = await client.rest.create_message(channel_id, body=MessageCreateRequest(content="Hi"))
```

Everything else is off until you pass it, as a list, so you can pass several:

```python
# not run
client = Client(
    requester,
    caches=[cache],                      # answer repeated GETs without sending them
    rate_limiters=[spacing, concurrency],  # hold requests back
    resolvers=[Resolver(cache={})],      # await partial.fetch() gives the full model
)
gateway = client.gateway(transport, token=token, intents=intents, handlers=[on_event])
```

Each part has a page with examples. See [Bring your own HTTP client](docs/requester.md),
[Caching](docs/caching.md), [Rate limiting](docs/rate-limiting.md),
[Resolving partials](docs/resolving.md) and [Gateway](docs/gateway.md).
## Development

```bash
uv sync
uv run prek install
just check   # lint + typecheck + test
```

See `justfile` (`just --list`) for all available tasks; every recipe wraps a
plain Python script under `scripts/`, so `uv run scripts/<name>.py` always
works even without `just` installed.

## Documentation

Docs are built with [Zensical](https://zensical.org) from `docs/`. Preview
locally with `just docs`.

## License

Custom non-commercial license — see [LICENSE](LICENSE). Commercial use
requires explicit written permission.
