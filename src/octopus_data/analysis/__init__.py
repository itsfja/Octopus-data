"""Analysis modules: tariff comparison, solar sizing, load shifting, ...

Importing this package registers all built-in modules with the registry.
"""

from octopus_data.analysis import (  # noqa: F401
    battery,
    heat_pump,
    load_shift,
    solar_sizing,
    tariff_compare,
    tariffs,
)
from octopus_data.analysis.base import (
    AnalysisError,
    AnalysisModule,
    AnalysisResult,
    PointOfInterest,
)
from octopus_data.analysis.registry import all_modules, get, register, run

__all__ = [
    "AnalysisError",
    "AnalysisModule",
    "AnalysisResult",
    "PointOfInterest",
    "all_modules",
    "get",
    "register",
    "run",
]
