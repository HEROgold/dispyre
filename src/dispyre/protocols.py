"""The seams of dispyre: what you plug in to add caching, rate limiting, resolving and a gateway.

Dispyre ships no HTTP client, cache, rate limiter or websocket. Each one is a `Protocol` here,
so anything with the right methods works, with no base class to inherit. `Client` takes them as
lists, in the order you want them applied:

```python
client = Client(requester, caches=[cache], rate_limiters=[per_route, global_limit])
```

`Requester` lives in `dispyre.discord.rest.route` because the generated REST client builds on
it. It is re-exported from `dispyre`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, TypeAlias, runtime_checkable

if TYPE_CHECKING:
    from contextlib import AbstractAsyncContextManager

    from dispyre.discord.rest.client import RestApi
    from dispyre.discord.rest.route import Route
    from dispyre.jsontypes import PathParams, Response
    from dispyre.partial import F, Partial

__all__ = [
    "Cache",
    "EventHandler",
    "GatewayClosed",
    "GatewayTransport",
    "PartialResolver",
    "RateLimiter",
]

CacheKey: TypeAlias = tuple[str, tuple[tuple[str, str], ...], tuple[tuple[str, str], ...]]
"""`(operation id, path parameters, query parameters)`, as `Client` builds it."""


@runtime_checkable
class Cache(Protocol):
    """Where `Client` keeps the answers of `GET` requests.

    A plain `dict` is a `Cache`. So is a `cachetools.TTLCache` or any other mapping that has
    `get`, item assignment and `pop`. The cache holds the decoded JSON of a response, keyed by
    the route and its parameters. It never sees a request that changes data.
    """

    def __setitem__(self, key: CacheKey, value: Response, /) -> None:
        """Store `value` under `key`."""
        ...

    def get(self, key: CacheKey, default: None = None, /) -> Response | None:
        """Return the entry for `key`, or `None` when there is none."""
        ...

    def pop(self, key: CacheKey, default: None, /) -> Response | None:
        """Remove `key` and return its entry, or `None` when there is none."""
        ...


@runtime_checkable
class RateLimiter(Protocol):
    """Holds a request back until it may go out.

    `Client` enters `limit(...)` before it sends a request and leaves it when the request
    finishes, so a limiter can wait on entry (a token bucket), count on entry and exit (a
    concurrency cap), or do both. With several limiters, `Client` enters them in the order
    given and leaves them in reverse.
    """

    def limit(self, route: Route, path: PathParams) -> AbstractAsyncContextManager[object]:
        """Return an async context manager that wraps one request to `route`.

        `path` holds the filled path parameters, such as `{"channel_id": "5"}`, for limits
        that are per channel or per guild.
        """
        ...


@runtime_checkable
class PartialResolver(Protocol):
    """Turns a partial model into its full model.

    `Client` asks each resolver in order and uses the first whose `can_resolve` is true.
    `dispyre.Resolver` is one, and it fetches through the REST API.
    """

    def can_resolve(self, partial: Partial[F]) -> bool:
        """Return whether this resolver handles `partial`."""
        ...

    def bind(self, api: RestApi) -> PartialResolver:
        """Return a resolver that uses `api` for its requests.

        `Client` calls this once with its own REST API. A resolver that needs no API returns
        `self`.
        """
        ...

    async def resolve(self, partial: Partial[F], **parents: str) -> F:
        """Return the full model for `partial`. `parents` holds ids such as `guild_id`."""
        ...

    def feed(self, event: str, payload: object) -> None:
        """Take in a gateway event, for resolvers that cache. Others do nothing."""
        ...


@runtime_checkable
class EventHandler(Protocol):
    """Receives each gateway event that `Gateway` dispatches.

    A plain `async def handler(event, payload)` is one. `event` is the event name such as
    `MESSAGE_CREATE`. `payload` is the decoded model, or the raw data for an event dispyre
    has no model for.
    """

    async def __call__(self, event: str, payload: object, /) -> None:
        """Handle one event."""
        ...


class GatewayClosed(Exception):  # noqa: N818 - reads as the connection state, not an error type
    """Raised by a `GatewayTransport` when the connection closes. `code` is the close code."""

    def __init__(self, code: int | None = None) -> None:
        """Store the close code, or `None` when the transport doesn't know it."""
        super().__init__(f"gateway closed with code {code}")
        self.code = code


@runtime_checkable
class GatewayTransport(Protocol):
    """A websocket connection to the gateway.

    Implement it with any websocket library. `receive` returns one text frame. If the
    connection closes, `receive` and `send` raise `GatewayClosed` with the close code, so
    `Gateway` can tell a reconnect from a fatal code such as an invalid token.
    """

    async def connect(self, url: str) -> None:
        """Open the connection to `url`."""
        ...

    async def send(self, data: str) -> None:
        """Send one text frame."""
        ...

    async def receive(self) -> str:
        """Wait for the next text frame."""
        ...

    async def close(self, code: int = 1000) -> None:
        """Close the connection with `code`.

        A `receive` that is waiting must then raise `GatewayClosed`, because `Gateway` closes
        the connection to wake its read loop. Closing a connection that is already closed
        must do nothing.
        """
        ...
