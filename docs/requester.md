# Bring your own HTTP client

A `Requester` is any object with an async `request` method. Dispyre calls it with a `Route`
(the method, the path and what the endpoint returns) and the values for one request, and
expects the decoded JSON body back.

| Argument | Meaning |
| --- | --- |
| `route` | The endpoint. `route.method` is the HTTP method and `route.url(**path)` builds the URL. |
| `path` | Values for the path placeholders, such as `{"channel_id": "5"}`. |
| `query` | Query parameters, already stripped of unset values. |
| `body` | JSON-ready data for the request body, or `None`. |
| `files` | File names and bytes. Send `multipart/form-data` and put `body` in a `payload_json` part. |
| `reason` | Send it as the `X-Audit-Log-Reason` header. |

This requester uses only the standard library. Replace the `urllib` calls with `httpx`,
`aiohttp` or any other client in the same shape.

```python
# not run
import asyncio
import json
import urllib.parse
import urllib.request


class UrllibRequester:
    """Sends dispyre's requests with the standard library."""

    def __init__(self, token):
        self.token = token

    async def request(self, route, *, path, query, body=None, files=None, reason=None):
        url = route.url(**path)
        if query:
            url += "?" + urllib.parse.urlencode(query, doseq=True)
        headers = {
            "Authorization": f"Bot {self.token}",
            "User-Agent": "DiscordBot (https://github.com/HEROgold/dispyre, 0.1)",
        }
        if reason:
            headers["X-Audit-Log-Reason"] = urllib.parse.quote(reason)
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(url, data, headers, method=route.method)
        return await asyncio.to_thread(self._send, request)

    @staticmethod
    def _send(request):
        with urllib.request.urlopen(request) as response:
            raw = response.read()
        return json.loads(raw) if raw else None


requester = UrllibRequester(token)
```

This one has no `files` support, no retries and no error types. Add what you need. Dispyre
does not catch anything your requester raises, so an HTTP error reaches the caller as you
raised it.

Reading Discord's rate limit headers (`X-RateLimit-*`, `Retry-After`) also belongs here,
because only the requester sees the response headers. A [rate limiter](rate-limiting.md)
can hold requests back before they go out, and the requester decides what to do when Discord
says to wait.
