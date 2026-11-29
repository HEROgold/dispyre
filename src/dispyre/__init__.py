"""Dispyre: a typed wrapper for Discord's API, with every optional part behind a Protocol."""

from dispyre.discord.rest.client import RestApi
from dispyre.discord.rest.route import Requester, Route
from dispyre.protocols import (
    Cache,
    EventHandler,
    GatewayClosed,
    GatewayTransport,
    PartialResolver,
    RateLimiter,
)
from dispyre.resolve import Resolver, feed, use
from dispyre.sentinel import MISSING, Missing

__version__ = "0.1.0"

__all__ = [
    "MISSING",
    "Cache",
    "EventHandler",
    "GatewayClosed",
    "GatewayTransport",
    "Missing",
    "PartialResolver",
    "RateLimiter",
    "Requester",
    "Resolver",
    "RestApi",
    "Route",
    "feed",
    "use",
]
