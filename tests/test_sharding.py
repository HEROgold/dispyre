"""Sharding: guild routing, the IDENTIFY limiter and `ShardManager`."""

from __future__ import annotations

import asyncio

import pytest

from dispyre import Client, Gateway, IdentifyLimiter, Resolver, ShardManager, shard_for_guild
from dispyre.discord.topics import GatewayOpcodes
from tests.conftest import Recorder
from tests.test_gateway import (
    DELETE,
    HELLO,
    READY,
    FakeTransport,
    data_of,
    frame,
    no_wait,
    run,
)

SHARD_BITS = 22


class Waits(IdentifyLimiter):
    """Records the shard ids it was asked about instead of waiting."""

    def __init__(self) -> None:
        super().__init__(1)
        self.shards: list[int] = []

    async def wait(self, shard_id: int) -> None:
        self.shards.append(shard_id)


def gateway_info(*, shards: int = 3, remaining: int = 999, max_concurrency: int = 16) -> Recorder:
    return Recorder(
        answers={
            "/gateway/bot": {
                "url": "wss://g.example",
                "shards": shards,
                "session_start_limit": {
                    "total": 1000,
                    "remaining": remaining,
                    "reset_after": 5000,
                    "max_concurrency": max_concurrency,
                },
            }
        }
    )


def test_a_guild_goes_to_its_id_shifted_right_modulo_the_count() -> None:
    assert shard_for_guild(5 << SHARD_BITS, 4) == 1
    assert shard_for_guild((6 << SHARD_BITS) | 123, 4) == 2  # noqa: PLR2004
    assert shard_for_guild(str(7 << SHARD_BITS), 4) == 3  # noqa: PLR2004
    assert shard_for_guild(123, 4) == 0


def test_the_limiter_spaces_identifies_in_one_bucket() -> None:
    now = [0.0]
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)
        now[0] += seconds

    limiter = IdentifyLimiter(2, sleep=sleep, clock=lambda: now[0])

    async def main() -> None:
        await limiter.wait(0)
        now[0] += 2
        await limiter.wait(2)

    asyncio.run(main())
    assert waits == [3]


def test_the_limiter_lets_different_buckets_go_together() -> None:
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    limiter = IdentifyLimiter(2, sleep=sleep, clock=lambda: 0.0)

    async def main() -> None:
        await limiter.wait(0)
        await limiter.wait(1)

    asyncio.run(main())
    assert waits == []


@pytest.mark.parametrize("value", [0, -1, True, 1.5])
def test_the_limiter_refuses_a_concurrency_below_one_or_not_an_int(value: object) -> None:
    with pytest.raises(ValueError, match="at least 1"):
        IdentifyLimiter(value)  # ty: ignore[invalid-argument-type]  # pyrefly: ignore[bad-argument-type]
    limiter = IdentifyLimiter(2)
    with pytest.raises(ValueError, match="at least 1"):
        limiter.max_concurrency = value  # ty: ignore[invalid-assignment]  # pyrefly: ignore[bad-argument-type]
    assert limiter.max_concurrency == 2  # noqa: PLR2004


def test_growing_the_limiter_carries_the_latest_identify_into_every_bucket() -> None:
    now = [0.0]
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)
        now[0] += seconds

    limiter = IdentifyLimiter(1, sleep=sleep, clock=lambda: now[0])

    async def main() -> None:
        await limiter.wait(0)
        limiter.max_concurrency = 2
        now[0] += 1
        await limiter.wait(1)

    asyncio.run(main())
    assert limiter.max_concurrency == 2  # noqa: PLR2004
    assert waits == [4]


def test_shrinking_the_limiter_during_a_wait_still_counts_the_identify() -> None:
    now = [0.0]
    limiter: IdentifyLimiter

    async def sleep(seconds: float) -> None:
        limiter.max_concurrency = 1
        now[0] += seconds

    limiter = IdentifyLimiter(4, sleep=sleep, clock=lambda: now[0])

    async def main() -> None:
        await limiter.wait(3)
        await limiter.wait(3)

    asyncio.run(main())
    assert limiter.max_concurrency == 1
    assert limiter._last == [5.0]  # noqa: SLF001


def test_every_identify_waits_for_the_limiter_but_a_resume_does_not() -> None:
    transport = FakeTransport(
        [frame(HELLO), frame(READY), frame({"op": GatewayOpcodes.INVALID_SESSION, "d": False})],
        [frame(HELLO), frame(READY), frame(DELETE)],
    )
    limiter = Waits()
    gateway = Gateway(
        transport,
        "token",
        0,
        shard=(3, 8),
        identify_limiter=limiter,
        jitter=lambda: 0,
        sleep=no_wait,
    )

    async def stop(event: str, payload: object, /) -> None:  # noqa: ARG001
        if event == "MESSAGE_DELETE":
            await gateway.close()

    gateway.handlers = [stop]
    run(gateway)
    identifies = [sent for sent in transport.sent if sent["op"] == GatewayOpcodes.IDENTIFY]
    assert [data_of(sent)["shard"] for sent in identifies] == [[3, 8], [3, 8]]
    assert limiter.shards == [3, 3]


