"""Types for the JSON that crosses the wire, so signatures can say what they carry.

```python
JsonValue = None | bool | int | float | str | list[JsonValue] | dict[str, JsonValue]
```
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import TypeAlias

__all__ = [
    "Hint",
    "JsonObject",
    "JsonValue",
    "PathParams",
    "QueryParams",
    "QueryValue",
    "Response",
]

JsonValue: TypeAlias = "bool | int | float | str | list[JsonValue] | dict[str, JsonValue] | None"
"""Anything `json.loads` can return, and anything `json.dumps` accepts."""

JsonObject: TypeAlias = "dict[str, JsonValue]"
"""A JSON object."""

Response: TypeAlias = "JsonValue | bytes"
"""What a `Requester` returns: the decoded JSON body, or the raw bytes of a non-JSON body."""

PathParams: TypeAlias = Mapping[str, str | int]
"""Values for the `{name}` placeholders of a route's path, such as `{"channel_id": "5"}`."""

QueryValue: TypeAlias = "str | int | float | bool | Sequence[str | int | float | bool | None]"
"""One query parameter. A sequence is sent as a repeated parameter."""

QueryParams: TypeAlias = Mapping[str, QueryValue]
"""Query parameters with the unset ones already removed."""

Hint: TypeAlias = object
"""A type annotation used as a value, such as `list[Guild]` or `Guild | None`.

Python has no static type for "any annotation" yet, so this is `object`.
"""
