"""Resolves partials into full models and feeds gateway events to the resolvers.

`resolve` and `feed` are the entry points. `Partial.fetch` and `Client` both go through them.

Import cycle: the generated models subclass `Partial`, `Partial.fetch` calls `resolve` here,
and this module reads `resolvers.RESOLVERS`, which imports the generated models. The functions
below import `RESOLVERS`, the resource models and `decode` inside their bodies to break that
cycle, and so that `import dispyre` doesn't load every model table. This is deliberate and
works. A possible cleanup is to route the three `RESOLVERS` imports through one cached
`_table()` helper, so the cycle is broken in one place. Moving `fetch` off the models would
remove the cycle entirely, but it changes the public API, so it isn't planned.
"""

from __future__ import annotations

import dataclasses
from contextvars import ContextVar
from dataclasses import dataclass
from functools import cache
from typing import TYPE_CHECKING, TypeAlias, cast

from dispyre.sentinel import MISSING

if TYPE_CHECKING:
    from collections.abc import Mapping, MutableMapping, Sequence
    from contextvars import Token
    from typing import Self

    from _typeshed import DataclassInstance

    from dispyre.discord.rest.client import RestApi
    from dispyre.discord.rest.route import Route
    from dispyre.partial import F, Partial
    from dispyre.protocols import PartialResolver

ResolverKey: TypeAlias = tuple[type | str, ...]
"""A cache key: the full model class, the parent ids when the id repeats across parents, the id."""

_EVENT_PREFIXES = ("GUILD_", "CHANNEL_", "THREAD_")


@dataclass(frozen=True, slots=True)
class Resolution:
    """Where a partial's full model comes from. `resolvers.RESOLVERS` holds these."""

    full: type
    route: Route
    own: str
    """The route's last path parameter."""
    parents: tuple[str, ...]
    """The route's other path parameters, in path order."""
    from_partial: tuple[str, ...]
    """Parents the partial carries as a field of the same name, such as `channel_id`."""
    own_field: str
    """Dotted path, such as `user.id` for a member."""

    @property
    def scoped(self) -> bool:
        """The own id repeats across parents, so the cache key includes them."""
        return self.own_field != "id"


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
        """Parent ids the partial carries override `parents`.

        Raises `TypeError` if no route returns the full model, and `ValueError` if the own
        id is missing or no route accepts the parents.
        """
        resolution, parent_ids = _choose(partial, _resolutions_of(partial), parents)
        own_id = partial.require_id(resolution.own_field)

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


@dataclass(frozen=True)
class Binding:
    """What `use` returns. Leaving it as a `with` block restores the resolver before `use`."""

    token: Token[PartialResolver | None]

    def __enter__(self) -> Self:
        """Return this binding."""
        return self

    def __exit__(self, *_: object) -> None:
        """Restore the resolver that was active before `use`."""
        _active.reset(self.token)


_active: ContextVar[PartialResolver | None] = ContextVar("dispyre_resolver", default=None)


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


def use(resolver: PartialResolver | None) -> Binding:
    """Make `resolver` the one `partial.fetch()` uses, or none with `None`.

    Call it before creating the tasks, since each task copies the active resolver. Inside
    `with use(resolver):` it applies until the block ends.
    """
    return Binding(_active.set(resolver))


def current() -> PartialResolver | None:
    """Return the resolver `use` made active, or `None`."""
    return _active.get()


async def resolve(
    partial: Partial[F], resolver: PartialResolver | None = None, /, **parents: str
) -> F:
    """Resolve `partial` with `resolver`, or the active one when it is `None`.

    Raises `RuntimeError` if neither is set.
    """
    chosen = resolver or _active.get()
    if chosen is None:
        msg = (
            "No resolver is active. Call dispyre.use(Resolver(api)) before creating "
            "the tasks that call fetch, or pass fetch(resolver=...)."
        )
        raise RuntimeError(msg)
    return await chosen.resolve(partial, **parents)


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
    partial: Partial[F], resolution: Resolution, given: Mapping[str, str]
) -> dict[str, str]:
    """Parent ids for `resolution`: the caller's, overridden by those the partial carries."""
    known = dict(given)
    for parent in resolution.from_partial:
        value = getattr(partial, parent, MISSING)
        if value is not MISSING and value is not None:
            known[parent] = str(value)
    return known


def _choose(
    partial: Partial[F], resolutions: Sequence[Resolution], parents: Mapping[str, str]
) -> tuple[Resolution, dict[str, str]]:
    candidates = [(r, _known_parents(partial, r, parents)) for r in resolutions]
    for resolution, known in candidates:
        if set(known) == set(resolution.parents):
            return resolution, known

    accepted = [sorted(r.parents) for r in resolutions]
    allowed = {parent for r in resolutions for parent in r.parents}
    unexpected = sorted(set(parents) - allowed)
    got = sorted({parent for _, known in candidates for parent in known})
    msg = f"{type(partial).__name__} takes the parents {accepted}, got {got}"
    if unexpected:
        msg += f"; unexpected keywords: {unexpected}"
    raise ValueError(msg)


@cache
def _unscoped_models() -> tuple[type, ...]:
    """Full models whose own id alone keys the cache, so a gateway payload can be stored."""
    from dispyre.resolvers import RESOLVERS  # noqa: PLC0415

    return tuple(dict.fromkeys(r.full for rs in RESOLVERS.values() for r in rs if not r.scoped))
