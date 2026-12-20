"""Repository-level tests guaranteeing GSI Query usage and zero Scans."""

from unittest.mock import MagicMock, patch

from botocore.exceptions import ClientError
import pytest

from app.exceptions import RepositoryError
from app.repositories.dynamodb import (
    DynamoDBIncidentRepository,
    DynamoDBRecoveryActionRepository,
)
from tests.conftest import seed_incident


def test_list_incidents_never_calls_scan_and_queries_gsi(ddb_resource) -> None:
    seed_incident(ddb_resource, incident_id="inc-q1", status="DETECTED")
    incidents_table = ddb_resource.Table("autorecover-incidents")
    audit_table = ddb_resource.Table("autorecover-audit-logs")
    repo = DynamoDBIncidentRepository(
        incidents_table=incidents_table,
        audit_logs_table=audit_table,
    )

    with patch.object(
        incidents_table, "scan", side_effect=AssertionError("Scan must never be called")
    ), patch.object(
        incidents_table, "query", wraps=incidents_table.query
    ) as query_spy:
        records, token = repo.list_incidents(limit=10)

    assert len(records) == 1
    assert token is None
    assert query_spy.call_count >= 1
    for call in query_spy.call_args_list:
        assert call.kwargs["IndexName"] == "gsi-status-updated"
        assert call.kwargs["ScanIndexForward"] is False
        assert call.kwargs["Limit"] == 10


def test_dynamodb_errors_raise_repository_error() -> None:
    boom = ClientError(
        {"Error": {"Code": "InternalServerError", "Message": "ddb down"}},
        "Query",
    )
    incidents_table = MagicMock()
    incidents_table.query.side_effect = boom
    incidents_table.get_item.side_effect = boom
    audit_table = MagicMock()
    repo = DynamoDBIncidentRepository(
        incidents_table=incidents_table,
        audit_logs_table=audit_table,
    )

    with pytest.raises(RepositoryError) as exc1:
        repo.get_incident("inc-1")
    assert exc1.value.status_code == 503

    with pytest.raises(RepositoryError) as exc2:
        repo.list_incidents(limit=10, status="DETECTED")
    assert exc2.value.status_code == 503

    actions_table = MagicMock()
    actions_table.get_item.side_effect = boom
    action_repo = DynamoDBRecoveryActionRepository(actions_table=actions_table)
    with pytest.raises(RepositoryError) as exc3:
        action_repo.get_action("act-1")
    assert exc3.value.status_code == 503
