"""Strict encoding and validation for opaque DynamoDB pagination cursors."""

import base64
import binascii
import json
from typing import Any

from app.exceptions import InvalidPaginationTokenError
from app.models.incidents import ALL_INCIDENT_STATUSES, IncidentStatus

_MAX_TOKEN_LENGTH = 2048
_CURSOR_VERSION = 1
_INCIDENT_GSI_KEYS = frozenset({"incident_id", "status", "updated_at"})
_ACTION_GSI_KEYS = frozenset({"action_id", "incident_id", "requested_at"})


def _encode_json_cursor(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _decode_json_cursor(token: str) -> dict[str, Any]:
    if not isinstance(token, str) or not token or len(token) > _MAX_TOKEN_LENGTH:
        raise InvalidPaginationTokenError("Pagination token is malformed or too long")

    padded = token + "=" * (-len(token) % 4)
    try:
        decoded_bytes = base64.urlsafe_b64decode(padded.encode("ascii"))
        data = json.loads(decoded_bytes.decode("utf-8"))
    except (ValueError, UnicodeDecodeError, binascii.Error, json.JSONDecodeError) as exc:
        raise InvalidPaginationTokenError("Pagination token could not be decoded") from exc

    if not isinstance(data, dict) or data.get("v") != _CURSOR_VERSION:
        raise InvalidPaginationTokenError("Pagination token version is unsupported")
    return data


def _validate_string_key_map(
    key: Any,
    required_attrs: frozenset[str],
    label: str,
) -> dict[str, str]:
    if not isinstance(key, dict) or set(key.keys()) != required_attrs:
        raise InvalidPaginationTokenError(f"Pagination token has invalid {label} key")
    validated: dict[str, str] = {}
    for attr in required_attrs:
        val = key.get(attr)
        if not isinstance(val, str) or not val:
            raise InvalidPaginationTokenError(
                f"Pagination token {label} attribute '{attr}' is invalid"
            )
        validated[attr] = val
    return validated


def encode_incident_cursor(
    *,
    status: IncidentStatus | None,
    keys: dict[str, dict[str, str] | None],
) -> str:
    """Encode per-status continuation keys for gsi-status-updated pagination."""
    return _encode_json_cursor(
        {
            "v": _CURSOR_VERSION,
            "kind": "incidents",
            "status": status,
            "keys": keys,
        }
    )


def decode_incident_cursor(
    token: str,
    *,
    expected_status: IncidentStatus | None,
) -> dict[str, dict[str, str] | None]:
    """Decode and strictly validate an incident list continuation token."""
    data = _decode_json_cursor(token)
    if data.get("kind") != "incidents" or data.get("status") != expected_status:
        raise InvalidPaginationTokenError(
            "Pagination token does not match the requested incident query filters"
        )

    raw_keys = data.get("keys")
    if not isinstance(raw_keys, dict) or not raw_keys:
        raise InvalidPaginationTokenError("Pagination token contains no continuation keys")

    allowed_statuses = (
        {expected_status} if expected_status is not None else set(ALL_INCIDENT_STATUSES)
    )
    validated: dict[str, dict[str, str] | None] = {}
    for status_key, key_map in raw_keys.items():
        if status_key not in allowed_statuses:
            raise InvalidPaginationTokenError(
                "Pagination token contains an unsupported status partition"
            )
        if key_map is None:
            if expected_status is not None:
                raise InvalidPaginationTokenError(
                    "Single-status pagination token requires a continuation key"
                )
            validated[status_key] = None
        else:
            validated[status_key] = _validate_string_key_map(
                key_map, _INCIDENT_GSI_KEYS, "incident"
            )
    return validated


def encode_action_cursor(
    *,
    incident_id: str,
    last_evaluated_key: dict[str, Any],
) -> str:
    """Encode a continuation key for gsi-incident-id pagination."""
    validated_key = _validate_string_key_map(
        last_evaluated_key, _ACTION_GSI_KEYS, "action"
    )
    return _encode_json_cursor(
        {
            "v": _CURSOR_VERSION,
            "kind": "actions",
            "incident_id": incident_id,
            "key": validated_key,
        }
    )


def decode_action_cursor(
    token: str,
    *,
    expected_incident_id: str,
) -> dict[str, str]:
    """Decode and validate an incident recovery-actions continuation token."""
    data = _decode_json_cursor(token)
    if (
        data.get("kind") != "actions"
        or data.get("incident_id") != expected_incident_id
    ):
        raise InvalidPaginationTokenError(
            "Pagination token does not match the requested incident_id"
        )
    return _validate_string_key_map(data.get("key"), _ACTION_GSI_KEYS, "action")
