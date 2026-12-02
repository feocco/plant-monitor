from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import cast

import pytest
from aiohttp import ClientConnectorError
from aiohttp.client_reqrep import ConnectionKey
from plant_monitor.ha import HomeAssistantClient
from plant_monitor.models import EntityState, ServiceConfig
from plant_monitor.monitor import PlantMonitor
from plant_monitor.runtime_state import RuntimeState
from plant_monitor.web import CallbackServer


async def test_run_connected_returns_when_ha_connection_closes(tmp_path: Path) -> None:
    ha = _FakeHA()
    monitor = PlantMonitor(
        _config(tmp_path / "state.json"),
        [],
        cast(HomeAssistantClient, ha),
        RuntimeState(),
    )
    callback_server = _FakeCallbackServer()
    monitor.callback_server = cast(CallbackServer, callback_server)

    await monitor._run_connected()

    assert ha.connected
    assert ha.subscriptions == ["state_changed", "mobile_app_notification_action"]
    assert ha.closed
    assert callback_server.started
    assert callback_server.stopped


async def test_run_connected_cleans_up_when_startup_evaluation_fails(tmp_path: Path) -> None:
    ha = _FakeHA()
    monitor = PlantMonitor(
        _config(tmp_path / "state.json"),
        [],
        cast(HomeAssistantClient, ha),
        RuntimeState(),
    )
    callback_server = _FakeCallbackServer()
    monitor.callback_server = cast(CallbackServer, callback_server)

    async def raise_after_callback_start(now=None):
        raise RuntimeError("notification failed")

    monitor.evaluate_and_notify = raise_after_callback_start

    try:
        await monitor._run_connected()
    except RuntimeError as exc:
        assert str(exc) == "notification failed"
    else:
        raise AssertionError("expected startup failure")

    assert callback_server.started
    assert callback_server.stopped
    assert ha.closed


