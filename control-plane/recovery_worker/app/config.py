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
        )
