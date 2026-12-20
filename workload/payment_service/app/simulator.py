"""Deterministic payment simulation separated from messaging and AWS I/O."""

from collections.abc import Collection
import hashlib
from typing import Protocol

from app.config import SimulatedOutcomeMode
from app.models import PaymentJobMessage, PaymentSimulationResult


class PaymentSimulator(Protocol):
    """Protocol implemented by deterministic payment simulators."""

    def simulate(self, payment_job: PaymentJobMessage) -> PaymentSimulationResult:
        """Return a deterministic payment decision for the given job."""
        ...


class DeterministicPaymentSimulator:
    """Reproducible, gateway-free payment simulator keyed strictly on order_id.

    No randomness, wall-clock timing, card details, or real financial operations
    are used. Identical order IDs always produce the same outcome under the same
    configuration.
    """

    def __init__(
        self,
        *,
        mode: SimulatedOutcomeMode = "auto",
        failure_rate_percent: int = 0,
        failure_order_ids: Collection[str] | None = None,
    ) -> None:
        if mode not in {"auto", "success", "failure"}:
            raise ValueError(f"Unsupported simulation mode: {mode}")
        if not 0 <= failure_rate_percent <= 100:
            raise ValueError("failure_rate_percent must be between 0 and 100")

        self._mode = mode
        self._failure_rate_percent = failure_rate_percent
        self._failure_order_ids = frozenset(failure_order_ids or ())

    def simulate(self, payment_job: PaymentJobMessage) -> PaymentSimulationResult:
        """Compute a deterministic PAID or PAYMENT_FAILED decision."""
        order_id = payment_job.order_id

        if order_id in self._failure_order_ids:
            return PaymentSimulationResult(
                order_id=order_id,
                outcome="PAYMENT_FAILED",
                reason_code="SIMULATED_DECLINE",
                message="Simulated payment declined by explicit test configuration",
            )

        if self._mode == "success":
            return PaymentSimulationResult(
                order_id=order_id,
                outcome="PAID",
                reason_code="SIMULATED_APPROVAL",
                message="Simulated payment approved",
            )

        if self._mode == "failure":
            return PaymentSimulationResult(
                order_id=order_id,
                outcome="PAYMENT_FAILED",
                reason_code="SIMULATED_DECLINE",
                message="Simulated payment declined",
            )

        if self._failure_rate_percent == 0:
            return PaymentSimulationResult(
                order_id=order_id,
                outcome="PAID",
                reason_code="SIMULATED_APPROVAL",
                message="Simulated payment approved",
            )

        if self._failure_rate_percent == 100:
            return PaymentSimulationResult(
                order_id=order_id,
                outcome="PAYMENT_FAILED",
                reason_code="SIMULATED_DECLINE",
                message="Simulated payment declined",
            )

        bucket = self._stable_bucket(order_id)
        if bucket < self._failure_rate_percent:
            return PaymentSimulationResult(
                order_id=order_id,
                outcome="PAYMENT_FAILED",
                reason_code="SIMULATED_DECLINE",
                message="Simulated payment declined deterministically",
            )

        return PaymentSimulationResult(
            order_id=order_id,
            outcome="PAID",
            reason_code="SIMULATED_APPROVAL",
            message="Simulated payment approved deterministically",
        )

    @staticmethod
    def _stable_bucket(order_id: str) -> int:
        """Map an opaque order_id deterministically onto [0, 99]."""
        digest = hashlib.sha256(order_id.encode("utf-8")).digest()
        return int.from_bytes(digest[:4], byteorder="big") % 100
