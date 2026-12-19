"""At-least-once EventBridge deduplication backed by DynamoDB conditional writes."""

import time
from typing import Any
import boto3
from botocore.exceptions import ClientError

from app.event_models import NormalisedIncidentEvent


class DynamoDBEventDeduplicator:
    """Guarantees duplicate EventBridge deliveries do not trigger duplicate processing."""

    def __init__(
        self,
        *,
        table_name: str,
        ttl_seconds: int = 900,
        dynamodb_client: Any | None = None,
    ) -> None:
        self._table_name = table_name
        self._ttl_seconds = ttl_seconds
        self._client = dynamodb_client or boto3.client("dynamodb")

    def try_acquire(self, event: NormalisedIncidentEvent) -> bool:
        """Record deduplication_key atomically; return False if already seen and unexpired."""
        now_epoch = int(time.time())
        expires_at = now_epoch + self._ttl_seconds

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
                    "ttl": {"N": str(expires_at)},
                },
                ConditionExpression="attribute_not_exists(dedup_key) OR #ttl < :now",
                ExpressionAttributeNames={"#ttl": "ttl"},
                ExpressionAttributeValues={":now": {"N": str(now_epoch)}},
            )
            return True
        except ClientError as exc:
            if (
                exc.response.get("Error", {}).get("Code")
                == "ConditionalCheckFailedException"
            ):
                return False
            raise
