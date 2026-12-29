from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from octopus_data.sources.home_assistant import HAApiError, HomeAssistantClient

START = datetime(2026, 1, 1, tzinfo=timezone.utc)
END = datetime(2026, 1, 2, tzinfo=timezone.utc)


class FakeResponse:
    def __init__(self, payload, status_code: int = 200) -> None:
        self._payload = payload
        self.status_code = status_code
        self.text = json.dumps(payload)

    def json(self):
        return self._payload


class FakeSession:
    def __init__(self, handler) -> None:
        self._handler = handler
        self.calls: list[dict] = []

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append(
            {"url": url, "params": params, "headers": headers, "timeout": timeout}
        )
        return self._handler(url, params)


def test_requires_url_and_token() -> None:
    with pytest.raises(ValueError):
        HomeAssistantClient("", "token")
    with pytest.raises(ValueError):
        HomeAssistantClient("http://ha.local:8123", "")


def test_get_state_sends_bearer_token() -> None:
    session = FakeSession(
        lambda url, params: FakeResponse({"entity_id": "sensor.a", "state": "50.9"})
    )
    client = HomeAssistantClient("http://ha.local:8123/", "tok", session=session)

    state = client.get_state("sensor.a")

    assert state["state"] == "50.9"
    call = session.calls[0]
    assert call["url"] == "http://ha.local:8123/api/states/sensor.a"
    assert call["headers"]["Authorization"] == "Bearer tok"


def test_get_history_parses_grouped_payload() -> None:
    session = FakeSession(
        lambda url, params: FakeResponse([[{"state": "1"}, {"state": "2"}]])
    )
    client = HomeAssistantClient("http://ha.local:8123", "tok", session=session)

    entries = client.get_history("sensor.a", START, END)

    assert [entry["state"] for entry in entries] == ["1", "2"]
    call = session.calls[0]
    assert call["url"].endswith(f"/api/history/period/{START.isoformat()}")
    assert call["params"] == {
        "filter_entity_id": "sensor.a",
        "end_time": END.isoformat(),
        "significant_changes_only": "0",
        "skip_initial_state": "1",
    }


def test_error_status_raises() -> None:
    session = FakeSession(
        lambda url, params: FakeResponse({"message": "denied"}, status_code=401)
    )
    client = HomeAssistantClient("http://ha.local:8123", "tok", session=session)

    with pytest.raises(HAApiError, match="401"):
        client.get_states()
