"""Fetches the full model behind a partial, with an optional cache."""

from __future__ import annotations

import dataclasses
from contextvars import ContextVar
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, TypeVar

from dispyre.sentinel import MISSING

if TYPE_CHECKING:
    from collections.abc import MutableMapping

    from dispyre.discord.rest.client import RestApi
    from dispyre.partial import Partial, Resolution
    from dispyre.protocols import PartialResolver

F = TypeVar("F")

_EVENT_PREFIXES = ("GUILD_", "CHANNEL_", "THREAD_")


@dataclass
class Resolver:
    """Resolves partials through the REST API.

    The cache is off by default. `Resolver(api, cache={})` turns it on. Any
    `MutableMapping` works, so a caller who needs a size limit passes their own.

    `api` can be left out when the resolver goes into `Client(resolvers=[...])`, which binds
    it to the client's REST API.
    """

    api: RestApi | None = None
    cache: MutableMapping[tuple[Any, ...], Any] | None = None

    def can_resolve(self, partial: Partial[Any]) -> bool:
        """Return whether a REST route returns the full model of `partial`."""
        from dispyre.resolvers import RESOLVERS  # noqa: PLC0415

        return type(partial) in RESOLVERS

    def bind(self, api: RestApi) -> Resolver:
        """Return a copy that requests through `api`. The copy shares this resolver's cache."""
        return dataclasses.replace(self, api=api)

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

        known: dict[str, str] = {}
        for resolution in resolutions:
            for parent, field in resolution.from_partial.items():
                value = getattr(partial, field, MISSING)
                if value is not MISSING and value is not None:
                    known[parent] = str(value)
        for parent, value in parents.items():
            known.setdefault(parent, value)

        resolution = next((r for r in resolutions if set(r.parents) == set(known)), None)
        if resolution is None:
            accepted = [sorted(r.parents) for r in resolutions]
            allowed = {parent for r in resolutions for parent in r.parents}
            unexpected = sorted(set(parents) - allowed)
            msg = f"{type(partial).__name__} takes the parents {accepted}, got {sorted(known)}"
            if unexpected:
                msg += f"; unexpected keywords: {unexpected}"
            raise ValueError(msg)

        own_id = partial.require_id(resolution.own_field)
        parent_ids = {name: known[name] for name in resolution.parents}

        if self.cache is None:
            return await self._fetch(resolution, own_id, parent_ids)

        key = (resolution.full, *(parent_ids.values() if resolution.scoped else ()), own_id)
        entry = self.cache.get(key)
        if isinstance(entry, resolution.full):
            result = merge(entry, partial)
        else:
            result = await self._fetch(resolution, own_id, parent_ids)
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
        from dispyre.resolvers import RESOLVERS  # noqa: PLC0415

        payload_id = getattr(payload, "id", None)
        if payload_id is None or payload_id is MISSING:
            return
        if event == "GUILD_DELETE":
            self.cache.pop((Guild, str(payload_id)), None)
            return
        if event in {"CHANNEL_DELETE", "THREAD_DELETE"}:
            self.cache.pop((Channel, str(payload_id)), None)
            return

        for resolutions in RESOLVERS.values():
            for resolution in resolutions:
                if not resolution.scoped and isinstance(payload, resolution.full):
                    self.cache[(resolution.full, str(payload_id))] = payload
                    return

    async def _fetch(
        self,
        resolution: Resolution,
        own_id: str,
        parent_ids: dict[str, str],
    ) -> Any:  # noqa: ANN401
        """Request the route and decode the reply into the full model."""
        from dispyre.decode import decode  # noqa: PLC0415

        if self.api is None:
            msg = (
                "This Resolver has no api. Use Resolver(api) or put it in Client(resolvers=[...])."
            )
            raise RuntimeError(msg)
        data = await self.api.request(
            resolution.route, path={resolution.own: own_id, **parent_ids}, query={}
        )
        return decode(resolution.full, data)


@dataclass(frozen=True)
class ResolverChain:
    """Several resolvers behind one. The first that `can_resolve` a partial resolves it.

    `Client(resolvers=[...])` builds one. It is a `PartialResolver` itself, so it also works
    with `use` and `fetch(resolver=...)`.
    """

    resolvers: tuple[PartialResolver, ...] = ()

    def can_resolve(self, partial: Partial[Any]) -> bool:
        """Return whether any resolver in the chain handles `partial`."""
        return any(resolver.can_resolve(partial) for resolver in self.resolvers)

    def bind(self, api: RestApi) -> ResolverChain:
        """Return a chain whose resolvers all request through `api`."""
        return ResolverChain(tuple(resolver.bind(api) for resolver in self.resolvers))

    async def resolve(self, partial: Partial[F], **parents: str) -> F:
        """Resolve `partial` with the first resolver that can. Raises `TypeError` if none can."""
        for resolver in self.resolvers:
            if resolver.can_resolve(partial):
                return await resolver.resolve(partial, **parents)
        msg = f"No resolver can resolve {type(partial).__name__}"
        raise TypeError(msg)

    def feed(self, event: str, payload: object) -> None:
        """Pass the event to every resolver in the chain."""
        for resolver in self.resolvers:
            resolver.feed(event, payload)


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


_active: ContextVar[PartialResolver | None] = ContextVar("dispyre_resolver", default=None)


def use(resolver: PartialResolver) -> None:
    """Make `resolver` the one `fetch` uses when it is not given one."""
    _active.set(resolver)


def feed(event: str, payload: object) -> None:
    """Forward a gateway event to the active resolver. Does nothing when none is active."""
    resolver = _active.get()
    if resolver is not None:
        resolver.feed(event, payload)
