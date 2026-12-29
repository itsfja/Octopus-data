from __future__ import annotations

import json

import pytest

from octopus_data.sources.home_assistant import (
    HAApiError,
    HomeAssistantWebSocketClient,
)


class FakeConnection:
    def __init__(self, incoming: list[dict]) -> None:
        self.incoming = list(incoming)
        self.sent: list[dict] = []
        self.closed = False

    def recv(self) -> str:
        return json.dumps(self.incoming.pop(0))

    def send(self, message: str) -> None:
        self.sent.append(json.loads(message))

    def close(self) -> None:
        self.closed = True


def test_websocket_authenticates_and_runs_command() -> None:
    connection = FakeConnection(
        [
            {"type": "auth_required"},
            {"type": "auth_ok"},
            {
                "id": 1,
                "type": "result",
                "success": True,
                "result": [{"statistic_id": "mypyllant:test"}],
            },
        ]
    )
    calls = {}

    def connector(url, **kwargs):
        calls["url"] = url
        calls["kwargs"] = kwargs
        return connection

    client = HomeAssistantWebSocketClient(
        "http://ha.local:8123/", "token", connector=connector
    )
    with client:
        result = client.command("recorder/get_statistics_metadata")

    assert result == [{"statistic_id": "mypyllant:test"}]
    assert calls["url"] == "ws://ha.local:8123/api/websocket"
    assert calls["kwargs"]["max_size"] == 64 * 1024 * 1024
    assert calls["kwargs"]["proxy"] is None
    assert connection.sent[0] == {"type": "auth", "access_token": "token"}
    assert connection.sent[1] == {
        "id": 1,
        "type": "recorder/get_statistics_metadata",
    }
    assert connection.closed


def test_websocket_command_error_is_clean() -> None:
    connection = FakeConnection(
        [
            {"type": "auth_required"},
            {"type": "auth_ok"},
            {
                "id": 1,
                "type": "result",
                "success": False,
                "error": {"code": "denied", "message": "not allowed"},
            },
        ]
    )
    client = HomeAssistantWebSocketClient(
        "https://ha.local:8123", "token", connector=lambda *args, **kwargs: connection
    )

    with client:
        with pytest.raises(HAApiError, match="not allowed"):
            client.command("recorder/get_statistics_metadata")


def test_websocket_auth_failure_closes_connection() -> None:
    connection = FakeConnection(
        [{"type": "auth_required"}, {"type": "auth_invalid", "message": "bad token"}]
    )
    client = HomeAssistantWebSocketClient(
        "http://ha.local:8123", "token", connector=lambda *args, **kwargs: connection
    )

    with pytest.raises(HAApiError, match="authentication failed"):
        with client:
            pass

    assert connection.closed
