from pathlib import Path

import yaml


def test_sam_router_configuration():
    template_path = Path(__file__).resolve().parents[3] / "infrastructure" / "template.yaml"
    template = yaml.safe_load(template_path.read_text())
    resources = template["Resources"]

    router = resources["InventoryRouterFunction"]
    props = router["Properties"]
    assert props["CodeUri"] == "../workload/inventory_router/"
    assert props["Handler"] == "app.handler.lambda_handler"
    assert props["Environment"]["Variables"]["ROUTING_CONFIG_TABLE"] == "autorecover-routing-config"
    assert props["Environment"]["Variables"]["INVENTORY_A_FUNCTION"] == "autorecover-inventory-a"
    assert props["Environment"]["Variables"]["INVENTORY_B_FUNCTION"] == "autorecover-inventory-b"
    assert "Events" not in props
