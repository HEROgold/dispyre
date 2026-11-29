"""The `MISSING` sentinel for payload keys that are absent.

A field typed `T | None | Missing = MISSING` tells a key the API left out (`MISSING`)
from a key the API sent as JSON null (`None`).
"""

from enum import Enum
from typing import Final, Literal


class _Missing(Enum):
    """The type of `MISSING`. It is an enum so pydantic can build a schema for it."""

    MISSING = 0

    def __repr__(self) -> str:
        return "MISSING"

    def __bool__(self) -> bool:
        return False


MISSING: Final = _Missing.MISSING
Missing = Literal[_Missing.MISSING]
