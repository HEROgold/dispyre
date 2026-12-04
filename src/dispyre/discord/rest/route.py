"""What the generated `routes.py` and `client.py` build on. Written by hand."""

from __future__ import annotations

from abc import abstractmethod
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, Protocol, runtime_checkable
from urllib.parse import quote

if TYPE_CHECKING:
    from collections.abc import Mapping

    from dispyre.jsontypes import Hint, JsonValue, PathParams, QueryParams, QueryValue, Response

API_VERSION = 10
"""The Discord API version for REST and the gateway. Change it here only."""
BASE_URL = f"https://discord.com/api/v{API_VERSION}"


@dataclass(frozen=True, slots=True)
class Route:
    """One REST endpoint."""

    operation_id: str
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"]
    path: str
    """Template with `{name}` placeholders."""
    path_params: tuple[str, ...] = ()
    query: tuple[str, ...] = ()
    required_query: tuple[str, ...] = ()
    body: Hint = None
    body_required: bool = False
    multipart: bool = False
    """Also accepts `multipart/form-data`."""
    form: bool = False
    """Takes `application/x-www-form-urlencoded` instead of JSON."""
    response: Hint = None
    """`None` for an empty response."""
    summary: str = ""
    docs: str = ""
    bot: bool = False
    oauth2_scopes: tuple[str, ...] = ()
    oauth2: bool = False
    """A bearer token may call it, with any of `oauth2_scopes` if listed."""
    anonymous: bool = False
    audit_log_reason: bool = False
    """Reads the `X-Audit-Log-Reason` header."""
    deprecated: bool = False
    source: Literal["openapi", "docs"] = "openapi"
    """`docs` means the route is only in the docs' markdown."""

    def url(self, *, base: str = BASE_URL, **params: object) -> str:
        """Fill the path template. Raises `KeyError` naming a missing path parameter."""
        missing = [name for name in self.path_params if name not in params]
        if missing:
            msg = f"{self.operation_id} needs path parameters {missing}"
            raise KeyError(msg)
        values = {name: quote(str(params[name]), safe="@") for name in self.path_params}
        return base + self.path.format(**values)


@runtime_checkable
class Requester(Protocol):
    """A `RestApi` subclass that implements `request` is a `Requester` too."""

    @abstractmethod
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
        """`query` has unset values removed. `body` is ready for `json.dumps`.

        With `files`, send `multipart/form-data` with the body in a `payload_json` part.
        Send `reason` as the `X-Audit-Log-Reason` header. For an error status, raise
        `dispyre.ApiError.from_response(status, body)`.
        """


def compact(values: Mapping[str, QueryValue | None]) -> dict[str, QueryValue]:
    """Drop `None`, so unset optional query parameters aren't sent."""
    return {key: value for key, value in values.items() if value is not None}
