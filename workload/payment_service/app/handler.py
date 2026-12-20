"""AWS Lambda SQS handler, batch processing, and structured JSON logging."""

import json
import logging
import time
from typing import Any
from uuid import uuid4

from aws_lambda_powertools.utilities.batch import (
    BatchProcessor,
    EventType,
    process_partial_response,
)
from aws_lambda_powertools.utilities.data_classes.sqs_event import SQSRecord
from aws_lambda_powertools.utilities.idempotency.exceptions import (
    IdempotencyAlreadyInProgressError,
    IdempotencyPersistenceLayerError,
    IdempotencyValidationError,
)
from botocore.exceptions import BotoCoreError, ClientError

from app.config import Settings
from app.exceptions import PaymentServiceError, PaymentValidationError
from app.inventory_client import InventoryReservationClient, LambdaInventoryClient
from app.models import utc_now_iso
from app.repository import DynamoDBOrderRepository
from app.service import (
    PaymentService,
    build_idempotency_config,
    build_idempotency_persistence,
    parse_payment_job,
)
from app.simulator import DeterministicPaymentSimulator, PaymentSimulator

_SERVICE_INSTANCE: PaymentService | None = None


class _JsonFormatter(logging.Formatter):
    """Emit structured single-line JSON logs compatible with CloudWatch Logs."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": utc_now_iso(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        extra = getattr(record, "structured_fields", None)
        if isinstance(extra, dict):
            payload.update(extra)
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def _configure_logger(level: str) -> logging.Logger:
    logger = logging.getLogger("autorecover.payment_service")
    logger.setLevel(getattr(logging, level, logging.INFO))
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(_JsonFormatter())
        logger.addHandler(handler)
    logger.propagate = False
    return logger


def create_service(
    settings: Settings | None = None,
    dynamodb_client: Any | None = None,
    lambda_client: Any | None = None,
    inventory_client: InventoryReservationClient | None = None,
    simulator: PaymentSimulator | None = None,
    persistence_store: Any | None = None,
) -> PaymentService:
    """Construct a PaymentService instance with explicit or env-backed dependencies."""
    resolved_settings = settings or Settings.from_env()
    order_repository = DynamoDBOrderRepository(
        orders_table=resolved_settings.orders_table,
        dynamodb_client=dynamodb_client,
    )
    resolved_inventory_client = inventory_client or LambdaInventoryClient(
        function_arn=resolved_settings.inventory_function_arn,
        lambda_client=lambda_client,
    )
    resolved_simulator = simulator or DeterministicPaymentSimulator(
        mode=resolved_settings.simulated_outcome,
        failure_rate_percent=resolved_settings.simulated_failure_rate_percent,
    )
    resolved_persistence = persistence_store or build_idempotency_persistence(
        table_name=resolved_settings.idempotency_table,
        dynamodb_client=dynamodb_client,
    )
    idempotency_config = build_idempotency_config(resolved_settings)

    return PaymentService(
        settings=resolved_settings,
        order_repository=order_repository,
        inventory_client=resolved_inventory_client,
        simulator=resolved_simulator,
        persistence_store=resolved_persistence,
        idempotency_config=idempotency_config,
    )


def reset_cached_service() -> None:
    """Clear the cached warm-start service (intended for unit tests)."""
    global _SERVICE_INSTANCE
    _SERVICE_INSTANCE = None


def _get_service() -> PaymentService:
    global _SERVICE_INSTANCE
    if _SERVICE_INSTANCE is None:
        _SERVICE_INSTANCE = create_service()
    return _SERVICE_INSTANCE


def _extract_request_id(context: Any) -> str:
    aws_request_id = getattr(context, "aws_request_id", None)
    if isinstance(aws_request_id, str) and aws_request_id:
        return aws_request_id
    return f"req-{uuid4().hex[:8]}"


def _process_single_record(
    record: SQSRecord,
    *,
    service: PaymentService,
    context: Any,
    logger: logging.Logger,
    request_id: str,
) -> dict[str, Any]:
    started = time.perf_counter()
    message_id = record.message_id
    base_fields: dict[str, Any] = {
        "service_id": service.settings.service_id,
        "request_id": request_id,
        "message_id": message_id,
        "operation": "process_payment",
    }

    try:
        payment_job = parse_payment_job(record.body)
        base_fields["job_id"] = payment_job.job_id
        base_fields["order_id"] = payment_job.order_id
        base_fields["reservation_id"] = payment_job.reservation_id

        result = service.process_payment_job(payment_job, context=context)
        duration_ms = round((time.perf_counter() - started) * 1000, 2)
        logger.info(
            result.message,
            extra={
                "structured_fields": {
                    **base_fields,
                    "order_status": result.order_status,
                    "reservation_status": result.reservation_status,
                    "processing_status": result.processing_status,
                    "duration_ms": duration_ms,
                }
            },
        )
        return result.model_dump()

    except PaymentValidationError as exc:
        duration_ms = round((time.perf_counter() - started) * 1000, 2)
        logger.warning(
            exc.message,
            extra={
                "structured_fields": {
                    **base_fields,
                    "error_code": exc.code,
                    "retryable": exc.retryable,
                    "duration_ms": duration_ms,
                }
            },
        )
        raise

    except (IdempotencyAlreadyInProgressError, IdempotencyValidationError) as exc:
        duration_ms = round((time.perf_counter() - started) * 1000, 2)
        logger.warning(
            "Payment idempotency conflict encountered",
            extra={
                "structured_fields": {
                    **base_fields,
                    "error_code": type(exc).__name__,
                    "duration_ms": duration_ms,
                }
            },
        )
        raise

    except IdempotencyPersistenceLayerError:
        duration_ms = round((time.perf_counter() - started) * 1000, 2)
        logger.exception(
            "Payment idempotency persistence failure",
            extra={
                "structured_fields": {
                    **base_fields,
                    "error_code": "IDEMPOTENCY_PERSISTENCE_ERROR",
                    "duration_ms": duration_ms,
                }
            },
        )
        raise

    except PaymentServiceError as exc:
        duration_ms = round((time.perf_counter() - started) * 1000, 2)
        logger.warning(
            exc.message,
            extra={
                "structured_fields": {
                    **base_fields,
                    "error_code": exc.code,
                    "retryable": exc.retryable,
                    "duration_ms": duration_ms,
                }
            },
        )
        raise

    except (ClientError, BotoCoreError):
        duration_ms = round((time.perf_counter() - started) * 1000, 2)
        logger.exception(
            "AWS DynamoDB or service error during payment processing",
            extra={
                "structured_fields": {
                    **base_fields,
                    "error_code": "AWS_SERVICE_ERROR",
                    "duration_ms": duration_ms,
                }
            },
        )
        raise

    except Exception:
        duration_ms = round((time.perf_counter() - started) * 1000, 2)
        logger.exception(
            "Unexpected payment service failure",
            extra={
                "structured_fields": {
                    **base_fields,
                    "error_code": "INTERNAL_SERVER_ERROR",
                    "duration_ms": duration_ms,
                }
            },
        )
        raise


def lambda_handler(
    event: dict[str, Any],
    context: Any = None,
    *,
    service: PaymentService | None = None,
) -> dict[str, Any]:
    """AWS Lambda SQS entrypoint returning ReportBatchItemFailures partial responses."""
    active_service = service or _get_service()
    logger = _configure_logger(active_service.settings.log_level)
    request_id = _extract_request_id(context)

    processor = BatchProcessor(
        event_type=EventType.SQS,
        raise_on_entire_batch_failure=False,
        logger=logger,
    )

    def record_handler(record: SQSRecord) -> dict[str, Any]:
        return _process_single_record(
            record,
            service=active_service,
            context=context,
            logger=logger,
            request_id=request_id,
        )

    return process_partial_response(
        event=event,
        record_handler=record_handler,
        processor=processor,
        context=context,
    )
