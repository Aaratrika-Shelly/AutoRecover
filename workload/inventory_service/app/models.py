"""Pydantic request and response contracts for Inventory Services A and B."""

from typing import Any, Literal
from pydantic import BaseModel, ConfigDict, Field


class InventoryItem(BaseModel):
    """Single SKU and quantity entry in a reservation request/response."""

    model_config = ConfigDict(str_strip_whitespace=True)

    sku: str = Field(min_length=1, description="Product SKU identifier")
    quantity: int = Field(gt=0, description="Positive quantity to reserve")


class ReserveInventoryRequest(BaseModel):
    """Lambda invoke payload for operation='reserve'."""

    model_config = ConfigDict(str_strip_whitespace=True)

    operation: Literal["reserve"] = "reserve"
    order_id: str = Field(min_length=1)
    items: list[InventoryItem] = Field(min_length=1)
    idempotency_key: str = Field(min_length=1)


class ReleaseReservationRequest(BaseModel):
    """Lambda invoke payload for operation='release'."""

    model_config = ConfigDict(str_strip_whitespace=True)

    operation: Literal["release"] = "release"
    reservation_id: str = Field(min_length=1)
    idempotency_key: str = Field(min_length=1)


class ConfirmReservationRequest(BaseModel):
    """Lambda invoke payload for operation='confirm'."""

    model_config = ConfigDict(str_strip_whitespace=True)

    operation: Literal["confirm"] = "confirm"
    reservation_id: str = Field(min_length=1)
    idempotency_key: str = Field(min_length=1)


class HealthCheckRequest(BaseModel):
    """Lambda invoke payload for operation='health_check'."""

    operation: Literal["health_check"] = "health_check"


class ReservationResponse(BaseModel):
    """Successful response body for reserve."""

    reservation_id: str
    status: Literal["RESERVED"]
    items: list[InventoryItem]


class ReleaseResponse(BaseModel):
    """Successful response body for release."""

    reservation_id: str
    status: Literal["RELEASED"]


class ConfirmResponse(BaseModel):
    """Successful response body for confirm."""

    reservation_id: str
    status: Literal["CONFIRMED"]


class HealthCheckResponse(BaseModel):
    """Successful response body for health_check."""

    status: Literal["healthy"]
    service: str
    timestamp: str


class ErrorDetail(BaseModel):
    """Unified error detail object."""

    code: str
    message: str
    request_id: str
    details: dict[str, Any] = Field(default_factory=dict)


class ErrorEnvelope(BaseModel):
    """Unified top-level error response envelope."""

    error: ErrorDetail
