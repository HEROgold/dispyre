"""Sharding: one `Gateway` per shard, started within Discord's identify limits."""

from __future__ import annotations

import asyncio
import random
import time
from dataclasses import KW_ONLY, dataclass, field
from typing import TYPE_CHECKING

from dispyre.gateway import Gateway, gateway_url

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Sequence

    from dispyre.discord.events.gateway import GatewayIntents
    from dispyre.discord.events.gateway_events import UpdatePresence
    from dispyre.discord.rest.client import RestApi
    from dispyre.protocols import EventHandler, GatewayTransport, Tracer

__all__ = ["IDENTIFY_INTERVAL", "IdentifyLimiter", "ShardManager", "shard_for_guild"]

IDENTIFY_INTERVAL = 5.0
"""Seconds between two IDENTIFY frames in one bucket."""


class IdentifyLimiter:
    """Spaces IDENTIFY frames 5 seconds apart within a bucket, `shard_id % max_concurrency`."""

    def __init__(
        self,
        max_concurrency: int,
        *,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Set the number of buckets from `max_concurrency`. Raises `ValueError` below 1."""
        self.sleep = sleep
        self.clock = clock
        self._locks: list[asyncio.Lock] = []
        self._last: list[float | None] = []
        self.max_concurrency = max_concurrency

    @property
    def max_concurrency(self) -> int:
        """The number of buckets. Discord sends it as `session_start_limit.max_concurrency`."""
        return len(self._locks)

    @max_concurrency.setter
    def max_concurrency(self, value: int) -> None:
        """Rebuild the buckets. Raises `ValueError` unless `value` is an `int` of at least 1.

        Every new bucket starts from the latest IDENTIFY of any old bucket, so a resize can
        delay the next IDENTIFY by up to 5 seconds but never lets one through early. A `wait`
        already in progress finishes under its old bucket's lock.
        """
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            msg = f"max_concurrency must be an int of at least 1, got {value!r}"
            raise ValueError(msg)
        latest = max((t for t in self._last if t is not None), default=None)
        self._locks = [asyncio.Lock() for _ in range(value)]
        self._last = [latest] * value

    async def wait(self, shard_id: int) -> None:
        """Return when `shard_id` may send IDENTIFY, and count that send."""
        async with self._locks[shard_id % self.max_concurrency]:
            last = self._last[shard_id % self.max_concurrency]
            if last is not None and (delay := last + IDENTIFY_INTERVAL - self.clock()) > 0:
                await self.sleep(delay)
            # Index again: `max_concurrency` may have changed during the sleep.
            self._last[shard_id % self.max_concurrency] = self.clock()


@dataclass
class ShardManager:
    """Runs one `Gateway` per shard. One fatal error in a shard stops the others."""

    api: RestApi
    transports: Callable[[], GatewayTransport]
    """Called once per shard. Each shard needs its own connection."""
    token: str
    intents: GatewayIntents | int
    _: KW_ONLY
    handlers: Sequence[EventHandler] = ()
    shard_count: int | None = None
    """`None` uses the count Discord recommends."""
    shard_ids: Sequence[int] | None = None
    """`None` runs every shard. Give a subset to split the shards across processes."""
    presence: UpdatePresence | None = None
    tracers: Sequence[Tracer] = ()
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
    jitter: Callable[[], float] = random.random
    clock: Callable[[], float] = time.monotonic
    shards: dict[int, Gateway] = field(default_factory=dict, init=False)
    _count: int | None = field(default=None, init=False)
    """Set by `run` once the shards are built. The count can come from Discord."""

    async def run(self) -> None:
        """Run every shard until `close`.

        Raises `RuntimeError` when the session start limit can't cover the shards, because
        spending it all resets the token.
        """
        info = await self.api.get_bot_gateway()
        count = self.shard_count or info.shards
        ids = list(range(count) if self.shard_ids is None else self.shard_ids)
        limit = info.session_start_limit
        if limit.remaining < len(ids):
            msg = (
                f"{len(ids)} shards need {len(ids)} session starts, but only {limit.remaining} "
                f"of {limit.total} remain. They reset in {limit.reset_after} ms."
            )
            raise RuntimeError(msg)
        url = gateway_url(info.url)
        limiter = IdentifyLimiter(limit.max_concurrency, sleep=self.sleep, clock=self.clock)
        self.shards = {
            shard_id: Gateway(
                self.transports(),
                self.token,
                self.intents,
                handlers=self.handlers,
                url=url,
                presence=self.presence,
                tracers=self.tracers,
                jitter=self.jitter,
                sleep=self.sleep,
                clock=self.clock,
                shard=(shard_id, count),
                identify_limiter=limiter,
            )
            for shard_id in ids
        }
        self._count = count
        async with asyncio.TaskGroup() as group:
            for gateway in self.shards.values():
                group.create_task(gateway.run())

    async def close(self) -> None:
        """Close every shard."""
        await asyncio.gather(*(gateway.close() for gateway in self.shards.values()))

    def shard_for(self, guild_id: str | int) -> Gateway:
        """Return the gateway that receives events for `guild_id`.

        Raises `RuntimeError` before `run` has built the shards, and `KeyError` if another
        process runs that shard.
        """
        if self._count is None:
            msg = "ShardManager.run() has not built the shards yet, so the shard count is unknown."
            raise RuntimeError(msg)
        return self.shards[shard_for_guild(guild_id, self._count)]


def shard_for_guild(guild_id: str | int, shard_count: int) -> int:
    """Return the shard that receives events for `guild_id`."""
    return (int(guild_id) >> 22) % shard_count
