"""`Tracer`: around each REST request and each gateway dispatch."""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from typing import TYPE_CHECKING

import pytest

from dispyre import Client, Tracer
from tests.conftest import Recorder
from tests.test_gateway import DELETE, HELLO, READY, FakeTransport, frame, no_wait, run
from tests.test_sharding import gateway_info

if TYPE_CHECKING:
    from collections.abc import Generator
    from typing import Literal

    from dispyre.jsontypes import JsonObject


class Log:
    """A `Tracer` that appends what happens to a shared list."""

    def __init__(self, label: str, log: list[str]) -> None:
        self.label = label
        self.log = log

    @contextmanager
    def trace(self, kind: Literal["rest", "dispatch"], name: str) -> Generator[None]:
        self.log.append(f"{self.label} enter {kind} {name}")
        try:
            yield
        except Exception as error:
            self.log.append(f"{self.label} error {type(error).__name__}")
            raise
        finally:
            self.log.append(f"{self.label} exit")


GATEWAY: JsonObject = {"url": "wss://g.example"}


def test_log_is_a_tracer() -> None:
    assert isinstance(Log("a", []), Tracer)


def test_tracers_enter_in_order_around_a_request_and_leave_in_reverse() -> None:
    log: list[str] = []
    client = Client(Recorder(GATEWAY), tracers=[Log("a", log), Log("b", log)])
    asyncio.run(client.rest.get_gateway())
    assert log == [
        "a enter rest GET /gateway",
        "b enter rest GET /gateway",
        "b exit",
        "a exit",
    ]


def test_a_failing_request_reaches_the_tracers_exit() -> None:
    class Failing(Recorder):
        async def request(self, *args: object, **kwargs: object) -> None:  # noqa: ARG002
            msg = "down"
            raise ConnectionError(msg)

    log: list[str] = []
    client = Client(Failing(), tracers=[Log("a", log)])
    with pytest.raises(ConnectionError):
        asyncio.run(client.rest.get_gateway())
    assert log == ["a enter rest GET /gateway", "a error ConnectionError", "a exit"]


def test_a_cache_hit_is_not_traced() -> None:
    log: list[str] = []
    client = Client(Recorder(GATEWAY), caches=[{}], tracers=[Log("a", log)])

    async def main() -> None:
        await client.rest.get_gateway()
        await client.rest.get_gateway()

    asyncio.run(main())
    assert log == ["a enter rest GET /gateway", "a exit"]


def test_a_dispatch_is_traced_with_the_event_name_around_the_handlers() -> None:
    log: list[str] = []
    client = Client(Recorder(), tracers=[Log("a", log)])
    transport = FakeTransport([frame(HELLO), frame(READY), frame(DELETE)])

    async def handler(event: str, payload: object, /) -> None:  # noqa: ARG001
        log.append(f"handler {event}")
        if event == "MESSAGE_DELETE":
            await gateway.close()

    gateway = client.gateway(transport, token="token", intents=0, handlers=[handler])  # noqa: S106
    gateway.jitter = lambda: 0
    gateway.sleep = no_wait
    run(gateway)
    assert log == [
        "a enter dispatch READY",
        "handler READY",
        "a exit",
        "a enter dispatch MESSAGE_DELETE",
        "handler MESSAGE_DELETE",
        "a exit",
    ]


def test_an_exception_from_a_handler_reaches_the_tracers_exit() -> None:
    log: list[str] = []
    client = Client(Recorder(), tracers=[Log("a", log)])
    transport = FakeTransport([frame(HELLO), frame(READY)])

    async def handler(event: str, payload: object, /) -> None:  # noqa: ARG001
        msg = "bad"
        raise ValueError(msg)

    gateway = client.gateway(transport, token="token", intents=0, handlers=[handler])  # noqa: S106
    gateway.jitter = lambda: 0
    with pytest.raises(ValueError, match="bad"):
        run(gateway)
    assert log == ["a enter dispatch READY", "a error ValueError", "a exit"]


def test_the_shard_manager_passes_the_tracers_to_every_shard() -> None:
    log: list[str] = []
    client = Client(gateway_info(shards=2), tracers=[Log("a", log)])
    ready = 0

    async def handler(event: str, payload: object, /) -> None:  # noqa: ARG001
        nonlocal ready
        ready += 1
        if ready == 2:  # noqa: PLR2004
            await manager.close()

    manager = client.shards(
        lambda: FakeTransport([frame(HELLO), frame(READY)]),
        token="token",  # noqa: S106
        intents=0,
        handlers=[handler],
    )
    manager.sleep = no_wait
    manager.jitter = lambda: 0
    asyncio.run(asyncio.wait_for(manager.run(), timeout=5))
    assert all(list(gateway.tracers) == list(client.tracers) for gateway in manager.shards.values())
    assert log.count("a enter dispatch READY") == 2  # noqa: PLR2004
