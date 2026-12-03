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

    `cache` is off by default. Any `MutableMapping` works, so pass your own for a size limit.
    Leave `api` out inside `Client(resolvers=[...])`, which binds it.
    """

    api: RestApi | None = None
    cache: MutableMapping[ResolverKey, object] | None = None

    def can_resolve(self, partial: Partial[F]) -> bool:
        """Return whether a route returns the full model of `partial`."""
        from dispyre.resolvers import RESOLVERS  # noqa: PLC0415

        return type(partial) in RESOLVERS

    def bind(self, api: RestApi) -> Resolver:
        """Return a copy that requests through `api`. It shares this resolver's cache."""
        return dataclasses.replace(self, api=api)

    async def resolve(self, partial: Partial[F], **parents: str) -> F:
        """Parent ids come from the partial's fields first, then from `parents`.

        Raises `TypeError` if no route returns the full model, and `ValueError` if the own
        id is missing or no route accepts the parents.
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
        """Only `GUILD_*`, `CHANNEL_*` and `THREAD_*` events count.

        Delete events remove the entry. Others store the payload if it is a full model in
        `RESOLVERS`. `event` is needed because several events share one payload class.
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
    """The first resolver that `can_resolve` a partial resolves it. `Client` builds one."""

    resolvers: tuple[PartialResolver, ...] = ()

    def can_resolve(self, partial: Partial[F]) -> bool:
        """Return whether any resolver in the chain handles `partial`."""
        return any(resolver.can_resolve(partial) for resolver in self.resolvers)

    def bind(self, api: RestApi) -> ResolverChain:
        """Return a chain whose resolvers all request through `api`."""
        return ResolverChain(tuple(resolver.bind(api) for resolver in self.resolvers))

    async def resolve(self, partial: Partial[F], **parents: str) -> F:
        """Resolve with the first resolver that can. Raises `TypeError` if none can."""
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
    """Return a copy of `entry` with the fields `partial` sets. `entry` is not changed.

    `MISSING` keeps the cached value and `None` overwrites it. Nested models and lists
    replace the cached ones, with no deep merge.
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
    """Make `resolver` the one `partial.fetch()` uses. Call it before creating the tasks."""
    _active.set(resolver)


def feed(event: str, payload: object) -> None:
    """Forward a gateway event to the active resolver."""
    resolver = _active.get()
    if resolver is not None:
        resolver.feed(event, payload)


def _resolutions_of(partial: Partial[F]) -> Sequence[Resolution]:
    from dispyre.resolvers import RESOLVERS  # noqa: PLC0415

    resolutions = RESOLVERS.get(type(partial))
    if resolutions is None:
        msg = f"{type(partial).__name__} has no route that returns its full model"
        raise TypeError(msg)
    return resolutions


def _known_parents(
    partial: Partial[F], resolutions: Sequence[Resolution], parents: Mapping[str, str]
) -> dict[str, str]:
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
