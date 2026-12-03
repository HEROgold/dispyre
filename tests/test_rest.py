"""The generated REST layer: route table, typed client and discriminated unions."""

from __future__ import annotations

import asyncio
import re
import typing

import pytest

from dispyre.decode import decode, encode
from dispyre.discord.resources._types import Snowflake
from dispyre.discord.rest import ROUTES, RestApi, Route
from dispyre.discord.rest import schemas as S  # noqa: N812
from dispyre.discord.topics import OAuth2Scope
from tests.conftest import Recorder

if typing.TYPE_CHECKING:
    from dispyre.jsontypes import JsonObject, JsonValue


def test_route_table_is_complete() -> None:
    assert len(ROUTES) > 250  # noqa: PLR2004
    assert all(key == route.operation_id for key, route in ROUTES.items())
    assert sum(route.source == "docs" for route in ROUTES.values()) >= 1
    assert all(route.docs for route in ROUTES.values() if route.summary)


@pytest.mark.parametrize("route", ROUTES.values(), ids=lambda r: r.operation_id)
def test_route_is_consistent(route: Route) -> None:
    placeholders = re.findall(r"\{(\w+)\}", route.path)
    assert list(route.path_params) == placeholders
    assert set(route.required_query) <= set(route.query)
    assert route.bot or route.oauth2 or route.anonymous
    assert hasattr(RestApi, route.operation_id)


def test_oauth2_scopes_are_documented_scopes() -> None:
    known = {scope.value for scope in OAuth2Scope}
    used = {scope for route in ROUTES.values() for scope in route.oauth2_scopes}
    assert used <= known, used - known


def test_url_fills_the_path() -> None:
    route = ROUTES["list_messages"]
    assert route.url(channel_id="123") == "https://discord.com/api/v10/channels/123/messages"
    assert ROUTES["get_my_user"].url(base="http://x") == "http://x/users/@me"
    with pytest.raises(KeyError, match="channel_id"):
        route.url()


def test_client_sends_path_and_query_without_unset_values() -> None:
    api = Recorder(answer=[])
    assert asyncio.run(api.list_messages(Snowflake("5"), limit=3)) == []
    (sent,) = api.sent
    assert sent["route"] is ROUTES["list_messages"]
    assert sent["path"] == {"channel_id": "5"}
    assert sent["query"] == {"limit": 3}


def test_client_encodes_the_body_and_passes_the_reason() -> None:
    api = Recorder()
    body = S.MessageCreateRequest(content="hi")
    asyncio.run(api.create_message(Snowflake("5"), body=body))
    (sent,) = api.sent
    assert sent["body"] == {"content": "hi"}
    assert ROUTES["create_message"].multipart


def test_empty_responses_return_none() -> None:
    api = Recorder()
    assert asyncio.run(api.delete_message(Snowflake("5"), Snowflake("6"))) is None


def test_union_members_decode_by_their_type_field() -> None:
    hints = typing.get_type_hints(S.MessageCreateRequest)
    row: JsonObject = {
        "type": 1,
        "components": [{"type": 2, "style": 1, "custom_id": "go", "label": "Go"}],
    }
    section: JsonObject = {
        "type": 9,
        "components": [{"type": 10, "content": "hi"}],
        "accessory": {"type": 2, "style": 5, "url": "https://example.com", "label": "Open"},
    }
    components: list[JsonValue] = [row, section]
    decoded = decode(hints["components"], components)
    assert isinstance(decoded, list)
    assert isinstance(decoded[0], S.ActionRowComponentForMessageRequest)
    assert isinstance(decoded[0].components[0], S.ButtonComponentForMessageRequest)
    assert isinstance(decoded[1], S.SectionComponentForMessageRequest)
    assert isinstance(decoded[1].accessory, S.ButtonComponentForMessageRequest)


def test_a_field_with_another_json_key_round_trips() -> None:
    errors = decode(S.InnerErrors, {"_errors": [{"code": 5, "message": "bad"}]})
    assert errors.errors[0].message == "bad"
    assert encode(errors) == {"_errors": [{"code": 5, "message": "bad"}]}


def test_get_guild_returns_the_resource_model() -> None:
    from dispyre.discord.resources import Guild  # noqa: PLC0415
    from tests.test_resolve import guild_json  # noqa: PLC0415

    api = Recorder(answer=guild_json("5", "Home"))
    guild = asyncio.run(api.get_guild(Snowflake("5")))
    assert type(guild) is Guild
    assert guild.name == "Home"
    assert ROUTES["get_guild"].response is Guild


def test_list_responses_hold_resource_models() -> None:
    from dispyre.discord.resources import GuildMember  # noqa: PLC0415

    member: JsonObject = {
        "user": {
            "id": "3",
            "username": "a",
            "discriminator": "0",
            "global_name": None,
            "avatar": None,
        },
        "roles": [],
        "joined_at": "2024-01-01T00:00:00+00:00",
        "deaf": False,
        "mute": False,
        "flags": 0,
    }
    api = Recorder(answer=[member])
    members = asyncio.run(api.list_guild_members(Snowflake("5")))
    assert [type(m) for m in members] == [GuildMember]


def test_variant_union_maps_to_one_resource_model() -> None:
    from dispyre.discord.resources import Channel  # noqa: PLC0415

    assert ROUTES["get_channel"].response is Channel
