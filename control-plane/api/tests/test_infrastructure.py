"""SAM infrastructure validation tests for Control-Plane Incident Management API."""

from pathlib import Path
from typing import Any

import yaml


class _CloudFormationLoader(yaml.SafeLoader):
    """PyYAML SafeLoader supporting CloudFormation short-form intrinsic tags."""


def _construct_ref(loader: yaml.SafeLoader, node: yaml.Node) -> dict[str, Any]:
    return {"Ref": loader.construct_scalar(node)}


def _construct_getatt(loader: yaml.SafeLoader, node: yaml.Node) -> dict[str, Any]:
    if isinstance(node, yaml.ScalarNode):
        return {"Fn::GetAtt": loader.construct_scalar(node).split(".", 1)}
    return {"Fn::GetAtt": loader.construct_sequence(node)}


def _construct_fn(fn_name: str):
    def _constructor(loader: yaml.SafeLoader, node: yaml.Node) -> dict[str, Any]:
        if isinstance(node, yaml.ScalarNode):
            return {fn_name: loader.construct_scalar(node)}
        if isinstance(node, yaml.SequenceNode):
            return {fn_name: loader.construct_sequence(node)}
        return {fn_name: loader.construct_mapping(node)}

    return _constructor


_CloudFormationLoader.add_constructor("!Ref", _construct_ref)
_CloudFormationLoader.add_constructor("!GetAtt", _construct_getatt)
for _tag, _fn in [
    ("!Base64", "Fn::Base64"),
    ("!Cidr", "Fn::Cidr"),
    ("!FindInMap", "Fn::FindInMap"),
    ("!GetAZs", "Fn::GetAZs"),
    ("!ImportValue", "Fn::ImportValue"),
    ("!Join", "Fn::Join"),
    ("!Select", "Fn::Select"),
    ("!Split", "Fn::Split"),
    ("!Sub", "Fn::Sub"),
    ("!Transform", "Fn::Transform"),
    ("!And", "Fn::And"),
    ("!Equals", "Fn::Equals"),
    ("!If", "Fn::If"),
    ("!Not", "Fn::Not"),
    ("!Or", "Fn::Or"),
]:
    _CloudFormationLoader.add_constructor(_tag, _construct_fn(_fn))


def _load_template() -> dict[str, Any]:
    template_path = Path(__file__).resolve().parents[3] / "infrastructure" / "template.yaml"
    return yaml.load(template_path.read_text(encoding="utf-8"), Loader=_CloudFormationLoader)


def test_incidents_table_has_strictly_one_gsi() -> None:
    resources = _load_template()["Resources"]
    incidents = resources["IncidentsTable"]["Properties"]
    assert incidents["TableName"] == "autorecover-incidents"
    assert incidents["BillingMode"] == "PAY_PER_REQUEST"
    assert incidents["KeySchema"] == [{"AttributeName": "incident_id", "KeyType": "HASH"}]
    gsis = incidents["GlobalSecondaryIndexes"]
    assert len(gsis) == 1
    assert gsis[0]["IndexName"] == "gsi-status-updated"
    assert gsis[0]["KeySchema"] == [
        {"AttributeName": "status", "KeyType": "HASH"},
        {"AttributeName": "updated_at", "KeyType": "RANGE"},
    ]


def test_audit_logs_and_recovery_actions_tables_match_contracts() -> None:
    resources = _load_template()["Resources"]

    audit = resources["AuditLogsTable"]["Properties"]
    assert audit["TableName"] == "autorecover-audit-logs"
    assert audit["KeySchema"] == [
        {"AttributeName": "incident_id", "KeyType": "HASH"},
        {"AttributeName": "occurred_at#audit_id", "KeyType": "RANGE"},
    ]

    actions = resources["RecoveryActionsTable"]["Properties"]
    assert actions["TableName"] == "autorecover-recovery-actions"
    assert actions["KeySchema"] == [{"AttributeName": "action_id", "KeyType": "HASH"}]
    gsis = actions["GlobalSecondaryIndexes"]
    assert len(gsis) == 1
    assert gsis[0]["IndexName"] == "gsi-incident-id"
    assert gsis[0]["KeySchema"] == [
        {"AttributeName": "incident_id", "KeyType": "HASH"},
        {"AttributeName": "requested_at", "KeyType": "RANGE"},
    ]


def test_incident_api_lambda_is_read_only_and_isolated_on_control_plane_api() -> None:
    resources = _load_template()["Resources"]
    assert "ControlPlaneApi" in resources

    fn_resource = resources["IncidentManagementApiFunction"]
    assert "DependsOn" not in fn_resource
    fn = fn_resource["Properties"]
    assert fn["CodeUri"] == "../control-plane/api/"
    assert fn["Handler"] == "app.main.lambda_handler"

    # All events bind to the dedicated ControlPlaneApi (not workload ServerlessRestApi).
    for event_cfg in fn["Events"].values():
        assert event_cfg["Properties"]["RestApiId"] == {"Ref": "ControlPlaneApi"}
        assert event_cfg["Properties"]["Method"] == "GET"

    # Strictly read-only DynamoDB actions (no Scan, PutItem, UpdateItem, DeleteItem, or Lambda invoke).
    all_actions: set[str] = set()
    for stmt in fn["Policies"][0]["Statement"]:
        all_actions.update(stmt["Action"])
    assert all_actions == {"dynamodb:GetItem", "dynamodb:Query"}
