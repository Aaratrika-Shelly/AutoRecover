"""SAM template validation tests using a CloudFormation-aware YAML loader."""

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


def test_sam_router_configuration():
    template = _load_template()
    resources = template["Resources"]

    assert {
        "InventoryTable",
        "ReservationsTable",
        "InventoryServiceAFunction",
        "InventoryServiceBFunction",
        "RoutingConfigTable",
        "InventoryRouterFunction",
    }.issubset(resources.keys())

    router = resources["InventoryRouterFunction"]
    props = router["Properties"]
    assert props["CodeUri"] == "../workload/inventory_router/"
    assert props["Handler"] == "app.handler.lambda_handler"
    assert props["Environment"]["Variables"]["ROUTING_CONFIG_TABLE"] == {
        "Ref": "RoutingConfigTable"
    }
    assert props["Environment"]["Variables"]["INVENTORY_A_FUNCTION"] == {
        "Ref": "InventoryServiceAFunction"
    }
    assert props["Environment"]["Variables"]["INVENTORY_B_FUNCTION"] == {
        "Ref": "InventoryServiceBFunction"
    }
    assert props["Policies"][0] == {
        "DynamoDBReadPolicy": {"TableName": {"Ref": "RoutingConfigTable"}}
    }
    assert "Events" not in props


def test_all_depends_on_entries_are_valid_logical_ids():
    resources = _load_template()["Resources"]

    for logical_id, resource in resources.items():
        if "DependsOn" not in resource:
            continue
        depends_on = resource["DependsOn"]
        if isinstance(depends_on, str):
            deps = [depends_on]
        else:
            assert isinstance(depends_on, list), f"{logical_id}.DependsOn must be str or list"
            deps = depends_on
        for target in deps:
            assert isinstance(target, str), f"{logical_id}.DependsOn entries must be logical ID strings"
            assert target != logical_id, f"{logical_id} must not depend on itself"
            assert target in resources, f"{logical_id}.DependsOn references unknown resource {target}"


def test_cloudformation_loader_handles_short_tags():
    sample = """
    Resources:
      Fn:
        Properties:
          TableName: !Ref MyTable
          TargetArn: !GetAtt MyOtherFn.Arn
          Desc: !Sub "arn:aws:lambda:${AWS::Region}:123456789012:function:test"
    """
    parsed = yaml.load(sample, Loader=_CloudFormationLoader)
    props = parsed["Resources"]["Fn"]["Properties"]
    assert props["TableName"] == {"Ref": "MyTable"}
    assert props["TargetArn"] == {"Fn::GetAtt": ["MyOtherFn", "Arn"]}
    assert "Fn::Sub" in props["Desc"]
