"""`ApiError.from_response`, `RateLimitedError` and `DecodeError`."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import pytest

from dispyre import ApiError, DecodeError, DiscordError, RateLimitedError
from dispyre.decode import decode, from_dict
from dispyre.discord.resources import User
from dispyre.discord.topics import JSONErrorCodes

if TYPE_CHECKING:
    from dispyre.jsontypes import JsonObject


def test_reads_discords_error_object() -> None:
    body: JsonObject = {
        "code": 50035,
        "message": "Invalid Form Body",
        "errors": {
            "embeds": {"0": {"description": {"_errors": [{"code": "X", "message": "Too long"}]}}},
            "content": {"_errors": [{"code": "Y", "message": "Required"}]},
        },
    }
    error = ApiError.from_response(400, body)
    assert type(error) is ApiError
    assert error.status == 400  # noqa: PLR2004
    assert error.code is JSONErrorCodes(50035)
    assert error.message == "Invalid Form Body"
    assert error.field_errors() == {"embeds.0.description": ["Too long"], "content": ["Required"]}


def test_unknown_code_stays_an_int() -> None:
    error = ApiError.from_response(400, {"code": 999_999_999, "message": "new"})
    assert error.code == 999_999_999  # noqa: PLR2004
    assert not isinstance(error.code, JSONErrorCodes)


@pytest.mark.parametrize("body", [b"<html>bad gateway</html>", "plain text", None])
def test_body_that_isnt_an_error_object(body: bytes | str | None) -> None:
    error = ApiError.from_response(502, body)
    assert error.status == 502  # noqa: PLR2004
    assert error.code == 0
    assert error.field_errors() == {}
    if body:
        assert "bad gateway" in error.message or error.message == "plain text"


def test_429_is_rate_limited() -> None:
    body: JsonObject = {
        "message": "You are being rate limited.",
        "retry_after": 1.5,
        "global": True,
    }
    error = ApiError.from_response(429, body)
    assert isinstance(error, RateLimitedError)
    assert error.retry_after == 1.5  # noqa: PLR2004
    assert error.is_global
    assert isinstance(error, DiscordError)


@dataclass(kw_only=True)
class Inner:
    size: int


@dataclass(kw_only=True)
class Outer:
    name: str
    inner: Inner


def test_missing_required_key_raises_decode_error() -> None:
    with pytest.raises(DecodeError) as caught:
        from_dict(Outer, {"inner": {"size": 1}})
    assert caught.value.model is Outer


def test_decode_error_names_the_innermost_model() -> None:
    with pytest.raises(DecodeError) as caught:
        decode(Outer, {"name": "x", "inner": {}})
    assert caught.value.model is Inner
    assert caught.value.data == {}


def test_generated_model_missing_its_id() -> None:
    with pytest.raises(DecodeError) as caught:
        decode(User, {"username": "bot"})
    assert caught.value.model is User
