"""Base types for analysis modules."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from octopus_data.storage.database import Database


class AnalysisError(RuntimeError):
    """Raised when an analysis cannot be run (e.g. missing data)."""


@dataclass
class PointOfInterest:
    title: str
    detail: str
    severity: str = "info"  # info | good | warning


@dataclass
class AnalysisResult:
    module: str
    title: str
    summary: str
    tables: dict[str, pd.DataFrame] = field(default_factory=dict)
    points_of_interest: list[PointOfInterest] = field(default_factory=list)


class AnalysisModule(ABC):
    name: str = ""
    title: str = ""
    description: str = ""

    @abstractmethod
    def run(self, db: Database, params: dict[str, Any]) -> AnalysisResult:
        """Run the analysis and return tables plus points of interest."""
