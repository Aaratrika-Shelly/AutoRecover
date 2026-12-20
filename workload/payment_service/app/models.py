"""Pydantic models for the SQS payment contract and internal payment results."""

from datetime import datetime, timedelta, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator

OrderPaymentStatus = Literal[
    "PENDING_PAYMENT",
    "PAID",
    "PAYMENT_FAILED",
    "CANCELLED",
    "COMPENSATION_PENDING",
]
PaymentOutcomeStatus = Literal["PAID", "PAYMENT_FAILED"]
ReservationAction = Literal["confirm", "release"]
ReservationStatus = Literal["CONFIRMED", "RELEASED"]


def utc_now_iso() -> str:
    """Return current UTC timestamp formatted as RFC 3339 / ISO 8601."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class PaymentItem(BaseModel):
    """Single SKU and positive quantity entry in a payment job message."""

    model_config = ConfigDict(str_strip_whitespace=True)

    sku: str = Field(min_length=1, description="Product SKU identifier")
    quantity: StrictInt = Field(gt=0, description="Positive integer quantity")


class PaymentJobMessage(BaseModel):
    """Authoritative SQS payment job payload (docs/schemas.md Section 9.4)."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="ignore")

    job_id: str = Field(min_length=1)
    order_id: str = Field(min_length=1)
    customer_id: str = Field(min_length=1)
    reservation_id: str = Field(min_length=1)
    items: list[PaymentItem] = Field(min_length=1)
    idempotency_key: str = Field(min_length=1)
    enqueued_at: str = Field(min_length=1)

    @field_validator("enqueued_at")
    @classmethod
    def validate_enqueued_at_utc_iso8601(cls, value: str) -> str:
        """Require a valid UTC ISO 8601 / RFC 3339 timestamp."""
        if value.endswith("Z"):
            candidate = f"{value[:-1]}+00:00"
        elif value.endswith("+00:00"):
            candidate = value
        else:
            raise ValueError("enqueued_at must be a UTC ISO 8601 timestamp ending in Z")

        try:
            parsed = datetime.fromisoformat(candidate)
        except ValueError as exc:
            raise ValueError(
                "enqueued_at must be a valid ISO 8601 / RFC 3339 timestamp"
            ) from exc

        if parsed.tzinfo is None or parsed.utcoffset() != timedelta(0):
            raise ValueError("enqueued_at must be expressed in UTC")
        return value


class PaymentSimulationResult(BaseModel):
    """Deterministic simulated payment decision."""

    order_id: str
    outcome: PaymentOutcomeStatus
    reason_code: str
    message: str


class PaymentProcessingResult(BaseModel):
    """Structured internal result stored by Powertools Idempotency."""

    job_id: str
    order_id: str
    reservation_id: str
    order_status: OrderPaymentStatus
    payment_outcome: PaymentOutcomeStatus | None = None
    reservation_status: ReservationStatus | None = None
    processing_status: Literal["PROCESSED", "ALREADY_PROCESSED", "IGNORED_CANCELLED"]
    message: str
    processed_at: str
