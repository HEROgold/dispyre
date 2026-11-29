"""Fetches the full model behind a partial, with an optional cache."""

from __future__ import annotations

import dataclasses
from contextvars import ContextVar
from dataclasses import dataclass
from functools import cache
from typing import TYPE_CHECKING, Any, TypeVar

from dispyre.sentinel import MISSING

if TYPE_CHECKING:
    from collections.abc import MutableMapping

    from dispyre.discord.rest.client import RestApi
    from dispyre.partial import Partial, Resolution

F = TypeVar("F")

_EVENT_PREFIXES = ("GUILD_", "CHANNEL_", "THREAD_")


@dataclass
class Resolver:
    """Resolves partials through the REST API.

    The cache is off by default. `Resolver(api, cache={})` turns it on. Any
    `MutableMapping` works, so a caller who needs a size limit passes their own.
    """

    api: RestApi
    cache: MutableMapping[tuple[Any, ...], Any] | None = None

    async def resolve(self, partial: Partial[F], **parents: str) -> F:
        """Return the full model for `partial`.

        The partial's own fields fill the parent ids first, and `parents` fills the rest.
        Raises `TypeError` for a partial with no route and `ValueError` for a missing id
        or a parent set no route accepts.
        """
        from dispyre.resolvers import RESOLVERS  # noqa: PLC0415

        resolutions = RESOLVERS.get(type(partial))
        if resolutions is None:
            msg = f"{type(partial).__name__} has no route that returns its full model"
            raise TypeError(msg)

        candidates = [(r, _known_parents(partial, r, parents)) for r in resolutions]
        match = next(((r, known) for r, known in candidates if set(known) == set(r.parents)), None)
        if match is None:
            accepted = [sorted(r.parents) for r in resolutions]
            allowed = {parent for r in resolutions for parent in r.parents}
            unexpected = sorted(set(parents) - allowed)
            got = sorted({parent for _, known in candidates for parent in known})
            msg = f"{type(partial).__name__} takes the parents {accepted}, got {got}"
            if unexpected:
                msg += f"; unexpected keywords: {unexpected}"
            raise ValueError(msg)

        resolution, parent_ids = match
        own_id = partial.require_id(resolution.own_field)

        if self.cache is None:
            return await self._request(resolution, own_id, parent_ids)

        key = (resolution.full, *(parent_ids.values() if resolution.scoped else ()), own_id)
        entry = self.cache.get(key)
        if isinstance(entry, resolution.full):
            result = merge(entry, partial)
        else:
            result = await self._request(resolution, own_id, parent_ids)
        self.cache[key] = result
        return result

    def feed(self, event: str, payload: object) -> None:
        """Update the cache from a gateway event.

        Does nothing when the cache is off. Only `GUILD_`, `CHANNEL_` and `THREAD_`
        events count. The delete events remove the entry. Any other event stores the
        payload when it is a full model that RESOLVERS maps to, such as `Guild` or `Channel`.
        The event name is needed because several events carry the same payload class.
        """
        if self.cache is None or not event.startswith(_EVENT_PREFIXES):
            return

        from dispyre.discord.resources import Channel, Guild  # noqa: PLC0415

        payload_id = getattr(payload, "id", None)
        if payload_id is None or payload_id is MISSING:
            return
        deleted = {"GUILD_DELETE": Guild, "CHANNEL_DELETE": Channel, "THREAD_DELETE": Channel}
        if event in deleted:
            self.cache.pop((deleted[event], str(payload_id)), None)
            return

        full = next((m for m in _unscoped_models() if isinstance(payload, m)), None)
        if full is not None:
            self.cache[(full, str(payload_id))] = payload

    async def _request(
        self,
        resolution: Resolution,
        own_id: str,
        parent_ids: dict[str, str],
    ) -> Any:  # noqa: ANN401
        """Request the route and decode the reply into the full model."""
        from dispyre.decode import from_dict  # noqa: PLC0415

        data = await self.api.request(
            resolution.route, path={resolution.own: own_id, **parent_ids}, query={}
        )
        return from_dict(resolution.full, data)


def merge(entry: Any, partial: Any) -> Any:  # noqa: ANN401
    """Return a copy of `entry` with every field the partial sets.

    A field left `MISSING` keeps the cached value. A field set to `None` sets `None`.
    A nested model or list on the partial replaces the cached one wholesale, with no
    deeper merge. `entry` itself is not changed, so a model a caller already holds stays as it was.
    """
    changes = {
        field.name: value
        for field in dataclasses.fields(partial)
        if (value := getattr(partial, field.name)) is not MISSING
    }
    return dataclasses.replace(entry, **changes)


_active: ContextVar[Resolver | None] = ContextVar("dispyre_resolver", default=None)


def use(resolver: Resolver) -> None:
    """Make `resolver` the one `fetch` uses when it is not given one."""
    _active.set(resolver)


def current() -> Resolver | None:
    """Return the resolver `use` made active, or `None`."""
    return _active.get()


def feed(event: str, payload: object) -> None:
    """Forward a gateway event to the active resolver. Does nothing when none is active."""
    resolver = _active.get()
    if resolver is not None:
        resolver.feed(event, payload)


def _known_parents(
    partial: Partial[Any], resolution: Resolution, given: dict[str, str]
) -> dict[str, str]:
    """Parent ids for `resolution`: the caller's, overridden by those the partial carries."""
    known = dict(given)
    for parent in resolution.from_partial:
        value = getattr(partial, parent, MISSING)
        if value is not MISSING and value is not None:
            known[parent] = str(value)
    return known


@cache
def _unscoped_models() -> tuple[type, ...]:
    """Full models whose own id alone keys the cache, so a gateway payload can be stored."""
    from dispyre.resolvers import RESOLVERS  # noqa: PLC0415

    return tuple(dict.fromkeys(r.full for rs in RESOLVERS.values() for r in rs if not r.scoped))
