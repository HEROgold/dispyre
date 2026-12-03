"""The base of every generated `PartialX` model, and the record that maps one to its REST route."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Generic, TypeVar

from dispyre.sentinel import MISSING

if TYPE_CHECKING:
    from dispyre.discord.rest.route import Route
    from dispyre.protocols import PartialResolver

F = TypeVar("F")


class Partial(Generic[F]):
    """Base of the generated partial models. `F` is the full model."""

    def require_id(self, field: str = "id") -> str:
        """`field` may be a dotted path, such as `user.id`.

        Raises `ValueError` if any step is `MISSING` or `None`.
        """
        value: object = self
        for name in field.split("."):
            value = getattr(value, name, MISSING)
            if value is MISSING or value is None:
                msg = f"{type(self).__name__} has no {field}"
                raise ValueError(msg)
        return str(value)

    async def _fetch(self: Partial[F], resolver: PartialResolver | None, **parents: str) -> F:
        from dispyre.resolve import current  # noqa: PLC0415

        active = resolver or current()
        if active is None:
            msg = (
                "No resolver is active. Call dispyre.use(Resolver(api)) before creating "
                "the tasks that call fetch, or pass fetch(resolver=...)."
            )
            raise RuntimeError(msg)
        return await active.resolve(self, **parents)


@dataclass(frozen=True, slots=True)
class Resolution:
    """Where a partial's full model comes from."""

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
