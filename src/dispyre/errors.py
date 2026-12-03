"""The errors dispyre raises, and `ApiError` for your `Requester` to raise."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from dispyre.discord.topics import JSONErrorCodes
    from dispyre.jsontypes import JsonObject, JsonValue, Response

__all__ = ["ApiError", "DecodeError", "DiscordError", "RateLimitedError"]

_TOO_MANY_REQUESTS = 429


class DiscordError(Exception):
    """Base of every error dispyre defines."""


class ApiError(DiscordError):
    """Discord answered with an error status.

    `code` is a `JSONErrorCodes` member when dispyre knows the code. `errors` is Discord's
    nested field error tree, empty when the body had none.
    """

    def __init__(
        self,
        status: int,
        code: JSONErrorCodes | int,
        message: str,
        errors: JsonObject | None = None,
    ) -> None:
        """Store the answer's parts."""
        super().__init__(f"{status} (code {int(code)}): {message}")
        self.status = status
        self.code = code
        self.message = message
        self.errors: JsonObject = errors or {}

    def field_errors(self) -> dict[str, list[str]]:
        """Messages per field path, such as `{"embeds.0.description": ["Must be 4096 ..."]}`."""
        found: dict[str, list[str]] = {}
        _walk(self.errors, (), found)
        return found

    @classmethod
    def from_response(cls, status: int, body: Response) -> ApiError:
        """Build the error from an error answer's status and decoded body.

        A 429 gives a `RateLimitedError`. A body that isn't Discord's error object (an HTML
        page from a proxy, for example) keeps the status, with the body as the message.
        """
        if not isinstance(body, Mapping):
            text = body.decode(errors="replace") if isinstance(body, bytes) else str(body or "")
            return cls(status, 0, text)
        message = str(body.get("message", ""))
        code = _code(body.get("code", 0))
        if status == _TOO_MANY_REQUESTS:
            retry_after = body.get("retry_after", 0)
            return RateLimitedError(
                status,
                code,
                message,
                retry_after=float(retry_after) if isinstance(retry_after, int | float) else 0.0,
                is_global=body.get("global") is True,
            )
        errors = body.get("errors")
        return cls(status, code, message, errors if isinstance(errors, dict) else None)


class RateLimitedError(ApiError):
    """A 429 answer. `retry_after` is in seconds."""

    def __init__(
        self,
        status: int,
        code: JSONErrorCodes | int,
        message: str,
        *,
        retry_after: float,
        is_global: bool,
    ) -> None:
        """Store the answer's parts."""
        super().__init__(status, code, message)
        self.retry_after = retry_after
        self.is_global = is_global


class DecodeError(DiscordError):
    """A payload doesn't fit its model. Raised from the innermost model that failed."""

    def __init__(self, model: type, data: object) -> None:
        """Store the model and the payload it rejected."""
        super().__init__(f"Cannot decode {model.__name__} from {data!r:.200}")
        self.model = model
        self.data = data


def _code(value: JsonValue) -> JSONErrorCodes | int:
    from dispyre.discord.topics import JSONErrorCodes  # noqa: PLC0415

    if not isinstance(value, int):
        return 0
    return JSONErrorCodes(value) if value in JSONErrorCodes._value2member_map_ else value


def _walk(node: JsonValue, path: tuple[str, ...], found: dict[str, list[str]]) -> None:
    if not isinstance(node, dict):
        return
    for key, child in node.items():
        if key == "_errors" and isinstance(child, list):
            messages = [str(e.get("message", "")) for e in child if isinstance(e, dict)]
            found.setdefault(".".join(path), []).extend(messages)
        else:
            _walk(child, (*path, key), found)
