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
import urllib.error
import urllib.parse
import urllib.request

from dispyre import ApiError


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
        try:
            with urllib.request.urlopen(request) as response:
                raw = response.read()
        except urllib.error.HTTPError as error:
            raw = error.read()
            body = json.loads(raw) if raw.startswith(b"{") else raw
            raise ApiError.from_response(error.code, body) from error
        return json.loads(raw) if raw else None


requester = UrllibRequester(token)
```

This one has no `files` support and no retries. Add what you need.

## Errors

For an error status, raise `ApiError.from_response(status, body)`. It reads Discord's error
object into `status`, `code` (a `JSONErrorCodes` member when dispyre knows it), `message`
and `errors`, the nested tree of field errors. `field_errors()` flattens that tree to
`{"embeds.0.description": [...]}`. A 429 gives a `RateLimitedError`, with `retry_after` in
seconds and `is_global`.

Dispyre doesn't catch what your requester raises, so the error reaches whoever called the
`RestApi` method. When a successful answer doesn't fit its model, dispyre raises
`DecodeError`, naming the innermost model that failed. All of these subclass `DiscordError`.

Reading Discord's rate limit headers (`X-RateLimit-*`, `Retry-After`) also belongs here,
because only the requester sees the response headers. A [rate limiter](rate-limiting.md)
can hold requests back before they go out, and the requester decides what to do when Discord
says to wait.
