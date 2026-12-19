
from dataclasses import dataclass
from typing import Any, Dict, Optional


@dataclass
class InventoryTarget:
    circuit_breaker_state: str
    failure_count: int = 0
    opened_at: Optional[str] = None
    cooldown_until: Optional[str] = None


@dataclass
class RoutingConfig:
    config_id: str
    active_inventory: str
    standby_inventory: str
    targets: Dict[str, InventoryTarget]
    version: int

    @classmethod
    def from_dict(cls, data: Dict[str, Any]):
        targets = {
            name: InventoryTarget(**details)
            for name, details in data["targets"].items()
        }

        return cls(
            config_id=data["config_id"],
            active_inventory=data["active_inventory"],
            standby_inventory=data["standby_inventory"],
            targets=targets,
            version=data["version"]
        )
