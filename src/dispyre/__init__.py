"""Dispyre: a typed wrapper for Discord's API, with every optional part behind a Protocol."""

from dispyre.client import Client
from dispyre.discord.events.gateway import GatewayIntents
from dispyre.discord.rest.client import RestApi
from dispyre.discord.rest.route import Requester, Route
from dispyre.errors import ApiError, DecodeError, DiscordError, RateLimitedError
from dispyre.gateway import Gateway
from dispyre.protocols import (
    Cache,
    EventHandler,
    GatewayClosed,
    GatewayTransport,
    PartialResolver,
    RateLimiter,
)
from dispyre.resolve import Resolver, ResolverChain, feed, use
from dispyre.sentinel import MISSING, Missing

__version__ = "0.1.0"

__all__ = [
    "MISSING",
    "ApiError",
    "Cache",
    "Client",
    "DecodeError",
    "DiscordError",
    "EventHandler",
    "Gateway",
    "GatewayClosed",
    "GatewayIntents",
    "GatewayTransport",
    "Missing",
    "PartialResolver",
    "RateLimitedError",
    "RateLimiter",
    "Requester",
    "Resolver",
    "ResolverChain",
    "RestApi",
    "Route",
    "feed",
    "use",
]
