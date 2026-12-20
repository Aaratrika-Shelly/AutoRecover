"""Read-only DynamoDB repositories using bounded GSI queries (no table Scans)."""

from decimal import Decimal
import logging
from typing import Any

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import BotoCoreError, ClientError
from pydantic import ValidationError

from app.config import Settings
from app.exceptions import RepositoryError
from app.models.actions import RecoveryActionRecord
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

    @staticmethod
    def _validate_action(raw: dict[str, Any]) -> RecoveryActionRecord:
        try:
            return RecoveryActionRecord.model_validate(_normalize_value(raw))
        except ValidationError as exc:
            _LOGGER.error("Stored recovery action failed schema validation: %s", exc)
            raise RepositoryError(
                "Stored recovery action record is invalid", status_code=500
            ) from exc


def create_dynamodb_repositories(
    settings: Settings,
    dynamodb_resource: Any | None = None,
) -> tuple[DynamoDBIncidentRepository, DynamoDBRecoveryActionRepository]:
    """Instantiate both repositories using an injected or default boto3 resource."""
    resource = dynamodb_resource or boto3.resource("dynamodb")
    incident_repo = DynamoDBIncidentRepository(
        incidents_table=resource.Table(settings.incidents_table),
        audit_logs_table=resource.Table(settings.audit_logs_table),
        status_gsi_name=settings.incidents_status_gsi,
    )
    action_repo = DynamoDBRecoveryActionRepository(
        actions_table=resource.Table(settings.recovery_actions_table),
        incident_gsi_name=settings.actions_incident_gsi,
    )
    return incident_repo, action_repo
