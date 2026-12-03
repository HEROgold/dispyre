"""Resolving partials: the resolver, its cache, `use` and `feed`."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, assert_type

import pytest

import dispyre
from dispyre.decode import from_dict
from dispyre.discord.resources import (
    Channel,
    Emoji,
    Guild,
    GuildMember,
    Message,
    PartialAttachment,
    PartialChannel,
    PartialEmoji,
    PartialGuild,
    PartialGuildMember,
    PartialIntegration,
    PartialMessage,
    PartialRole,
    Role,
    User,
)
from dispyre.discord.resources._types import Snowflake
from dispyre.discord.rest import routes
from dispyre.resolve import Resolver, merge
from dispyre.sentinel import MISSING
from tests.conftest import Recorder

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine

    from dispyre.jsontypes import JsonObject
    from dispyre.resolve import ResolverKey


def guild_json(guild_id: str = "1", name: str = "Old") -> JsonObject:
    return {
        "id": guild_id,
        "name": name,
        "icon": "abc",
        "splash": None,
        "discovery_splash": None,
        "owner_id": "9",
        "afk_channel_id": None,
        "afk_timeout": 300,
        "verification_level": 0,
        "default_message_notifications": 0,
        "explicit_content_filter": 0,
        "roles": [],
        "emojis": [],
        "features": [],
        "mfa_level": 0,
        "application_id": None,
        "system_channel_id": None,
        "system_channel_flags": 0,
        "rules_channel_id": None,
        "vanity_url_code": None,
        "description": "desc",
        "banner": None,
        "premium_tier": 0,
        "preferred_locale": "en-US",
        "public_updates_channel_id": None,
        "nsfw_level": 0,
        "premium_progress_bar_enabled": False,
        "safety_alerts_channel_id": None,
        "incidents_data": None,
    }


def channel_json(channel_id: str = "2") -> JsonObject:
    return {"id": channel_id, "type": 0, "name": "general"}


def user_json(user_id: str = "7") -> JsonObject:
    return {
        "id": user_id,
        "username": "u",
        "discriminator": "0",
        "global_name": None,
        "avatar": None,
    }


def role_json(role_id: str = "3") -> JsonObject:
    return {
        "id": role_id,
        "name": "mods",
        "color": 0,
        "colors": {"primary_color": 0, "secondary_color": None, "tertiary_color": None},
        "hoist": False,
        "position": 1,
        "permissions": "0",
        "managed": False,
        "mentionable": False,
        "flags": 0,
    }


def member_json(user_id: str = "7") -> JsonObject:
    return {
        "user": user_json(user_id),
        "roles": [],
        "joined_at": "2020-01-01T00:00:00+00:00",
        "deaf": False,
        "mute": False,
        "flags": 0,
    }


def message_json(message_id: str = "4", channel_id: str = "2") -> JsonObject:
    return {
        "id": message_id,
        "channel_id": channel_id,
        "author": user_json(),
        "content": "hi",
        "timestamp": "2020-01-01T00:00:00+00:00",
        "edited_timestamp": None,
        "tts": False,
        "mention_everyone": False,
        "mentions": [],
        "mention_roles": [],
        "attachments": [],
        "embeds": [],
        "pinned": False,
        "type": 0,
    }


def test_cache_off_fetches_every_time() -> None:
    api = Recorder(answer=guild_json())
    resolver = Resolver(api)
    for _ in range(3):
        guild = asyncio.run(resolver.resolve(PartialGuild(id=Snowflake("1"))))
        assert isinstance(guild, Guild)
    assert len(api.sent) == 3  # noqa: PLR2004
    assert api.sent[0]["route"] is routes.GET_GUILD
    assert api.sent[0]["path"] == {"guild_id": "1"}
    assert api.sent[0]["query"] == {}


def test_cache_on_hits_after_a_miss() -> None:
    api = Recorder(answer=guild_json())
    cache: dict[ResolverKey, object] = {}
    resolver = Resolver(api, cache=cache)
    first = asyncio.run(resolver.resolve(PartialGuild(id=Snowflake("1"))))
    second = asyncio.run(resolver.resolve(PartialGuild(id=Snowflake("1"))))
    assert len(api.sent) == 1
    assert first == second
    assert (Guild, "1") in cache


def test_merge_sets_given_fields_and_keeps_the_rest() -> None:
    api = Recorder(answer=guild_json())
    cache: dict[ResolverKey, object] = {}
    resolver = Resolver(api, cache=cache)
    held = asyncio.run(resolver.resolve(PartialGuild(id=Snowflake("1"))))
    assert held.icon == "abc"

    merged = asyncio.run(resolver.resolve(PartialGuild(id=Snowflake("1"), name="New", icon=None)))
    assert merged.name == "New"
    assert merged.icon is None
    assert merged.description == "desc"
    assert held.name == "Old"
    assert held.icon == "abc"
    assert cache[(Guild, "1")] is merged
    assert len(api.sent) == 1


def test_merge_function_leaves_the_entry_alone() -> None:
    api = Recorder(answer=guild_json())
    resolver = Resolver(api)
    guild = asyncio.run(resolver.resolve(PartialGuild(id=Snowflake("1"))))
    assert merge(guild, PartialGuild(name="X")).name == "X"
    assert guild.name == "Old"


def test_no_entry_fetches_without_merging() -> None:
    api = Recorder(answer=guild_json())
    cache: dict[ResolverKey, object] = {}
    resolver = Resolver(api, cache=cache)
    guild = asyncio.run(resolver.resolve(PartialGuild(id=Snowflake("1"), name="Ignored")))
    assert guild.name == "Old"
    assert len(api.sent) == 1


def test_feed_upserts_and_deletes() -> None:
    from dispyre.discord.events.gateway_events import GuildCreate  # noqa: PLC0415

    cache: dict[ResolverKey, object] = {}
    resolver = Resolver(Recorder(), cache=cache)
    created = from_dict(
        GuildCreate,
        {
            **guild_json(),
            "joined_at": "2020-01-01T00:00:00+00:00",
            "large": False,
            "member_count": 1,
            "voice_states": [],
            "members": [],
            "channels": [],
            "threads": [],
            "presences": [],
            "stage_instances": [],
            "guild_scheduled_events": [],
            "soundboard_sounds": [],
        },
    )
    resolver.feed("GUILD_CREATE", created)
    assert cache[(Guild, "1")] is created
    resolver.feed("GUILD_DELETE", created)
    assert (Guild, "1") not in cache

    channel = from_dict(Channel, channel_json())
    resolver.feed("CHANNEL_CREATE", channel)
    assert cache[(Channel, "2")] is channel
    resolver.feed("CHANNEL_DELETE", channel)
    assert (Channel, "2") not in cache


def test_feed_ignores_other_events_and_cache_off() -> None:
    channel = from_dict(Channel, channel_json())
    off = Resolver(Recorder())
    off.feed("CHANNEL_CREATE", channel)
    assert off.cache is None
    cache: dict[ResolverKey, object] = {}
    on = Resolver(Recorder(), cache=cache)
    on.feed("MESSAGE_CREATE", channel)
    on.feed("GUILD_MEMBER_ADD", from_dict(GuildMember, member_json()))
    assert cache == {}


def test_module_feed_uses_the_active_resolver() -> None:
    channel = from_dict(Channel, channel_json())
    dispyre.feed("CHANNEL_CREATE", channel)
    cache: dict[ResolverKey, object] = {}
    resolver = Resolver(Recorder(), cache=cache)
    dispyre.use(resolver)
    dispyre.feed("CHANNEL_CREATE", channel)
    assert (Channel, "2") in cache


def test_use_as_a_context_manager_restores_the_previous_resolver() -> None:
    outer = Recorder(answer=guild_json("1", "Outer"))
    inner = Recorder(answer=guild_json("1", "Inner"))
    partial = PartialGuild(id=Snowflake("1"))
    dispyre.use(Resolver(outer))
    with dispyre.use(Resolver(inner)):
        assert asyncio.run(partial.fetch()).name == "Inner"
    assert asyncio.run(partial.fetch()).name == "Outer"
    with dispyre.use(None), pytest.raises(RuntimeError, match="No resolver is active"):
        asyncio.run(partial.fetch())


def test_role_fetch_uses_the_guild_path() -> None:
    api = Recorder(answers={"/guilds/5/roles/3": role_json()})
    role = asyncio.run(
        PartialRole(id=Snowflake("3")).fetch(guild_id=Snowflake("5"), resolver=Resolver(api))
    )
    assert role.name == "mods"
    assert api.sent[0]["route"] is routes.GET_GUILD_ROLE
    assert api.sent[0]["path"] == {"role_id": "3", "guild_id": "5"}


def test_emoji_fetch_picks_the_route_by_parent() -> None:
    api = Recorder(answer={"id": "8", "name": "e"})
    resolver = Resolver(api)
    partial = PartialEmoji(id=Snowflake("8"))
    asyncio.run(partial.fetch(application_id=Snowflake("6"), resolver=resolver))
    asyncio.run(partial.fetch(guild_id=Snowflake("5"), resolver=resolver))
    assert api.sent[0]["route"] is routes.GET_APPLICATION_EMOJI
    assert api.sent[0]["path"] == {"emoji_id": "8", "application_id": "6"}
    assert api.sent[1]["route"] is routes.GET_GUILD_EMOJI
    assert api.sent[1]["path"] == {"emoji_id": "8", "guild_id": "5"}


def test_message_reads_its_channel_from_the_partial() -> None:
    api = Recorder(answer=message_json())
    partial = PartialMessage(id=Snowflake("4"), channel_id=Snowflake("2"))
    message = asyncio.run(partial.fetch(resolver=Resolver(api)))
    assert message.content == "hi"
    assert api.sent[0]["path"] == {"message_id": "4", "channel_id": "2"}


def test_member_cache_is_per_guild() -> None:
    api = Recorder(answer=member_json())
    cache: dict[ResolverKey, object] = {}
    resolver = Resolver(api, cache=cache)
    partial = PartialGuildMember(user=from_dict(User, user_json()))
    asyncio.run(partial.fetch(guild_id=Snowflake("1"), resolver=resolver))
    asyncio.run(partial.fetch(guild_id=Snowflake("2"), resolver=resolver))
    asyncio.run(partial.fetch(guild_id=Snowflake("2"), resolver=resolver))
    assert len(api.sent) == 2  # noqa: PLR2004
    assert api.sent[0]["path"] == {"user_id": "7", "guild_id": "1"}
    assert (GuildMember, "1", "7") in cache
    assert (GuildMember, "2", "7") in cache


def test_fetch_through_use_and_through_keyword() -> None:
    api = Recorder(answer=guild_json())
    partial = PartialGuild(id=Snowflake("1"))
    asyncio.run(partial.fetch(resolver=Resolver(api)))
    dispyre.use(Resolver(api))
    asyncio.run(partial.fetch())
    assert len(api.sent) == 2  # noqa: PLR2004


def test_fetch_types() -> None:
    api = Recorder(
        answers={
            "/guilds/1": guild_json(),
            "/guilds/5/roles/3": role_json(),
            "/channels/2": channel_json(),
        }
    )
    dispyre.use(Resolver(api))

    async def run() -> None:
        guild = await PartialGuild(id=Snowflake("1")).fetch()
        assert_type(guild, Guild)
        role = await PartialRole(id=Snowflake("3")).fetch(guild_id=Snowflake("5"))
        assert_type(role, Role)
        channel = await PartialChannel(id=Snowflake("2")).fetch()
        assert_type(channel, Channel)
        emoji = await PartialEmoji(id=Snowflake("8")).fetch(guild_id=Snowflake("5"))
        assert_type(emoji, Emoji)
        message = await PartialMessage(id=Snowflake("4"), channel_id=Snowflake("2")).fetch()
        assert_type(message, Message)

    api.answers["/guilds/5/emojis/8"] = {"id": "8", "name": "e"}
    api.answers["/channels/2/messages/4"] = message_json()
    asyncio.run(run())


def test_fetch_without_a_resolver_raises() -> None:
    with pytest.raises(RuntimeError, match=r"dispyre\.use"):
        asyncio.run(PartialGuild(id=Snowflake("1")).fetch())


def test_missing_id_message_names_the_field() -> None:
    assert PartialGuild(id=MISSING) is not None
    with pytest.raises(ValueError, match="id"):
        asyncio.run(Resolver(Recorder()).resolve(PartialGuild()))


@pytest.mark.parametrize(
    ("call", "error"),
    [
        pytest.param(lambda r: r.resolve(PartialGuild()), ValueError, id="missing_id"),
        pytest.param(lambda r: r.resolve(PartialIntegration()), TypeError, id="unmapped"),
        pytest.param(lambda r: r.resolve(PartialAttachment()), TypeError, id="unmapped_attachment"),
        pytest.param(
            lambda r: r.resolve(PartialRole(id=Snowflake("3")), channel_id="1"),
            ValueError,
            id="wrong_parent",
        ),
        pytest.param(
            lambda r: r.resolve(PartialRole(id=Snowflake("3"))), ValueError, id="no_parent"
        ),
    ],
)
def test_resolve_errors(
    call: Callable[[Resolver], Coroutine[object, object, object]], error: type[Exception]
) -> None:
    resolver = Resolver(Recorder(answer=guild_json()))
    with pytest.raises(error):
        asyncio.run(call(resolver))
