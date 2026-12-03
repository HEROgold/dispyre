"""Build `@model` dataclasses from JSON payloads, and encode them back.

- Keys the class doesn't declare are ignored, so new API fields don't break decoding.
- A field named after a Python keyword (`global_`) reads the key without the `_`.
- An `int` field accepts a numeric string, because the API sends snowflakes as strings.
- An enum field keeps the raw value when the enum doesn't know it.
- In a union of models, a `Literal` field (a discriminator such as a component's `type`)
  picks the member. Otherwise the first model whose required fields are all present wins.
- `field(metadata={"key": "_errors"})` overrides the JSON key.
- A payload that can't build its model raises `DecodeError`.
"""

from __future__ import annotations

import dataclasses
import keyword
import types
import typing
from collections.abc import Mapping
from enum import Enum, Flag
from functools import cache
from typing import TYPE_CHECKING, Literal, TypeVar, get_args, get_origin, get_type_hints, overload

from dispyre.errors import DecodeError
from dispyre.sentinel import MISSING

if TYPE_CHECKING:
    from typing import Any

    from _typeshed import DataclassInstance

    from dispyre.jsontypes import Hint, JsonObject, JsonValue, Response

T = TypeVar("T")


def from_dict(cls: type[T], data: Mapping[str, JsonValue]) -> T:
    """Decode `data` into `cls`. Undeclared keys are ignored.

    Raises `DecodeError` when a required key is missing or pydantic rejects a value.
    """
    kwargs = {
        name: decode(hint, data[key]) for name, (key, hint) in _fields(cls).items() if key in data
    }
    try:
        return cls(**kwargs)
    except (TypeError, ValueError) as error:  # missing argument, or pydantic's ValidationError
        raise DecodeError(cls, data) from error


@overload
def decode(hint: type[T], value: Response) -> T: ...
@overload
def decode(hint: Hint, value: Response) -> Any: ...  # noqa: ANN401 - see the docstring
def decode(hint: Hint, value: Response) -> object:
    """Return `Any` for a union or generic, until PEP 747 `TypeForm` exists.

    The generated REST methods return `decode(A | B, data)` and rely on that.
    """
    hint = _unwrap_newtype(hint)
    if value is None:
        return value
    origin = get_origin(hint)
    if origin in (types.UnionType, typing.Union):
        return _decode_union(get_args(hint), value)
    if origin is list and isinstance(value, list):
        (item,) = get_args(hint) or (object,)
        return [decode(item, element) for element in value]
    if origin is dict and isinstance(value, Mapping):
        key_hint, value_hint = get_args(hint) or (object, object)
        return {decode(key_hint, k): decode(value_hint, v) for k, v in value.items()}
    if isinstance(hint, type):
        return _decode_class(hint, value)
    return value


def encode(value: object) -> JsonValue:
    """Drop optional fields left at `None`. A required `None` stays as an explicit null."""
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        keys = _fields(type(value))
        result: JsonObject = {}
        for f in dataclasses.fields(value):
            item = getattr(value, f.name)
            if (item is None and f.default is None) or item is MISSING:
                continue
            result[keys[f.name][0]] = encode(item)
        return result
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Mapping):
        return {key: encode(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [encode(item) for item in value]
    if value is None or isinstance(value, bool | int | float | str):
        return value
    msg = f"Cannot encode a {type(value).__name__}"
    raise TypeError(msg)


def _decode_class(hint: type, value: Response) -> object:
    if dataclasses.is_dataclass(hint) and isinstance(value, Mapping):
        return from_dict(hint, value)
    if issubclass(hint, Flag) and isinstance(value, int):
        return hint(value)  # IntFlag keeps unknown bits
    if issubclass(hint, Enum):
        return hint(value) if value in _enum_values(hint) else value
    if hint is int and isinstance(value, str) and value.lstrip("-").isdigit():
        return int(value)
    if hint is float and isinstance(value, int) and not isinstance(value, bool):
        return float(value)
    return value


def _decode_union(options: tuple[Hint, ...], value: Response) -> object:
    options = tuple(
        _unwrap_newtype(option)
        for option in options
        if option is not type(None) and not _is_missing(option)
    )
    if len(options) == 1:
        return decode(options[0], value)
    if isinstance(value, Mapping):
        return _decode_model_union(options, value)
    if isinstance(value, list):
        lists = [option for option in options if get_origin(option) is list]
        return decode(lists[0], value) if lists else value
    for option in options:
        if isinstance(option, type) and issubclass(option, Enum) and value in _enum_values(option):
            return option(value)
    return value


def _decode_model_union(options: tuple[Hint, ...], value: Mapping[str, JsonValue]) -> object:
    models = [
        option
        for option in options
        if isinstance(option, type) and dataclasses.is_dataclass(option)
    ]
    tagged = [option for option in models if _tag_matches(option, value)]
    for group in (tagged, models):
        for option in group:
            if _required_keys(option) <= value.keys():
                return from_dict(option, value)
    chosen = tagged or models
    return from_dict(chosen[0], value) if chosen else value


def _is_missing(option: Hint) -> bool:
    return get_origin(option) is Literal and get_args(option) == (MISSING,)


def _unwrap_newtype(hint: Hint) -> Hint:
    while hasattr(hint, "__supertype__"):
        hint = hint.__supertype__
    return hint


@cache
def _fields(cls: type[DataclassInstance]) -> dict[str, tuple[str, Hint]]:
    hints = get_type_hints(cls)
    result: dict[str, tuple[str, Hint]] = {}
    for f in dataclasses.fields(cls):
        key = f.name[:-1] if f.name.endswith("_") and keyword.iskeyword(f.name[:-1]) else f.name
        result[f.name] = (f.metadata.get("key", key), hints[f.name])
    return result


@cache
def _tags(cls: type[DataclassInstance]) -> dict[str, frozenset[object]]:
    return {
        key: frozenset(get_args(hint))
        for key, hint in _fields(cls).values()
        if get_origin(hint) is Literal
    }


def _tag_matches(cls: type[DataclassInstance], value: Mapping[str, JsonValue]) -> bool:
    tags = _tags(cls)
    return bool(tags) and all(
        key in value and value[key] in allowed for key, allowed in tags.items()
    )


@cache
def _required_keys(cls: type[DataclassInstance]) -> frozenset[str]:
    keys = _fields(cls)
    return frozenset(
        keys[f.name][0]
        for f in dataclasses.fields(cls)
        if f.default is dataclasses.MISSING and f.default_factory is dataclasses.MISSING
    )


@cache
def _enum_values(cls: type[Enum]) -> frozenset[object]:
    return frozenset(member.value for member in cls)
