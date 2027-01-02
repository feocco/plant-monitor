from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

from plant_monitor.ha import HomeAssistantClient
from plant_monitor.models import EntityMap, EntityState, PlantConfig, ServiceConfig
from plant_monitor.monitor import PlantMonitor
from plant_monitor.notify import Notifier
from plant_monitor.runtime_state import RuntimeState
from plant_monitor.watering import SensorReading, _watering_lookback_job

NOW = datetime(2026, 5, 2, 12, 0, tzinfo=UTC)


async def test_due_watering_lookback_logs_result_and_removes_job_without_phone_alert(
    tmp_path: Path,
) -> None:
    plant = _plant()
    state_path = tmp_path / "state.json"
    job = _watering_lookback_job(
        plant,
        NOW - timedelta(hours=1, minutes=5),
        timedelta(hours=1),
        [
            SensorReading(
                "moisture",
                "sensor.office_pothos_moisture",
                12.0,
                NOW - timedelta(hours=1),
            )
        ],
    )
    state = RuntimeState(scheduled_jobs=[job])
    monitor = PlantMonitor(
        _config(state_path),
        [plant],
        cast(
            HomeAssistantClient,
            _FakeHA(
                {"sensor.office_pothos_moisture": _state("sensor.office_pothos_moisture", 15.5)}
            ),
        ),
        state,
    )
    notifier = _FakeNotifier()
    monitor.notifier = cast(Notifier, notifier)
    monitor.watering.notifier = cast(Notifier, notifier)

    await monitor.watering.run_due_scheduled_jobs(now=NOW)

    assert state.scheduled_jobs == []
    assert RuntimeState.load(state_path).scheduled_jobs == []
    assert notifier.lookbacks == []
    assert notifier.daily == []
    assert notifier.urgent == []


class _FakeHA:
    def __init__(self, states: dict[str, EntityState]) -> None:
        self.states = states
        self.event_handlers = []

    def add_event_handler(self, handler) -> None:
        self.event_handlers.append(handler)

    async def get_states(self) -> dict[str, EntityState]:
        return self.states


class _FakeNotifier:
    def __init__(self) -> None:
        self.lookbacks: list[tuple[str, str]] = []
        self.daily: list[str] = []
        self.urgent: list[str] = []

    async def send_watering_lookback(self, plant: PlantConfig, message: str) -> None:
        self.lookbacks.append((plant.id, message))

    async def send_daily_alert(self, plants: list[PlantConfig], statuses) -> None:
        self.daily.append("daily")

    async def send_urgent(self, plant: PlantConfig, status, message=None) -> None:
        self.urgent.append(plant.id)


def _plant() -> PlantConfig:
    return PlantConfig(
        id="office_pothos",
        name="Office Pothos",
        location="Office",
        species="golden_pothos",
        plant_entity=None,
        entities=EntityMap(moisture="sensor.office_pothos_moisture"),
    )


def _state(entity_id: str, value: float) -> EntityState:
    return EntityState(
        entity_id=entity_id,
        state=str(value),
        attributes={},
        last_changed=NOW,
        last_updated=NOW,
    )


def _config(state_path: Path) -> ServiceConfig:
    return ServiceConfig(
        ha_url="http://homeassistant.local",
        ha_token="token",
        homelab_functions_url="http://homelab-functions:8091",
        homelab_functions_token="token",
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
