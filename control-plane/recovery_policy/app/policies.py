"""Predefined deterministic recovery policies for the AutoRecover MVP workload."""

from __future__ import annotations

from app.config import PolicyEngineSettings
from app.models import RecoveryPolicy


def get_default_policies(
    settings: PolicyEngineSettings | None = None,
) -> list[RecoveryPolicy]:
    """Return the default ordered MVP recovery policies.

    Cooldown durations and retry limits derive from ``PolicyEngineSettings`` so
    they remain configurable rather than hardcoded across handlers.
    """
    cfg = settings or PolicyEngineSettings.from_env()
    cooldown = cfg.default_cooldown_seconds
    max_retries = cfg.default_max_retries

    return [
        RecoveryPolicy(
            policy_id="pol-inventory-failover",
            failure_type="HIGH_LATENCY",
            failure_types=[
                "HIGH_LATENCY",
                "HIGH_ERROR_RATE",
                "THROTTLING",
                "UNAVAILABLE",
            ],
            target_service="active-inventory",
            action_type="INVENTORY_FAILOVER",
            max_retries=max_retries,
            cooldown_seconds=cooldown,
            enabled=True,
            allowed_severities=["MEDIUM", "HIGH", "CRITICAL"],
            require_active_path=True,
            priority=10,
            description=(
                "Open circuit breaker on the active degraded inventory service and "
                "fail over routing to the healthy standby inventory target."
            ),
        ),
        RecoveryPolicy(
            policy_id="pol-inventory-router-breaker",
            failure_type="HIGH_ERROR_RATE",
            failure_types=["HIGH_ERROR_RATE", "UNAVAILABLE", "THROTTLING"],
            target_service="inventory-router",
            action_type="OPEN_CIRCUIT_BREAKER",
            max_retries=max_retries,
            cooldown_seconds=cooldown,
            enabled=True,
            allowed_severities=["HIGH", "CRITICAL"],
            require_active_path=True,
            priority=20,
            description=(
                "Open the active inventory circuit breaker when Inventory Router "
                "experiences sustained downstream failures."
            ),
        ),
        RecoveryPolicy(
            policy_id="pol-order-traffic-throttling",
            failure_type="THROTTLING",
            failure_types=["THROTTLING", "HIGH_LATENCY"],
            target_service="order-service",
            action_type="TRAFFIC_THROTTLING",
            max_retries=max_retries,
            cooldown_seconds=cooldown,
            enabled=True,
            allowed_severities=["HIGH", "CRITICAL"],
            require_active_path=True,
            priority=30,
            description=(
                "Apply checkout traffic throttling when Order Service experiences "
                "sustained throttling or severe latency."
            ),
        ),
        RecoveryPolicy(
            policy_id="pol-queue-backlog-mitigation",
            failure_type="QUEUE_BACKLOG",
            failure_types=["QUEUE_BACKLOG", "THROTTLING"],
            target_service="payment-queue",
            target_services=["payment-queue", "payment-service"],
            action_type="QUEUE_BACKLOG_MITIGATION",
            max_retries=max_retries,
            cooldown_seconds=cooldown,
            enabled=True,
            allowed_severities=["MEDIUM", "HIGH", "CRITICAL"],
            require_active_path=False,
            priority=40,
            description=(
                "Mitigate asynchronous payment queue backlog without disrupting "
                "synchronous checkout routing."
            ),
        ),
    ]
