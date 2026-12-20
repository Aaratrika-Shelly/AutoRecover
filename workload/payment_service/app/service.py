"""Business logic layer coordinating validation, simulation, state, and idempotency."""

import json
import logging
from typing import Any

from aws_lambda_powertools.utilities.idempotency import (
    BasePersistenceLayer,
    DynamoDBPersistenceLayer,
    IdempotencyConfig,
    idempotent_function,
)
from pydantic import ValidationError

from app.config import Settings
from app.exceptions import (
    OrderNotFoundError,
    OrderStateConflictError,
    PaymentValidationError,
    ReservationIntegrationError,
)
from app.inventory_client import InventoryReservationClient
from app.models import (
    PaymentJobMessage,
    PaymentOutcomeStatus,
    PaymentProcessingResult,
    ReservationStatus,
    utc_now_iso,
)
from app.repository import DynamoDBOrderRepository
from app.simulator import PaymentSimulator

_PAYMENT_IDEMPOTENCY_PREFIX = "payment-service"
_LOGGER = logging.getLogger("autorecover.payment_service")


def parse_payment_job(raw_body: str | dict[str, Any]) -> PaymentJobMessage:
    """Parse and strictly validate an SQS payment job message body."""
    if isinstance(raw_body, str):
        try:
            payload = json.loads(raw_body)
        except (TypeError, json.JSONDecodeError) as exc:
            raise PaymentValidationError("Payment message body must be valid JSON") from exc
    else:
        payload = raw_body

    if not isinstance(payload, dict):
        raise PaymentValidationError("Payment message body must be a JSON object")

    try:
        return PaymentJobMessage.model_validate(payload)
    except ValidationError as exc:
        raise PaymentValidationError(
            "Payment message failed schema validation",
            details={
                "errors": [
                    {"loc": [str(part) for part in err["loc"]], "msg": err["msg"]}
                    for err in exc.errors()
                ]
            },
        ) from exc


def build_idempotency_persistence(
    *,
    table_name: str,
    dynamodb_client: Any | None = None,
) -> DynamoDBPersistenceLayer:
    """Create a Powertools DynamoDB persistence layer for Payment Service."""
    kwargs: dict[str, Any] = {"table_name": table_name}
    if dynamodb_client is not None:
        kwargs["boto3_client"] = dynamodb_client
    return DynamoDBPersistenceLayer(**kwargs)


def build_idempotency_config(settings: Settings) -> IdempotencyConfig:
    """Build Powertools IdempotencyConfig keyed on order_id with payload validation."""
    return IdempotencyConfig(
        event_key_jmespath="order_id",
        payload_validation_jmespath="[order_id, customer_id, reservation_id, items]",
        raise_on_no_idempotency_key=True,
        expires_after_seconds=settings.idempotency_expires_after_seconds,
        hash_function="sha256",
    )


