# Dynamic Inventory Router

## Overview

The Dynamic Inventory Router is an internal AWS Lambda service in the AutoRecover project.

Its responsibility is to route inventory requests to the currently active inventory service (Inventory A or Inventory B) using the latest routing configuration stored in Amazon DynamoDB.

The router does not independently decide when to fail over. Recovery Worker owns failover decisions and routing configuration updates.

## Architecture

The request flow is:

1. Order Service invokes the Dynamic Inventory Router.
2. Router reads the latest routing configuration from DynamoDB.
3. Router identifies the active inventory target.
4. Router validates the target and checks its circuit-breaker state.
5. Router invokes the corresponding Inventory Lambda.
6. Router returns the downstream response.

A strongly consistent DynamoDB read is performed for every request to avoid using stale routing information.

## Project Structure

```text
inventory_router/
├── app/
│   ├── __init__.py
│   ├── config.py
│   ├── exceptions.py
│   ├── handler.py
│   ├── models.py
│   ├── repository.py
│   └── router.py
├── tests/
│   ├── __init__.py
│   ├── test_repository.py
│   └── test_router.py
├── requirements.txt
├── requirements-dev.txt
└── README.md
```

## Routing Configuration

The router reads the `inventory-routing` item from the `autorecover-routing-config` DynamoDB table.

Example configuration:

```json
{
  "config_id": "inventory-routing",
  "active_inventory": "inventory-b",
  "standby_inventory": "inventory-a",
  "targets": {
    "inventory-a": {
      "circuit_breaker_state": "OPEN",
      "failure_count": 5,
      "opened_at": "2026-12-18T09:01:00Z",
      "cooldown_until": "2026-12-18T09:03:00Z"
    },
    "inventory-b": {
      "circuit_breaker_state": "CLOSED",
      "failure_count": 0,
      "opened_at": null,
      "cooldown_until": null
    }
  },
  "version": 2
}
```

The router checks the circuit-breaker state of the active inventory target before invoking it.

Supported circuit-breaker states include:

- `CLOSED`
- `OPEN`
- `HALF_OPEN`

The router currently permits routing only when the active target's state is `CLOSED`.

## Configuration

The router uses environment variables:

| Variable | Description |
|---|---|
| `ROUTING_TABLE` | DynamoDB routing configuration table |
| `INVENTORY_A_FUNCTION` | Inventory A Lambda function name |
| `INVENTORY_B_FUNCTION` | Inventory B Lambda function name |
| `AWS_REGION` | AWS deployment region |
| `LOG_LEVEL` | Logging level |

Default values are defined in `app/config.py`.

## Error Handling

The router handles the following conditions:

- Missing routing configuration
- Invalid active inventory target
- Missing target configuration
- Open or non-closed circuit breaker
- DynamoDB read failures
- Inventory Lambda invocation failures
- Unexpected handler errors

Application-specific routing errors are represented by custom exceptions in `app/exceptions.py`.

The Lambda handler returns structured error responses with request IDs for troubleshooting.

## Local Setup

Install dependencies:

```bash
pip install -r requirements-dev.txt
```

Run the test suite from the service directory:

```bash
python -m pytest -v
```

The tests use mocked AWS clients and repositories. They do not require a live AWS account.

## AWS Infrastructure

The infrastructure template is maintained at:

```text
infrastructure/template.yaml
```

It defines:

- The routing configuration DynamoDB table
- The Dynamic Inventory Router Lambda
- Environment variables
- Read access to the routing table
- Permission to invoke Inventory A and Inventory B

The Inventory A and Inventory B function ARNs are supplied as template parameters.

AWS deployment and integration testing must be completed separately.

## Design Responsibilities

The Dynamic Inventory Router:

- Reads routing configuration before every request.
- Uses strongly consistent DynamoDB reads.
- Routes requests to the configured active inventory.
- Checks the active target's circuit-breaker state.
- Preserves the downstream inventory response.
- Does not modify routing configuration.
- Does not independently perform failover.
- Does not maintain a long-lived routing cache.

Recovery Worker is responsible for updating the routing configuration and managing failover decisions.
