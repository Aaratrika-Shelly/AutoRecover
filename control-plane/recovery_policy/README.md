# AutoRecover Recovery Policy Engine

Deterministic, guardrail-protected Recovery Policy Engine (`Aaratrika-Shelly/AutoRecover#14`) that evaluates incident context, dependency blast-radius results, and current inventory routing state to produce structured `EXECUTABLE`, `SUPPRESSED`, or `NO_MATCH` recovery decisions.

## Key Capabilities

- **Deterministic Rule Catalog (`app/policies.py`):** Maps active inventory failures (`inventory-a` or `inventory-b` dynamically via `active-inventory`), router isolation, checkout throttling, and async queue backlog mitigation to typed `RecoveryPolicy` definitions (`docs/schemas.md` Section 7.1), mergeable with `autorecover-policies` in DynamoDB.
- **Active vs. Standby & Target Eligibility:** Suppresses automated failover on standby-capacity failures (`ACTION_SKIPPED_STANDBY_FAILURE`) and rejects failover when the standby target is unhealthy or has an `OPEN` circuit breaker (`ACTION_SKIPPED_STANDBY_UNAVAILABLE`).
- **Atomic Cooldown & Retry Guardrails (`app/repository.py`):** Uses DynamoDB `TransactWriteItems` across `autorecover-policy-guardrails` and `autorecover-recovery-actions` with conditional version/cooldown/retry expressions so concurrent event deliveries cannot bypass cooldown windows (`ACTION_SKIPPED_COOLDOWN`) or retry limits (`ACTION_SKIPPED_RETRY_LIMIT`).
- **Traceable Suppressed Decisions:** Suppressed evaluations are logged as `REJECTED` records for auditability without incrementing `executed_attempts` or counting toward retry limits.

## Running Tests

From the repository root:

```bash
.venv/bin/pytest -v control-plane/recovery_policy/tests
```
