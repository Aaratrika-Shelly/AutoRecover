"""Configuration for AutoRecover Recovery Policy Engine."""

from dataclasses import dataclass
import os


@dataclass(frozen=True)
class PolicyEngineSettings:
    """Runtime settings for policy loading, guardrail persistence, and logging."""

    policies_table: str = "autorecover-policies"
    incidents_table: str = "autorecover-incidents"
    actions_table: str = "autorecover-recovery-actions"
    guardrails_table: str = "autorecover-policy-guardrails"
    routing_table: str = "autorecover-routing-config"
    routing_config_id: str = "inventory-routing"
    default_cooldown_seconds: int = 60
    default_max_retries: int = 2
    aws_region: str = "ap-south-1"
    log_level: str = "INFO"

    @classmethod
    def from_env(cls) -> "PolicyEngineSettings":
        """Build PolicyEngineSettings from environment variables."""
        return cls(
            policies_table=os.getenv("POLICIES_TABLE", "autorecover-policies"),
            incidents_table=os.getenv("INCIDENTS_TABLE", "autorecover-incidents"),
            actions_table=os.getenv("ACTIONS_TABLE", "autorecover-recovery-actions"),
            guardrails_table=os.getenv(
                "GUARDRAILS_TABLE", "autorecover-policy-guardrails"
            ),
            routing_table=os.getenv("ROUTING_TABLE", "autorecover-routing-config"),
            routing_config_id=os.getenv("ROUTING_CONFIG_ID", "inventory-routing"),
            default_cooldown_seconds=int(
                os.getenv("DEFAULT_COOLDOWN_SECONDS", "60")
            ),
            default_max_retries=int(os.getenv("DEFAULT_MAX_RETRIES", "2")),
            aws_region=os.getenv("AWS_REGION", "ap-south-1"),
            log_level=os.getenv("LOG_LEVEL", "INFO").upper(),
        )
