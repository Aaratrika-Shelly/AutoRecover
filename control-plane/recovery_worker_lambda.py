"""SAM Lambda entrypoint exposing recovery_worker with sibling control-plane modules."""

from pathlib import Path
import sys

_WORKER_ROOT = Path(__file__).resolve().parent / "recovery_worker"
if str(_WORKER_ROOT) not in sys.path:
    sys.path.insert(0, str(_WORKER_ROOT))

from app.handler import lambda_handler  # noqa: E402, F401
