"""Environment-backed configuration for the Incident Management API."""

from dataclasses import dataclass
import os


@dataclass(frozen=True)
class Settings:
    """Runtime settings for DynamoDB tables, auth credentials, and logging."""

    incidents_table: str = "autorecover-incidents"
    audit_logs_table: str = "autorecover-audit-logs"
    recovery_actions_table: str = "autorecover-recovery-actions"
    incidents_status_gsi: str = "gsi-status-updated"
    actions_incident_gsi: str = "gsi-incident-id"
    default_page_size: int = 20
    max_page_size: int = 100
    dashboard_api_key: str = ""
    operator_api_key: str = ""
    log_level: str = "INFO"

    def __post_init__(self) -> None:
        if not self.incidents_table.strip():
            raise ValueError("incidents_table must be nonempty")
        if not self.audit_logs_table.strip():
            raise ValueError("audit_logs_table must be nonempty")
        if not self.recovery_actions_table.strip():
            raise ValueError("recovery_actions_table must be nonempty")
        if self.default_page_size < 1 or self.max_page_size < self.default_page_size:
            raise ValueError("Invalid pagination size limits")

    @classmethod
    def from_env(cls) -> "Settings":
        """Load settings from Lambda / process environment variables."""
        return cls(
            incidents_table=os.environ.get("INCIDENTS_TABLE", "autorecover-incidents"),
            audit_logs_table=os.environ.get("AUDIT_LOGS_TABLE", "autorecover-audit-logs"),
            recovery_actions_table=os.environ.get(
                "RECOVERY_ACTIONS_TABLE", "autorecover-recovery-actions"
            ),
            incidents_status_gsi=os.environ.get(
                "INCIDENTS_STATUS_GSI", "gsi-status-updated"
            ),
            actions_incident_gsi=os.environ.get(
                "ACTIONS_INCIDENT_GSI", "gsi-incident-id"
            ),
            default_page_size=int(os.environ.get("DEFAULT_PAGE_SIZE", "20")),
            max_page_size=int(os.environ.get("MAX_PAGE_SIZE", "100")),
            dashboard_api_key=os.environ.get("DASHBOARD_API_KEY", ""),
            operator_api_key=os.environ.get("OPERATOR_API_KEY", ""),
            log_level=os.environ.get("LOG_LEVEL", "INFO").upper(),
        )
