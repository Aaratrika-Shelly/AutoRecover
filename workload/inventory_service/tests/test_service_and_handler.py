"""Handler, shared-state, concurrency, and SAM template validation tests."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Lock
import yaml

from app.config import Settings
from app.handler import create_service, lambda_handler


class _ThreadSafeClientProxy:
    """Serialize moto's in-memory backend calls across test threads.

    moto's DynamoDB transact_write_items calls copy.deepcopy on internal dicts
    without locking; this proxy models DynamoDB's server-side transaction
    serialization while keeping service and repository logic concurrent.
    """

    def __init__(self, client) -> None:
        self._client = client
        self._lock = Lock()

    def __getattr__(self, name: str):
        attr = getattr(self._client, name)
        if not callable(attr):
            return attr

        def wrapped(*args, **kwargs):
            with self._lock:
                return attr(*args, **kwargs)

        return wrapped


def test_health_check_for_primary_and_standby(
    service_a, service_b, lambda_context
) -> None:
    resp_a = lambda_handler(
        {"operation": "health_check"}, lambda_context, service=service_a
    )
    resp_b = lambda_handler(
        {"operation": "health_check"}, lambda_context, service=service_b
    )

    assert resp_a["status_code"] == 200
    assert resp_a["body"]["status"] == "healthy"
    assert resp_a["body"]["service"] == "inventory-a"
    assert resp_a["body"]["timestamp"].endswith("Z")

    assert resp_b["status_code"] == 200
    assert resp_b["body"]["status"] == "healthy"
    assert resp_b["body"]["service"] == "inventory-b"


def test_shared_state_consistency_between_inventory_a_and_b(
    service_a, service_b, lambda_context
) -> None:
    # Reserve on Primary A
    res_a = lambda_handler(
        {
            "operation": "reserve",
            "order_id": "order-a1",
            "items": [{"sku": "SKU-123", "quantity": 12}],
            "idempotency_key": "order-a1-reservation",
        },
        lambda_context,
        service=service_a,
    )
    assert res_a["status_code"] == 200
    assert service_b.get_stock("SKU-123")["available_qty"] == 8

    # Standby B rejects exceeding remaining stock
    fail_b = lambda_handler(
        {
            "operation": "reserve",
            "order_id": "order-b1",
            "items": [{"sku": "SKU-123", "quantity": 9}],
            "idempotency_key": "order-b1-reservation",
        },
        lambda_context,
        service=service_b,
    )
    assert fail_b["status_code"] == 409
    assert fail_b["body"]["error"]["code"] == "INSUFFICIENT_INVENTORY"
    assert fail_b["body"]["error"]["request_id"] == "req-test-001"

    # Standby B can release reservation created by Primary A
    rel_b = lambda_handler(
        {
            "operation": "release",
            "reservation_id": res_a["body"]["reservation_id"],
            "idempotency_key": "order-a1-release",
        },
        lambda_context,
        service=service_b,
    )
    assert rel_b == {
        "status_code": 200,
        "body": {"reservation_id": "res-order-a1", "status": "RELEASED"},
    }
    assert service_a.get_stock("SKU-123")["available_qty"] == 20


def test_duplicate_sku_entries_are_aggregated(
    service_a, lambda_context
) -> None:
    res = lambda_handler(
        {
            "operation": "reserve",
            "order_id": "order-dup-sku",
            "items": [
                {"sku": "SKU-123", "quantity": 2},
                {"sku": "SKU-123", "quantity": 3},
            ],
            "idempotency_key": "order-dup-sku-reservation",
        },
        lambda_context,
        service=service_a,
    )
    assert res["status_code"] == 200
    assert res["body"]["items"] == [{"sku": "SKU-123", "quantity": 5}]
    assert service_a.get_stock("SKU-123")["available_qty"] == 15


def test_concurrent_reservations_prevent_overselling(
    dynamodb_client, lambda_context
) -> None:
    safe_client = _ThreadSafeClientProxy(dynamodb_client)
    svc_a = create_service(
        settings=Settings(
            service_id="inventory-a",
            service_role="primary",
            inventory_table="autorecover-inventory",
            reservations_table="autorecover-reservations",
        ),
        dynamodb_client=safe_client,
    )
    svc_b = create_service(
        settings=Settings(
            service_id="inventory-b",
            service_role="standby",
            inventory_table="autorecover-inventory",
            reservations_table="autorecover-reservations",
        ),
        dynamodb_client=safe_client,
    )

    # SKU-456 starts with 10 units; 10 concurrent orders of 2 units each -> max 5 succeed.
    def attempt(idx: int) -> dict:
        svc = svc_a if idx % 2 == 0 else svc_b
        return lambda_handler(
            {
                "operation": "reserve",
                "order_id": f"concurrent-{idx}",
                "items": [{"sku": "SKU-456", "quantity": 2}],
                "idempotency_key": f"concurrent-{idx}-reservation",
            },
            lambda_context,
            service=svc,
        )

    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(attempt, range(10)))

    successes = [r for r in results if r["status_code"] == 200]
    conflicts = [r for r in results if r["status_code"] == 409]

    assert len(successes) == 5
    assert len(conflicts) == 5
    assert all(r["body"]["error"]["code"] == "INSUFFICIENT_INVENTORY" for r in conflicts)
    stock = svc_a.get_stock("SKU-456")
    assert stock["available_qty"] == 0
    assert stock["reserved_qty"] == 10


def test_concurrent_identical_order_retries_deduct_stock_once(
    dynamodb_client, lambda_context
) -> None:
    safe_client = _ThreadSafeClientProxy(dynamodb_client)
    svc_a = create_service(
        settings=Settings(
            service_id="inventory-a",
            service_role="primary",
            inventory_table="autorecover-inventory",
            reservations_table="autorecover-reservations",
        ),
        dynamodb_client=safe_client,
    )

    def attempt(_: int) -> dict:
        return lambda_handler(
            {
                "operation": "reserve",
                "order_id": "order-race-same",
                "items": [{"sku": "SKU-123", "quantity": 4}],
                "idempotency_key": "order-race-same-reservation",
            },
            lambda_context,
            service=svc_a,
        )

    with ThreadPoolExecutor(max_workers=5) as pool:
        results = list(pool.map(attempt, range(5)))

    assert all(r["status_code"] == 200 for r in results)
    assert all(r["body"]["reservation_id"] == "res-order-race-same" for r in results)
    stock = svc_a.get_stock("SKU-123")
    assert stock["available_qty"] == 16
    assert stock["reserved_qty"] == 4


def test_validation_and_unknown_operation_return_unified_error_envelope(
    service_a, lambda_context
) -> None:
    bad_op = lambda_handler(
        {"operation": "unknown"}, lambda_context, service=service_a
    )
    assert bad_op["status_code"] == 422
    assert bad_op["body"]["error"]["code"] == "VALIDATION_ERROR"
    assert bad_op["body"]["error"]["request_id"] == "req-test-001"

    bad_qty = lambda_handler(
        {
            "operation": "reserve",
            "order_id": "order-bad",
            "items": [{"sku": "SKU-123", "quantity": 0}],
            "idempotency_key": "k1",
        },
        lambda_context,
        service=service_a,
    )
    assert bad_qty["status_code"] == 422
    assert bad_qty["body"]["error"]["code"] == "VALIDATION_ERROR"


def test_sam_template_defines_primary_and_standby_on_shared_tables() -> None:
    template_path = Path(__file__).resolve().parents[3] / "infrastructure" / "template.yaml"
    assert template_path.exists()

    class _CfnLoader(yaml.SafeLoader):
        pass

    for tag in ("!Ref", "!GetAtt", "!Sub"):
        _CfnLoader.add_constructor(
            tag, lambda loader, node: {tag: loader.construct_scalar(node)}
        )

    template = yaml.load(template_path.read_text(), Loader=_CfnLoader)
    resources = template["Resources"]

    fn_a = resources["InventoryServiceAFunction"]["Properties"]
    fn_b = resources["InventoryServiceBFunction"]["Properties"]

    assert fn_a["CodeUri"] == "../workload/inventory_service/"
    assert fn_b["CodeUri"] == "../workload/inventory_service/"
    assert fn_a["Handler"] == "app.handler.lambda_handler"
    assert fn_b["Handler"] == "app.handler.lambda_handler"
    assert fn_a["Environment"]["Variables"]["SERVICE_ID"] == "inventory-a"
    assert fn_b["Environment"]["Variables"]["SERVICE_ID"] == "inventory-b"
    assert "ReservedConcurrentExecutions" in fn_a
    assert "ProvisionedConcurrencyConfig" not in fn_b
    assert "InventoryTable" in resources
    assert "ReservationsTable" in resources
