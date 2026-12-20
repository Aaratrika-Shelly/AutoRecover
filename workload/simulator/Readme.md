# AutoRecover Flash Sale Simulator

The AutoRecover Flash Sale Simulator is an asynchronous HTTP workload generator designed to simulate checkout traffic against the Workload API.

It supports baseline traffic, flash-sale traffic surges, configurable request pacing, and optional fault-injection integration with the Control Plane.

## Features

- Generates asynchronous checkout requests using `httpx`.
- Supports baseline, flash-sale, and custom workload scenarios.
- Configurable request count, concurrency, request rate, and simulation duration.
- Gradual traffic ramp-up to simulate increasing demand.
- Seeded SKU and quantity variation for reproducible payload variation.
- Supports optional `LATENCY`, `UNAVAILABLE`, and `ERROR_RATE` fault-injection requests.
- Collects HTTP status distributions, success rate, throughput, and p50/p95 latency.
- Records fault activation and cleanup timestamps and cleanup status.
- Exports simulation metrics as JSON.

## Requirements

- Python 3.10+
- `httpx`

Install the dependency:

```bash
python3 -m pip install httpx
```

To run the simulator tests, install pytest:

```bash
python3 -m pip install pytest
```

## Environment Variables

| Variable | Description |
|---|---|
| `WORKLOAD_API_URL` | Checkout API endpoint. Defaults to the configured example URL in the simulator. |
| `CONTROL_PLANE_API_URL` | Fault-injection API endpoint. Defaults to the configured example URL in the simulator. |
| `ADMIN_API_KEY` | Admin API key required when fault injection is requested. |

The simulator can generate normal checkout traffic without `ADMIN_API_KEY`. The key is required only when `--fault-type` is supplied.

## Usage

Run commands from the repository root:

### Baseline scenario

Generates steady checkout traffic using the baseline defaults.

```bash
python3 workload/simulator/flash_sale_simulator.py --scenario baseline
```

### Flash-sale scenario

Generates a higher-volume workload with increased concurrency and request rate.

```bash
python3 workload/simulator/flash_sale_simulator.py --scenario flash_sale
```

### Custom scenario

Custom scenarios require both `--requests` and `--concurrency`.

```bash
python3 workload/simulator/flash_sale_simulator.py \
  --scenario custom \
  --requests 200 \
  --concurrency 20 \
  --rate 10 \
  --duration 20 \
  --ramp-up 5 \
  --seed 42
```

### Fault-injection scenario

Example request for a latency fault:

```bash
export ADMIN_API_KEY="your-admin-api-key"

python3 workload/simulator/flash_sale_simulator.py \
  --scenario flash_sale \
  --fault-type LATENCY \
  --fault-target inventory-a
```

Other supported fault types are `UNAVAILABLE` and `ERROR_RATE`.

**Important:** Fault injection currently depends on a proposed Control Plane endpoint, `POST /api/v1/simulation/faults`. This endpoint is not yet implemented or deployed in the current infrastructure template. Fault-injection scenarios therefore require the corresponding Control Plane integration to be implemented and deployed before they can work against the deployed stack.

## CLI Options

| Argument | Description | Default |
|---|---|---|
| `--url` | Target checkout API URL | `WORKLOAD_API_URL` |
| `--scenario` | `baseline`, `flash_sale`, or `custom` | Required |
| `--requests` | Maximum number of requests to generate | 20; 100 for flash sale |
| `--concurrency` | Maximum number of in-flight requests | 2; 15 for flash sale |
| `--rate` | Target request generation rate (requests/second) | 2; 15 for flash sale |
| `--duration` | Traffic-generation window in seconds | Requests / rate |
| `--ramp-up` | Time in seconds to reach the target request rate | 2; 0 for flash sale |
| `--seed` | Seed for reproducible SKU and quantity selection | 42 |
| `--fault-type` | `LATENCY`, `UNAVAILABLE`, or `ERROR_RATE` | Disabled |
| `--fault-target` | `inventory-a` or `inventory-b` | `inventory-a` |
| `--error-rate` | Configured error probability for `ERROR_RATE` faults | 0.5 |
| `--fault-duration` | Requested fault duration in seconds | 60 |
| `--output` | Custom path for the JSON metrics output | Automatically generated |

## Workload Behaviour

- The simulator starts at 10% of the configured target request rate when ramp-up is enabled.
- The request rate increases linearly until it reaches the configured target rate.
- A semaphore limits the number of concurrent in-flight checkout requests.
- Traffic generation stops when either the request limit or duration deadline is reached.
- Requests already started are allowed to finish after the traffic-generation window.
- The random seed controls SKU and quantity selection. UUID-based customer IDs and idempotency keys remain unique and are not deterministic.

## Metrics

Each run produces a JSON report containing:

- Run ID, scenario name, and timestamps.
- Workload configuration.
- Total requests and successful 2xx responses.
- 3xx redirects, 4xx errors, 429 throttled requests, and 5xx errors.
- Network errors.
- Success rate and achieved requests per second.
- p50 and p95 request latency.
- Fault activation timestamp, cleanup attempt timestamp, successful deactivation timestamp when available, and cleanup status.

The fault duration metric represents the elapsed time from observed activation to the start of the cleanup attempt. It is not a server-confirmed fault duration.

## Output

By default, each run writes a JSON report to:

```text
run_<scenario>_<run_id>.json
```

A custom output path can be supplied:

```bash
python3 workload/simulator/flash_sale_simulator.py \
  --scenario baseline \
  --output results/baseline.json
```

## Tests

Run the simulator unit tests from the repository root:

```bash
python3 -m pytest workload/simulator/tests/test_simulator.py -q
```

The tests cover metric aggregation, CLI validation, seeded payload variation, and fault activation/deactivation behaviour.