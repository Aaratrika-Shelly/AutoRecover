"""Configuration loader for Payment Service."""

from dataclasses import dataclass
import os
from typing import Literal

SimulatedOutcomeMode = Literal["auto", "success", "failure"]
_VALID_OUTCOME_MODES = frozenset({"auto", "success", "failure"})


@dataclass(frozen=True)
class Settings:
    """Runtime settings loaded from AWS Lambda environment variables."""

    service_id: str = "payment-service"
    orders_table: str = "autorecover-orders"
    idempotency_table: str = "autorecover-payment-idempotency"
    inventory_function_arn: str = "autorecover-inventory-a"
    idempotency_expires_after_seconds: int = 86400
    simulated_outcome: SimulatedOutcomeMode = "auto"
    simulated_failure_rate_percent: int = 0
    log_level: str = "INFO"

    def __post_init__(self) -> None:
        if not self.service_id.strip():
            raise ValueError("service_id must be nonempty")
        if not self.orders_table.strip():
            raise ValueError("orders_table must be nonempty")
        if not self.idempotency_table.strip():
            raise ValueError("idempotency_table must be nonempty")
        if not self.inventory_function_arn.strip():
            raise ValueError("inventory_function_arn must be nonempty")
        if self.idempotency_expires_after_seconds <= 0:
            raise ValueError("idempotency_expires_after_seconds must be positive")
        if self.simulated_outcome not in _VALID_OUTCOME_MODES:
            raise ValueError(
                f"simulated_outcome must be one of {sorted(_VALID_OUTCOME_MODES)}"
            )
        if not 0 <= self.simulated_failure_rate_percent <= 100:
            raise ValueError("simulated_failure_rate_percent must be between 0 and 100")

    @classmethod
    def from_env(cls) -> "Settings":
        """Build Settings from AWS Lambda environment variables."""
        raw_mode = os.environ.get("SIMULATED_OUTCOME", "auto").strip().lower()
        return cls(
            service_id=os.environ.get("SERVICE_ID", "payment-service"),
            orders_table=os.environ.get("ORDERS_TABLE", "autorecover-orders"),
            idempotency_table=os.environ.get(
                "IDEMPOTENCY_TABLE", "autorecover-payment-idempotency"
            ),
            inventory_function_arn=os.environ.get(
                "INVENTORY_FUNCTION_ARN", "autorecover-inventory-a"
            ),
            idempotency_expires_after_seconds=int(
                os.environ.get("IDEMPOTENCY_EXPIRES_AFTER_SECONDS", "86400")
            ),
            simulated_outcome=raw_mode,  # type: ignore[arg-type]
            simulated_failure_rate_percent=int(
                os.environ.get("SIMULATED_FAILURE_RATE_PERCENT", "0")
            ),
            log_level=os.environ.get("LOG_LEVEL", "INFO").upper(),
        )
