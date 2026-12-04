"""`Client`: a `Requester` of your own, plus the optional parts you list."""

from __future__ import annotations

import functools
from contextlib import AsyncExitStack
from dataclasses import KW_ONLY, dataclass, field
from typing import TYPE_CHECKING

from dispyre.discord.rest.client import RestApi
from dispyre.discord.rest.routes import ROUTES
from dispyre.gateway import Gateway
from dispyre.resolve import ResolverChain, resolve, use_if_unset
from dispyre.sharding import ShardManager

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from dispyre.discord.events.gateway import GatewayIntents
    from dispyre.discord.events.gateway_events import UpdatePresence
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
        Tracer,
    )

__all__ = ["Client"]


@dataclass(frozen=True)
class Client:
    """Your `Requester`, with caches, rate limiters and partial resolvers around it.

    Every `client.rest` call runs these steps. Lists are used in the order given.

    1. `GET` only: a cache hit returns and is copied into the caches before it.
    2. Enter each tracer, then each rate limiter. Leave them in reverse order.
    3. Send with `requester`.
    4. `GET`: store the answer in every cache.
    5. Other methods: remove the cached `GET` of the same path. A `GET` cached with query
       parameters stays, so give those caches a TTL.

    Resolvers are bound to `client.rest`, so build them without an `api`. `client.resolver`
    chains them. When no resolver is active yet, passing any makes `client.resolver` the
    active one, so `partial.fetch()` uses it. A later client leaves it in place: use
    `with dispyre.use(client.resolver):` or `fetch(resolver=client.resolver)` for that one.

    A client is frozen, and it keeps the lists you pass as tuples, because `rest` and
    `resolver` are built from them once. Build a new `Client` to change them.
    """

    requester: Requester
    _: KW_ONLY
    caches: Sequence[Cache] = ()
    rate_limiters: Sequence[RateLimiter] = ()
    resolvers: Sequence[PartialResolver] = ()
    tracers: Sequence[Tracer] = ()
    rest: RestApi = field(init=False)
    resolver: ResolverChain = field(init=False)

    def __post_init__(self) -> None:
        """Copy the lists into tuples and bind the resolvers to `rest`."""
        # `frozen=True` blocks plain assignment, so `__post_init__` sets fields this way.
        for name in ("caches", "rate_limiters", "resolvers", "tracers"):
            object.__setattr__(self, name, tuple(getattr(self, name)))
        rest = _Pipeline(self)
        object.__setattr__(self, "rest", rest)
        object.__setattr__(
            self, "resolver", ResolverChain(tuple(r.bind(rest) for r in self.resolvers))
        )
        if self.resolvers:
            use_if_unset(self.resolver)

    def feed(self, event: str, payload: object) -> None:
        """Pass a gateway event to the resolvers."""
        self.resolver.feed(event, payload)

    def gateway(
        self,
        transport: GatewayTransport,
        *,
        token: str,
        intents: GatewayIntents | int,
        handlers: Sequence[EventHandler] = (),
    ) -> Gateway:
        """Feed every event to the resolvers before `handlers`, so they read a current cache.

        `token` is a parameter because the client doesn't hold it. Your `Requester` does.
        """
        return Gateway(
            transport, token, intents, handlers=self._handlers(handlers), tracers=self.tracers
        )

    def shards(  # noqa: PLR0913
        self,
        transports: Callable[[], GatewayTransport],
        *,
        token: str,
        intents: GatewayIntents | int,
        handlers: Sequence[EventHandler] = (),
        shard_count: int | None = None,
        shard_ids: Sequence[int] | None = None,
        presence: UpdatePresence | None = None,
    ) -> ShardManager:
        """Like `gateway`, for several shards. `transports` makes one transport per shard."""
        return ShardManager(
            self.rest,
            transports,
            token,
            intents,
            handlers=self._handlers(handlers),
            shard_count=shard_count,
            shard_ids=shard_ids,
            presence=presence,
            tracers=self.tracers,
        )

    async def resolve(self, partial: Partial[F], **parents: str) -> F:
        """Resolve with the first resolver that can. Raises `TypeError` if none can."""
        return await resolve(partial, self.resolver, **parents)

    async def _feed_event(self, event: str, payload: object, /) -> None:
        self.feed(event, payload)

    def _handlers(self, handlers: Sequence[EventHandler]) -> tuple[EventHandler, ...]:
        """Put the resolver feed first, so handlers read a current cache."""
        feeding = (self._feed_event,) if self.resolver.resolvers else ()
        return (*feeding, *handlers)


class _Pipeline(RestApi):
    """The `RestApi` behind `Client.rest`."""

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
        async with AsyncExitStack() as stack:
            for tracer in self.client.tracers:
                stack.enter_context(tracer.trace("rest", f"{route.method} {route.path}"))
            for limiter in self.client.rate_limiters:
                await stack.enter_async_context(limiter.limit(route, path))
            return await self.client.requester.request(
                route, path=path, query=query, body=body, files=files, reason=reason
            )

    def _lookup(self, key: CacheKey) -> Response | None:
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
        if key is not None and data is not None:
            for cache in self.client.caches:
                cache[key] = data
        elif route.method != "GET" and self.client.caches:
            self._invalidate(route, path)

    def _invalidate(self, route: Route, path: PathParams) -> None:
        for getter in _getters().get(route.path, ()):
            key = cache_key(getter, path, {})
            for cache in self.client.caches:
                cache.pop(key, None)


def cache_key(route: Route, path: PathParams, query: QueryParams) -> CacheKey:
    """Values become strings, so `5` and `"5"` share a key and a list stays hashable."""
    return (
        route.operation_id,
        tuple(sorted((name, str(value)) for name, value in path.items())),
        tuple(sorted((name, str(value)) for name, value in query.items())),
    )


@functools.cache
def _getters() -> dict[str, tuple[Route, ...]]:
    found: dict[str, list[Route]] = {}
    for route in ROUTES.values():
        if route.method == "GET":
            found.setdefault(route.path, []).append(route)
    return {path: tuple(routes) for path, routes in found.items()}
