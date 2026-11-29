"""Shared test helpers."""

from __future__ import annotations

from typing import TYPE_CHECKING, TypedDict

import pytest

from dispyre.discord.rest import RestApi

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

    from dispyre.discord.rest import Route
    from dispyre.jsontypes import JsonValue, PathParams, QueryParams, QueryValue, Response


class Sent(TypedDict):
    """One request a `Recorder` received."""

    route: Route
    path: dict[str, str | int]
    query: dict[str, QueryValue]
    body: JsonValue
    reason: str | None


class Recorder(RestApi):
    """A client that records what it was asked to send and answers with canned data.

    `answers` maps a filled request path such as `/guilds/5` to its answer. Any other
    path gets `answer`.
    """

    def __init__(
        self, answer: JsonValue = None, answers: Mapping[str, JsonValue] | None = None
    ) -> None:
        self.answer = answer
        self.answers = dict(answers or {})
        self.sent: list[Sent] = []

    async def request(  # noqa: PLR0913
        self,
        route: Route,
        *,
        path: PathParams,
        query: QueryParams,
        body: JsonValue = None,
        files: Mapping[str, bytes] | None = None,  # noqa: ARG002
        reason: str | None = None,
    ) -> Response:
        self.sent.append(
            {
                "route": route,
                "path": dict(path),
                "query": dict(query),
                "body": body,
                "reason": reason,
            }
        )
        return self.answers.get(route.path.format(**path), self.answer)


@pytest.fixture(autouse=True)
def _reset_active_resolver() -> Iterator[None]:
    """Forget the resolver a test passed to `use`, so tests don't see each other's."""
    from dispyre.resolve import _active  # noqa: PLC0415

    token = _active.set(None)
    yield
    _active.reset(token)
