"""`Client`: a `Requester` of your own, plus the optional parts you list.

Every optional part is a list argument, so adding one is one more item and several can sit
side by side:

```python
client = Client(
    requester,
    rate_limiters=[global_limit, per_route_limit],
    caches=[memory, shared],
    resolvers=[Resolver(cache={})],
)
message = await client.rest.create_message(channel_id, body=MessageCreateRequest(content="hi"))
```

An argument you leave out costs nothing. No cache means no lookups, and no limiter means no
waiting.
"""

from __future__ import annotations

import functools
from contextlib import AsyncExitStack
from dataclasses import KW_ONLY, dataclass, field
from typing import TYPE_CHECKING

from dispyre.discord.rest.client import RestApi
from dispyre.discord.rest.routes import ROUTES
from dispyre.gateway import Gateway
from dispyre.resolve import ResolverChain, use

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from dispyre.discord.events.gateway import GatewayIntents
    from dispyre.discord.rest.route import Requester, Route
    from dispyre.jsontypes import JsonValue, PathParams, QueryParams, Response
    from dispyre.partial import F, Partial
    from dispyre.protocols import (
        Cache,
        CacheKey,
        EventHandler,
        GatewayTransport,
        PartialResolver,
        RateLimiter,
    )

__all__ = ["Client"]


@dataclass
class Client:
    """Your `Requester`, with caches, rate limiters and partial resolvers around it.

    `client.rest` has every REST endpoint as a method. Each call goes through the same steps:

    1. Look the answer up in `caches`, in order, for a `GET`. A hit skips the next steps and is
       copied into the caches before the one that had it.
    2. Enter every limiter in `rate_limiters`, in order, and leave them in reverse when the
       request ends.
    3. Send the request with `requester`.
    4. Store the answer of a `GET` in every cache. After a request that changes data, remove
       the cached answer of the same path's `GET` without query parameters. A `GET` cached
       with query parameters, such as a message list, stays until your cache drops it, so give
       such a cache a time limit.

    `resolvers` are asked in order, and the first one that can resolve a partial wins. They
    are bound to `client.rest`, so build them without an api: `Resolver(cache={})`. Creating
    the client with resolvers also calls `dispyre.use`, so `partial.fetch()` uses them.
    """

    requester: Requester
    _: KW_ONLY
    caches: Sequence[Cache] = ()
    rate_limiters: Sequence[RateLimiter] = ()
    resolvers: Sequence[PartialResolver] = ()
    rest: RestApi = field(init=False)
    """Every REST endpoint as a typed method, going through the steps above."""

    def __post_init__(self) -> None:
        """Build `rest` and bind the resolvers to it."""
        self.rest = _Pipeline(self)
        self._chain = ResolverChain(tuple(r.bind(self.rest) for r in self.resolvers))
        if self.resolvers:
            use(self._chain)

    def feed(self, event: str, payload: object) -> None:
        """Pass a gateway event to the resolvers, so the ones that cache stay current."""
        self._chain.feed(event, payload)

    def gateway(
        self,
        transport: GatewayTransport,
        *,
        token: str,
        intents: GatewayIntents | int,
        handlers: Sequence[EventHandler] = (),
    ) -> Gateway:
        """Return a `Gateway` on `transport` that also feeds every event to the resolvers.

        `handlers` run after the resolvers have seen an event, so they read a current cache.
        `token` is the bot token. The client doesn't hold it, because your `Requester` does.
        """
        feeding = (self._feed_event,) if self.resolvers else ()
        return Gateway(transport, token, intents, handlers=(*feeding, *handlers))

    async def resolve(self, partial: Partial[F], **parents: str) -> F:
        """Return the full model for `partial` from the first resolver that can resolve it.

        Raises `TypeError` when no resolver can.
        """
        return await self._chain.resolve(partial, **parents)

    async def _feed_event(self, event: str, payload: object, /) -> None:
        self.feed(event, payload)


class _Pipeline(RestApi):
    """The `RestApi` behind `Client.rest`. It runs each request through the client's steps."""

    def __init__(self, client: Client) -> None:
        self.client = client

    async def request(  # noqa: PLR0913
        self,
        route: Route,
        *,
        path: PathParams,
        query: QueryParams,
        body: JsonValue = None,
        files: Mapping[str, bytes] | None = None,
        reason: str | None = None,
    ) -> Response:
        key = self._key(route, path, query)
        if key is not None and (hit := self._lookup(key)) is not None:
            return hit
        data = await self._send(route, path, query, body=body, files=files, reason=reason)
        self._remember(route, path, key, data)
        return data

    def _key(self, route: Route, path: PathParams, query: QueryParams) -> CacheKey | None:
        """Return the cache key of a `GET`, or `None` for a request that skips the caches."""
        if route.method == "GET" and self.client.caches:
            return cache_key(route, path, query)
        return None

    async def _send(  # noqa: PLR0913
        self,
        route: Route,
        path: PathParams,
        query: QueryParams,
        *,
        body: JsonValue,
        files: Mapping[str, bytes] | None,
        reason: str | None,
    ) -> Response:
        """Send the request with the requester, inside every rate limiter."""
        async with AsyncExitStack() as stack:
            for limiter in self.client.rate_limiters:
                await stack.enter_async_context(limiter.limit(route, path))
            return await self.client.requester.request(
                route, path=path, query=query, body=body, files=files, reason=reason
            )

    def _lookup(self, key: CacheKey) -> Response | None:
        """Return the first cached answer, and copy it into the caches before that one."""
        caches = self.client.caches
        for index, cache in enumerate(caches):
            hit = cache.get(key)
            if hit is not None:
                for earlier in caches[:index]:
                    earlier[key] = hit
                return hit
        return None

    def _remember(
        self, route: Route, path: PathParams, key: CacheKey | None, data: Response
    ) -> None:
        """Store the answer of a `GET`, or drop what a write made stale."""
        if key is not None and data is not None:
            for cache in self.client.caches:
                cache[key] = data
        elif route.method != "GET" and self.client.caches:
            self._invalidate(route, path)

    def _invalidate(self, route: Route, path: PathParams) -> None:
        """Remove the cached `GET` of the path a write changed, for every cache."""
        for getter in _getters().get(route.path, ()):
            key = cache_key(getter, path, {})
            for cache in self.client.caches:
                cache.pop(key, None)


def cache_key(route: Route, path: PathParams, query: QueryParams) -> CacheKey:
    """Return the key a cache stores the answer of `route` under.

    Values are turned into strings, so `5` and `"5"` share a key and a list in a query
    stays hashable.
    """
    return (
        route.operation_id,
        tuple(sorted((name, str(value)) for name, value in path.items())),
        tuple(sorted((name, str(value)) for name, value in query.items())),
    )


@functools.cache
def _getters() -> dict[str, tuple[Route, ...]]:
    """`GET` routes by path template, to find the cached answer a write makes stale."""
    found: dict[str, list[Route]] = {}
    for route in ROUTES.values():
        if route.method == "GET":
            found.setdefault(route.path, []).append(route)
    return {path: tuple(routes) for path, routes in found.items()}
