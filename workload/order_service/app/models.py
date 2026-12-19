
from typing import Literal
from pydantic import BaseModel, Field, ConfigDict


class CheckoutItem(BaseModel):
    """A single product included in a checkout request."""

    sku: str = Field(min_length=1, description="Product SKU")
    quantity: int = Field(gt=0, description="Quantity to order")


class CheckoutRequest(BaseModel):
    """Request body submitted by a customer during checkout."""

    model_config = ConfigDict(str_strip_whitespace=True)

    customer_id: str = Field(min_length=1)
    items: list[CheckoutItem] = Field(min_length=1)
    idempotency_key: str = Field(min_length=1)


class CheckoutResponse(BaseModel):
    """Response returned after an order has been accepted."""

    order_id: str
    status: Literal["PENDING_PAYMENT"]
    reservation_id: str
    message: str


class InventoryReservationRequest(BaseModel):
    """Request sent by Order Service to the Inventory Router."""

    order_id: str
    items: list[CheckoutItem]
    idempotency_key: str


class InventoryReservationResponse(BaseModel):
    """Successful response from the Inventory Router."""

    reservation_id: str
    status: Literal["RESERVED"]
    items: list[CheckoutItem]
