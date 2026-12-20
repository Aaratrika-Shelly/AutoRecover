"""DynamoDB persistence for policies, incident/action history, and atomic guardrails."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import boto3
from boto3.dynamodb.conditions import Key
from boto3.dynamodb.types import TypeSerializer
from botocore.exceptions import BotoCoreError, ClientError
from pydantic import ValidationError

from app.config import PolicyEngineSettings
from app.exceptions import (
    GuardrailReservationConflictError,
    PolicyConfigurationError,
    PolicyPersistenceError,
)
from app.models import (
    RETRY_COUNTING_ACTION_STATUSES,
    RecoveryActionRecord,
    RecoveryPolicy,
    RoutingStateSnapshot,
)
from app.policies import get_default_policies


@dataclass(frozen=True)
class GuardrailState:
    """Persisted guardrail counters and cooldown window in DynamoDB."""

    guardrail_key: str
    version: int
    executed_attempts: int = 0
    cooldown_until: str | None = None
    last_action_at: str | None = None
    last_incident_id: str | None = None
    last_action_id: str | None = None


class PolicyHistoryRepository:
    """Reads policies/history and atomically enforces cooldown and retry guardrails."""

    def __init__(
        self,
        dynamodb_resource: Any | None = None,
        dynamodb_client: Any | None = None,
        settings: PolicyEngineSettings | None = None,
    ) -> None:
        self.settings = settings or PolicyEngineSettings.from_env()
        self.dynamodb = dynamodb_resource or boto3.resource(
            "dynamodb",
            region_name=self.settings.aws_region,
        )
        self.client = dynamodb_client or boto3.client(
            "dynamodb",
            region_name=self.settings.aws_region,
        )
        self._serializer = TypeSerializer()

        self.policies_table = self.dynamodb.Table(self.settings.policies_table)
        self.incidents_table = self.dynamodb.Table(self.settings.incidents_table)
        self.actions_table = self.dynamodb.Table(self.settings.actions_table)
        self.guardrails_table = self.dynamodb.Table(self.settings.guardrails_table)
        self.routing_table = self.dynamodb.Table(self.settings.routing_table)

    def _serialize_item(self, item: dict[str, Any]) -> dict[str, Any]:
        return {
            key: self._serializer.serialize(value)
            for key, value in item.items()
            if value is not None
        }

    def list_policies(self) -> list[RecoveryPolicy]:
        """Load policies from DynamoDB and merge with default deterministic rules."""
        merged: dict[str, RecoveryPolicy] = {
            policy.policy_id: policy
            for policy in get_default_policies(self.settings)
        }

        try:
            response = self.policies_table.scan()
            items = list(response.get("Items", []))
            while response.get("LastEvaluatedKey"):
                response = self.policies_table.scan(
                    ExclusiveStartKey=response["LastEvaluatedKey"]
                )
                items.extend(response.get("Items", []))
        except ClientError as exc:
            error_code = exc.response.get("Error", {}).get("Code", "")
            if error_code == "ResourceNotFoundException":
                items = []
            else:
                raise PolicyPersistenceError(
                    "Unable to read recovery policies from DynamoDB."
                ) from exc
        except BotoCoreError as exc:
            raise PolicyPersistenceError(
                "Unable to read recovery policies from DynamoDB."
            ) from exc

        for item in items:
            try:
                parsed = RecoveryPolicy.model_validate(item)
            except ValidationError as exc:
                raise PolicyConfigurationError(
                    f"Invalid policy record in DynamoDB: {exc}"
                ) from exc
            merged[parsed.policy_id] = parsed

        return sorted(merged.values(), key=lambda p: (p.priority, p.policy_id))

    def get_routing_state(self) -> RoutingStateSnapshot | None:
        """Read current inventory routing config with ConsistentRead=True."""
        try:
            response = self.routing_table.get_item(
                Key={"config_id": self.settings.routing_config_id},
                ConsistentRead=True,
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ResourceNotFoundException":
                return None
            raise PolicyPersistenceError(
                "Unable to read inventory routing configuration."
            ) from exc
        except BotoCoreError as exc:
            raise PolicyPersistenceError(
                "Unable to read inventory routing configuration."
            ) from exc

        item = response.get("Item")
        if not item:
            return None
        try:
            return RoutingStateSnapshot.model_validate(item)
        except ValidationError as exc:
            raise PolicyPersistenceError(
                f"Invalid routing configuration in DynamoDB: {exc}"
            ) from exc

    def get_incident_record(self, incident_id: str) -> dict[str, Any] | None:
        """Fetch persisted incident state with ConsistentRead=True."""
        try:
            response = self.incidents_table.get_item(
                Key={"incident_id": incident_id},
                ConsistentRead=True,
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ResourceNotFoundException":
                return None
            raise PolicyPersistenceError(
                f"Unable to read incident '{incident_id}' from DynamoDB."
            ) from exc
        except BotoCoreError as exc:
            raise PolicyPersistenceError(
                f"Unable to read incident '{incident_id}' from DynamoDB."
            ) from exc
        return response.get("Item")

    def list_incident_actions(self, incident_id: str) -> list[RecoveryActionRecord]:
        """List recovery actions (both executed attempts and rejected records) for an incident."""
        try:
            response = self.actions_table.query(
                IndexName="gsi-incident-id",
                KeyConditionExpression=Key("incident_id").eq(incident_id),
            )
            items = list(response.get("Items", []))
            while response.get("LastEvaluatedKey"):
                response = self.actions_table.query(
                    IndexName="gsi-incident-id",
                    KeyConditionExpression=Key("incident_id").eq(incident_id),
                    ExclusiveStartKey=response["LastEvaluatedKey"],
                )
                items.extend(response.get("Items", []))
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ResourceNotFoundException":
                return []
            raise PolicyPersistenceError(
                f"Unable to query recovery action history for '{incident_id}'."
            ) from exc
        except BotoCoreError as exc:
            raise PolicyPersistenceError(
                f"Unable to query recovery action history for '{incident_id}'."
            ) from exc

        records: list[RecoveryActionRecord] = []
        for item in items:
            try:
                records.append(RecoveryActionRecord.model_validate(item))
            except ValidationError as exc:
                raise PolicyPersistenceError(
                    f"Invalid recovery action record in DynamoDB: {exc}"
                ) from exc
        return records

    def count_executed_attempts(
        self,
        incident_id: str,
        action_type: str,
    ) -> int:
        """Count non-suppressed recovery attempts for an incident and action type."""
        actions = self.list_incident_actions(incident_id)
        return sum(
            1
            for action in actions
            if action.action_type == action_type
            and action.status in RETRY_COUNTING_ACTION_STATUSES
        )

    def get_guardrail_state(self, guardrail_key: str) -> GuardrailState | None:
        """Read guardrail state with ConsistentRead=True."""
        try:
            response = self.guardrails_table.get_item(
                Key={"guardrail_key": guardrail_key},
                ConsistentRead=True,
            )
        except (BotoCoreError, ClientError) as exc:
            raise PolicyPersistenceError(
                f"Unable to read guardrail state '{guardrail_key}'."
            ) from exc

        item = response.get("Item")
        if not item:
            return None
        return GuardrailState(
            guardrail_key=item["guardrail_key"],
            version=int(item.get("version", 1)),
            executed_attempts=int(item.get("executed_attempts", 0)),
            cooldown_until=item.get("cooldown_until"),
            last_action_at=item.get("last_action_at"),
            last_incident_id=item.get("last_incident_id"),
            last_action_id=item.get("last_action_id"),
        )

    def reserve_execution_slot(
        self,
        *,
        service_key: str,
        incident_key: str,
        service_guardrail: GuardrailState | None,
        incident_guardrail: GuardrailState | None,
        now_iso: str,
        cooldown_until_iso: str,
        max_retries: int,
        initial_incident_attempts: int,
        action_record: RecoveryActionRecord,
    ) -> None:
        """Atomically reserve cooldown and retry-limit slots and record REQUESTED action."""
        transact_items: list[dict[str, Any]] = []

        if service_guardrail is None:
            transact_items.append(
                {
                    "Put": {
                        "TableName": self.settings.guardrails_table,
                        "Item": self._serialize_item(
                            {
                                "guardrail_key": service_key,
                                "version": 1,
                                "executed_attempts": 1,
                                "cooldown_until": cooldown_until_iso,
                                "last_action_at": now_iso,
                                "last_incident_id": action_record.incident_id,
                                "last_action_id": action_record.action_id,
                            }
                        ),
                        "ConditionExpression": "attribute_not_exists(guardrail_key)",
                    }
                }
            )
        else:
            transact_items.append(
                {
                    "Update": {
                        "TableName": self.settings.guardrails_table,
                        "Key": {"guardrail_key": {"S": service_key}},
                        "UpdateExpression": (
                            "SET version = :next_version, "
                            "executed_attempts = executed_attempts + :one, "
                            "cooldown_until = :cooldown_until, "
                            "last_action_at = :now_iso, "
                            "last_incident_id = :incident_id, "
                            "last_action_id = :action_id"
                        ),
                        "ConditionExpression": (
                            "version = :expected_version AND "
                            "(attribute_not_exists(cooldown_until) OR cooldown_until <= :now_iso)"
                        ),
                        "ExpressionAttributeValues": {
                            ":expected_version": {"N": str(service_guardrail.version)},
                            ":next_version": {"N": str(service_guardrail.version + 1)},
                            ":one": {"N": "1"},
                            ":cooldown_until": {"S": cooldown_until_iso},
                            ":now_iso": {"S": now_iso},
                            ":incident_id": {"S": action_record.incident_id},
                            ":action_id": {"S": action_record.action_id},
                        },
                    }
                }
            )

        if incident_guardrail is None:
            transact_items.append(
                {
                    "Put": {
                        "TableName": self.settings.guardrails_table,
                        "Item": self._serialize_item(
                            {
                                "guardrail_key": incident_key,
                                "version": 1,
                                "executed_attempts": initial_incident_attempts + 1,
                                "last_action_at": now_iso,
                                "last_incident_id": action_record.incident_id,
                                "last_action_id": action_record.action_id,
                            }
                        ),
                        "ConditionExpression": "attribute_not_exists(guardrail_key)",
                    }
                }
            )
        else:
            transact_items.append(
                {
                    "Update": {
                        "TableName": self.settings.guardrails_table,
                        "Key": {"guardrail_key": {"S": incident_key}},
                        "UpdateExpression": (
                            "SET version = :next_version, "
                            "executed_attempts = executed_attempts + :one, "
                            "last_action_at = :now_iso, "
                            "last_action_id = :action_id"
                        ),
                        "ConditionExpression": (
                            "version = :expected_version AND executed_attempts < :max_retries"
                        ),
                        "ExpressionAttributeValues": {
                            ":expected_version": {"N": str(incident_guardrail.version)},
                            ":next_version": {"N": str(incident_guardrail.version + 1)},
                            ":one": {"N": "1"},
                            ":max_retries": {"N": str(max_retries)},
                            ":now_iso": {"S": now_iso},
                            ":action_id": {"S": action_record.action_id},
                        },
                    }
                }
            )

        transact_items.append(
            {
                "Put": {
                    "TableName": self.settings.actions_table,
                    "Item": self._serialize_item(
                        action_record.model_dump(exclude_none=True)
                    ),
                    "ConditionExpression": "attribute_not_exists(action_id)",
                }
            }
        )

        try:
            self.client.transact_write_items(TransactItems=transact_items)
        except ClientError as exc:
            error_info = exc.response.get("Error", {})
            error_code = error_info.get("Code", "")
            if error_code == "ConditionalCheckFailedException":
                raise GuardrailReservationConflictError(
                    "Concurrent guardrail reservation prevented duplicate execution."
                ) from exc
            if error_code == "TransactionCanceledException":
                reasons = [
                    r.get("Code", "")
                    for r in exc.response.get("CancellationReasons", [])
                ]
                conflict_codes = {"ConditionalCheckFailed", "TransactionConflict"}
                if any(code in conflict_codes for code in reasons) or not reasons:
                    raise GuardrailReservationConflictError(
                        "Concurrent guardrail reservation prevented duplicate execution."
                    ) from exc
            raise PolicyPersistenceError(
                "Failed to reserve policy guardrail slot in DynamoDB."
            ) from exc
        except BotoCoreError as exc:
            raise PolicyPersistenceError(
                "Failed to reserve policy guardrail slot in DynamoDB."
            ) from exc

    def record_suppressed_action(self, action_record: RecoveryActionRecord) -> None:
        """Persist a REJECTED recovery action record for traceability without counting retries."""
        try:
            self.actions_table.put_item(
                Item=action_record.model_dump(exclude_none=True),
                ConditionExpression="attribute_not_exists(action_id)",
            )
        except ClientError as exc:
            error_code = exc.response.get("Error", {}).get("Code", "")
            if error_code in {"ResourceNotFoundException", "ConditionalCheckFailedException"}:
                return
            raise PolicyPersistenceError(
                "Unable to persist suppressed decision record."
            ) from exc
        except BotoCoreError as exc:
            raise PolicyPersistenceError(
                "Unable to persist suppressed decision record."
            ) from exc
