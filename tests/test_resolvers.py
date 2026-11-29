"""The generated map from partials to the routes that return their full models."""

import dataclasses
import inspect
from typing import Any

import pytest

from dispyre.decode import from_dict
from dispyre.discord.resources import (
    PartialApplication,
    PartialAttachment,
    PartialAttachmentRequest,
    PartialChannel,
    PartialEmoji,
    PartialGuild,
    PartialGuildMember,
    PartialIntegration,
    PartialMessage,
    PartialOverwrite,
    PartialRole,
    PartialUser,
)
from dispyre.discord.resources._types import Snowflake
from dispyre.discord.rest import routes
from dispyre.partial import Partial
from dispyre.resolvers import RESOLVERS
from dispyre.sentinel import MISSING


class _Holder(Partial[object]):
    """A bare partial with a nested object, to read a dotted id path."""

    user: Any = None


def test_require_id_reads_a_dotted_path() -> None:
    holder = _Holder()
    holder.user = type("U", (), {"id": 5})()
    assert holder.require_id("user.id") == "5"


@pytest.mark.parametrize(
    ("partial", "mapped"),
    [
        (PartialGuild, [routes.GET_GUILD]),
        (PartialChannel, [routes.GET_CHANNEL]),
        (PartialUser, [routes.GET_USER]),
        (PartialMessage, [routes.GET_MESSAGE]),
        (PartialRole, [routes.GET_GUILD_ROLE]),
        (PartialGuildMember, [routes.GET_GUILD_MEMBER]),
        (PartialEmoji, [routes.GET_APPLICATION_EMOJI, routes.GET_GUILD_EMOJI]),
    ],
)
def test_resolution_routes(partial: type, mapped: list[object]) -> None:
    resolutions = RESOLVERS[partial]
    assert [r.route for r in resolutions] == mapped
    assert partial.__mro__[1].__name__ == "Partial"
    for r in resolutions:
        assert r.own == r.route.path_params[-1]
        assert r.parents == r.route.path_params[:-1]


@pytest.mark.parametrize(
    "partial",
    [
        PartialIntegration,
        PartialApplication,
        PartialAttachment,
        PartialAttachmentRequest,
        PartialOverwrite,
    ],
)
def test_unmapped_partials(partial: type) -> None:
    assert partial not in RESOLVERS


def test_list_and_token_routes_are_skipped() -> None:
    mapped = {r.route for resolutions in RESOLVERS.values() for r in resolutions}
    assert routes.LIST_MESSAGE_REACTIONS_BY_EMOJI not in mapped
    assert routes.GET_WEBHOOK_MESSAGE not in mapped
    (user,) = RESOLVERS[PartialUser]
    assert user.own_field == "id"
    assert not user.scoped


def test_member_is_identified_through_its_user() -> None:
    (member,) = RESOLVERS[PartialGuildMember]
    assert member.own == "user_id"
    assert member.parents == ("guild_id",)
    assert member.own_field == "user.id"
    assert member.scoped


def test_message_reads_its_channel_from_the_partial() -> None:
    (message,) = RESOLVERS[PartialMessage]
    assert message.parents == ("channel_id",)
    assert message.from_partial == {"channel_id": "channel_id"}
    assert message.own_field == "id"


def test_member_without_user_has_no_id() -> None:
    with pytest.raises(ValueError, match=r"PartialGuildMember has no user\.id"):
        PartialGuildMember().require_id("user.id")
    with pytest.raises(ValueError, match=r"PartialGuildMember has no user\.id"):
        PartialGuildMember(user=None).require_id("user.id")


def test_typed_fetch_has_keyword_only_parent() -> None:
    parameters = inspect.signature(PartialRole.fetch).parameters
    assert parameters["guild_id"].kind is inspect.Parameter.KEYWORD_ONLY
    assert parameters["resolver"].default is None
    assert "guild_id" not in inspect.signature(PartialMessage.fetch).parameters


@pytest.mark.parametrize("partial", [PartialGuild, PartialChannel, PartialUser])
def test_partial_defaults_to_missing(
    partial: type[PartialGuild | PartialChannel | PartialUser],
) -> None:
    assert issubclass(partial, Partial)
    fields = dataclasses.fields(partial)
    assert fields
    assert all(f.default is MISSING for f in fields)
    instance = partial()
    assert all(getattr(instance, f.name) is MISSING for f in fields)


def test_require_id_returns_the_id() -> None:
    assert PartialGuild(id=Snowflake("1")).require_id() == "1"


@pytest.mark.parametrize("partial", [PartialGuild(), PartialGuild(id=None)])
def test_require_id_rejects_missing_or_null(partial: PartialGuild) -> None:
    with pytest.raises(ValueError, match="PartialGuild has no id"):
        partial.require_id()


def test_from_dict_leaves_unset_fields_missing() -> None:
    guild = from_dict(PartialGuild, {"id": "1"})
    assert guild.id == "1"
    assert guild.name is MISSING
    assert guild.icon is MISSING
