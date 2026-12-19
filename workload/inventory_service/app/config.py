"""Configuration loader for Inventory Service instances."""

from dataclasses import dataclass
import os


@dataclass(frozen=True)
class Settings:
    """Runtime settings differentiating primary and standby Lambda instances."""

    service_id: str
    service_role: str
    inventory_table: str
    reservations_table: str
    log_level: str = "INFO"

    @classmethod
    def from_env(cls) -> "Settings":
        """Build Settings from AWS Lambda environment variables."""
        return cls(
            service_id=os.environ.get("SERVICE_ID", "inventory-a"),
            service_role=os.environ.get("SERVICE_ROLE", "primary"),
            inventory_table=os.environ.get("INVENTORY_TABLE", "autorecover-inventory"),
            reservations_table=os.environ.get(
                "RESERVATIONS_TABLE", "autorecover-reservations"
            ),
            log_level=os.environ.get("LOG_LEVEL", "INFO").upper(),
        )
