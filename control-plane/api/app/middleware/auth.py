"""Fail-closed API key authentication for dashboard and operator endpoints."""

import hmac

from fastapi import Depends, Request

from app.config import Settings
from app.exceptions import ForbiddenError, UnauthorizedError

DASHBOARD_KEY_HEADER = "X-Dashboard-API-Key"
OPERATOR_KEY_HEADER = "X-Operator-API-Key"


def _matches_secret(provided: str | None, expected: str) -> bool:
    if not provided or not expected:
        return False
    return hmac.compare_digest(provided, expected)


def _get_settings(request: Request) -> Settings:
    return request.app.state.settings


def require_dashboard_auth(
    request: Request,
    settings: Settings = Depends(_get_settings),
) -> str:
    """Authorize dashboard read endpoints (accepts dashboard or operator key)."""
    dashboard_key = request.headers.get(DASHBOARD_KEY_HEADER)
    operator_key = request.headers.get(OPERATOR_KEY_HEADER)

    if _matches_secret(operator_key, settings.operator_api_key):
        return "operator"
    if _matches_secret(dashboard_key, settings.dashboard_api_key):
        return "dashboard"

    raise UnauthorizedError("Valid dashboard or operator API key is required")


def require_operator_auth(
    request: Request,
    settings: Settings = Depends(_get_settings),
) -> str:
    """Authorize operator-only endpoints (rejects dashboard-only keys with 403)."""
    operator_key = request.headers.get(OPERATOR_KEY_HEADER)
    dashboard_key = request.headers.get(DASHBOARD_KEY_HEADER)

    if _matches_secret(operator_key, settings.operator_api_key):
        return "operator"
    if _matches_secret(dashboard_key, settings.dashboard_api_key):
        raise ForbiddenError("Dashboard credentials cannot perform operator actions")

    raise UnauthorizedError("Valid operator API key is required")
