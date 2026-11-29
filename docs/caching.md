# Caching

Pass `caches=[...]` to keep the answers of `GET` requests. A repeated request is answered
from the cache and never reaches your requester.

```python
from dispyre import Client

cache = {}
client = Client(requester, caches=[cache])

guild = await client.rest.get_guild(guild_id)
again = await client.rest.get_guild(guild_id)  # answered from the cache
```

A plain `dict` is a `Cache`. It has no size limit and never expires an entry, so use it for
a script or a test. For a long-running bot, pass a cache that expires entries. It needs three
methods, and it inherits from nothing.

```python
import time


class TTLCache:
    """Keeps an answer for `ttl` seconds."""

    def __init__(self, ttl):
        self.ttl = ttl
        self.items = {}

    def get(self, key, default=None, /):
        expires, value = self.items.get(key, (0, default))
        return value if expires > time.monotonic() else default

    def __setitem__(self, key, value, /):
        self.items[key] = (time.monotonic() + self.ttl, value)

    def pop(self, key, default=None, /):
        return self.items.pop(key, (0, default))[1]


client = Client(requester, caches=[TTLCache(ttl=60)])
```

## What is cached

- Only `GET` requests. The key is the endpoint, its path values and its query parameters, so
  a different `limit` is a different entry.
- The decoded JSON of the answer. Each call decodes it again, so changing a result never
  changes the cache.
- Nothing for a request that fails, or for an empty answer.

## Writes and stale answers

After a request that changes data, such as `update_channel`, dispyre removes the cached `GET`
for the same path. `get_channel` then asks Discord again.

A `GET` cached with query parameters, such as `list_messages(limit=50)`, is not removed by a
write. Give a cache that holds those a time limit, as `TTLCache` does.

## Several caches

With more than one cache, dispyre asks them in order and uses the first answer. It copies
that answer into the caches before it, and a new answer goes into all of them. List a fast
in-memory cache first and a slower shared one after it.

```python
client = Client(requester, caches=[TTLCache(ttl=30), TTLCache(ttl=600)])
```
