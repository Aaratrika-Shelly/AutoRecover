"""Shared error envelope and helper validators."""

from typing import Any

from pydantic import BaseModel, Field


class ErrorDetail(BaseModel):
    """Inner error object matching docs/api-contracts.md Section 3."""

    code: str
    message: str
    request_id: str
    details: dict[str, Any] = Field(default_factory=dict)


class ErrorEnvelope(BaseModel):
    """Unified top-level error response envelope."""

    error: ErrorDetail