def test_a_dropped_session_resumes_without_the_limiter() -> None:
    from dispyre.protocols import GatewayClosed  # noqa: PLC0415

    transport = FakeTransport(
        [frame(HELLO), frame(READY), GatewayClosed(1006)],
        [frame(HELLO), frame(DELETE)],
    )
    limiter = Waits()
    gateway = Gateway(
        transport,
        "token",
        0,
        identify_limiter=limiter,
        jitter=lambda: 0,
        sleep=no_wait,
    )

    async def stop(event: str, payload: object, /) -> None:  # noqa: ARG001
        if event == "MESSAGE_DELETE":
            await gateway.close()

    gateway.handlers = [stop]
    run(gateway)
    assert GatewayOpcodes.RESUME in transport.ops()
    assert limiter.shards == [0]
    assert "shard" not in data_of(transport.sent[0])


def test_the_manager_starts_the_chosen_shards_on_the_recommended_url() -> None:
    transports: list[FakeTransport] = []

    def make_transport() -> FakeTransport:
        transport = FakeTransport([frame(HELLO), frame(READY)])
        transports.append(transport)
        return transport

    ready = 0

    async def handler(event: str, payload: object, /) -> None:  # noqa: ARG001
        nonlocal ready
        ready += 1
        if ready == 2:  # noqa: PLR2004
            await manager.close()

    manager = ShardManager(
        gateway_info(),
        make_transport,
        "token",
        0,
        handlers=[handler],
        shard_count=4,
        shard_ids=[1, 3],
        sleep=no_wait,
        jitter=lambda: 0,
    )
    asyncio.run(asyncio.wait_for(manager.run(), timeout=5))
    assert sorted(manager.shards) == [1, 3]
    assert manager.shard_for(3 << SHARD_BITS) is manager.shards[3]
    assert [t.urls for t in transports] == [["wss://g.example/?v=10&encoding=json"]] * 2
    pairs = [data_of(t.sent[0])["shard"] for t in transports]
    assert pairs == [[1, 4], [3, 4]]


def test_the_manager_defaults_to_the_recommended_shard_count() -> None:
    transports: list[FakeTransport] = []

    def make_transport() -> FakeTransport:
        transport = FakeTransport([frame(HELLO), frame(READY)])
        transports.append(transport)
        return transport

    ready = 0

    async def handler(event: str, payload: object, /) -> None:  # noqa: ARG001
        nonlocal ready
        ready += 1
        if ready == 3:  # noqa: PLR2004
            await manager.close()

    manager = ShardManager(
        gateway_info(shards=3),
        make_transport,
        "token",
        0,
        handlers=[handler],
        sleep=no_wait,
        jitter=lambda: 0,
    )
    asyncio.run(asyncio.wait_for(manager.run(), timeout=5))
    assert sorted(manager.shards) == [0, 1, 2]
    assert [data_of(t.sent[0])["shard"] for t in transports] == [[0, 3], [1, 3], [2, 3]]


def test_the_manager_refuses_when_the_session_limit_is_too_low() -> None:
    manager = ShardManager(
        gateway_info(shards=3, remaining=2),
        FakeTransport,
        "token",
        0,
    )
    with pytest.raises(RuntimeError, match=r"only 2 of 1000 remain.*5000"):
        asyncio.run(manager.run())
    assert manager.shards == {}
    with pytest.raises(RuntimeError, match="has not built the shards"):
        manager.shard_for(123)


def test_routing_a_guild_before_run_names_the_missing_shard_count() -> None:
    manager = ShardManager(gateway_info(), FakeTransport, "token", 0)
    with pytest.raises(RuntimeError, match="has not built the shards"):
        manager.shard_for(123)


def test_client_shards_feeds_the_resolvers_before_the_handlers() -> None:
    async def handler(event: str, payload: object, /) -> None: ...

    client = Client(Recorder(), resolvers=[Resolver(cache={})])
    manager = client.shards(FakeTransport, token="token", intents=1, handlers=[handler])  # noqa: S106
    assert list(manager.handlers) == [client._feed_event, handler]  # noqa: SLF001
    assert manager.api is client.rest


def test_client_shards_without_resolvers_adds_no_feeding_handler() -> None:
    manager = Client(Recorder()).shards(FakeTransport, token="token", intents=1)  # noqa: S106
    assert list(manager.handlers) == []
