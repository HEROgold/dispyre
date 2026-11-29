"""Build a minimal valid JSON payload for any model, so tests can answer any route."""

from __future__ import annotations

import dataclasses
import types
import typing
from enum import Enum
from typing import TYPE_CHECKING, Literal, get_args, get_origin, get_type_hints

from tests.conftest import Recorder

if TYPE_CHECKING:
    from collections.abc import Mapping

    from _typeshed import DataclassInstance

    from dispyre import Route
    from dispyre.jsontypes import Hint, JsonObject, JsonValue, PathParams, QueryParams, Response

_TIMESTAMP = "2020-01-01T00:00:00+00:00"


class Answering(Recorder):
    """A client that answers every route with a valid sample of the type it returns."""

    async def request(  # noqa: PLR0913
        self,
        route: Route,
        *,
        path: PathParams,
        query: QueryParams,
        body: JsonValue = None,
        files: Mapping[str, bytes] | None = None,
        reason: str | None = None,
    ) -> Response:
        """Record the request and answer with a sample of `route.response`."""
        await super().request(route, path=path, query=query, body=body, files=files, reason=reason)
        return None if route.response is None else sample(route.response)


def sample(hint: Hint) -> JsonValue:  # noqa: PLR0911, C901
    """Return JSON data that decodes into `hint`, with every required field filled in."""
    while hasattr(hint, "__supertype__"):
        hint = hint.__supertype__
    origin = get_origin(hint)
    if origin in (types.UnionType, typing.Union):
        options = [option for option in get_args(hint) if option is not type(None)]
        return None if len(options) < len(get_args(hint)) else sample(options[0])
    if origin is Literal:
        return get_args(hint)[0]
    if origin is list:
        return []
    if origin is dict:
        return {}
    if isinstance(hint, type):
        if dataclasses.is_dataclass(hint):
            return _model(hint)
        if issubclass(hint, Enum):
            return next(iter(hint)).value
        if hint is bool:
            return False
        if hint is int:
            return 0
        if hint is float:
            return 0.0
        if hint is str:
            return _TIMESTAMP if "ISO8601" in repr(hint) else "1"
    return None


def _model(cls: type[DataclassInstance]) -> JsonObject:
    hints = get_type_hints(cls)
    data: JsonObject = {}
    for field in dataclasses.fields(cls):
        required = (
            field.default is dataclasses.MISSING and field.default_factory is dataclasses.MISSING
        )
        if required:
            name = field.name.removesuffix("_") if field.name.endswith("_") else field.name
            data[field.metadata.get("key", name)] = sample(hints[field.name])
    return data
