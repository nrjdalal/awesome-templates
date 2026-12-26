"""Serve the admin behind a proxy that strips the app's ``root_path`` (#448).

The app declares ``root_path="/api"``. A proxy that removes that prefix sends
``/_nicegui/...`` while the scope still says ``root_path="/api"``. Plain routes
cope with that, mounts do not: NiceGUI's static files and websocket are mounted,
so they answered 404. And the router's trailing-slash redirect is an absolute
URL built from the stripped path, which loses the prefix.

This runs inside the NiceGUI app, so request IDs, the access log and the body
limit of the outer app see every request as it arrived.
"""

from __future__ import annotations

from urllib.parse import quote, unquote, urlsplit

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

# NiceGUI's two mounts: assets and uploads, and the socket.
_ASSET_ROOTS = ("/_nicegui", "/_nicegui_ws")
_ADMIN_ROOT = "/admin"
# What a browser leaves unencoded in a path, besides letters and digits.
_UNENCODED = "/:@!$&'()*+,;=-._~"


class AdminProxyPrefixMiddleware:
    """Put the prefix back on asset requests; make admin slash redirects relative."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        root = scope.get("root_path", "").rstrip("/")
        if root and scope["type"] in ("http", "websocket"):
            path = scope["path"]
            if _is_below(path, _ASSET_ROOTS):
                # A copy: the outer middlewares keep the path they were given.
                scope = {**scope, "path": root + path}
                if scope.get("raw_path") is not None:
                    scope["raw_path"] = root.encode() + scope["raw_path"]
            elif scope["type"] == "http":
                route = path[len(root) :] if path.startswith(f"{root}/") else path
                if _is_below(route, (_ADMIN_ROOT,)):
                    send = _with_relative_slash_redirect(scope, send)
        await self.app(scope, receive, send)


def _is_below(path: str, roots: tuple[str, ...]) -> bool:
    return any(path == root or path.startswith(f"{root}/") for root in roots)


def _with_relative_slash_redirect(scope: Scope, send: Send) -> Send:
    # Read now: the routers below rewrite the scope in place.
    path: str = scope["path"]
    raw_path: str = (scope.get("raw_path") or quote(path).encode()).decode("latin-1")
    host = Headers(scope=scope).get("host")

    async def wrapped(message: Message) -> None:
        if message["type"] == "http.response.start" and message["status"] == 307:
            headers = MutableHeaders(raw=list(message["headers"]))
            relative = _relative_location(
                headers.get("location", ""), path=path, raw_path=raw_path, host=host
            )
            if relative is not None:
                headers["location"] = relative
                message = {**message, "headers": headers.raw}
        await send(message)

    return wrapped


def _relative_location(
    location: str, *, path: str, raw_path: str, host: str | None
) -> str | None:
    """``location`` relative to the request, if it only toggles a trailing slash.

    ``None`` leaves any other redirect as it is. The result starts with "./" or
    "../", so a browser cannot read it as another host.
    """
    target = urlsplit(location)
    if not host or target.netloc != host:
        return None
    # A relative URL is built from the path as sent. If that is not the plain
    # encoding of the path ("%2F" for a slash, "%75" for "u"), it would resolve
    # somewhere else than the router's redirect, so that one is left as it is.
    if raw_path != quote(path, safe=_UNENCODED):
        return None
    last = raw_path.rstrip("/").rsplit("/", 1)[-1]
    # Both decoded: the redirect may or may not have re-encoded the path.
    destination, requested = unquote(target.path), unquote(path)
    if destination == f"{requested}/":
        relative = f"./{last}/"
    elif requested == f"{destination}/":
        relative = f"../{last}"
    else:
        return None
    return f"{relative}?{target.query}" if target.query else relative
