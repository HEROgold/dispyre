"""Protocols you implement to plug into `Client` and `Gateway`. No base class needed.

`Requester` is in `dispyre.discord.rest.route`, because the generated REST client builds on it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal, Protocol, TypeAlias, runtime_checkable

if TYPE_CHECKING:
    from contextlib import AbstractAsyncContextManager, AbstractContextManager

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
    "Tracer",
]

CacheKey: TypeAlias = tuple[str, tuple[tuple[str, str], ...], tuple[tuple[str, str], ...]]
"""`(operation id, path parameters, query parameters)`."""


@runtime_checkable
class Cache(Protocol):
    """A plain `dict` is a `Cache`. It never sees a request that changes data."""

    def __setitem__(self, key: CacheKey, value: Response, /) -> None:
        """Store `value` under `key`."""
        ...

    def get(self, key: CacheKey, default: None = None, /) -> Response | None:
        """Return the entry, or `None`."""
        ...

    def pop(self, key: CacheKey, default: None, /) -> Response | None:
        """Remove and return the entry, or `None`."""
        ...


@runtime_checkable
class RateLimiter(Protocol):
    """`Client` enters `limit(...)` before a request and leaves it when the request ends.

    That fits a wait on entry (token bucket) and a count on entry and exit (concurrency cap).
    """

    def limit(self, route: Route, path: PathParams) -> AbstractAsyncContextManager[object]:
        """Return a context manager around one request. `path` allows per-channel limits."""
        ...


@runtime_checkable
class Tracer(Protocol):
    """Runs around each REST request and each gateway dispatch, for timing or tracing.

    Dispyre enters the returned context manager before the work and leaves it after. An
    exception from the work reaches its `__exit__`.
    """

    def trace(self, kind: Literal["rest", "dispatch"], name: str) -> AbstractContextManager[object]:
        """Return a context manager around one unit of work.

        `name` is `"GET /channels/{channel_id}"` for REST, with the path template and no ids,
        and the event name such as `MESSAGE_CREATE` for a dispatch.
        """
        ...


@runtime_checkable
class PartialResolver(Protocol):
    """`Client` uses the first resolver whose `can_resolve` is true."""

    def can_resolve(self, partial: Partial[F]) -> bool:
        """Return whether this resolver handles `partial`."""
        ...

    def bind(self, api: RestApi) -> PartialResolver:
        """Return a resolver that uses `api`. A resolver that needs none returns `self`."""
        ...

    async def resolve(self, partial: Partial[F], **parents: str) -> F:
        """Return the full model. `parents` holds ids such as `guild_id`."""
        ...

    def feed(self, event: str, payload: object) -> None:
        """Take in a gateway event. Resolvers without a cache do nothing."""
        ...


@runtime_checkable
class EventHandler(Protocol):
    """`payload` is raw data for an event dispyre has no model for."""

    async def __call__(self, event: str, payload: object, /) -> None:
        """Handle one event, such as `MESSAGE_CREATE`."""
        ...


class GatewayClosed(Exception):  # noqa: N818 - reads as the connection state, not an error type
    """Raised by a `GatewayTransport` when the connection closes. `code` may be `None`."""

    def __init__(self, code: int | None = None) -> None:
        """Store the close code."""
        super().__init__(f"gateway closed with code {code}")
        self.code = code


@runtime_checkable
class GatewayTransport(Protocol):
    """`receive` and `send` raise `GatewayClosed`, so `Gateway` can tell a fatal code apart."""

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
        """Close with `code`.

        A waiting `receive` must raise `GatewayClosed`. Closing twice is a no-op.
        """
        ...
