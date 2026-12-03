"""The base of every generated `PartialX` model."""

from __future__ import annotations

from typing import TYPE_CHECKING, Generic, TypeVar

from dispyre.sentinel import MISSING

if TYPE_CHECKING:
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
        from dispyre.resolve import resolve  # noqa: PLC0415

        return await resolve(self, resolver, **parents)
