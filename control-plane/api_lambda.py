"""SAM Lambda entrypoint exposing control-plane API with sibling control-plane modules."""

from pathlib import Path
import sys

_API_ROOT = Path(__file__).resolve().parent / "api"
if str(_API_ROOT) not in sys.path:
    sys.path.insert(0, str(_API_ROOT))

from app.main import lambda_handler  # noqa: E402, F401
