# Resolving partials

A payload often carries only a partial model, such as the `PartialGuild` inside an invite.
Pass `resolvers=[...]` to turn it into the full model with one call.

```python
import dispyre
from dispyre import Client, Resolver
from dispyre.discord.resources import PartialGuild

client = Client(requester, resolvers=[Resolver()])
dispyre.use(client.resolver)

partial = PartialGuild(id=guild_id)
guild = await partial.fetch()  # a full Guild
```

`client.resolver` holds the client's resolvers, bound to its REST API. `dispyre.use` makes
it the one `fetch` uses. Creating a `Client` doesn't do that for you, so nothing changes
until you call `use`. `client.resolve(partial)` works without `use`.

`Resolver` fetches through the client's REST API, so build it without an `api`. The client
binds it for you.

## Several clients

Pick the client per call with `fetch(resolver=...)`, or per block with `with dispyre.use(...)`,
which puts the previous resolver back when the block ends.

```python
other = Client(requester, resolvers=[Resolver(cache={})])

with dispyre.use(client.resolver):
    guild = await partial.fetch()  # through client
    guild = await partial.fetch(resolver=other.resolver)  # through other
    with dispyre.use(other.resolver):
        guild = await partial.fetch()  # through other
```

The active resolver lives in a `ContextVar`, so a task copies the one that is active when
the task is created. Call `use` before you create the tasks that call `fetch`.

## A cache for resolved models

`Resolver()` fetches every time. `Resolver(cache={})` keeps each full model, and the next
`fetch` of the same id merges what the partial carries into the cached copy instead of
asking Discord. The cache is any `MutableMapping`, so pass your own to limit its size.

```python
client = Client(requester, resolvers=[Resolver(cache={})])
```

Some partials need a parent id as a keyword, such as `role.fetch(guild_id=...)`. The error
for a missing one names the parents the partial accepts.

## Several resolvers

Resolvers are asked in the order you list them. The first whose `can_resolve` returns true
for the partial resolves it. A resolver of your own needs four methods and inherits from
nothing. This one answers channels from data you already hold and leaves everything else to
the next resolver.

```python
from dispyre.discord.resources import PartialChannel


class KnownChannels:
    """Resolves a channel from a dict you keep, without a request."""

    def __init__(self, channels):
        self.channels = channels

    def can_resolve(self, partial):
        return isinstance(partial, PartialChannel) and str(partial.id) in self.channels

    def bind(self, api):
        return self

    async def resolve(self, partial, **parents):
        return self.channels[str(partial.id)]

    def feed(self, event, payload):
        pass


client = Client(requester, resolvers=[KnownChannels({}), Resolver(cache={})])
```

`bind` receives the client's REST API, and a resolver that needs no requests returns `self`.
`feed` receives each gateway event, for a resolver that keeps a cache. One that doesn't
does nothing.

## Keeping the cache current

A cache that only fills on `fetch` goes stale. Events from the [gateway](gateway.md) update
it. `client.gateway(...)` passes every event to the resolvers before your own handlers, so
there is nothing to call.

Without a `Client`, use `dispyre.use(resolver)` once, and call `dispyre.feed(event, payload)`
in your event loop. `use` always replaces the active resolver. `dispyre.use(None)` clears it.