async def test_run_logs_one_warning_per_reconnect_episode(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ha = _ScriptedHA(
        [
            None,
            _connector_error(),
            _connector_error(),
            None,
            _connector_error(),
            None,
            asyncio.CancelledError(),
        ]
    )
    delays = _patch_sleep(monkeypatch)
    caplog.set_level(logging.INFO, logger="plant_monitor.monitor")

    with pytest.raises(asyncio.CancelledError):
        await _monitor(tmp_path, ha).run()

    assert _messages(caplog, logging.WARNING) == [
        "Home Assistant WebSocket unavailable (ClientConnectorError); retrying",
        "Home Assistant WebSocket unavailable (ClientConnectorError); retrying",
    ]
    assert _reconnect_events(caplog) == [
        "closed",
        "warning",
        "reconnected",
        "closed",
        "warning",
        "reconnected",
        "closed",
    ]
    assert _messages(caplog, logging.ERROR) == []
    assert all(
        record.exc_info is None for record in caplog.records if record.levelno == logging.WARNING
    )
    assert "sentinel-unreachable" not in caplog.text
    assert delays == [15, 15, 15]
    assert ha.connect_attempts == 7


async def test_run_keeps_unexpected_exceptions_visible(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ha = _ScriptedHA(
        [
            RuntimeError("planner failed"),
            OSError("storage failed"),
            asyncio.CancelledError(),
        ]
    )
    delays = _patch_sleep(monkeypatch)
    caplog.set_level(logging.INFO, logger="plant_monitor.monitor")

    with pytest.raises(asyncio.CancelledError):
        await _monitor(tmp_path, ha).run()

    errors = [
        record
        for record in caplog.records
        if record.levelno == logging.ERROR and record.name == "plant_monitor.monitor"
    ]
    assert [record.message for record in errors] == [
        "Monitor crashed; reconnecting soon",
        "Monitor crashed; reconnecting soon",
    ]
    raised: list[type[BaseException]] = []
    for record in errors:
        assert record.exc_info is not None
        assert record.exc_info[1] is not None
        raised.append(type(record.exc_info[1]))
    assert raised == [RuntimeError, OSError]
    assert _messages(caplog, logging.WARNING) == []
    assert "Home Assistant WebSocket reconnected" not in caplog.text
    assert delays == [15, 15]


async def test_run_propagates_cancelled_error(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ha = _ScriptedHA([asyncio.CancelledError()])
    delays = _patch_sleep(monkeypatch)
    caplog.set_level(logging.DEBUG, logger="plant_monitor.monitor")

    with pytest.raises(asyncio.CancelledError):
        await _monitor(tmp_path, ha).run()

    assert _messages(caplog, logging.WARNING) == []
    assert _messages(caplog, logging.ERROR) == []
    assert delays == []
    assert ha.connect_attempts == 1


async def test_run_logs_unexpected_errors_during_a_reconnect_episode(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ha = _ScriptedHA(
        [
            _connector_error(),
            RuntimeError("planner failed"),
            _connector_error(),
            None,
            asyncio.CancelledError(),
        ]
    )
    _patch_sleep(monkeypatch)
    caplog.set_level(logging.INFO, logger="plant_monitor.monitor")

    with pytest.raises(asyncio.CancelledError):
        await _monitor(tmp_path, ha).run()

    assert _messages(caplog, logging.WARNING) == [
        "Home Assistant WebSocket unavailable (ClientConnectorError); retrying",
    ]
    assert _messages(caplog, logging.ERROR) == ["Monitor crashed; reconnecting soon"]
    assert _messages(caplog, logging.INFO).count("Home Assistant WebSocket reconnected") == 1


class _FakeHA:
    def __init__(self) -> None:
        self.connected = False
        self.closed = False
        self.subscriptions: list[str] = []
        self.event_handlers = []

    def add_event_handler(self, handler) -> None:
        self.event_handlers.append(handler)

    async def connect(self) -> None:
        self.connected = True

    async def close(self) -> None:
        self.closed = True

    async def wait_closed(self) -> None:
        return None

    async def get_states(self) -> dict[str, EntityState]:
        return {}

    async def subscribe_events(self, event_type: str | None = None) -> None:
        if event_type is not None:
            self.subscriptions.append(event_type)


class _ScriptedHA(_FakeHA):
    def __init__(self, effects: list[BaseException | None]) -> None:
        super().__init__()
        self._effects = list(effects)
        self.connect_attempts = 0

    async def connect(self) -> None:
        self.connect_attempts += 1
        if not self._effects:
            raise AssertionError("connect called after the script ended")
        effect = self._effects.pop(0)
        if effect is not None:
            raise effect
        await super().connect()


class _FakeCallbackServer:
    def __init__(self) -> None:
        self.started = False
        self.stopped = False

    async def start(self) -> None:
        self.started = True

    async def stop(self) -> None:
        self.stopped = True


def _monitor(tmp_path: Path, ha: _FakeHA) -> PlantMonitor:
    monitor = PlantMonitor(
        _config(tmp_path / "state.json"),
        [],
        cast(HomeAssistantClient, ha),
        RuntimeState(),
    )
    monitor.callback_server = cast(CallbackServer, _FakeCallbackServer())
    return monitor


def _patch_sleep(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    delays: list[float] = []
    real_sleep = asyncio.sleep

    async def sleep(delay: float) -> None:
        if delay == 15:
            delays.append(delay)
            return
        await real_sleep(delay)

    monkeypatch.setattr("plant_monitor.monitor.asyncio.sleep", sleep)
    return delays


def _reconnect_events(caplog: pytest.LogCaptureFixture) -> list[str]:
    events: list[str] = []
    for record in caplog.records:
        if record.name != "plant_monitor.monitor":
            continue
        if "WebSocket closed" in record.message:
            events.append("closed")
        elif record.levelno == logging.WARNING and "unavailable" in record.message:
            events.append("warning")
        elif "reconnected" in record.message:
            events.append("reconnected")
    return events


def _messages(caplog: pytest.LogCaptureFixture, level: int) -> list[str]:
    return [
        record.message
        for record in caplog.records
        if record.levelno == level and record.name == "plant_monitor.monitor"
    ]


def _connector_error() -> ClientConnectorError:
    key = ConnectionKey("", None, False, False, None, None, None)
    return ClientConnectorError(key, OSError("sentinel-unreachable"))


def _config(state_path: Path) -> ServiceConfig:
    return ServiceConfig(
        ha_url="http://homeassistant.local",
        ha_token="token",
        homelab_functions_url=None,
        homelab_functions_token=None,
        plants_dashboard_url="/lovelace/plants",
        alert_snooze_hours=24,
        alert_repeat_hours=24,
        config_path="plants.yaml",
        state_path=str(state_path),
        service_host="127.0.0.1",
        service_port=0,
        callback_token="",
        dry_run=False,
        log_level="INFO",
        timezone="UTC",
    )
