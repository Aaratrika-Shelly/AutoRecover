"""Environment configuration for the Inventory Router."""

from dataclasses import dataclass
import os


@dataclass(frozen=True)
class Settings:
    routing_table: str = "autorecover-routing-config"
    inventory_a_function: str = "autorecover-inventory-a"
    inventory_b_function: str = "autorecover-inventory-b"
    log_level: str = "INFO"

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            routing_table=os.environ.get("ROUTING_CONFIG_TABLE", "autorecover-routing-config"),
            inventory_a_function=os.environ.get("INVENTORY_A_FUNCTION", "autorecover-inventory-a"),
            inventory_b_function=os.environ.get("INVENTORY_B_FUNCTION", "autorecover-inventory-b"),
            log_level=os.environ.get("LOG_LEVEL", "INFO").upper(),
        )
