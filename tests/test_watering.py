from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

import pytest
from plant_monitor.ha import HomeAssistantClient
from plant_monitor.models import EntityMap, EntityState, PlantConfig, ServiceConfig
from plant_monitor.notify import Notifier
from plant_monitor.runtime_state import RuntimeState
from plant_monitor.watering import HomeAssistantPumpActuator, WateringService, watering_decision

NOW = datetime(2026, 5, 2, 16, 0, tzinfo=UTC)


def test_watering_guard_blocks_stale_sensor() -> None:
    plant = _plant()
    decision = watering_decision(
        plant,
        _states(moisture=10, age_hours=25),
        last_watered_at=None,
        now=NOW,
    )

    assert not decision.allowed
    assert any("stale" in reason for reason in decision.reasons)


def test_watering_guard_blocks_active_cooldown() -> None:
    plant = _plant()
    decision = watering_decision(
        plant,
        _states(moisture=10),
        last_watered_at=NOW - timedelta(hours=2),
        now=NOW,
    )

    assert not decision.allowed
    assert any("cooldown" in reason for reason in decision.reasons)


def test_watering_guard_caps_duration_when_allowed() -> None:
    plant = _plant()
    decision = watering_decision(
        plant,
        _states(moisture=10),
        last_watered_at=None,
        requested_seconds=999,
        now=NOW,
    )

    assert decision.allowed
    assert decision.seconds == plant.watering.max_seconds


async def test_allowed_watering_uses_the_mock_actuator(tmp_path: Path) -> None:
    plant = _plant()
    states = _states(moisture=10, now=datetime.now(UTC))
    actuator = _RecordingActuator()
    ha = _RecordingHA()
    service = _service(tmp_path / "state.json", states, ha, actuator)

    status, payload = await service.handle_water_request(plant.id, None)

    assert status == 200
    assert payload == {"allowed": True, "seconds": plant.watering.max_seconds}
    assert actuator.calls == [("switch.office_watering_kit", plant.watering.max_seconds)]
    assert ha.calls == []


async def test_blocked_watering_does_not_run_the_actuator(tmp_path: Path) -> None:
    plant = _plant()
    states = _states(moisture=10, age_hours=25)
    actuator = _RecordingActuator()
    service = _service(tmp_path / "state.json", states, _RecordingHA(), actuator)

    status, payload = await service.handle_water_request(plant.id, None)

    assert status == 409
    assert payload["allowed"] is False
    assert actuator.calls == []


async def test_home_assistant_actuator_toggles_a_fake_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def no_sleep(_seconds: float) -> None:
        return None

    monkeypatch.setattr("plant_monitor.watering.asyncio.sleep", no_sleep)
    ha = _RecordingHA()
    actuator = HomeAssistantPumpActuator(cast(HomeAssistantClient, ha))

    await actuator.run("switch.office_watering_kit", 0)

    assert ha.calls == [
        ("switch", "turn_on", {"entity_id": "switch.office_watering_kit"}),
        ("switch", "turn_off", {"entity_id": "switch.office_watering_kit"}),
    ]


class _RecordingActuator:
    def __init__(self) -> None:
        self.calls: list[tuple[str, int]] = []

    async def run(self, entity_id: str, seconds: int) -> None:
        self.calls.append((entity_id, seconds))


class _RecordingHA:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict[str, str]]] = []

    async def call_service(
        self,
        domain: str,
        service: str,
        service_data: dict[str, str] | None = None,
    ) -> dict[str, bool]:
        self.calls.append((domain, service, service_data or {}))
        return {}


class _Notifier:
    async def send_watering_result(self, plant: PlantConfig, message: str) -> None:
        return None


def _service(
    state_path: Path,
    states: dict[str, EntityState],
    ha: _RecordingHA,
    actuator: _RecordingActuator,
) -> WateringService:
    return WateringService(
        _config(state_path),
        [_plant()],
        cast(HomeAssistantClient, ha),
        RuntimeState(),
        cast(Notifier, _Notifier()),
        lambda: states,
        lambda _states: None,
        actuator=actuator,
    )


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
        callback_token="token",
        dry_run=False,
        log_level="INFO",
        timezone="UTC",
    )


def _plant() -> PlantConfig:
    return PlantConfig(
        id="office_shelf_golden_pothos",
        name="Golden Pothos",
        location="Office shelf",
        species="golden_pothos",
        plant_entity="plant.office_shelf_golden_pothos",
        entities=EntityMap(
            moisture="sensor.moisture",
            pump="switch.office_watering_kit",
        ),
    )


def _states(
    moisture: float,
    age_hours: int = 1,
    *,
    now: datetime | None = None,
) -> dict[str, EntityState]:
    updated = (now or NOW) - timedelta(hours=age_hours)
    return {
        "sensor.moisture": EntityState(
            entity_id="sensor.moisture",
            state=str(moisture),
            attributes={},
            last_changed=updated,
            last_updated=updated,
        )
    }
