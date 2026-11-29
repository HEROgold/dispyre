# Rate limiting

Pass `rate_limiters=[...]` to hold requests back before they go out. A `RateLimiter` has one
method, `limit(route, path)`, which returns an async context manager. Dispyre enters it before
it sends the request and leaves it when the request ends, including when the request fails.

An `asyncio.Semaphore` already is an async context manager, so a cap on concurrent requests
is a few lines:

```python
import asyncio

from dispyre import Client


class Concurrency:
    """At most `size` requests at once."""

    def __init__(self, size):
        self.semaphore = asyncio.Semaphore(size)

    def limit(self, route, path):
        return self.semaphore


client = Client(requester, rate_limiters=[Concurrency(5)])
```

A limiter can also wait on entry. This one starts requests at least `interval` seconds apart:

```python
import asyncio
import contextlib
import time


class Spacing:
    """Waits so that requests start `interval` seconds apart."""

    def __init__(self, interval):
        self.interval = interval
        self.next = 0.0

    @contextlib.asynccontextmanager
    async def limit(self, route, path):
        now = time.monotonic()
        start = max(now, self.next)
        self.next = start + self.interval
        await asyncio.sleep(start - now)
        yield
```

## Several limiters

List as many as you need. Dispyre enters them in the order given and leaves them in reverse,
so the first one is the outermost.

```python
client = Client(requester, rate_limiters=[Spacing(0.02), Concurrency(5)])
```

A limiter sees the route and the path values, so it can limit per route or per channel. Use
`route.operation_id` or `path["channel_id"]` as the key of a per-bucket limiter.

## What a limiter cannot do

A limiter runs before the request, so it never sees the response headers. Code that reads
`X-RateLimit-Remaining` or `Retry-After` belongs in your [requester](requester.md).

A request answered from a [cache](caching.md) never enters the limiters.
