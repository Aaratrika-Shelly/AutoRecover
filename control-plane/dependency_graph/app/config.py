"""Configuration for AutoRecover dependency graph and blast-radius analysis."""

from dataclasses import dataclass
import os


@dataclass(frozen=True)
class DependencyGraphSettings:
    """Runtime settings for DynamoDB routing-state lookups and logging."""

    routing_table: str = "autorecover-routing-config"
    routing_config_id: str = "inventory-routing"
    aws_region: str = "ap-south-1"
    log_level: str = "INFO"

    @classmethod
    def from_env(cls) -> "DependencyGraphSettings":
        """Load dependency graph settings from environment variables."""
        return cls(
            routing_table=os.getenv("ROUTING_TABLE", "autorecover-routing-config"),
            routing_config_id=os.getenv("ROUTING_CONFIG_ID", "inventory-routing"),
            aws_region=os.getenv("AWS_REGION", "ap-south-1"),
            log_level=os.getenv("LOG_LEVEL", "INFO").upper(),
        )
