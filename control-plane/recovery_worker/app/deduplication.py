"""At-least-once EventBridge deduplication with lease-based processing state."""

import time
from typing import Any, Callable
import boto3
from botocore.exceptions import ClientError

from app.event_models import NormalisedIncidentEvent


class DynamoDBEventDeduplicator:
    """Lease-based DynamoDB deduplicator for safe at-least-once EventBridge handling.

    - Acquires an ``IN_PROGRESS`` lease before downstream processing so concurrent
      duplicate deliveries cannot execute the same event simultaneously.
    - Marks the event ``COMPLETED`` only after downstream processing succeeds.
    - Marks the event ``FAILED`` if processing raises so retries can re-acquire
      the key immediately (or once ``lease_expires_at`` elapses after a crash).
    """

    def __init__(
        self,
        *,
        table_name: str,
        ttl_seconds: int = 900,
        lease_seconds: int = 60,
        dynamodb_client: Any | None = None,
        time_fn: Callable[[], float] | None = None,
    ) -> None:
        self._table_name = table_name
        self._ttl_seconds = ttl_seconds
        self._lease_seconds = lease_seconds
        self._client = dynamodb_client or boto3.client("dynamodb")
        self._time_fn = time_fn or time.time

    def try_acquire_lease(
        self,
        event: NormalisedIncidentEvent,
        *,
        lease_owner: str,
    ) -> bool:
        """Acquire an IN_PROGRESS lease if unseen, expired, failed, or stale lease."""
        now_epoch = int(self._time_fn())
        expires_at = now_epoch + self._ttl_seconds
        lease_expires_at = now_epoch + self._lease_seconds

        try:
            self._client.put_item(
                TableName=self._table_name,
                Item={
                    "dedup_key": {"S": event.deduplication_key},
                    "event_id": {"S": event.event_id},
                    "root_service": {"S": event.root_service},
                    "failure_type": {"S": event.failure_type},
                    "alarm_state": {
                        "S": str(event.details.get("alarm_state", "UNKNOWN"))
                    },
                    "occurred_at": {"S": event.occurred_at},
                    "processing_state": {"S": "IN_PROGRESS"},
                    "lease_owner": {"S": lease_owner},
                    "lease_expires_at": {"N": str(lease_expires_at)},
                    "ttl": {"N": str(expires_at)},
                },
                ConditionExpression=(
                    "attribute_not_exists(dedup_key) "
                    "OR #ttl < :now "
                    "OR processing_state = :failed "
                    "OR (processing_state = :in_progress AND lease_expires_at <= :now)"
                ),
                ExpressionAttributeNames={"#ttl": "ttl"},
                ExpressionAttributeValues={
                    ":now": {"N": str(now_epoch)},
                    ":failed": {"S": "FAILED"},
                    ":in_progress": {"S": "IN_PROGRESS"},
                },
            )
            return True
        except ClientError as exc:
            if (
                exc.response.get("Error", {}).get("Code")
                == "ConditionalCheckFailedException"
            ):
                return False
            raise

    def mark_completed(self, dedup_key: str, *, lease_owner: str) -> None:
        """Mark a leased event as COMPLETED after downstream processing succeeds."""
        now_epoch = int(self._time_fn())
        expires_at = now_epoch + self._ttl_seconds
        try:
            self._client.update_item(
                TableName=self._table_name,
                Key={"dedup_key": {"S": dedup_key}},
                UpdateExpression=(
                    "SET processing_state = :completed, "
                    "completed_at = :now, "
                    "#ttl = :expires_at"
                ),
                ConditionExpression=(
                    "lease_owner = :owner AND processing_state = :in_progress"
                ),
                ExpressionAttributeNames={"#ttl": "ttl"},
                ExpressionAttributeValues={
                    ":completed": {"S": "COMPLETED"},
                    ":now": {"N": str(now_epoch)},
                    ":expires_at": {"N": str(expires_at)},
                    ":owner": {"S": lease_owner},
                    ":in_progress": {"S": "IN_PROGRESS"},
                },
            )
        except ClientError as exc:
            if (
                exc.response.get("Error", {}).get("Code")
                == "ConditionalCheckFailedException"
            ):
                return
            raise

    def mark_failed(
        self,
        dedup_key: str,
        *,
        lease_owner: str,
        error_message: str = "",
    ) -> None:
        """Mark a leased event as FAILED so Lambda/EventBridge retries can re-run it."""
        now_epoch = int(self._time_fn())
        try:
            self._client.update_item(
                TableName=self._table_name,
                Key={"dedup_key": {"S": dedup_key}},
                UpdateExpression=(
                    "SET processing_state = :failed, "
                    "failed_at = :now, "
                    "last_error = :err"
                ),
                ConditionExpression=(
                    "lease_owner = :owner AND processing_state = :in_progress"
                ),
                ExpressionAttributeValues={
                    ":failed": {"S": "FAILED"},
                    ":now": {"N": str(now_epoch)},
                    ":err": {"S": error_message[:512]},
                    ":owner": {"S": lease_owner},
                    ":in_progress": {"S": "IN_PROGRESS"},
                },
            )
        except ClientError:
            # Never mask the original downstream exception during failure cleanup.
            return
