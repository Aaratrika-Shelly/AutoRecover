
import json
import logging

from app.config import Settings
from app.repository import RoutingRepository
from app.router import DynamicInventoryRouter
from app.exceptions import RouterError


settings = Settings.from_env()

logger = logging.getLogger()
logger.setLevel(settings.log_level)


def lambda_handler(event, context):

    request_id = getattr(context, "aws_request_id", "unknown")

    logger.info(
        "Inventory router request received",
        extra={"request_id": request_id}
    )

    try:
        repository = RoutingRepository()

        router = DynamicInventoryRouter(
            repository=repository
        )

        result = router.route_request(event)

        logger.info(
            "Inventory request routed successfully",
            extra={"request_id": request_id}
        )

        return result

    except RouterError as error:

        logger.error(
            "Inventory routing failed: %s",
            str(error),
            extra={"request_id": request_id}
        )

        return {
            "status_code": 503,
            "body": {
                "error": {
                    "code": "ROUTING_FAILED",
                    "message": str(error),
                    "request_id": request_id
                }
            }
        }

    except Exception:

        logger.exception(
            "Unexpected inventory router failure",
            extra={"request_id": request_id}
        )

        return {
            "status_code": 500,
            "body": {
                "error": {
                    "code": "INTERNAL_ERROR",
                    "message": "An unexpected routing error occurred.",
                    "request_id": request_id
                }
            }
        }
