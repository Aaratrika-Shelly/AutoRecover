"""Pytest fixtures for Recovery Worker event ingestion and deduplication tests."""

from pathlib import Path
import sys
from types import SimpleNamespace
import boto3
from moto import mock_aws
import pytest

WORKER_ROOT = Path(__file__).resolve().parents[1]
if str(WORKER_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKER_ROOT))


@pytest.fixture
def aws_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_SECURITY_TOKEN", "testing")
    monkeypatch.setenv("AWS_SESSION_TOKEN", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")


@pytest.fixture
def dedup_dynamodb_client(aws_credentials: None):
    with mock_aws():
        client = boto3.client("dynamodb", region_name="us-east-1")
        client.create_table(
            TableName="autorecover-event-dedup",
            AttributeDefinitions=[{"AttributeName": "dedup_key", "AttributeType": "S"}],
            KeySchema=[{"AttributeName": "dedup_key", "KeyType": "HASH"}],
            BillingMode="PAY_PER_REQUEST",
        )
        yield client


@pytest.fixture
def lambda_context():
    return SimpleNamespace(aws_request_id="req-worker-001")
