"""Shared test helpers."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from dispyre.discord.rest import RestApi

if TYPE_CHECKING:
    from collections.abc import Mapping

    from dispyre.discord.rest import Route


class Recorder(RestApi):
    """A client that records what it was asked to send and answers with canned data.

    `answers` maps a filled request path such as `/guilds/5` to its answer. Any other
    path gets `answer`.
    """

    def __init__(self, answer: object = None, answers: Mapping[str, object] | None = None) -> None:
        self.answer = answer
        self.answers = dict(answers or {})
        self.sent: list[dict[str, Any]] = []

    async def request(  # noqa: PLR0913
        self,
        route: Route,
        *,
        path: Mapping[str, Any],
        query: Mapping[str, Any],
        body: object = None,
        files: Mapping[str, bytes] | None = None,  # noqa: ARG002
        reason: str | None = None,
    ) -> object:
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
