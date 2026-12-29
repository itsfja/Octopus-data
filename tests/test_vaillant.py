from __future__ import annotations

import pytest

from octopus_data.sources.home_assistant import DEFAULT_HA_ENTITIES
from octopus_data.sources.vaillant import (
    VaillantEntityError,
    discover_vaillant_entities,
    match_vaillant_entities,
    resolve_entity_groups,
)

HEATING_ELECTRICITY = (
    "sensor.number38_device_0_arotherm_plus_consumed_electrical_energy_heating"
)
HEATING_OUTPUT = "sensor.number38_device_0_arotherm_plus_heat_generated_heating"
OUTDOOR = "sensor.number38_outdoor_temperature"


class FakeClient:
    def __init__(self, states: list[dict]) -> None:
        self.states = states
        self.calls = 0

    def get_states(self) -> list[dict]:
        self.calls += 1
        return self.states


def test_matches_real_myvaillant_entity_names() -> None:
    matches = match_vaillant_entities(
        [
            HEATING_ELECTRICITY,
            HEATING_OUTPUT,
            OUTDOOR,
            "sensor.number38_heating_energy_efficiency",
            "sensor.number38_device_0_arotherm_plus_heating_energy_efficiency",
        ]
    )

    assert matches["heating_electricity"] == HEATING_ELECTRICITY
    assert matches["heating_output"] == HEATING_OUTPUT
    assert matches["outdoor_temperature"] == OUTDOOR
    assert matches["reported_efficiency"].endswith(
        "_device_0_arotherm_plus_heating_energy_efficiency"
    )


def test_prefix_disambiguates_multiple_systems() -> None:
    ids = [
        HEATING_ELECTRICITY,
        HEATING_OUTPUT,
        HEATING_ELECTRICITY.replace("number38", "otherhome"),
        HEATING_OUTPUT.replace("number38", "otherhome"),
    ]

    with pytest.raises(VaillantEntityError, match="Ambiguous"):
        match_vaillant_entities(ids)

    matches = match_vaillant_entities(ids, "number38")

    assert matches["heating_electricity"] == HEATING_ELECTRICITY
    assert matches["heating_output"] == HEATING_OUTPUT


def test_discovers_states_and_resolves_combined_groups() -> None:
    client = FakeClient(
        [
            {"entity_id": HEATING_ELECTRICITY},
            {"entity_id": HEATING_OUTPUT},
            {"entity_id": OUTDOOR},
        ]
    )

    entities = resolve_entity_groups(
        client, ["powerwall", "vaillant", "sensor.powerwall_percentage_charged"]
    )

    assert client.calls == 1
    assert len(entities) == len(set(entities))
    assert set(DEFAULT_HA_ENTITIES) <= set(entities)
    assert {HEATING_ELECTRICITY, HEATING_OUTPUT, OUTDOOR} <= set(entities)
    assert entities.count("sensor.powerwall_percentage_charged") == 1


def test_all_group_accepts_prefix() -> None:
    client = FakeClient(
        [
            {"entity_id": HEATING_ELECTRICITY},
            {"entity_id": HEATING_OUTPUT},
            {
                "entity_id": HEATING_ELECTRICITY.replace("number38", "otherhome")
            },
            {"entity_id": HEATING_OUTPUT.replace("number38", "otherhome")},
        ]
    )

    entities = resolve_entity_groups(client, ["all:number38"])

    assert HEATING_ELECTRICITY in entities
    assert HEATING_OUTPUT in entities
    assert not any("otherhome" in entity for entity in entities)
    assert set(DEFAULT_HA_ENTITIES) <= set(entities)


def test_missing_core_entities_raise_helpful_error() -> None:
    client = FakeClient([{"entity_id": OUTDOOR}])

    with pytest.raises(VaillantEntityError, match="core myVAILLANT"):
        resolve_entity_groups(client, ["vaillant"])


def test_discovery_can_return_optional_entities_without_core() -> None:
    matches = discover_vaillant_entities([{"entity_id": OUTDOOR}])

    assert matches == {"outdoor_temperature": OUTDOOR}


def test_explicit_entities_do_not_require_discovery() -> None:
    client = FakeClient([])

    entities = resolve_entity_groups(client, ["sensor.a", "sensor.b"])

    assert entities == ["sensor.a", "sensor.b"]
    assert client.calls == 0
