"""Isolated loader for sibling control-plane modules (dependency_graph, recovery_policy).

All control-plane packages expose their modules under a top-level ``app``
package. Scoping ``sys.modules['app']`` during import allows the Recovery Worker
to reuse ``BlastRadiusAnalyzer`` and ``RecoveryPolicyEvaluator`` directly
without duplicating domain logic or colliding with ``recovery_worker.app``.
"""

from __future__ import annotations

from dataclasses import dataclass
import importlib
from pathlib import Path
import sys
from types import ModuleType
from typing import Any


@dataclass(frozen=True)
class ControlPlaneModules:
    """Cached references to the imported sibling control-plane packages."""

    dependency_graph: ModuleType
    recovery_policy: ModuleType


_CACHED_MODULES: ControlPlaneModules | None = None


def _resolve_control_plane_root() -> Path:
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "dependency_graph").is_dir() and (parent / "recovery_policy").is_dir():
            return parent
    raise ImportError(
        "Unable to locate sibling control-plane modules 'dependency_graph' and 'recovery_policy'."
    )


def _import_isolated_app_package(package_dir: Path, alias: str) -> ModuleType:
    if alias in sys.modules:
        return sys.modules[alias]

    # Snapshot any existing 'app' modules (e.g. recovery_worker's own app.*)
    saved_app_modules: dict[str, ModuleType] = {
        name: mod
        for name, mod in list(sys.modules.items())
        if name == "app" or name.startswith("app.")
    }
    for name in saved_app_modules:
        sys.modules.pop(name, None)

    package_str = str(package_dir)
    added_to_path = package_str not in sys.path
    if added_to_path:
        sys.path.insert(0, package_str)

    try:
        importlib.invalidate_caches()
        loaded = importlib.import_module("app")
        sys.modules[alias] = loaded
        return loaded
    finally:
        for name in list(sys.modules):
            if name == "app" or name.startswith("app."):
                sys.modules.pop(name, None)
        sys.modules.update(saved_app_modules)
        if added_to_path and package_str in sys.path:
            sys.path.remove(package_str)


def load_control_plane_modules() -> ControlPlaneModules:
    """Import and return dependency_graph and recovery_policy modules once."""
    global _CACHED_MODULES
    if _CACHED_MODULES is not None:
        return _CACHED_MODULES

    root = _resolve_control_plane_root()
    dep_mod = _import_isolated_app_package(
        root / "dependency_graph",
        "_autorecover_dependency_graph_app",
    )
    pol_mod = _import_isolated_app_package(
        root / "recovery_policy",
        "_autorecover_recovery_policy_app",
    )
    _CACHED_MODULES = ControlPlaneModules(
        dependency_graph=dep_mod,
        recovery_policy=pol_mod,
    )
    return _CACHED_MODULES
