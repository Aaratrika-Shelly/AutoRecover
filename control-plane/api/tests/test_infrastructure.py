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


def test_incident_api_lambda_is_isolated_on_control_plane_api_with_least_privilege_iam() -> None:
    resources = _load_template()["Resources"]
    assert "ControlPlaneApi" in resources
    assert "EvaluationRunsTable" in resources

    eval_table = resources["EvaluationRunsTable"]["Properties"]
    assert eval_table["TableName"] == "autorecover-evaluation-runs"
    assert eval_table["KeySchema"] == [{"AttributeName": "run_id", "KeyType": "HASH"}]
    assert eval_table["GlobalSecondaryIndexes"][0]["IndexName"] == "gsi-mode-started"

    fn_resource = resources["IncidentManagementApiFunction"]
    assert "DependsOn" not in fn_resource
    fn = fn_resource["Properties"]
    assert fn["CodeUri"] == "../control-plane/"
    assert fn["Handler"] == "api_lambda.lambda_handler"
    assert fn["MemorySize"] >= 512

    # All events bind to the dedicated ControlPlaneApi (not workload ServerlessRestApi).
    expected_routes = {
        ("/api/v1/health", "GET"),
        ("/api/v1/services", "GET"),
        ("/api/v1/dependency-graph", "GET"),
        ("/api/v1/routing/inventory", "GET"),
        ("/api/v1/incidents", "GET"),
        ("/api/v1/incidents/{incident_id}", "GET"),
        ("/api/v1/incidents/{incident_id}/actions", "GET"),
        ("/api/v1/recovery/actions/{action_id}", "GET"),
        ("/api/v1/recovery/actions", "POST"),
        ("/api/v1/metrics", "GET"),
        ("/api/v1/simulations/flash-sale", "GET"),
        ("/api/v1/simulations/flash-sale", "POST"),
        ("/api/v1/simulations/flash-sale/stop", "POST"),
    }
    observed_routes = set()
    for event_cfg in fn["Events"].values():
        props = event_cfg["Properties"]
        assert props["RestApiId"] == {"Ref": "ControlPlaneApi"}
        observed_routes.add((props["Path"], props["Method"]))
    assert expected_routes.issubset(observed_routes)

    # No wildcard IAM resources and no Scan on incidents/audit/actions/evaluation tables.
    statements = {stmt["Sid"]: stmt for stmt in fn["Policies"][0]["Statement"]}
    for stmt in statements.values():
        assert stmt["Resource"] != "*"
    assert "dynamodb:Scan" not in statements["ReadIncidentsAndStatusGsi"]["Action"]
    assert "dynamodb:Scan" not in statements["RecoveryActionsReadAndGuardrailReserve"]["Action"]
    assert "dynamodb:Scan" not in statements["EvaluationRunsAndModeGsi"]["Action"]
    assert statements["InvokeWorkerAndStandbyHealth"]["Action"] == ["lambda:InvokeFunction"]


def test_shared_deployment_parameters_outputs_iam_and_docs() -> None:
    tpl = _load_template()
    params = tpl["Parameters"]
    assert {"Environment", "LogLevel", "VerificationSku", "RecoveryCooldownSeconds", "RecoveryMaxRetries", "DashboardApiKey", "OperatorApiKey"}.issubset(params.keys())
    assert params["DashboardApiKey"]["NoEcho"] is True
    assert params["DashboardApiKey"]["Default"] == ""
    assert params["OperatorApiKey"]["NoEcho"] is True
    assert params["OperatorApiKey"]["Default"] == ""

    resources = tpl["Resources"]
    for fn_name in ("InventoryServiceAFunction", "InventoryServiceBFunction"):
        fn_res = resources[fn_name]
        assert "DependsOn" not in fn_res
        env_vars = fn_res["Properties"]["Environment"]["Variables"]
        assert env_vars["INVENTORY_TABLE"] == {"Ref": "InventoryTable"}
        assert env_vars["RESERVATIONS_TABLE"] == {"Ref": "ReservationsTable"}

    # Ensure zero wildcard IAM resources across all Lambda functions in the integrated template.
    for res_name, res in resources.items():
        if res.get("Type") != "AWS::Serverless::Function":
            continue
        for policy in res["Properties"].get("Policies", []):
            if isinstance(policy, dict) and "Statement" in policy:
                stmts = policy["Statement"]
                if isinstance(stmts, dict):
                    stmts = [stmts]
                for stmt in stmts:
                    assert stmt["Resource"] != "*", f"Wildcard IAM resource in {res_name}"

    outputs = tpl["Outputs"]
    assert {
        "DeploymentEnvironment",
        "ControlPlaneApiUrl",
        "OrderServiceApiUrl",
        "WorkloadCheckoutUrl",
        "RoutingConfigTableName",
        "EvaluationRunsTableName",
    }.issubset(outputs.keys())

    repo_root = Path(__file__).resolve().parents[3]
    assert (repo_root / "infrastructure" / "samconfig.toml").is_file()
    assert (repo_root / "frontend" / "amplify.yml").is_file()
    assert (repo_root / "docs" / "deployment.md").is_file()
