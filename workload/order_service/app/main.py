
from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse

from app.models import CheckoutRequest, CheckoutResponse
from app.services import (
    OrderService,
    InventoryError,
    InventoryUnavailableError,
)

app = FastAPI(
    title="AutoRecover Order Service",
    description="Handles customer checkout and inventory reservations.",
    version="1.0.0"
)

order_service = OrderService()


@app.get("/health")
def health_check():
    return {
        "status": "healthy",
        "service": "order-service"
    }


@app.post(
    "/api/v1/checkout",
    response_model=CheckoutResponse,
    status_code=202
)
def checkout(request: CheckoutRequest):

    try:
        result = order_service.checkout(request)
        return result

    except InventoryError as error:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "INSUFFICIENT_INVENTORY",
                "message": str(error)
            }
        )

    except InventoryUnavailableError:
        raise HTTPException(
            status_code=503,
            detail={
                "code": "INVENTORY_SERVICE_UNAVAILABLE",
                "message": "Inventory service is temporarily unavailable"
            }
        )

    except Exception:
        raise HTTPException(
            status_code=500,
            detail={
                "code": "INTERNAL_SERVER_ERROR",
                "message": "An unexpected error occurred"
            }
        )
