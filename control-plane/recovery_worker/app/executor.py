"""Recovery execution helpers: standby health checks and checkout-path verification."""

from __future__ import annotations

from dataclasses import dataclass
import json
import time
from typing import Any, Callable
import urllib.error
import urllib.request

import boto3
from botocore.config import Config as BotocoreConfig

from app.config import WorkerSettings
from app.repositories import ControlPlaneStateRepository


@dataclass(frozen=True)
class HealthCheckOutcome:
    """Result of invoking an inventory Lambda's health_check operation."""

    healthy: bool
    target_service: str
    status_code: int | None
    reason: str
    duration_ms: float


@dataclass(frozen=True)
class VerificationOutcome:
    """Result of verifying end-to-end recovery via the workload checkout path."""

    passed: bool
    target_service: str
    http_status: int | None
    order_id: str | None
    reservation_id: str | None
    duration_ms: float
    attempts: int
    reason: str


HttpPostCallable = Callable[[str, dict[str, Any], float], tuple[int, dict[str, Any]]]


def _default_http_post(
    url: str,
    payload: dict[str, Any],
    timeout_seconds: float,
) -> tuple[int, dict[str, Any]]:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "Content-Type": "application/json",
            "User-Agent": "autorecover-recovery-worker/1.0",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_seconds) as resp:
            raw_body = resp.read().decode("utf-8")
            parsed = json.loads(raw_body) if raw_body else {}
            return int(resp.status), parsed if isinstance(parsed, dict) else {}
    except urllib.error.HTTPError as exc:
        raw_err = exc.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(raw_err) if raw_err else {}
        except json.JSONDecodeError:
            parsed = {"raw": raw_err[:256]}
        return int(exc.code), parsed if isinstance(parsed, dict) else {}


class StandbyHealthChecker:
    """Invokes target inventory Lambda with operation='health_check'."""

    def __init__(
        self,
        *,
        settings: WorkerSettings,
        lambda_client: Any | None = None,
    ) -> None:
        self._settings = settings
        self._function_map = {
            "inventory-a": settings.inventory_a_function,
            "inventory-b": settings.inventory_b_function,
        }
        if lambda_client is not None:
            self._lambda_client = lambda_client
        else:
            boto_cfg = BotocoreConfig(
                connect_timeout=min(settings.health_check_timeout_seconds, 3.0),
                read_timeout=settings.health_check_timeout_seconds,
                retries={"max_attempts": 1},
            )
            self._lambda_client = boto3.client(
                "lambda",
                region_name=settings.aws_region,
                config=boto_cfg,
            )

    def check(self, target_service: str) -> HealthCheckOutcome:
        """Invoke ``health_check`` on ``target_service`` and validate its payload."""
        started = time.perf_counter()
        function_name = self._function_map.get(target_service)
        if not function_name:
            return HealthCheckOutcome(
                healthy=False,
                target_service=target_service,
                status_code=None,
                reason=f"Unsupported inventory target '{target_service}'",
                duration_ms=round((time.perf_counter() - started) * 1000, 2),
            )

        try:
            response = self._lambda_client.invoke(
                FunctionName=function_name,
                InvocationType="RequestResponse",
                Payload=json.dumps({"operation": "health_check"}).encode("utf-8"),
            )
        except Exception as exc:
            return HealthCheckOutcome(
                healthy=False,
                target_service=target_service,
                status_code=None,
                reason=f"Lambda invoke failed: {exc}",
                duration_ms=round((time.perf_counter() - started) * 1000, 2),
            )

        duration_ms = round((time.perf_counter() - started) * 1000, 2)
        if response.get("FunctionError"):
            return HealthCheckOutcome(
                healthy=False,
                target_service=target_service,
                status_code=500,
                reason=f"Lambda returned FunctionError: {response.get('FunctionError')}",
                duration_ms=duration_ms,
            )

        raw_payload = response.get("Payload")
        if raw_payload is None:
            return HealthCheckOutcome(
                healthy=False,
                target_service=target_service,
                status_code=None,
                reason="Health check returned empty payload",
                duration_ms=duration_ms,
            )

        try:
            raw_bytes = raw_payload.read()
            if isinstance(raw_bytes, bytes):
                raw_bytes = raw_bytes.decode("utf-8")
            parsed = json.loads(raw_bytes)
        except Exception as exc:
            return HealthCheckOutcome(
                healthy=False,
                target_service=target_service,
                status_code=None,
                reason=f"Malformed health check response JSON: {exc}",
                duration_ms=duration_ms,
            )

        if not isinstance(parsed, dict):
            return HealthCheckOutcome(
                healthy=False,
                target_service=target_service,
                status_code=None,
                reason="Health check response must be a JSON object",
                duration_ms=duration_ms,
            )

        status_code = parsed.get("status_code")
        body = parsed.get("body")
        if (
            status_code == 200
            and isinstance(body, dict)
            and body.get("status") == "healthy"
            and body.get("service") == target_service
        ):
            return HealthCheckOutcome(
                healthy=True,
                target_service=target_service,
                status_code=200,
                reason=f"Target '{target_service}' reported healthy",
                duration_ms=duration_ms,
            )

        return HealthCheckOutcome(
            healthy=False,
            target_service=target_service,
            status_code=status_code if isinstance(status_code, int) else None,
            reason=f"Unexpected health check response: {parsed}",
            duration_ms=duration_ms,
        )


