"""Registry of analysis modules.

Modules register themselves at import time; the presentation layer (CLI now,
Streamlit in phase 4) discovers and runs them through this registry.
"""

from __future__ import annotations

from typing import Any

from octopus_data.analysis.base import AnalysisError, AnalysisModule, AnalysisResult
from octopus_data.storage.database import Database

_REGISTRY: dict[str, AnalysisModule] = {}


def register(module: AnalysisModule) -> AnalysisModule:
    if not module.name:
        raise ValueError("Analysis modules must define a name")
    _REGISTRY[module.name] = module
    return module


def get(name: str) -> AnalysisModule:
    try:
        return _REGISTRY[name]
    except KeyError:
        available = ", ".join(sorted(_REGISTRY)) or "none"
        raise AnalysisError(
            f"Unknown analysis module '{name}'. Available: {available}"
        ) from None


def all_modules() -> list[AnalysisModule]:
    return [_REGISTRY[name] for name in sorted(_REGISTRY)]


def run(name: str, db: Database, params: dict[str, Any] | None = None) -> AnalysisResult:
    return get(name).run(db, params or {})
