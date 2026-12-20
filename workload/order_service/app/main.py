import logging
import os
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from mangum import Mangum

from app.models import CheckoutRequest, CheckoutResponse
from app.services import (
    OrderService,
    InventoryError,
    InventoryUnavailableError,
    IdempotencyConflictError,
    OrderPersistenceError,
    CompensationError,
)

logger = logging.getLogger(__name__)

app = FastAPI(
    title="AutoRecover Order Service",
    description="Handles customer checkout and inventory reservations.",
    version="1.0.0",
)

order_service = None


def get_order_service():
    global order_service

    if order_service is None:
        is_production = (
            os.getenv("APP_ENV") == "production"
            or bool(os.getenv("AWS_LAMBDA_FUNCTION_NAME"))
        )

        if is_production:
            from app.repositories.dynamodb import DynamoDBOrderRepository
            from app.adapters.inventory_lambda import InventoryLambdaRouter

            repository = DynamoDBOrderRepository()
            inventory_router = InventoryLambdaRouter()

            order_service = OrderService(
                inventory_router=inventory_router,
                order_repository=repository,
            )
        else:
            order_service = OrderService()

    return order_service


def error_response(request, status_code, error_code, message):
    request_id = request.headers.get("x-request-id") or str(uuid4())

    return JSONResponse(
        status_code=status_code,
        content={
            "error": {
                "code": error_code,
                "message": message,
                "request_id": request_id,
            }
        },
        headers={"x-request-id": request_id},
    )


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    return error_response(
        request,
        422,
        "VALIDATION_ERROR",
        "The checkout request is invalid.",
    )


@app.get("/health")
def health_check():
    return {"status": "healthy", "service": "order-service"}


@app.post(
    "/api/v1/checkout",
    response_model=CheckoutResponse,
    status_code=202,
)
def checkout(request: Request, checkout_request: CheckoutRequest):
    try:
        return get_order_service().checkout(checkout_request)

    except IdempotencyConflictError as error:
        return error_response(
            request, 409, "IDEMPOTENCY_CONFLICT", str(error)
        )

    except InventoryError as error:
        return error_response(
            request, 409, "INSUFFICIENT_INVENTORY", str(error)
        )

    except InventoryUnavailableError:
        return error_response(
            request,
            503,
            "SERVICE_UNAVAILABLE",
            "The requested inventory service is currently unavailable.",
        )

    except CompensationError:
        logger.exception("Critical checkout compensation failure")
        return error_response(
            request,
            500,
            "INTERNAL_SERVER_ERROR",
            "Inventory rollback failed. Recovery is required.",
        )

    except OrderPersistenceError:
        logger.exception("Order persistence failed")
        return error_response(
            request,
            503,
            "SERVICE_UNAVAILABLE",
            "The order could not be persisted.",
        )

    except Exception:
        logger.exception("Unexpected checkout failure")
        return error_response(
            request,
            500,
            "INTERNAL_SERVER_ERROR",
            "An unexpected error occurred.",
        )


lambda_handler = Mangum(app)