class PaymentService:
    """Processes validated SQS payment jobs idempotently and safely."""

    def __init__(
        self,
        *,
        settings: Settings,
        order_repository: DynamoDBOrderRepository,
        inventory_client: InventoryReservationClient,
        simulator: PaymentSimulator,
        persistence_store: BasePersistenceLayer,
        idempotency_config: IdempotencyConfig | None = None,
    ) -> None:
        self._settings = settings
        self._order_repository = order_repository
        self._inventory_client = inventory_client
        self._simulator = simulator
        self._persistence_store = persistence_store
        self._idempotency_config = idempotency_config or build_idempotency_config(settings)

        # Wrap the business-level payment execution with Powertools Idempotency.
        @idempotent_function(
            data_keyword_argument="payment_payload",
            persistence_store=self._persistence_store,
            config=self._idempotency_config,
            key_prefix=_PAYMENT_IDEMPOTENCY_PREFIX,
        )
        def _idempotent_execute(payment_payload: dict[str, Any]) -> dict[str, Any]:
            payment_job = PaymentJobMessage.model_validate(payment_payload)
            return self._execute_payment(payment_job).model_dump()

        self._idempotent_execute = _idempotent_execute

    @property
    def settings(self) -> Settings:
        return self._settings

    def process_payment_job(
        self,
        payment_job: PaymentJobMessage,
        context: Any = None,
    ) -> PaymentProcessingResult:
        """Execute a validated payment job under Powertools idempotency protection."""
        if context is not None and callable(
            getattr(context, "get_remaining_time_in_millis", None)
        ):
            self._idempotency_config.register_lambda_context(context)

        raw_result = self._idempotent_execute(
            payment_payload=payment_job.model_dump()
        )
        return PaymentProcessingResult.model_validate(raw_result)

    def _execute_payment(self, payment_job: PaymentJobMessage) -> PaymentProcessingResult:
        order_id = payment_job.order_id
        existing = self._order_repository.get_order(order_id)
        if existing is None:
            raise OrderNotFoundError(order_id)

        current_status = existing["status"]
        if current_status == "CANCELLED":
            return PaymentProcessingResult(
                job_id=payment_job.job_id,
                order_id=order_id,
                reservation_id=payment_job.reservation_id,
                order_status="CANCELLED",
                payment_outcome=existing.get("payment_outcome"),
                reservation_status=None,
                processing_status="IGNORED_CANCELLED",
                message="Order is already CANCELLED; payment message ignored",
                processed_at=utc_now_iso(),
            )

        if current_status in {"PAID", "PAYMENT_FAILED"}:
            return PaymentProcessingResult(
                job_id=payment_job.job_id,
                order_id=order_id,
                reservation_id=payment_job.reservation_id,
                order_status=current_status,
                payment_outcome=current_status,
                reservation_status=None,
                processing_status="ALREADY_PROCESSED",
                message=f"Order already finalized with status {current_status}",
                processed_at=utc_now_iso(),
            )

        if current_status == "COMPENSATION_PENDING":
            return self._resume_compensation_pending(
                payment_job=payment_job,
                existing_order=existing,
            )

        if current_status != "PENDING_PAYMENT":
            raise OrderStateConflictError(order_id, current_status, "PAID|PAYMENT_FAILED")

        simulation = self._simulator.simulate(payment_job)
        transition = self._order_repository.transition_from_pending(
            order_id=order_id,
            target_status=simulation.outcome,
        )

        if not transition["transitioned"]:
            return self._handle_concurrent_transition(
                payment_job=payment_job,
                latest_order=transition["order"],
            )

        reservation_status = self._sync_reservation_with_compensation(
            payment_job=payment_job,
            payment_outcome=simulation.outcome,
        )
        return PaymentProcessingResult(
            job_id=payment_job.job_id,
            order_id=order_id,
            reservation_id=payment_job.reservation_id,
            order_status=simulation.outcome,
            payment_outcome=simulation.outcome,
            reservation_status=reservation_status,
            processing_status="PROCESSED",
            message=simulation.message,
            processed_at=utc_now_iso(),
        )

    def _handle_concurrent_transition(
        self,
        *,
        payment_job: PaymentJobMessage,
        latest_order: dict[str, Any],
    ) -> PaymentProcessingResult:
        latest_status = latest_order["status"]
        if latest_status == "CANCELLED":
            return PaymentProcessingResult(
                job_id=payment_job.job_id,
                order_id=payment_job.order_id,
                reservation_id=payment_job.reservation_id,
                order_status="CANCELLED",
                payment_outcome=latest_order.get("payment_outcome"),
                reservation_status=None,
                processing_status="IGNORED_CANCELLED",
                message="Order was cancelled concurrently; payment message ignored",
                processed_at=utc_now_iso(),
            )
        if latest_status in {"PAID", "PAYMENT_FAILED"}:
            return PaymentProcessingResult(
                job_id=payment_job.job_id,
                order_id=payment_job.order_id,
                reservation_id=payment_job.reservation_id,
                order_status=latest_status,
                payment_outcome=latest_status,
                reservation_status=None,
                processing_status="ALREADY_PROCESSED",
                message=f"Order already transitioned concurrently to {latest_status}",
                processed_at=utc_now_iso(),
            )
        if latest_status == "COMPENSATION_PENDING":
            return self._resume_compensation_pending(
                payment_job=payment_job,
                existing_order=latest_order,
            )
        raise OrderStateConflictError(
            payment_job.order_id, latest_status, "PAID|PAYMENT_FAILED"
        )

    def _resume_compensation_pending(
        self,
        *,
        payment_job: PaymentJobMessage,
        existing_order: dict[str, Any],
    ) -> PaymentProcessingResult:
        preserved_outcome = existing_order.get("payment_outcome")
        if preserved_outcome not in {"PAID", "PAYMENT_FAILED"}:
            raise OrderStateConflictError(
                payment_job.order_id,
                "COMPENSATION_PENDING",
                "PAID|PAYMENT_FAILED",
            )

        reservation_status = self._sync_reservation_with_compensation(
            payment_job=payment_job,
            payment_outcome=preserved_outcome,
        )
        resolved = self._order_repository.resolve_compensation_pending(
            order_id=payment_job.order_id,
            payment_outcome=preserved_outcome,
        )
        return PaymentProcessingResult(
            job_id=payment_job.job_id,
            order_id=payment_job.order_id,
            reservation_id=payment_job.reservation_id,
            order_status=resolved["status"],
            payment_outcome=preserved_outcome,
            reservation_status=reservation_status,
            processing_status="PROCESSED",
            message=(
                f"Recovered reservation sync and finalized order as {resolved['status']}"
            ),
            processed_at=utc_now_iso(),
        )

    def _sync_reservation_with_compensation(
        self,
        *,
        payment_job: PaymentJobMessage,
        payment_outcome: PaymentOutcomeStatus,
    ) -> ReservationStatus:
        order_id = payment_job.order_id
        reservation_id = payment_job.reservation_id

        try:
            if payment_outcome == "PAID":
                self._inventory_client.confirm_reservation(
                    reservation_id=reservation_id,
                    idempotency_key=f"{order_id}-confirm",
                )
                return "CONFIRMED"

            self._inventory_client.release_reservation(
                reservation_id=reservation_id,
                idempotency_key=f"{order_id}-release",
            )
            return "RELEASED"
        except ReservationIntegrationError as exc:
            self._record_compensation_error(
                order_id=order_id,
                payment_outcome=payment_outcome,
                error_message=exc.message,
            )
            raise
        except Exception as exc:
            self._record_compensation_error(
                order_id=order_id,
                payment_outcome=payment_outcome,
                error_message="Unexpected reservation synchronization failure",
            )
            operation = "confirm" if payment_outcome == "PAID" else "release"
            raise ReservationIntegrationError(
                operation=operation,
                reservation_id=reservation_id,
                message="Unexpected reservation synchronization failure",
                retryable=True,
                upstream_code=type(exc).__name__,
            ) from exc

    def _record_compensation_error(
        self,
        *,
        order_id: str,
        payment_outcome: PaymentOutcomeStatus,
        error_message: str,
    ) -> None:
        try:
            self._order_repository.mark_compensation_pending(
                order_id=order_id,
                payment_outcome=payment_outcome,
                error_message=error_message,
            )
        except Exception:
            _LOGGER.exception(
                "Failed to persist COMPENSATION_PENDING state for order",
                extra={
                    "structured_fields": {
                        "service_id": self._settings.service_id,
                        "order_id": order_id,
                        "payment_outcome": payment_outcome,
                        "error_code": "COMPENSATION_STATE_WRITE_FAILED",
                    }
                },
            )
