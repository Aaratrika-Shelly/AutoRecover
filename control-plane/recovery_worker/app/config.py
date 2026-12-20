"""Configuration for Recovery Worker event ingestion and deduplication."""

from dataclasses import dataclass, field
import json
import os
from typing import Any


@dataclass(frozen=True)
class AlarmMappingRule:
    """Maps a CloudWatch alarm name to normalized incident metadata."""

    root_service: str
    failure_type: str
    severity: str


DEFAULT_ALARM_MAPPINGS: dict[str, AlarmMappingRule] = {
    "autorecover-inventory-a-high-latency": AlarmMappingRule(
        root_service="inventory-a",
        failure_type="HIGH_LATENCY",
        severity="HIGH",
    ),
    "autorecover-inventory-a-high-error-rate": AlarmMappingRule(
        root_service="inventory-a",
        failure_type="HIGH_ERROR_RATE",
        severity="CRITICAL",
    ),
    "autorecover-inventory-a-throttling": AlarmMappingRule(
        root_service="inventory-a",
        failure_type="THROTTLING",
        severity="HIGH",
    ),
    "autorecover-inventory-a-errors": AlarmMappingRule(
        root_service="inventory-a",
        failure_type="HIGH_ERROR_RATE",
        severity="HIGH",
    ),
    "autorecover-inventory-b-high-error-rate": AlarmMappingRule(
        root_service="inventory-b",
        failure_type="HIGH_ERROR_RATE",
        severity="MEDIUM",
    ),
}


def _load_alarm_mappings(raw_json: str | None) -> dict[str, AlarmMappingRule]:
    mappings = dict(DEFAULT_ALARM_MAPPINGS)
    if not raw_json:
        return mappings
    parsed: dict[str, dict[str, Any]] = json.loads(raw_json)
    for alarm_name, entry in parsed.items():
        mappings[alarm_name] = AlarmMappingRule(
            root_service=entry["root_service"],
            failure_type=entry["failure_type"],
            severity=entry["severity"],
        )
    return mappings


@dataclass(frozen=True)
class WorkerSettings:
    """Runtime settings loaded from Lambda environment variables."""

    event_dedup_table: str = "autorecover-event-dedup"
    dedup_ttl_seconds: int = 900
    lease_seconds: int = 60
    alarm_prefix: str = "autorecover-"
    log_level: str = "INFO"
    alarm_mappings: dict[str, AlarmMappingRule] = field(
        default_factory=lambda: dict(DEFAULT_ALARM_MAPPINGS)
    )
    aws_region: str = "ap-south-1"
    routing_table: str = "autorecover-routing-config"
    routing_config_id: str = "inventory-routing"
    incidents_table: str = "autorecover-incidents"
    incidents_status_gsi: str = "gsi-status-updated"
    audit_logs_table: str = "autorecover-audit-logs"
    actions_table: str = "autorecover-recovery-actions"
    actions_incident_gsi: str = "gsi-incident-id"
    policies_table: str = "autorecover-policies"
    guardrails_table: str = "autorecover-policy-guardrails"
    inventory_a_function: str = "autorecover-inventory-a"
    inventory_b_function: str = "autorecover-inventory-b"
    workload_checkout_url: str = ""
    verification_sku: str = "SKU-123"
    verification_timeout_seconds: float = 5.0
    verification_max_attempts: int = 2
    health_check_timeout_seconds: float = 5.0
    recovery_lock_seconds: int = 60
    default_cooldown_seconds: int = 60
    default_max_retries: int = 2

    @classmethod
    def from_env(cls) -> "WorkerSettings":
        """Build WorkerSettings from environment variables."""
        return cls(
            event_dedup_table=os.environ.get(
                "EVENT_DEDUP_TABLE", "autorecover-event-dedup"
            ),
            dedup_ttl_seconds=int(os.environ.get("DEDUP_TTL_SECONDS", "900")),
            lease_seconds=int(os.environ.get("LEASE_SECONDS", "60")),
            alarm_prefix=os.environ.get("ALARM_PREFIX", "autorecover-"),
            log_level=os.environ.get("LOG_LEVEL", "INFO").upper(),
            alarm_mappings=_load_alarm_mappings(os.environ.get("ALARM_MAPPING_JSON")),
            aws_region=(
                os.environ.get("AWS_REGION")
                or os.environ.get("AWS_DEFAULT_REGION")
                or "ap-south-1"
            ),
            routing_table=os.environ.get(
                "ROUTING_TABLE", "autorecover-routing-config"
            ),
            routing_config_id=os.environ.get(
                "ROUTING_CONFIG_ID", "inventory-routing"
            ),
            incidents_table=os.environ.get(
                "INCIDENTS_TABLE", "autorecover-incidents"
            ),
            incidents_status_gsi=os.environ.get(
                "INCIDENTS_STATUS_GSI", "gsi-status-updated"
            ),
            audit_logs_table=os.environ.get(
                "AUDIT_LOGS_TABLE", "autorecover-audit-logs"
            ),
            actions_table=os.environ.get(
                "ACTIONS_TABLE", "autorecover-recovery-actions"
            ),
            actions_incident_gsi=os.environ.get(
                "ACTIONS_INCIDENT_GSI", "gsi-incident-id"
            ),
            policies_table=os.environ.get("POLICIES_TABLE", "autorecover-policies"),
            guardrails_table=os.environ.get(
                "GUARDRAILS_TABLE", "autorecover-policy-guardrails"
            ),
            inventory_a_function=os.environ.get(
                "INVENTORY_A_FUNCTION", "autorecover-inventory-a"
            ),
            inventory_b_function=os.environ.get(
                "INVENTORY_B_FUNCTION", "autorecover-inventory-b"
            ),
            workload_checkout_url=os.environ.get("WORKLOAD_CHECKOUT_URL", ""),
            verification_sku=os.environ.get("VERIFICATION_SKU", "SKU-123"),
            verification_timeout_seconds=float(
                os.environ.get("VERIFICATION_TIMEOUT_SECONDS", "5.0")
            ),
            verification_max_attempts=int(
                os.environ.get("VERIFICATION_MAX_ATTEMPTS", "2")
            ),
            health_check_timeout_seconds=float(
                os.environ.get("HEALTH_CHECK_TIMEOUT_SECONDS", "5.0")
            ),
            recovery_lock_seconds=int(
                os.environ.get("RECOVERY_LOCK_SECONDS", "60")
            ),
            default_cooldown_seconds=int(
                os.environ.get("DEFAULT_COOLDOWN_SECONDS", "60")
            ),
            default_max_retries=int(os.environ.get("DEFAULT_MAX_RETRIES", "2")),
        )
