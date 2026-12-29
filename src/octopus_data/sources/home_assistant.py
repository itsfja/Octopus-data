"""Home Assistant REST API client (https://www.home-assistant.io/integrations/rest/).

Used to pull sensor history — e.g. Tesla Powerwall and myVAILLANT entities —
into DuckDB.
Authentication is a long-lived access token created under your HA profile:
Profile → Security → Long-lived access tokens.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

import requests

DEFAULT_BASE_URL = "http://homeassistant.local:8123"
DEFAULT_TIMEOUT = 60

DEFAULT_HA_ENTITIES = (
    "sensor.powerwall_percentage_charged",
    "sensor.powerwall_battery_power",
    "sensor.powerwall_solar_power",
    "sensor.powerwall_grid_power",
    "sensor.powerwall_load_power",
    "number.powerwall_backup_reserve",
)


class HAApiError(RuntimeError):
    """Raised when the Home Assistant API returns an error response."""


class HomeAssistantClient:
    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        session: Any | None = None,
        timeout: int = DEFAULT_TIMEOUT,
    ) -> None:
        if not base_url:
            raise ValueError("A Home Assistant URL is required")
        if not token:
            raise ValueError("A Home Assistant access token is required")
        self._base_url = base_url.rstrip("/")
        self._headers = {"Authorization": f"Bearer {token}"}
        self._session = session or requests.Session()
        self._timeout = timeout

    def _get(self, path: str, params: dict | None = None) -> Any:
        response = self._session.get(
            f"{self._base_url}{path}",
            params=params,
            headers=self._headers,
            timeout=self._timeout,
        )
        if response.status_code != 200:
            raise HAApiError(
                f"GET {path} failed with status {response.status_code}: "
                f"{response.text[:200]}"
            )
        return response.json()

    def get_state(self, entity_id: str) -> dict:
        return self._get(f"/api/states/{entity_id}")

    def get_states(self) -> list[dict]:
        return self._get("/api/states")

    def get_history(
        self, entity_id: str, start: datetime, end: datetime
    ) -> list[dict]:
        """State entries for one entity in [start, end], oldest first."""
        payload = self._get(
            f"/api/history/period/{start.isoformat()}",
            params={
                "filter_entity_id": entity_id,
                "end_time": end.isoformat(),
                "minimal_response": "false",
                "significant_changes_only": "0",
            },
        )
        entries: list[dict] = []
        for group in payload:
            entries.extend(group)
        return entries
