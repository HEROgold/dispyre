"""The protocols accept plain objects, with no base class."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any

import pytest

import dispyre
from dispyre import Cache, EventHandler, GatewayTransport, PartialResolver, RateLimiter, Requester
from dispyre.discord.resources import PartialGuild
from dispyre.discord.resources._types import Snowflake
from dispyre.partial import Partial
from tests.conftest import Recorder

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Mapping

    from dispyre import Route


class PlainRequester:
    """Not a subclass of anything."""

    async def request(  # noqa: PLR0913
        self,
        route: Route,  # noqa: ARG002
        *,
        path: Mapping[str, Any],  # noqa: ARG002
        query: Mapping[str, Any],  # noqa: ARG002
        body: Any = None,  # noqa: ANN401, ARG002
        files: Mapping[str, bytes] | None = None,  # noqa: ARG002
        reason: str | None = None,  # noqa: ARG002
    ) -> Any:  # noqa: ANN401
        return {"id": "5"}


class PlainLimiter:
    @asynccontextmanager
    async def limit(self, route: Route, path: Mapping[str, Any]) -> AsyncGenerator[None]:  # noqa: ARG002
        yield


class PlainResolver:
    def can_resolve(self, partial: object) -> bool:  # noqa: ARG002
        return False

    def bind(self, api: object) -> PlainResolver:  # noqa: ARG002
        return self

    async def resolve(self, partial: object, **parents: str) -> object:  # noqa: ARG002
        return partial

    def feed(self, event: str, payload: object) -> None:
        """Do nothing."""


class PlainTransport:
    async def connect(self, url: str) -> None: ...
    async def send(self, data: str) -> None: ...
    async def receive(self) -> str:
        return "{}"

    async def close(self, code: int = 1000) -> None: ...


async def handler(event: str, payload: object, /) -> None: ...


def test_plain_objects_satisfy_the_protocols() -> None:
    assert isinstance(PlainRequester(), Requester)
    assert isinstance({}, Cache)
    assert isinstance(PlainLimiter(), RateLimiter)
    assert isinstance(PlainResolver(), PartialResolver)
    assert isinstance(PlainTransport(), GatewayTransport)
    assert isinstance(handler, EventHandler)


def test_the_concrete_resolver_is_a_partial_resolver() -> None:
    resolver = dispyre.Resolver()
    assert isinstance(resolver, PartialResolver)
    assert resolver.can_resolve(PartialGuild())
    assert not resolver.can_resolve(Partial())


def test_bind_keeps_the_cache() -> None:
    cache: dict[tuple[Any, ...], Any] = {}
    resolver = dispyre.Resolver(cache=cache)
    bound = resolver.bind(Recorder())
    assert bound is not resolver
    assert bound.api is not None
    assert bound.cache is cache


def test_a_resolver_without_an_api_says_so() -> None:
    with pytest.raises(RuntimeError, match="no api"):
        asyncio.run(dispyre.Resolver().resolve(PartialGuild(id=Snowflake("5"))))