class CheckoutVerifier:
    """Verifies post-recovery health through the public Workload checkout API."""

    def __init__(
        self,
        *,
        settings: WorkerSettings,
        state_repo: ControlPlaneStateRepository,
        health_checker: StandbyHealthChecker,
        http_post: HttpPostCallable | None = None,
    ) -> None:
        self._settings = settings
        self._state_repo = state_repo
        self._health_checker = health_checker
        self._http_post = http_post or _default_http_post

    def verify(
        self,
        *,
        incident_id: str,
        action_id: str,
        expected_target: str,
    ) -> VerificationOutcome:
        """Confirm routing state, target health, and normal checkout path success."""
        started = time.perf_counter()

        routing = self._state_repo.get_routing_config()
        if not routing or routing.get("active_inventory") != expected_target:
            active = routing.get("active_inventory") if routing else None
            return VerificationOutcome(
                passed=False,
                target_service=expected_target,
                http_status=None,
                order_id=None,
                reservation_id=None,
                duration_ms=round((time.perf_counter() - started) * 1000, 2),
                attempts=0,
                reason=(
                    f"Routing verification failed: expected active_inventory='{expected_target}', "
                    f"observed '{active}'."
                ),
            )

        target_state = (routing.get("targets") or {}).get(expected_target) or {}
        if target_state.get("circuit_breaker_state") != "CLOSED":
            return VerificationOutcome(
                passed=False,
                target_service=expected_target,
                http_status=None,
                order_id=None,
                reservation_id=None,
                duration_ms=round((time.perf_counter() - started) * 1000, 2),
                attempts=0,
                reason=(
                    f"Target '{expected_target}' circuit breaker is not CLOSED "
                    f"(state='{target_state.get('circuit_breaker_state')}')."
                ),
            )

        health = self._health_checker.check(expected_target)
        if not health.healthy:
            return VerificationOutcome(
                passed=False,
                target_service=expected_target,
                http_status=health.status_code,
                order_id=None,
                reservation_id=None,
                duration_ms=round((time.perf_counter() - started) * 1000, 2),
                attempts=0,
                reason=f"Target health check failed during verification: {health.reason}",
            )

        checkout_url = self._settings.workload_checkout_url.strip()
        if not checkout_url:
            return VerificationOutcome(
                passed=False,
                target_service=expected_target,
                http_status=None,
                order_id=None,
                reservation_id=None,
                duration_ms=round((time.perf_counter() - started) * 1000, 2),
                attempts=0,
                reason="WORKLOAD_CHECKOUT_URL is not configured for post-recovery verification.",
            )

        max_attempts = max(1, self._settings.verification_max_attempts)
        per_attempt_timeout = max(0.5, self._settings.verification_timeout_seconds)
        overall_budget = per_attempt_timeout * max_attempts + 1.0

        last_status: int | None = None
        last_reason = "Verification request did not complete"
        attempts_run = 0

        for attempt in range(1, max_attempts + 1):
            elapsed = time.perf_counter() - started
            remaining = overall_budget - elapsed
            if remaining <= 0.1:
                last_reason = "Verification exceeded overall time budget"
                break

            attempts_run = attempt
            payload = {
                "customer_id": "autorecover-verifier",
                "items": [{"sku": self._settings.verification_sku, "quantity": 1}],
                "idempotency_key": f"verify-{incident_id}-{action_id}-{attempt}",
            }
            try:
                status_code, body = self._http_post(
                    checkout_url,
                    payload,
                    min(per_attempt_timeout, remaining),
                )
            except Exception as exc:
                last_status = None
                last_reason = f"Verification HTTP request error: {exc}"
                continue

            last_status = status_code
            if status_code in (200, 201, 202) and isinstance(body, dict):
                order_id = body.get("order_id")
                order_status = body.get("status")
                reservation_id = body.get("reservation_id")
                if (
                    isinstance(order_id, str)
                    and order_id
                    and order_status == "PENDING_PAYMENT"
                ):
                    return VerificationOutcome(
                        passed=True,
                        target_service=expected_target,
                        http_status=status_code,
                        order_id=order_id,
                        reservation_id=(
                            reservation_id if isinstance(reservation_id, str) else None
                        ),
                        duration_ms=round((time.perf_counter() - started) * 1000, 2),
                        attempts=attempts_run,
                        reason=(
                            f"Checkout verification succeeded via {checkout_url} "
                            f"(HTTP {status_code}, order_id={order_id}, active_inventory={expected_target})."
                        ),
                    )
                last_reason = f"Unexpected checkout verification body: {body}"
            else:
                last_reason = f"Checkout verification returned HTTP {status_code}: {body}"

        return VerificationOutcome(
            passed=False,
            target_service=expected_target,
            http_status=last_status,
            order_id=None,
            reservation_id=None,
            duration_ms=round((time.perf_counter() - started) * 1000, 2),
            attempts=attempts_run,
            reason=last_reason,
        )
