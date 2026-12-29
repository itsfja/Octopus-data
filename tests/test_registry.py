from __future__ import annotations

import pytest

from octopus_data.analysis import AnalysisError, registry


def test_builtin_modules_registered() -> None:
    names = {module.name for module in registry.all_modules()}

    assert {"tariff_compare", "solar_sizing", "load_shift", "battery", "heat_pump"} <= names


def test_unknown_module_raises() -> None:
    with pytest.raises(AnalysisError, match="Unknown analysis module"):
        registry.get("does_not_exist")
