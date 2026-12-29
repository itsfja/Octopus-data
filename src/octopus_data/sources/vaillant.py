"""Discovery and named groups for myVAILLANT Home Assistant entities."""

from __future__ import annotations

import logging
from collections.abc import Iterable

from octopus_data.sources.home_assistant import DEFAULT_HA_ENTITIES

logger = logging.getLogger(__name__)

VAILLANT_ROLE_SUFFIXES = {
    "heating_electricity": "_device_0_arotherm_plus_consumed_electrical_energy_heating",
    "dhw_electricity": "_device_0_arotherm_plus_consumed_electrical_energy_domestic_hot_water",
    "heating_output": "_device_0_arotherm_plus_heat_generated_heating",
    "dhw_output": "_device_0_arotherm_plus_heat_generated_domestic_hot_water",
    "heating_environment": "_device_0_arotherm_plus_earned_environment_energy_heating",
    "dhw_environment": "_device_0_arotherm_plus_earned_environment_energy_domestic_hot_water",
    "reported_efficiency": "_device_0_arotherm_plus_heating_energy_efficiency",
    "outdoor_temperature": "_outdoor_temperature",
    "flow_temperature": "_circuit_0_current_flow_temperature",
    "flow_setpoint": "_circuit_0_flow_temperature_setpoint",
    "energy_state": "_energy_manager_state",
    "circuit_state": "_circuit_0_state",
    "dhw_temperature": "_domestic_hot_water_0_tank_temperature",
    "dhw_setpoint": "_domestic_hot_water_0_setpoint",
}
VAILLANT_ENERGY_ROLES = (
    "heating_electricity",
    "dhw_electricity",
    "heating_output",
    "dhw_output",
    "heating_environment",
    "dhw_environment",
)
VAILLANT_CORE_ROLES = ("heating_electricity", "heating_output")


class VaillantEntityError(RuntimeError):
    """Raised when myVAILLANT entities are missing or ambiguous."""


def match_vaillant_entities(
    entity_ids: Iterable[str], prefix: str | None = None
) -> dict[str, str]:
    ids = sorted(set(entity_ids))
    if prefix:
        marker = f".{prefix}_"
        ids = [entity_id for entity_id in ids if marker in entity_id]
    matches: dict[str, str] = {}
    ambiguous: dict[str, list[str]] = {}
    for role, suffix in VAILLANT_ROLE_SUFFIXES.items():
        found = [entity_id for entity_id in ids if entity_id.endswith(suffix)]
        if len(found) == 1:
            matches[role] = found[0]
        elif len(found) > 1:
            ambiguous[role] = found
    if ambiguous:
        details = "; ".join(
            f"{role}: {', '.join(found)}" for role, found in ambiguous.items()
        )
        raise VaillantEntityError(
            f"Ambiguous myVAILLANT entities ({details}). Use a group prefix "
            "such as 'vaillant:number38' or explicit entity IDs."
        )
    return matches


def discover_vaillant_entities(
    states: Iterable[dict], prefix: str | None = None
) -> dict[str, str]:
    return match_vaillant_entities(
        [
            state["entity_id"]
            for state in states
            if state.get("entity_id")
        ],
        prefix,
    )


def resolve_entity_groups(client, requested: Iterable[str]) -> list[str]:
    resolved: list[str] = []
    states: list[dict] | None = None

    def add(entity_ids: Iterable[str]) -> None:
        for entity_id in entity_ids:
            if entity_id not in resolved:
                resolved.append(entity_id)

    def add_vaillant(prefix: str | None) -> None:
        nonlocal states
        if states is None:
            states = client.get_states()
        matches = discover_vaillant_entities(states, prefix)
        missing_core = [
            role for role in VAILLANT_CORE_ROLES if role not in matches
        ]
        if missing_core:
            raise VaillantEntityError(
                "Could not find the core myVAILLANT heating electricity/output "
                f"entities (missing: {', '.join(missing_core)}). Check that "
                "myPyllant is working or use explicit entity IDs."
            )
        missing = sorted(set(VAILLANT_ROLE_SUFFIXES) - set(matches))
        if missing:
            logger.warning("myVAILLANT optional entities not found: %s", missing)
        add(matches.values())

    for item in requested:
        if item == "powerwall":
            add(DEFAULT_HA_ENTITIES)
        elif item == "vaillant" or item.startswith("vaillant:"):
            prefix = item.split(":", 1)[1] if ":" in item else None
            add_vaillant(prefix or None)
        elif item == "all" or item.startswith("all:"):
            add(DEFAULT_HA_ENTITIES)
            prefix = item.split(":", 1)[1] if ":" in item else None
            add_vaillant(prefix or None)
        else:
            add([item])
    if not resolved:
        raise VaillantEntityError("No Home Assistant entities selected.")
    return resolved
