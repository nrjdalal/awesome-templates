"""Customer access tokens as MCP bearer tokens (#18, ADR 068)."""

from __future__ import annotations

from collections.abc import Callable

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken

from src._core.exceptions.base_exception import BaseCustomException
from src.auth.application.use_cases.auth_use_case import AuthUseCase


class CustomerTokenVerifier:
    """Accept exactly what ``get_current_user`` accepts on the REST API.

    The SDK calls this on every HTTP request, so an expired token or a deleted
    user stops working at once. Refresh tokens and admin-realm tokens fail in the
    shared use case.
    """

    def __init__(self, auth_use_case: Callable[[], AuthUseCase]) -> None:
        self._auth_use_case = auth_use_case

    async def verify_token(self, token: str) -> AccessToken | None:
        try:
            user = await self._auth_use_case().get_current_user(token)
        except BaseCustomException as exc:
            if exc.status_code != 401:
                raise
            return None
        return AccessToken(
            token=token, client_id="customer", scopes=[], subject=str(user.id)
        )


def token_user_id() -> str | None:
    """ID of the user whose token authenticated the current HTTP request."""
    token = get_access_token()
    return token.subject if token else None
