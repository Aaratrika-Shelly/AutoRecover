"""Tests for DeterministicPaymentSimulator."""

import pytest

from app.models import PaymentJobMessage
from app.simulator import DeterministicPaymentSimulator
from tests.conftest import make_payment_payload


def _job(order_id: str) -> PaymentJobMessage:
    return PaymentJobMessage.model_validate(make_payment_payload(order_id=order_id))


def test_deterministic_success_mode() -> None:
    sim = DeterministicPaymentSimulator(mode="success")
    result = sim.simulate(_job("order-1"))
    assert result.outcome == "PAID"
    assert result.order_id == "order-1"


def test_deterministic_failure_mode() -> None:
    sim = DeterministicPaymentSimulator(mode="failure")
    result = sim.simulate(_job("order-1"))
    assert result.outcome == "PAYMENT_FAILED"
    assert result.order_id == "order-1"


def test_explicit_failure_order_ids_override_auto_mode() -> None:
    sim = DeterministicPaymentSimulator(
        mode="auto",
        failure_rate_percent=0,
        failure_order_ids={"order-decline"},
    )
    assert sim.simulate(_job("order-decline")).outcome == "PAYMENT_FAILED"
    assert sim.simulate(_job("order-approve")).outcome == "PAID"


def test_repeated_simulation_returns_identical_result() -> None:
    sim = DeterministicPaymentSimulator(mode="auto", failure_rate_percent=50)
    results = [sim.simulate(_job(f"order-{i}")) for i in range(30)]
    repeated = [sim.simulate(_job(f"order-{i}")) for i in range(30)]

    assert results == repeated
    outcomes = {r.outcome for r in results}
    assert outcomes == {"PAID", "PAYMENT_FAILED"}


def test_invalid_failure_rate_raises() -> None:
    with pytest.raises(ValueError):
        DeterministicPaymentSimulator(mode="auto", failure_rate_percent=101)
    with pytest.raises(ValueError):
        DeterministicPaymentSimulator(mode="auto", failure_rate_percent=-1)
