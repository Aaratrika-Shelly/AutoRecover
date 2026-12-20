"""Minimal typed response models for Router responses."""

from typing import Any


def error_envelope(status_code: int, code: str, message: str, request_id: str,
                   details: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "status_code": status_code,
        "body": {
            "error": {
                "code": code,
                "message": message,
                "request_id": request_id,
                "details": details or {},
            }
        },
    }
