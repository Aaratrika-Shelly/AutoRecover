
import os
from dataclasses import dataclass


@dataclass
class Settings:
    routing_table: str
    inventory_a_function: str
    inventory_b_function: str
    aws_region: str
    log_level: str

    @classmethod
    def from_env(cls):
        return cls(
            routing_table=os.getenv(
                "ROUTING_TABLE",
                "autorecover-routing-config"
            ),
            inventory_a_function=os.getenv(
                "INVENTORY_A_FUNCTION",
                "autorecover-inventory-a"
            ),
            inventory_b_function=os.getenv(
                "INVENTORY_B_FUNCTION",
                "autorecover-inventory-b"
            ),
            aws_region=os.getenv(
                "AWS_REGION",
                "ap-south-1"
            ),
            log_level=os.getenv(
                "LOG_LEVEL",
                "INFO"
            )
        )
