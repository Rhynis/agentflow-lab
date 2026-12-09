"""Local-only hardening: host allow-list, same-origin writes, security headers.

The server listens on 127.0.0.1, but any web page the user opens can still send requests to it.
- A Host allow-list blocks DNS-rebinding (a hostile domain resolving to 127.0.0.1).
- Writes must come from the dashboard itself: a request whose Origin is another site is refused,
  so a page cannot start lab runs (which may spend the user's Claude quota) or rewrite the flow.
- Every response carries the usual security headers.
See docs/THREAT_MODEL.md.
"""

from collections.abc import Awaitable, Callable

from fastapi import Request, Response
from fastapi.responses import JSONResponse

ALLOWED_HOSTS = {"127.0.0.1", "localhost", "::1", "testserver"}
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
        "script-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
    ),
}
Next = Callable[[Request], Awaitable[Response]]


def _host(value: str) -> str:
    """'127.0.0.1:4317' -> '127.0.0.1', '[::1]:4317' -> '::1'."""
    if value.startswith("["):
        return value[1 : value.find("]")] if "]" in value else value
    return value.split(":", 1)[0]


def _same_origin(request: Request) -> bool:
    origin = request.headers.get("origin")
    if origin is None:  # curl, the hook, dispatch.py: no browser involved
        return True
    host = origin.split("://", 1)[-1]
    return _host(host) in ALLOWED_HOSTS and host == request.headers.get("host")


async def guard(request: Request, call_next: Next) -> Response:
    """Reject foreign hosts and cross-origin writes, then add security headers."""
    if _host(request.headers.get("host", "")) not in ALLOWED_HOSTS:
        return JSONResponse({"detail": "Host not allowed"}, status_code=400)
    if request.method not in SAFE_METHODS and not _same_origin(request):
        return JSONResponse({"detail": "Cross-origin request refused"}, status_code=403)
    response = await call_next(request)
    for k, v in HEADERS.items():
        response.headers.setdefault(k, v)
    if "server" in response.headers:
        del response.headers["server"]
    return response
