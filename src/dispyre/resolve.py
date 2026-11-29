"""Fetches the full model behind a partial, with an optional cache."""

from __future__ import annotations

import dataclasses
from contextvars import ContextVar
from dataclasses import dataclass
from typing import TYPE_CHECKING, TypeAlias, cast

from dispyre.sentinel import MISSING

if TYPE_CHECKING:
    from collections.abc import Mapping, MutableMapping, Sequence

    from _typeshed import DataclassInstance

    from dispyre.discord.rest.client import RestApi
    from dispyre.partial import F, Partial, Resolution
    from dispyre.protocols import PartialResolver

ResolverKey: TypeAlias = tuple[type | str, ...]
"""A cache key: the full model class, the parent ids when the id repeats across parents, the id."""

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
    cache: MutableMapping[ResolverKey, object] | None = None

    def can_resolve(self, partial: Partial[F]) -> bool:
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
        resolutions = _resolutions_of(partial)
        known = _known_parents(partial, resolutions, parents)
        resolution = _choose(partial, resolutions, known, parents)
        own_id = partial.require_id(resolution.own_field)
        parent_ids = {name: known[name] for name in resolution.parents}

        if self.cache is None:
            return await self._fetch(resolution, own_id, parent_ids)
        return await self._through_cache(self.cache, partial, resolution, own_id, parent_ids)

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

    async def _through_cache(
        self,
        cache: MutableMapping[ResolverKey, object],
        partial: Partial[F],
        resolution: Resolution,
        own_id: str,
        parent_ids: Mapping[str, str],
    ) -> F:
        """Merge the partial into the cached model, or fetch and cache the full one."""
        scope = tuple(parent_ids.values()) if resolution.scoped else ()
        key = (resolution.full, *scope, own_id)
        entry = cache.get(key)
        if isinstance(entry, resolution.full):
            result = merge(cast("F", entry), partial)
        else:
            result = await self._fetch(resolution, own_id, parent_ids)
        cache[key] = result
        return result

    async def _fetch(self, resolution: Resolution, own_id: str, parent_ids: Mapping[str, str]) -> F:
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
        # `RESOLVERS` pairs each `Partial[Full]` class with `Full`, so this is an `F`.
        return cast("F", decode(resolution.full, data))


@dataclass(frozen=True)
class ResolverChain:
    """Several resolvers behind one. The first that `can_resolve` a partial resolves it.

    `Client(resolvers=[...])` builds one. It is a `PartialResolver` itself, so it also works
    with `use` and `fetch(resolver=...)`.
    """

    resolvers: tuple[PartialResolver, ...] = ()

    def can_resolve(self, partial: Partial[F]) -> bool:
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


def merge(entry: F, partial: Partial[F]) -> F:
    """Return a copy of `entry` with every field the partial sets.

    A field left `MISSING` keeps the cached value. A field set to `None` sets `None`.
    A nested model or list on the partial replaces the cached one wholesale, with no
    deeper merge. `entry` itself is not changed, so a model a caller already holds stays as it was.
    Raises `TypeError` when either side is not a dataclass.
    """
    if not (dataclasses.is_dataclass(entry) and dataclasses.is_dataclass(partial)):
        msg = f"Cannot merge {type(partial).__name__} into {type(entry).__name__}"
        raise TypeError(msg)
    changes = {
        field.name: value
        for field in dataclasses.fields(partial)
        if (value := getattr(partial, field.name)) is not MISSING
    }
    # `replace` returns the type it is given, and the check above made `entry` a dataclass.
    return cast("F", dataclasses.replace(cast("DataclassInstance", entry), **changes))


_active: ContextVar[PartialResolver | None] = ContextVar("dispyre_resolver", default=None)


def use(resolver: PartialResolver) -> None:
    """Make `resolver` the one `fetch` uses when it is not given one."""
    _active.set(resolver)


def feed(event: str, payload: object) -> None:
    """Forward a gateway event to the active resolver. Does nothing when none is active."""
    resolver = _active.get()
    if resolver is not None:
        resolver.feed(event, payload)


def _resolutions_of(partial: Partial[F]) -> Sequence[Resolution]:
    """Return the routes that can return the full model of `partial`."""
    from dispyre.resolvers import RESOLVERS  # noqa: PLC0415

    resolutions = RESOLVERS.get(type(partial))
    if resolutions is None:
        msg = f"{type(partial).__name__} has no route that returns its full model"
        raise TypeError(msg)
    return resolutions


def _known_parents(
    partial: Partial[F], resolutions: Sequence[Resolution], parents: Mapping[str, str]
) -> dict[str, str]:
    """Collect the parent ids: the partial's own fields first, then the keywords."""
    known: dict[str, str] = {}
    for resolution in resolutions:
        for parent, field in resolution.from_partial.items():
            value = getattr(partial, field, MISSING)
            if value is not MISSING and value is not None:
                known[parent] = str(value)
    for parent, value in parents.items():
        known.setdefault(parent, value)
    return known


def _choose(
    partial: Partial[F],
    resolutions: Sequence[Resolution],
    known: Mapping[str, str],
    parents: Mapping[str, str],
) -> Resolution:
    """Return the route whose parents are exactly the ones known, or raise `ValueError`."""
    for resolution in resolutions:
        if set(resolution.parents) == set(known):
            return resolution

    accepted = [sorted(r.parents) for r in resolutions]
    allowed = {parent for r in resolutions for parent in r.parents}
    unexpected = sorted(set(parents) - allowed)
    msg = f"{type(partial).__name__} takes the parents {accepted}, got {sorted(known)}"
    if unexpected:
        msg += f"; unexpected keywords: {unexpected}"
    raise ValueError(msg)
