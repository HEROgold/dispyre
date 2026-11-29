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
from typing import TYPE_CHECKING, Any

from dispyre.discord.rest.client import RestApi
from dispyre.discord.rest.routes import ROUTES
from dispyre.resolve import ResolverChain, use
from dispyre.sentinel import MISSING

if TYPE_CHECKING:
    from collections.abc import Hashable, Mapping, Sequence

    from dispyre.discord.rest.route import Requester, Route
    from dispyre.partial import F, Partial
    from dispyre.protocols import Cache, PartialResolver, RateLimiter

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

    async def resolve(self, partial: Partial[F], **parents: str) -> F:
        """Return the full model for `partial` from the first resolver that can resolve it.

        Raises `TypeError` when no resolver can.
        """
        return await self._chain.resolve(partial, **parents)


class _Pipeline(RestApi):
    """The `RestApi` behind `Client.rest`. It runs a request through the client's steps."""

    def __init__(self, client: Client) -> None:
        self.client = client

    async def request(  # noqa: PLR0913
        self,
        route: Route,
        *,
        path: Mapping[str, Any],
        query: Mapping[str, Any],
        body: Any = None,  # noqa: ANN401
        files: Mapping[str, bytes] | None = None,
        reason: str | None = None,
    ) -> Any:  # noqa: ANN401
        client = self.client
        key = cache_key(route, path, query) if route.method == "GET" and client.caches else None
        if key is not None:
            hit = self._lookup(key)
            if hit is not MISSING:
                return hit

        async with AsyncExitStack() as stack:
            for limiter in client.rate_limiters:
                await stack.enter_async_context(limiter.limit(route, path))
            data = await client.requester.request(
                route, path=path, query=query, body=body, files=files, reason=reason
            )

        if key is not None and data is not None:
            for cache in client.caches:
                cache[key] = data
        elif route.method != "GET" and client.caches:
            self._invalidate(route, path)
        return data

    def _lookup(self, key: Hashable) -> Any:  # noqa: ANN401
        caches = self.client.caches
        for index, cache in enumerate(caches):
            hit = cache.get(key, MISSING)
            if hit is not MISSING:
                for earlier in caches[:index]:
                    earlier[key] = hit
                return hit
        return MISSING

    def _invalidate(self, route: Route, path: Mapping[str, Any]) -> None:
        for getter in _getters().get(route.path, ()):
            key = cache_key(getter, path, {})
            for cache in self.client.caches:
                cache.pop(key, None)


def cache_key(route: Route, path: Mapping[str, Any], query: Mapping[str, Any]) -> Hashable:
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
