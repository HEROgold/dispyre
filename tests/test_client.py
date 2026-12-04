"""`Client`: caches, rate limiters and resolvers, each given as a list."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, cast

import pytest

from dispyre import Client, Resolver, use
from dispyre.discord.resources import PartialChannel, PartialGuild
from dispyre.discord.resources._types import Snowflake
from dispyre.discord.rest import ROUTES
from tests.conftest import Recorder
from tests.test_resolve import guild_json

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from dispyre import Route
    from dispyre.jsontypes import PathParams, Response
    from dispyre.partial import F, Partial
    from dispyre.protocols import CacheKey
    from dispyre.resolve import ResolverKey

GET = ROUTES["get_channel"]
PATCH = ROUTES["update_channel"]
FIVE = {"channel_id": "5"}


class Limiter:
    """Records when it is entered and left, into a log shared between limiters."""

    def __init__(self, name: str, log: list[str]) -> None:
        self.name = name
        self.log = log

    @asynccontextmanager
    async def limit(self, route: Route, path: PathParams) -> AsyncGenerator[None]:  # noqa: ARG002
        self.log.append(f"enter {self.name}")
        try:
            yield
        finally:
            self.log.append(f"leave {self.name}")


class Resolves:
    """A resolver that handles one partial type and records what it was asked."""

    def __init__(self, handles: type, answer: object) -> None:
        self.handles = handles
        self.answer = answer
        self.api: object = None
        self.fed: list[tuple[str, object]] = []

    def can_resolve(self, partial: object) -> bool:
        return isinstance(partial, self.handles)

    def bind(self, api: object) -> Resolves:
        self.api = api
        return self

    async def resolve(self, partial: Partial[F], **parents: str) -> F:  # noqa: ARG002
        return cast("F", self.answer)

    def feed(self, event: str, payload: object) -> None:
        self.fed.append((event, payload))


def get(client: Client) -> Response:
    return asyncio.run(client.rest.request(GET, path=FIVE, query={}))


def test_without_options_every_request_goes_out() -> None:
    requester = Recorder(answer={"id": "5"})
    client = Client(requester)
    assert get(client) == {"id": "5"}
    get(client)
    assert len(requester.sent) == 2  # noqa: PLR2004


def test_a_cache_answers_repeated_gets() -> None:
    requester = Recorder(answer={"id": "5"})
    cache: dict[CacheKey, Response] = {}
    client = Client(requester, caches=[cache])
    get(client)
    assert get(client) == {"id": "5"}
    assert len(requester.sent) == 1
    assert len(cache) == 1


def test_the_query_is_part_of_the_key() -> None:
    requester = Recorder(answer=[])
    client = Client(requester, caches=[{}])
    route = ROUTES["list_messages"]
    for limit in (1, 1, 2):
        asyncio.run(client.rest.request(route, path=FIVE, query={"limit": limit}))
    assert len(requester.sent) == 2  # noqa: PLR2004


def test_the_first_cache_with_an_entry_wins_and_fills_the_ones_before_it() -> None:
    requester = Recorder(answer={"id": "fresh"})
    near: dict[CacheKey, Response] = {}
    far: dict[CacheKey, Response] = {}
    client = Client(requester, caches=[near, far])
    get(client)
    near.clear()
    assert get(client) == {"id": "fresh"}
    assert len(requester.sent) == 1
    assert len(near) == 1


def test_a_write_drops_the_cached_get_of_the_same_path() -> None:
    requester = Recorder(answer={"id": "5"})
    client = Client(requester, caches=[{}])
    get(client)
    get(client)
    assert len(requester.sent) == 1
    asyncio.run(client.rest.request(PATCH, path=FIVE, query={}, body={"name": "x"}))
    get(client)
    assert [sent["route"].method for sent in requester.sent] == ["GET", "PATCH", "GET"]


def test_a_write_is_never_answered_from_the_cache() -> None:
    requester = Recorder(answer={"id": "5"})
    client = Client(requester, caches=[{}])
    for _ in range(2):
        asyncio.run(client.rest.request(PATCH, path=FIVE, query={}, body={}))
    assert len(requester.sent) == 2  # noqa: PLR2004


def test_limiters_enter_in_order_and_leave_in_reverse() -> None:
    log: list[str] = []
    requester = Recorder(answer={})
    client = Client(requester, rate_limiters=[Limiter("a", log), Limiter("b", log)])
    get(client)
    assert log == ["enter a", "enter b", "leave b", "leave a"]


def test_a_cache_hit_skips_the_limiters() -> None:
    log: list[str] = []
    client = Client(Recorder(answer={"id": "5"}), caches=[{}], rate_limiters=[Limiter("a", log)])
    get(client)
    get(client)
    assert log == ["enter a", "leave a"]


def test_limiters_are_left_when_the_request_fails() -> None:
    class Failing(Recorder):
        async def request(self, *args: object, **kwargs: object) -> Response:  # noqa: ARG002
            msg = "boom"
            raise OSError(msg)

    log: list[str] = []
    client = Client(Failing(), rate_limiters=[Limiter("a", log)])
    with pytest.raises(OSError, match="boom"):
        get(client)
    assert log == ["enter a", "leave a"]


def test_a_failed_get_is_not_cached() -> None:
    cache: dict[CacheKey, Response] = {}
    client = Client(Recorder(answer=None), caches=[cache])
    get(client)
    assert not cache


def test_the_first_resolver_that_can_resolve_wins() -> None:
    guild, other = object(), object()
    first = Resolves(PartialGuild, guild)
    second = Resolves(PartialGuild, other)
    client = Client(Recorder(), resolvers=[first, second])
    assert asyncio.run(client.resolve(PartialGuild())) is guild
    assert first.api is client.rest
    assert second.api is client.rest


def test_a_later_resolver_takes_what_an_earlier_one_cannot() -> None:
    channel = object()
    client = Client(
        Recorder(),
        resolvers=[Resolves(PartialGuild, object()), Resolves(PartialChannel, channel)],
    )
    assert asyncio.run(client.resolve(PartialChannel())) is channel


def test_no_resolver_for_a_partial_is_a_type_error() -> None:
    client = Client(Recorder(), resolvers=[Resolves(PartialGuild, object())])
    with pytest.raises(TypeError, match="No resolver"):
        asyncio.run(client.resolve(object()))  # ty: ignore[invalid-argument-type]  # pyrefly: ignore[bad-argument-type]


def test_a_client_cannot_drift_from_the_resolvers_it_was_built_with() -> None:
    resolvers = [Resolves(PartialGuild, object())]
    client = Client(Recorder(), resolvers=resolvers)
    with pytest.raises(AttributeError):
        client.resolvers = []  # ty: ignore[invalid-assignment]  # pyrefly: ignore[read-only]
    resolvers.append(Resolves(PartialChannel, object()))
    assert len(client.resolvers) == len(client.resolver.resolvers) == 1


def test_events_reach_every_resolver() -> None:
    one, two = Resolves(PartialGuild, 1), Resolves(PartialGuild, 2)
    Client(Recorder(), resolvers=[one, two]).feed("GUILD_UPDATE", "payload")
    assert one.fed == two.fed == [("GUILD_UPDATE", "payload")]


def test_creating_a_client_with_resolvers_activates_nothing() -> None:
    Client(Recorder(answer=guild_json("5", "Full")), resolvers=[Resolver()])
    with pytest.raises(RuntimeError, match="No resolver is active"):
        asyncio.run(PartialGuild(id=Snowflake("5")).fetch())


def test_fetch_uses_the_client_resolver_once_use_makes_it_active() -> None:
    requester = Recorder(answer=guild_json("5", "Full"))
    client = Client(requester, resolvers=[Resolver()])
    with use(client.resolver):
        guild = asyncio.run(PartialGuild(id=Snowflake("5")).fetch())
    assert guild.name == "Full"
    assert requester.sent[0]["path"] == {"guild_id": "5"}


def test_each_client_resolves_only_where_it_is_named() -> None:
    async def one_task() -> list[str]:
        first = Client(Recorder(answer=guild_json("5", "First")), resolvers=[Resolver()])
        second = Client(Recorder(answer=guild_json("5", "Second")), resolvers=[Resolver()])
        partial = PartialGuild(id=Snowflake("5"))
        with use(first.resolver):
            names = [(await partial.fetch()).name]
            with use(second.resolver):
                names.append((await partial.fetch()).name)
            names.append((await partial.fetch()).name)
        names.append((await partial.fetch(resolver=second.resolver)).name)
        return names

    assert asyncio.run(one_task()) == ["First", "Second", "First", "Second"]


def test_the_resolver_cache_is_shared_through_bind() -> None:
    requester = Recorder(answer=guild_json("5", "Full"))
    cache: dict[ResolverKey, object] = {}
    client = Client(requester, resolvers=[Resolver(cache=cache)])
    asyncio.run(client.resolve(PartialGuild(id=Snowflake("5"))))
    asyncio.run(client.resolve(PartialGuild(id=Snowflake("5"))))
    assert len(requester.sent) == 1
    assert cache


def test_a_client_leaves_the_active_resolver_in_place() -> None:
    outer = Resolver(Recorder(answer=guild_json("5", "Outer")))
    with use(outer):
        Client(Recorder(answer=guild_json("5", "Client")), resolvers=[Resolver()])
        guild = asyncio.run(PartialGuild(id=Snowflake("5")).fetch())
    assert guild.name == "Outer"
