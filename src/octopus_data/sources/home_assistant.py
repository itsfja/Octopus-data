"""Home Assistant REST API client (https://www.home-assistant.io/integrations/rest/).

Used to pull sensor history — e.g. Tesla Powerwall and myVAILLANT entities —
into DuckDB.
Authentication is a long-lived access token created under your HA profile:
Profile → Security → Long-lived access tokens.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

import requests
from websockets.sync.client import connect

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
                "significant_changes_only": "0",
                "skip_initial_state": "1",
            },
        )
        entries: list[dict] = []
        for group in payload:
            entries.extend(group)
        return entries


class HomeAssistantWebSocketClient:
    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        timeout: int = DEFAULT_TIMEOUT,
        connector: Any | None = None,
    ) -> None:
        if not base_url:
            raise ValueError("A Home Assistant URL is required")
        if not token:
            raise ValueError("A Home Assistant access token is required")
        self._url = _websocket_url(base_url)
        self._token = token
        self._timeout = timeout
        self._connector = connector or connect
        self._connection: Any | None = None
        self._next_id = 1

    def __enter__(self) -> "HomeAssistantWebSocketClient":
        self._connection = self._connector(
            self._url,
            open_timeout=self._timeout,
            close_timeout=self._timeout,
            max_size=64 * 1024 * 1024,
            proxy=None,
        )
        try:
            greeting = self._receive()
            if greeting.get("type") == "auth_required":
                self._send({"type": "auth", "access_token": self._token})
                greeting = self._receive()
            if greeting.get("type") != "auth_ok":
                raise HAApiError(
                    f"Home Assistant WebSocket authentication failed: {greeting}"
                )
            return self
        except Exception:
            self._connection.close()
            self._connection = None
            raise

    def __exit__(self, *exc_info: object) -> None:
        if self._connection is not None:
            self._connection.close()
            self._connection = None

    def command(self, command_type: str, **params: Any) -> Any:
        if self._connection is None:
            raise HAApiError("Home Assistant WebSocket is not connected")
        message_id = self._next_id
        self._next_id += 1
        self._send(
            {"id": message_id, "type": command_type, **params}
        )
        while True:
            message = self._receive()
            if message.get("id") != message_id:
                continue
            if message.get("type") != "result":
                continue
            if not message.get("success", False):
                error = message.get("error") or {}
                raise HAApiError(
                    f"{command_type} failed: {error.get('code', 'unknown')}: "
                    f"{error.get('message', 'unknown error')}"
                )
            return message.get("result")

    def _send(self, message: dict[str, Any]) -> None:
        if self._connection is None:
            raise HAApiError("Home Assistant WebSocket is not connected")
        self._connection.send(json.dumps(message))

    def _receive(self) -> dict[str, Any]:
        if self._connection is None:
            raise HAApiError("Home Assistant WebSocket is not connected")
        return json.loads(self._connection.recv())


def _websocket_url(base_url: str) -> str:
    base = base_url.rstrip("/")
    if base.startswith("https://"):
        base = "wss://" + base.removeprefix("https://")
    elif base.startswith("http://"):
        base = "ws://" + base.removeprefix("http://")
    elif not base.startswith(("ws://", "wss://")):
        raise ValueError("HA_URL must use http://, https://, ws:// or wss://")
    return f"{base}/api/websocket"
