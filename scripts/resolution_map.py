"""Join each generated partial to the REST route that returns its full model.

Shared by `generate_resolvers.py`, which writes `resolvers.py`, and `generate_resources.py`,
which emits a typed `fetch` on each mapped partial.

A GET operation maps to a model when the last segment of its docs path is a placeholder
`{X.id}` and the first model link in the endpoint's first paragraph names the model.
List, search and `/@me` routes end in a literal word, so they fail the first test.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from docgen import PATH_PARAM, Model, pascal

if TYPE_CHECKING:
    from collections.abc import Iterable

    from docgen import Item, Registry
    from generate_rest import Operation


@dataclass(frozen=True)
class Mapped:
    """One route that returns the full model behind a partial."""

    partial: str
    full: str
    op: Operation
    own: str
    parents: tuple[str, ...]
    from_partial: dict[str, str]
    own_field: str
    scoped: bool

    @property
    def keyword_parents(self) -> tuple[str, ...]:
        """Parents the caller passes to `fetch`: the ones the partial does not carry itself."""
        return tuple(p for p in self.parents if p not in self.from_partial)


def partial_fields(per_page: dict[str, list[Item]]) -> dict[str, dict[str, str]]:
    """Field annotations of every generated model, by class name and field name."""
    return {
        item.name: {f.name: f.annotation for f in item.fields}
        for items in per_page.values()
        for item in items
        if isinstance(item, Model)
    }


def docs_params(path: str) -> list[str]:
    """Parameter names in a docs path: `{guild.id}` gives `guild_id`."""
    return [
        f"{m.group(1)}_{m.group(2)}" if m.group(2) else m.group(1)
        for m in PATH_PARAM.finditer(path)
    ]


def returns_list(response: str) -> bool:
    """Whether any member of the response annotation is a `list[...]`."""
    return any(part.strip().startswith("list[") for part in response.split(" | "))


def map_operations(
    operations: Iterable[Operation],
    registry: Registry,
    fields: dict[str, dict[str, str]],
) -> tuple[dict[str, list[Mapped]], list[str], list[str]]:
    """Return `({partial: [routes]}, unmapped partial lines, skipped route lines)`.

    A route that ends in `{X.id}` for an entity `X` other than the returned model maps only
    when the returned model has a field typed `X` (`GuildMember.user` is a `User`). The
    object is then identified through that field. A route that returns a list is skipped.
    """
    found: dict[str, list[Mapped]] = {}
    skipped: list[str] = []
    for op in operations:
        if op.method != "GET" or op.docs is None or op.docs.deprecated:
            continue
        last = PATH_PARAM.fullmatch(op.docs.path.rsplit("/", 1)[-1])
        if not last or last.group(2) != "id":
            continue
        full = op.docs.model(registry)
        if full is None or full not in registry.partials:
            continue
        if returns_list(op.response):
            skipped.append(f"{op.const}: ends in {last.group(0)} but returns {op.response}")
            continue
        tokens = [
            m.group(0) for m in PATH_PARAM.finditer(op.docs.path) if m.group(2) not in {None, "id"}
        ]
        if tokens:
            skipped.append(f"{op.const}: path needs {', '.join(tokens)}, which is not an id")
            continue
        entity = pascal(last.group(1))
        if entity != full and not any(
            entity in re.findall(r"[A-Za-z_]\w*", annotation)
            for annotation in fields.get(full, {}).values()
        ):
            skipped.append(
                f"{op.const}: ends in {last.group(0)} but {full} has no field of type {entity}"
            )
            continue
        names = docs_params(op.docs.path)
        wire = [p.wire for p in op.path_params]
        if names != wire:
            msg = f"{op.const}: docs path parameters {names} differ from route parameters {wire}"
            raise ValueError(msg)
        partial = f"Partial{full}"
        parents = tuple(names[:-1])
        own_fields = fields.get(partial, {})
        found.setdefault(partial, []).append(
            Mapped(
                partial=partial,
                full=full,
                op=op,
                own=names[-1],
                parents=parents,
                from_partial={p: p for p in parents if p in own_fields},
                own_field="id" if entity == full else f"{last.group(1)}.id",
                scoped=entity != full,
            )
        )
    for routes in found.values():
        routes.sort(key=lambda m: m.op.const)
    unmapped = [
        f"Partial{full}: no GET endpoint for one object by its own id links it"
        for full in sorted(registry.partials)
        if f"Partial{full}" not in found
    ]
    return found, unmapped, skipped
