"""Read-only DynamoDB repositories using bounded GSI queries (no table Scans)."""

from decimal import Decimal
import logging
from typing import Any
from uuid import uuid4

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import BotoCoreError, ClientError
from pydantic import ValidationError

from app.config import Settings
from app.exceptions import RepositoryError
from app.models.actions import RecoveryActionRecord
from app.models.control_plane import (
    EvaluationMode,
    EvaluationRunRecord,
    InventoryRoutingResponse,
)
from app.models.incidents import (
    ALL_INCIDENT_STATUSES,
    AuditLogRecord,
    IncidentRecord,
    IncidentStatus,
)
from app.repositories.pagination import (
    decode_action_cursor,
    decode_incident_cursor,
    encode_action_cursor,
    encode_incident_cursor,
)

_LOGGER = logging.getLogger("autorecover.control_plane_api")


def _normalize_value(value: Any) -> Any:
    """Convert DynamoDB Decimal numbers cleanly to JSON-native int or float."""
    if isinstance(value, Decimal):
        return int(value) if value % 1 == 0 else float(value)
    if isinstance(value, dict):
        return {k: _normalize_value(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_normalize_value(entry) for entry in value]
    return value


def _to_dynamo_safe(value: Any) -> Any:
    """Convert Python floats to Decimal for boto3 DynamoDB persistence."""
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, dict):
        return {k: _to_dynamo_safe(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_to_dynamo_safe(entry) for entry in value]
    return value


def _extract_incident_key(record: IncidentRecord) -> dict[str, str]:
    return {
        "incident_id": record.incident_id,
        "status": record.status,
        "updated_at": record.updated_at,
    }


def _extract_string_key_subset(
    raw_key: dict[str, Any] | None,
    attrs: tuple[str, ...],
) -> dict[str, str] | None:
    if not isinstance(raw_key, dict):
        return None
    extracted: dict[str, str] = {}
    for attr in attrs:
        val = raw_key.get(attr)
        if not isinstance(val, str) or not val:
            return None
        extracted[attr] = val
    return extracted


class DynamoDBIncidentRepository:
    """Bounded read-only repository over autorecover-incidents and autorecover-audit-logs."""

    def __init__(
        self,
        *,
        incidents_table: Any,
        audit_logs_table: Any,
        status_gsi_name: str = "gsi-status-updated",
    ) -> None:
        self._incidents_table = incidents_table
        self._audit_logs_table = audit_logs_table
        self._status_gsi_name = status_gsi_name

    def get_incident(self, incident_id: str) -> IncidentRecord | None:
        try:
            response = self._incidents_table.get_item(
                Key={"incident_id": incident_id},
                ConsistentRead=True,
            )
        except (ClientError, BotoCoreError) as exc:
            _LOGGER.exception("Failed reading incident from DynamoDB")
            raise RepositoryError() from exc

        item = response.get("Item")
        if not item:
            return None
        try:
            return IncidentRecord.model_validate(_normalize_value(item))
        except ValidationError as exc:
            _LOGGER.error("Stored incident record failed schema validation: %s", exc)
            raise RepositoryError("Stored incident record is invalid", status_code=500) from exc

    def list_incidents(
        self,
        *,
        limit: int,
        status: IncidentStatus | None = None,
        next_token: str | None = None,
    ) -> tuple[list[IncidentRecord], str | None]:
        if status is not None:
            return self._query_single_status(
                status=status,
                limit=limit,
                next_token=next_token,
            )
        return self._query_all_statuses_bounded(
            limit=limit,
            next_token=next_token,
        )

    def _query_single_status(
        self,
        *,
        status: IncidentStatus,
        limit: int,
        next_token: str | None,
    ) -> tuple[list[IncidentRecord], str | None]:
        start_key: dict[str, str] | None = None
        if next_token is not None:
            decoded = decode_incident_cursor(next_token, expected_status=status)
            start_key = decoded.get(status)

        kwargs: dict[str, Any] = {
            "IndexName": self._status_gsi_name,
            "KeyConditionExpression": Key("status").eq(status),
            "ScanIndexForward": False,
            "Limit": limit,
        }
        if start_key is not None:
            kwargs["ExclusiveStartKey"] = start_key

        try:
            response = self._incidents_table.query(**kwargs)
        except (ClientError, BotoCoreError) as exc:
            _LOGGER.exception("Failed querying incidents GSI for status=%s", status)
            raise RepositoryError() from exc

        records = [self._validate_incident(item) for item in response.get("Items", [])]
        last_key = _extract_string_key_subset(
            response.get("LastEvaluatedKey"),
            ("incident_id", "status", "updated_at"),
        )
        out_token = (
            encode_incident_cursor(status=status, keys={status: last_key})
            if last_key is not None
            else None
        )
        return records, out_token

    def _query_all_statuses_bounded(
        self,
        *,
        limit: int,
        next_token: str | None,
    ) -> tuple[list[IncidentRecord], str | None]:
        # Strictly uses gsi-status-updated Query per canonical status partition (never Scan).
        if next_token is not None:
            incoming_keys = decode_incident_cursor(next_token, expected_status=None)
            target_statuses = [
                s for s in ALL_INCIDENT_STATUSES if s in incoming_keys
            ]
        else:
            incoming_keys = {}
            target_statuses = list(ALL_INCIDENT_STATUSES)

        partition_items: dict[str, list[IncidentRecord]] = {}
        partition_last_keys: dict[str, dict[str, str] | None] = {}
        candidates: list[IncidentRecord] = []

        for current_status in target_statuses:
            kwargs: dict[str, Any] = {
                "IndexName": self._status_gsi_name,
                "KeyConditionExpression": Key("status").eq(current_status),
                "ScanIndexForward": False,
                "Limit": limit,
            }
            start_key = incoming_keys.get(current_status)
            if start_key is not None:
                kwargs["ExclusiveStartKey"] = start_key

            try:
                response = self._incidents_table.query(**kwargs)
            except (ClientError, BotoCoreError) as exc:
                _LOGGER.exception(
                    "Failed querying incidents GSI for status=%s", current_status
                )
                raise RepositoryError() from exc

            validated = [
                self._validate_incident(item) for item in response.get("Items", [])
            ]
            partition_items[current_status] = validated
            partition_last_keys[current_status] = _extract_string_key_subset(
                response.get("LastEvaluatedKey"),
                ("incident_id", "status", "updated_at"),
            )
            candidates.extend(validated)

        candidates.sort(
            key=lambda inc: (inc.updated_at, inc.incident_id),
            reverse=True,
        )
        page = candidates[:limit]
        consumed_ids_by_status: dict[str, set[str]] = {s: set() for s in target_statuses}
        for record in page:
            consumed_ids_by_status[record.status].add(record.incident_id)

        next_keys: dict[str, dict[str, str] | None] = {}
        for current_status in target_statuses:
            fetched = partition_items[current_status]
            consumed_ids = consumed_ids_by_status[current_status]
            has_overflow = len(consumed_ids) < len(fetched)

            if has_overflow:
                consumed_in_order = [
                    rec for rec in fetched if rec.incident_id in consumed_ids
                ]
                if consumed_in_order:
                    next_keys[current_status] = _extract_incident_key(
                        consumed_in_order[-1]
                    )
                else:
                    # Preserve prior cursor key (or None to restart partition from top)
                    # so unconsumed items are never skipped.
                    next_keys[current_status] = incoming_keys.get(current_status)
            else:
                last_key = partition_last_keys[current_status]
                if last_key is not None:
                    next_keys[current_status] = last_key

        out_token = (
            encode_incident_cursor(status=None, keys=next_keys)
            if next_keys
            else None
        )
        return page, out_token

    def list_audit_logs(self, incident_id: str) -> list[AuditLogRecord]:
        try:
            response = self._audit_logs_table.query(
                KeyConditionExpression=Key("incident_id").eq(incident_id),
                ScanIndexForward=True,
            )
            items = list(response.get("Items", []))
            while response.get("LastEvaluatedKey"):
                response = self._audit_logs_table.query(
                    KeyConditionExpression=Key("incident_id").eq(incident_id),
                    ScanIndexForward=True,
                    ExclusiveStartKey=response["LastEvaluatedKey"],
                )
                items.extend(response.get("Items", []))
        except (ClientError, BotoCoreError) as exc:
            _LOGGER.exception("Failed querying audit logs for incident")
            raise RepositoryError() from exc

        records: list[AuditLogRecord] = []
        for item in items:
            try:
                records.append(AuditLogRecord.model_validate(_normalize_value(item)))
            except ValidationError as exc:
                _LOGGER.error("Stored audit log failed schema validation: %s", exc)
                raise RepositoryError(
                    "Stored audit log record is invalid", status_code=500
                ) from exc
        return records

    def append_audit_log(
        self,
        *,
        incident_id: str,
        operation: str,
        outcome: str,
        occurred_at: str,
        actor: str = "operator",
        action_id: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> AuditLogRecord:
        audit_id = f"audit-{uuid4().hex[:10]}"
        item = {
            "incident_id": incident_id,
            "occurred_at#audit_id": f"{occurred_at}#{audit_id}",
            "audit_id": audit_id,
            "action_id": action_id,
            "actor": actor,
            "operation": operation,
            "occurred_at": occurred_at,
            "outcome": outcome,
            "details": _to_dynamo_safe(dict(details or {})),
        }
        try:
            self._audit_logs_table.put_item(
                Item=item,
                ConditionExpression="attribute_not_exists(incident_id) AND attribute_not_exists(#sk)",
                ExpressionAttributeNames={"#sk": "occurred_at#audit_id"},
            )
        except (ClientError, BotoCoreError) as exc:
            _LOGGER.exception("Failed appending audit log entry")
            raise RepositoryError() from exc
        return AuditLogRecord.model_validate(_normalize_value(item))

    @staticmethod
    def _validate_incident(raw: dict[str, Any]) -> IncidentRecord:
        try:
            return IncidentRecord.model_validate(_normalize_value(raw))
        except ValidationError as exc:
            _LOGGER.error("Stored incident record failed schema validation: %s", exc)
            raise RepositoryError(
                "Stored incident record is invalid", status_code=500
            ) from exc


class DynamoDBRecoveryActionRepository:
    """Read-only repository over autorecover-recovery-actions (matches PR #28 schema)."""

    def __init__(
        self,
        *,
        actions_table: Any,
        incident_gsi_name: str = "gsi-incident-id",
    ) -> None:
        self._actions_table = actions_table
        self._incident_gsi_name = incident_gsi_name

    def get_action(self, action_id: str) -> RecoveryActionRecord | None:
        try:
            response = self._actions_table.get_item(
                Key={"action_id": action_id},
                ConsistentRead=True,
            )
        except (ClientError, BotoCoreError) as exc:
            _LOGGER.exception("Failed reading recovery action from DynamoDB")
            raise RepositoryError() from exc

        item = response.get("Item")
        if not item:
            return None
        return self._validate_action(item)

    def list_actions_for_incident(
        self,
        *,
        incident_id: str,
        limit: int,
        next_token: str | None = None,
    ) -> tuple[list[RecoveryActionRecord], str | None]:
        start_key: dict[str, str] | None = None
        if next_token is not None:
            start_key = decode_action_cursor(
                next_token,
                expected_incident_id=incident_id,
            )

        kwargs: dict[str, Any] = {
            "IndexName": self._incident_gsi_name,
            "KeyConditionExpression": Key("incident_id").eq(incident_id),
            "ScanIndexForward": False,
            "Limit": limit,
        }
        if start_key is not None:
            kwargs["ExclusiveStartKey"] = start_key

        try:
            response = self._actions_table.query(**kwargs)
        except (ClientError, BotoCoreError) as exc:
            _LOGGER.exception("Failed querying recovery actions for incident")
            raise RepositoryError() from exc

        records = [self._validate_action(item) for item in response.get("Items", [])]
        last_key = _extract_string_key_subset(
            response.get("LastEvaluatedKey"),
            ("action_id", "incident_id", "requested_at"),
        )
        out_token = (
            encode_action_cursor(incident_id=incident_id, last_evaluated_key=last_key)
            if last_key is not None
            else None
        )
        return records, out_token

    def find_action_by_operator_key(
        self,
        *,
        incident_id: str,
        operator_idempotency_key: str,
    ) -> RecoveryActionRecord | None:
        actions, _ = self.list_actions_for_incident(
            incident_id=incident_id,
            limit=100,
        )
        for action in actions:
            if (
                action.operator_idempotency_key == operator_idempotency_key
                or action.idempotency_key == operator_idempotency_key
            ):
                return action
        return None

    def attach_operator_idempotency_key(
        self,
        *,
        action_id: str,
        operator_idempotency_key: str,
    ) -> None:
        try:
            self._actions_table.update_item(
                Key={"action_id": action_id},
                UpdateExpression="SET operator_idempotency_key = :key",
                ConditionExpression="attribute_exists(action_id)",
                ExpressionAttributeValues={":key": operator_idempotency_key},
            )
        except (ClientError, BotoCoreError) as exc:
            _LOGGER.exception("Failed attaching operator idempotency key")
            raise RepositoryError() from exc

    @staticmethod
    def _validate_action(raw: dict[str, Any]) -> RecoveryActionRecord:
        try:
            return RecoveryActionRecord.model_validate(_normalize_value(raw))
        except ValidationError as exc:
            _LOGGER.error("Stored recovery action failed schema validation: %s", exc)
            raise RepositoryError(
                "Stored recovery action record is invalid", status_code=500
            ) from exc


class DynamoDBRoutingConfigRepository:
    """Read-only repository over autorecover-routing-config with ConsistentRead=True."""

    def __init__(
        self,
        *,
        routing_table: Any,
        config_id: str = "inventory-routing",
    ) -> None:
        self._routing_table = routing_table
        self._config_id = config_id

    def get_routing_config(self) -> InventoryRoutingResponse | None:
        try:
            response = self._routing_table.get_item(
                Key={"config_id": self._config_id},
                ConsistentRead=True,
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ResourceNotFoundException":
                return None
            _LOGGER.exception("Failed reading routing configuration")
            raise RepositoryError() from exc
        except BotoCoreError as exc:
            _LOGGER.exception("Failed reading routing configuration")
            raise RepositoryError() from exc

        item = response.get("Item")
        if not item:
            return None
        try:
            return InventoryRoutingResponse.model_validate(_normalize_value(item))
        except ValidationError as exc:
            _LOGGER.error("Stored routing configuration failed validation: %s", exc)
            raise RepositoryError(
                "Stored routing configuration is invalid", status_code=500
            ) from exc


class DynamoDBEvaluationRunRepository:
    """Repository over autorecover-evaluation-runs using gsi-mode-started (no Scans)."""

    def __init__(
        self,
        *,
        runs_table: Any,
        mode_gsi_name: str = "gsi-mode-started",
    ) -> None:
        self._runs_table = runs_table
        self._mode_gsi_name = mode_gsi_name

    def get_run(self, run_id: str) -> EvaluationRunRecord | None:
        try:
            response = self._runs_table.get_item(
                Key={"run_id": run_id},
                ConsistentRead=True,
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ResourceNotFoundException":
                return None
            _LOGGER.exception("Failed reading evaluation run")
            raise RepositoryError() from exc
        except BotoCoreError as exc:
            _LOGGER.exception("Failed reading evaluation run")
            raise RepositoryError() from exc

        item = response.get("Item")
        if not item:
            return None
        return self._validate_run(item)

    def list_runs(
        self,
        *,
        mode: EvaluationMode | None = None,
        limit: int = 50,
    ) -> list[EvaluationRunRecord]:
        target_modes: tuple[EvaluationMode, ...] = (
            (mode,) if mode is not None else ("BASELINE", "AUTORECOVER")
        )
        runs: list[EvaluationRunRecord] = []
        for current_mode in target_modes:
            try:
                response = self._runs_table.query(
                    IndexName=self._mode_gsi_name,
                    KeyConditionExpression=Key("mode").eq(current_mode),
                    ScanIndexForward=False,
                    Limit=limit,
                )
            except ClientError as exc:
                if exc.response.get("Error", {}).get("Code") == "ResourceNotFoundException":
                    continue
                _LOGGER.exception("Failed querying evaluation runs for mode=%s", current_mode)
                raise RepositoryError() from exc
            except BotoCoreError as exc:
                _LOGGER.exception("Failed querying evaluation runs for mode=%s", current_mode)
                raise RepositoryError() from exc

            for item in response.get("Items", []):
                runs.append(self._validate_run(item))

        runs.sort(key=lambda r: (r.started_at, r.run_id), reverse=True)
        return runs[:limit]

    def put_run(self, run: EvaluationRunRecord) -> EvaluationRunRecord:
        payload = _to_dynamo_safe(run.model_dump(exclude_none=True))
        try:
            self._runs_table.put_item(
                Item=payload,
                ConditionExpression="attribute_not_exists(run_id)",
            )
        except (ClientError, BotoCoreError) as exc:
            _LOGGER.exception("Failed persisting evaluation run")
            raise RepositoryError() from exc
        return run

    def update_run_status(
        self,
        *,
        run_id: str,
        status: str,
        completed_at: str | None = None,
    ) -> EvaluationRunRecord | None:
        set_clauses = ["#status = :status"]
        expr_values: dict[str, Any] = {":status": status}
        if completed_at is not None:
            set_clauses.append("completed_at = :completed_at")
            expr_values[":completed_at"] = completed_at

        try:
            response = self._runs_table.update_item(
                Key={"run_id": run_id},
                UpdateExpression="SET " + ", ".join(set_clauses),
                ConditionExpression="attribute_exists(run_id)",
                ExpressionAttributeNames={"#status": "status"},
                ExpressionAttributeValues=expr_values,
                ReturnValues="ALL_NEW",
            )
        except ClientError as exc:
            if (
                exc.response.get("Error", {}).get("Code")
                == "ConditionalCheckFailedException"
            ):
                return None
            _LOGGER.exception("Failed updating evaluation run status")
            raise RepositoryError() from exc
        except BotoCoreError as exc:
            _LOGGER.exception("Failed updating evaluation run status")
            raise RepositoryError() from exc

        attrs = response.get("Attributes")
        return self._validate_run(attrs) if attrs else None

    @staticmethod
    def _validate_run(raw: dict[str, Any]) -> EvaluationRunRecord:
        try:
            return EvaluationRunRecord.model_validate(_normalize_value(raw))
        except ValidationError as exc:
            _LOGGER.error("Stored evaluation run failed validation: %s", exc)
            raise RepositoryError(
                "Stored evaluation run record is invalid", status_code=500
            ) from exc


def create_dynamodb_repositories(
    settings: Settings,
    dynamodb_resource: Any | None = None,
) -> tuple[
    DynamoDBIncidentRepository,
    DynamoDBRecoveryActionRepository,
    DynamoDBRoutingConfigRepository,
    DynamoDBEvaluationRunRepository,
]:
    """Instantiate Control-Plane repositories using an injected or default boto3 resource."""
    resource = dynamodb_resource or boto3.resource(
        "dynamodb",
        region_name=settings.aws_region,
    )
    incident_repo = DynamoDBIncidentRepository(
        incidents_table=resource.Table(settings.incidents_table),
        audit_logs_table=resource.Table(settings.audit_logs_table),
        status_gsi_name=settings.incidents_status_gsi,
    )
    action_repo = DynamoDBRecoveryActionRepository(
        actions_table=resource.Table(settings.recovery_actions_table),
        incident_gsi_name=settings.actions_incident_gsi,
    )
    routing_repo = DynamoDBRoutingConfigRepository(
        routing_table=resource.Table(settings.routing_table),
        config_id=settings.routing_config_id,
    )
    eval_repo = DynamoDBEvaluationRunRepository(
        runs_table=resource.Table(settings.evaluation_runs_table),
        mode_gsi_name=settings.evaluation_mode_gsi,
    )
    return incident_repo, action_repo, routing_repo, eval_repo
