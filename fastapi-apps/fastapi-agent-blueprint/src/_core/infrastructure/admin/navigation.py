"""Navigation inside the admin UI (#448 D12).

The app runs with ``root_path="/api"`` and NiceGUI puts that prefix on every URL
that starts with "/", so an absolute admin path took a direct visit at
``/admin/...`` to ``/api/admin/...``. A relative URL is left alone: the browser
resolves it against the page it is on and keeps the prefix the visitor came
through. Admin code therefore goes somewhere only through :func:`navigate_to`
and :func:`link`; ``test_navigation.py`` fails on the usual direct ways
(``ui.navigate``, ``ui.link``, redirects, ``href=``), not on every indirect one.
"""

from __future__ import annotations

import structlog
from nicegui import context, ui

_logger = structlog.stdlib.get_logger(__name__)

_ADMIN_ROOT = "/admin"


def admin_url(path: str) -> str:
    """``path`` (``/admin/...[?query]``) relative to the page being viewed.

    Raises ``ValueError`` for anything that is not a path inside the admin UI.
    Without a page request to be relative to, ``path`` comes back unchanged.
    """
    route, mark, query = path.partition("?")
    if not _is_admin_route(route):
        raise ValueError(f"not an admin path: {path!r}")

    current = _current_path()
    if current is None:
        return path
    segments = current.split("/")
    if "admin" not in segments:
        return path
    # What follows "/admin" in the address of the page: ["user", "1"].
    below = segments[segments.index("admin") + 1 :]
    rest = route[len(_ADMIN_ROOT) + 1 :]
    # Always led by "./" or "../", so no rest can be read as a scheme ("a:b") or
    # as another origin ("//host").
    base = "../" * (len(below) - 1) or "./" if below else "./admin/"
    return f"{base}{rest}{mark}{query}"


def navigate_to(path: str) -> None:
    """``ui.navigate.to`` for an admin path. A refused path keeps the page."""
    try:
        url = admin_url(path)
    except ValueError:
        _log_refusal(path)
        ui.notify("That page cannot be opened.", type="negative")
        return
    ui.navigate.to(url)


def link(text: str, path: str) -> ui.link | ui.label:
    """``ui.link`` to an admin page; plain text if the path is refused."""
    try:
        url = admin_url(path)
    except ValueError:
        _log_refusal(path)
        return ui.label(text)
    return ui.link(text, url)


def _log_refusal(path: str) -> None:
    # Without the query: a list's search term is operator input.
    _logger.error("admin_navigation_refused", route=path.partition("?")[0])


def _is_admin_route(route: str) -> bool:
    if route != _ADMIN_ROOT and not route.startswith(f"{_ADMIN_ROOT}/"):
        return False
    # Browsers read a backslash as a slash, drop control characters and outer
    # spaces, end the path at "#" and resolve dot segments (also "%2e"), any of
    # which can lead out of the admin UI.
    if "\\" in route or "#" in route or route != route.strip():
        return False
    if any(ord(char) < 32 for char in route):
        return False
    return not any(
        segment.lower().replace("%2e", ".") in (".", "..")
        for segment in route.split("/")
    )


def _current_path() -> str | None:
    """The path this client's page was requested with, as sent (still encoded).

    ``raw_path`` is optional in ASGI, and the decoded ``path`` would turn an
    encoded slash into an extra level, so there is no fallback to it.
    """
    try:
        raw_path = context.client.request.scope.get("raw_path")
    except RuntimeError:  # no client, or a client without a request
        return None
    return raw_path.decode("latin-1") if raw_path else None
