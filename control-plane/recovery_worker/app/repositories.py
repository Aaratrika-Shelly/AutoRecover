"""DynamoDB state, audit-log, recovery-action, and routing-config repositories."""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from uuid import uuid4

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import BotoCoreError, ClientError

from app.config import WorkerSettings

NON_TERMINAL_INCIDENT_STATUSES: tuple[str, ...] = (
    "DETECTED",
    "DIAGNOSING",
    "RECOVERING",
    "VERIFYING",
)

TERMINAL_INCIDENT_STATUSES: frozenset[str] = frozenset(
    {"RECOVERED", "RECOVERY_FAILED", "MANUAL_INTERVENTION_REQUIRED"}
)


class StateRepositoryError(RuntimeError):
    """Raised when control-plane DynamoDB state cannot be read or written."""


class ConditionalConflictError(StateRepositoryError):
    """Raised when an optimistic-concurrency or state-transition condition fails."""


def _normalize_dynamo(value: Any) -> Any:
    if isinstance(value, Decimal):
        return int(value) if value % 1 == 0 else float(value)
    if isinstance(value, dict):
        return {k: _normalize_dynamo(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_normalize_dynamo(entry) for entry in value]
    return value


def _to_dynamo_safe(value: Any) -> Any:
    """Convert Python floats to Decimal so boto3 DynamoDB resource accepts nested payloads."""
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, dict):
        return {k: _to_dynamo_safe(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_to_dynamo_safe(entry) for entry in value]
    return value


class ControlPlaneStateRepository:
    """Manages incidents, append-only audit logs, recovery actions, and routing config."""

    def __init__(
        self,
        *,
        dynamodb_resource: Any | None = None,
        settings: WorkerSettings | None = None,
    ) -> None:
        self.settings = settings or WorkerSettings.from_env()
        self.dynamodb = dynamodb_resource or boto3.resource(
            "dynamodb",
            region_name=self.settings.aws_region,
        )
        self.incidents_table = self.dynamodb.Table(self.settings.incidents_table)
        self.audit_logs_table = self.dynamodb.Table(self.settings.audit_logs_table)
        self.actions_table = self.dynamodb.Table(self.settings.actions_table)
        self.routing_table = self.dynamodb.Table(self.settings.routing_table)

    # ------------------------------------------------------------------
    # Incidents
    # ------------------------------------------------------------------

    def get_incident(self, incident_id: str) -> dict[str, Any] | None:
        """Read a single incident record with ConsistentRead=True."""
        try:
            response = self.incidents_table.get_item(
                Key={"incident_id": incident_id},
                ConsistentRead=True,
            )
        except (ClientError, BotoCoreError) as exc:
            raise StateRepositoryError(
                f"Failed to read incident '{incident_id}'."
            ) from exc
        item = response.get("Item")
        return _normalize_dynamo(item) if item else None

    def find_active_incident(self, root_service: str) -> dict[str, Any] | None:
        """Find the most recent non-terminal incident for ``root_service`` via GSI."""
        candidates: list[dict[str, Any]] = []
        for status in NON_TERMINAL_INCIDENT_STATUSES:
            try:
                response = self.incidents_table.query(
                    IndexName=self.settings.incidents_status_gsi,
                    KeyConditionExpression=Key("status").eq(status),
                    ScanIndexForward=False,
                    Limit=20,
                )
            except ClientError as exc:
                if exc.response.get("Error", {}).get("Code") == "ResourceNotFoundException":
                    continue
                raise StateRepositoryError(
                    f"Failed querying active incidents for status '{status}'."
                ) from exc
            except BotoCoreError as exc:
                raise StateRepositoryError(
                    f"Failed querying active incidents for status '{status}'."
                ) from exc

            for item in response.get("Items", []):
                normalized = _normalize_dynamo(item)
                if normalized.get("root_service") == root_service:
                    candidates.append(normalized)

        if not candidates:
            return None
        candidates.sort(
            key=lambda inc: (str(inc.get("updated_at", "")), str(inc.get("incident_id", ""))),
            reverse=True,
        )
        return candidates[0]

    def create_incident(self, incident: dict[str, Any]) -> dict[str, Any]:
        """Persist a new incident record conditionally (must not already exist)."""
        try:
            self.incidents_table.put_item(
                Item=_to_dynamo_safe(dict(incident)),
                ConditionExpression="attribute_not_exists(incident_id)",
            )
        except ClientError as exc:
            if (
                exc.response.get("Error", {}).get("Code")
                == "ConditionalCheckFailedException"
            ):
                raise ConditionalConflictError(
                    f"Incident '{incident.get('incident_id')}' already exists."
                ) from exc
            raise StateRepositoryError("Failed creating incident record.") from exc
        except BotoCoreError as exc:
            raise StateRepositoryError("Failed creating incident record.") from exc
        return dict(incident)

    def transition_incident_status(
        self,
        *,
        incident_id: str,
        expected_status: str,
        new_status: str,
        updated_at: str,
        blast_radius: list[str] | None = None,
        recovery_action_id: str | None = None,
        retry_count: int | None = None,
        summary: str | None = None,
        resolved_at: str | None = None,
    ) -> dict[str, Any]:
        """Conditionally transition an incident from ``expected_status`` to ``new_status``."""
        set_clauses = ["#status = :new_status", "updated_at = :updated_at"]
        expr_names: dict[str, str] = {"#status": "status"}
        expr_values: dict[str, Any] = {
            ":expected_status": expected_status,
            ":new_status": new_status,
            ":updated_at": updated_at,
        }

        if blast_radius is not None:
            set_clauses.append("blast_radius = :blast_radius")
            expr_values[":blast_radius"] = list(blast_radius)
        if recovery_action_id is not None:
            set_clauses.append("recovery_action_id = :recovery_action_id")
            expr_values[":recovery_action_id"] = recovery_action_id
        if retry_count is not None:
            set_clauses.append("retry_count = :retry_count")
            expr_values[":retry_count"] = int(retry_count)
        if summary is not None:
            set_clauses.append("summary = :summary")
            expr_values[":summary"] = summary
        if resolved_at is not None:
            set_clauses.append("resolved_at = :resolved_at")
            expr_values[":resolved_at"] = resolved_at

        try:
            response = self.incidents_table.update_item(
                Key={"incident_id": incident_id},
                UpdateExpression="SET " + ", ".join(set_clauses),
                ConditionExpression="#status = :expected_status",
                ExpressionAttributeNames=expr_names,
                ExpressionAttributeValues=expr_values,
                ReturnValues="ALL_NEW",
            )
        except ClientError as exc:
            if (
                exc.response.get("Error", {}).get("Code")
                == "ConditionalCheckFailedException"
            ):
                raise ConditionalConflictError(
                    f"Incident '{incident_id}' is no longer in status '{expected_status}'."
                ) from exc
            raise StateRepositoryError(
                f"Failed updating incident '{incident_id}'."
            ) from exc
        except BotoCoreError as exc:
            raise StateRepositoryError(
                f"Failed updating incident '{incident_id}'."
            ) from exc

        return _normalize_dynamo(response.get("Attributes", {}))

    def update_incident_blast_radius(
        self,
        *,
        incident_id: str,
        blast_radius: list[str],
        updated_at: str,
    ) -> None:
        """Persist computed blast_radius onto an active incident."""
        try:
            self.incidents_table.update_item(
                Key={"incident_id": incident_id},
                UpdateExpression="SET blast_radius = :blast_radius, updated_at = :updated_at",
                ConditionExpression="attribute_exists(incident_id)",
                ExpressionAttributeValues={
                    ":blast_radius": list(blast_radius),
                    ":updated_at": updated_at,
                },
            )
        except (ClientError, BotoCoreError) as exc:
            raise StateRepositoryError(
                f"Failed updating blast_radius on incident '{incident_id}'."
            ) from exc

    # ------------------------------------------------------------------
    # Append-only Audit Logs
    # ------------------------------------------------------------------

    def append_audit_log(
        self,
        *,
        incident_id: str,
        operation: str,
        outcome: str,
        occurred_at: str,
        actor: str = "recovery-worker",
        action_id: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Write an immutable append-only audit entry to autorecover-audit-logs."""
        audit_id = f"audit-{uuid4().hex[:10]}"
        sort_key = f"{occurred_at}#{audit_id}"
        item: dict[str, Any] = {
            "incident_id": incident_id,
            "occurred_at#audit_id": sort_key,
            "audit_id": audit_id,
            "action_id": action_id,
            "actor": actor,
            "operation": operation,
            "occurred_at": occurred_at,
            "outcome": outcome,
            "details": _to_dynamo_safe(dict(details or {})),
        }
        try:
            self.audit_logs_table.put_item(
                Item=item,
                ConditionExpression="attribute_not_exists(incident_id) AND attribute_not_exists(#sk)",
                ExpressionAttributeNames={"#sk": "occurred_at#audit_id"},
            )
        except (ClientError, BotoCoreError) as exc:
            raise StateRepositoryError(
                f"Failed appending audit log for incident '{incident_id}'."
            ) from exc
        return item

    # ------------------------------------------------------------------
    # Recovery Actions
    # ------------------------------------------------------------------

    def get_latest_incident_action(self, incident_id: str) -> dict[str, Any] | None:
        """Retrieve the most recent RecoveryAction record for an incident."""
        try:
            response = self.actions_table.query(
                IndexName=self.settings.actions_incident_gsi,
                KeyConditionExpression=Key("incident_id").eq(incident_id),
                ScanIndexForward=False,
                Limit=5,
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ResourceNotFoundException":
                return None
            raise StateRepositoryError(
                f"Failed querying recovery actions for '{incident_id}'."
            ) from exc
        except BotoCoreError as exc:
            raise StateRepositoryError(
                f"Failed querying recovery actions for '{incident_id}'."
            ) from exc

        items = [_normalize_dynamo(item) for item in response.get("Items", [])]
        if not items:
            return None
        items.sort(
            key=lambda a: (int(a.get("attempt_number", 0)), str(a.get("requested_at", ""))),
            reverse=True,
        )
        return items[0]

    def update_action_status(
        self,
        *,
        action_id: str,
        expected_status: str,
        new_status: str,
        timestamp: str,
        message: str,
    ) -> dict[str, Any]:
        """Conditionally advance a RecoveryAction lifecycle status."""
        set_clauses = ["#status = :new_status", "message = :message"]
        expr_values: dict[str, Any] = {
            ":expected_status": expected_status,
            ":new_status": new_status,
            ":message": message,
        }
        if new_status == "RUNNING":
            set_clauses.append("started_at = :ts")
            expr_values[":ts"] = timestamp
        elif new_status in {"SUCCEEDED", "FAILED"}:
            set_clauses.append("completed_at = :ts")
            expr_values[":ts"] = timestamp

        try:
            response = self.actions_table.update_item(
                Key={"action_id": action_id},
                UpdateExpression="SET " + ", ".join(set_clauses),
                ConditionExpression="#status = :expected_status",
                ExpressionAttributeNames={"#status": "status"},
                ExpressionAttributeValues=expr_values,
                ReturnValues="ALL_NEW",
            )
        except ClientError as exc:
            if (
                exc.response.get("Error", {}).get("Code")
                == "ConditionalCheckFailedException"
            ):
                raise ConditionalConflictError(
                    f"Recovery action '{action_id}' is no longer in status '{expected_status}'."
                ) from exc
            raise StateRepositoryError(
                f"Failed updating recovery action '{action_id}'."
            ) from exc
        except BotoCoreError as exc:
            raise StateRepositoryError(
                f"Failed updating recovery action '{action_id}'."
            ) from exc

        return _normalize_dynamo(response.get("Attributes", {}))

    # ------------------------------------------------------------------
    # Routing Config & Concurrency Locks
    # ------------------------------------------------------------------

    def get_routing_config(self) -> dict[str, Any] | None:
        """Read autorecover-routing-config with ConsistentRead=True."""
        try:
            response = self.routing_table.get_item(
                Key={"config_id": self.settings.routing_config_id},
                ConsistentRead=True,
            )
        except (ClientError, BotoCoreError) as exc:
            raise StateRepositoryError("Failed reading routing configuration.") from exc
        item = response.get("Item")
        return _normalize_dynamo(item) if item else None

    def acquire_recovery_lock(
        self,
        *,
        incident_id: str,
        now_iso: str,
        lock_expires_at: str,
    ) -> tuple[bool, dict[str, Any] | None]:
        """Acquire optimistic service-level lock on autorecover-routing-config."""
        current = self.get_routing_config()
        if current is None:
            return False, None

        expected_version = int(current.get("version", 1))
        try:
            response = self.routing_table.update_item(
                Key={"config_id": self.settings.routing_config_id},
                UpdateExpression=(
                    "SET active_incident_id = :incident_id, "
                    "lock_expires_at = :lock_expires_at, "
                    "version = :next_version, "
                    "updated_at = :now_iso, "
                    "updated_by = :actor"
                ),
                ConditionExpression=(
                    "version = :expected_version AND ("
                    "attribute_not_exists(active_incident_id) "
                    "OR active_incident_id = :null_val "
                    "OR active_incident_id = :incident_id "
                    "OR attribute_not_exists(lock_expires_at) "
                    "OR lock_expires_at = :null_val "
                    "OR lock_expires_at <= :now_iso"
                    ")"
                ),
                ExpressionAttributeValues={
                    ":expected_version": expected_version,
                    ":next_version": expected_version + 1,
                    ":incident_id": incident_id,
                    ":lock_expires_at": lock_expires_at,
                    ":now_iso": now_iso,
                    ":actor": "recovery-worker",
                    ":null_val": None,
                },
                ReturnValues="ALL_NEW",
            )
        except ClientError as exc:
            if (
                exc.response.get("Error", {}).get("Code")
                == "ConditionalCheckFailedException"
            ):
                return False, current
            raise StateRepositoryError("Failed acquiring recovery lock.") from exc
        except BotoCoreError as exc:
            raise StateRepositoryError("Failed acquiring recovery lock.") from exc

        return True, _normalize_dynamo(response.get("Attributes", {}))

    def release_recovery_lock(self, *, incident_id: str, now_iso: str) -> None:
        """Release active_incident_id lock if still owned by ``incident_id``."""
        current = self.get_routing_config()
        if not current or current.get("active_incident_id") != incident_id:
            return
        expected_version = int(current.get("version", 1))
        try:
            self.routing_table.update_item(
                Key={"config_id": self.settings.routing_config_id},
                UpdateExpression=(
                    "SET active_incident_id = :null_val, "
                    "lock_expires_at = :null_val, "
                    "version = :next_version, "
                    "updated_at = :now_iso, "
                    "updated_by = :actor"
                ),
                ConditionExpression="version = :expected_version AND active_incident_id = :incident_id",
                ExpressionAttributeValues={
                    ":expected_version": expected_version,
                    ":next_version": expected_version + 1,
                    ":incident_id": incident_id,
                    ":now_iso": now_iso,
                    ":actor": "recovery-worker",
                    ":null_val": None,
                },
            )
        except ClientError as exc:
            if (
                exc.response.get("Error", {}).get("Code")
                == "ConditionalCheckFailedException"
            ):
                return
            raise StateRepositoryError("Failed releasing recovery lock.") from exc
        except BotoCoreError as exc:
            raise StateRepositoryError("Failed releasing recovery lock.") from exc

    def open_circuit_breaker(
        self,
        *,
        target_service: str,
        incident_id: str,
        now_iso: str,
        cooldown_until_iso: str,
        reason: str,
    ) -> dict[str, Any]:
        """Set targets[target_service].circuit_breaker_state = OPEN conditionally."""
        current = self.get_routing_config()
        if current is None:
            raise StateRepositoryError("Routing configuration not found.")

        expected_version = int(current.get("version", 1))
        targets = dict(current.get("targets") or {})
        prev_target = dict(targets.get(target_service) or {})
        failure_count = int(prev_target.get("failure_count", 0)) + 1
        targets[target_service] = {
            "circuit_breaker_state": "OPEN",
            "failure_count": failure_count,
            "opened_at": now_iso,
            "cooldown_until": cooldown_until_iso,
        }

        try:
            response = self.routing_table.update_item(
                Key={"config_id": self.settings.routing_config_id},
                UpdateExpression=(
                    "SET targets = :targets, "
                    "version = :next_version, "
                    "updated_at = :now_iso, "
                    "updated_by = :actor, "
                    "reason = :reason"
                ),
                ConditionExpression="version = :expected_version AND active_incident_id = :incident_id",
                ExpressionAttributeValues={
                    ":targets": targets,
                    ":expected_version": expected_version,
                    ":next_version": expected_version + 1,
                    ":incident_id": incident_id,
                    ":now_iso": now_iso,
                    ":actor": "recovery-worker",
                    ":reason": reason,
                },
                ReturnValues="ALL_NEW",
            )
        except ClientError as exc:
            if (
                exc.response.get("Error", {}).get("Code")
                == "ConditionalCheckFailedException"
            ):
                raise ConditionalConflictError(
                    "Routing configuration version or lock changed while opening circuit breaker."
                ) from exc
            raise StateRepositoryError("Failed opening circuit breaker.") from exc
        except BotoCoreError as exc:
            raise StateRepositoryError("Failed opening circuit breaker.") from exc

        return _normalize_dynamo(response.get("Attributes", {}))

    def execute_inventory_failover(
        self,
        *,
        expected_active: str,
        new_active: str,
        incident_id: str,
        now_iso: str,
        cooldown_until_iso: str,
        reason: str,
    ) -> dict[str, Any]:
        """Atomically flip active_inventory -> new_active using version + lock check."""
        current = self.get_routing_config()
        if current is None:
            raise StateRepositoryError("Routing configuration not found.")

        expected_version = int(current.get("version", 1))
        targets = dict(current.get("targets") or {})
        targets[new_active] = {
            "circuit_breaker_state": "CLOSED",
            "failure_count": 0,
            "opened_at": None,
            "cooldown_until": None,
        }

        try:
            response = self.routing_table.update_item(
                Key={"config_id": self.settings.routing_config_id},
                UpdateExpression=(
                    "SET active_inventory = :new_active, "
                    "standby_inventory = :expected_active, "
                    "targets = :targets, "
                    "cooldown_until = :cooldown_until, "
                    "version = :next_version, "
                    "updated_at = :now_iso, "
                    "updated_by = :actor, "
                    "reason = :reason"
                ),
                ConditionExpression=(
                    "version = :expected_version "
                    "AND active_incident_id = :incident_id "
                    "AND active_inventory = :expected_active"
                ),
                ExpressionAttributeValues={
                    ":new_active": new_active,
                    ":expected_active": expected_active,
                    ":targets": targets,
                    ":cooldown_until": cooldown_until_iso,
                    ":expected_version": expected_version,
                    ":next_version": expected_version + 1,
                    ":incident_id": incident_id,
                    ":now_iso": now_iso,
                    ":actor": "recovery-worker",
                    ":reason": reason,
                },
                ReturnValues="ALL_NEW",
            )
        except ClientError as exc:
            if (
                exc.response.get("Error", {}).get("Code")
                == "ConditionalCheckFailedException"
            ):
                raise ConditionalConflictError(
                    "Concurrent routing change or lock loss prevented inventory failover."
                ) from exc
            raise StateRepositoryError("Failed updating inventory routing.") from exc
        except BotoCoreError as exc:
            raise StateRepositoryError("Failed updating inventory routing.") from exc

        return _normalize_dynamo(response.get("Attributes", {}))
