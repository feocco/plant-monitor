from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast
from zoneinfo import ZoneInfo

from plant_monitor.ha import HomeAssistantClient
from plant_monitor.models import EntityMap, EntityState, PlantConfig, PlantStatus, ServiceConfig
from plant_monitor.monitor import PlantMonitor
from plant_monitor.notify import Notifier
from plant_monitor.runtime_state import RuntimeState

ET = ZoneInfo("America/New_York")
NINE_AM_ET = datetime(2026, 5, 2, 9, 0, tzinfo=ET)
AFTERNOON_ET = datetime(2026, 5, 2, 15, 0, tzinfo=ET)
FRIDAY_FOUR_PM_ET = datetime(2026, 5, 1, 16, 0, tzinfo=ET)


async def test_combined_daily_alert_includes_every_plant_that_needs_attention(
    tmp_path: Path,
) -> None:
    fern = _plant("boston_fern", "Boston Fern", "Bathroom", battery="sensor.fern_battery")
    pothos = _plant("golden_pothos", "Golden Pothos", "Office", battery="sensor.pothos_battery")
    monitor, notifier = _monitor(tmp_path, [fern, pothos])
    monitor.states = {
        **_healthy_states("sensor.fern", NINE_AM_ET, battery=8),
        **_healthy_states("sensor.pothos", NINE_AM_ET, battery=8),
    }

    await monitor.evaluate_and_notify(now=NINE_AM_ET.astimezone(UTC))
    sent = await monitor.maybe_send_daily_alert(now=NINE_AM_ET.astimezone(UTC))

    assert sent is True
    assert notifier.urgent == []
    assert notifier.weekly == []
    assert len(notifier.daily) == 1
    plants, statuses, message = notifier.daily[0]
    assert {plant.id for plant in plants} == {"boston_fern", "golden_pothos"}
    assert "Boston Fern" in message
    assert "Golden Pothos" in message
    assert "battery is critically low" in message
    assert all(status.plant_id in {"boston_fern", "golden_pothos"} for status in statuses)


async def test_no_daily_alert_when_nothing_needs_attention(tmp_path: Path) -> None:
    plant = _plant("boston_fern", "Boston Fern", "Bathroom", battery="sensor.fern_battery")
    monitor, notifier = _monitor(tmp_path, [plant])
    monitor.states = _healthy_states("sensor.fern", NINE_AM_ET, battery=88)

    await monitor.evaluate_and_notify(now=NINE_AM_ET.astimezone(UTC))
    sent = await monitor.maybe_send_daily_alert(now=NINE_AM_ET.astimezone(UTC))

    assert sent is False
    assert notifier.daily == []
    assert notifier.urgent == []
    assert notifier.weekly == []
    assert RuntimeState.load(tmp_path / "state.json").last_daily_key == "2026-05-02"


async def test_evaluate_does_not_send_individual_alerts(tmp_path: Path) -> None:
    plant = _plant("boston_fern", "Boston Fern", "Bathroom", battery="sensor.fern_battery")
    monitor, notifier = _monitor(tmp_path, [plant])
    monitor.states = _healthy_states("sensor.fern", AFTERNOON_ET, battery=8)

    await monitor.evaluate_and_notify(now=AFTERNOON_ET.astimezone(UTC))
    await monitor.evaluate_and_notify(now=AFTERNOON_ET.astimezone(UTC) + timedelta(hours=24))

    assert notifier.urgent == []
    assert notifier.daily == []
    assert notifier.weekly == []


async def test_friday_digest_is_not_sent(tmp_path: Path) -> None:
    plant = _plant("boston_fern", "Boston Fern", "Bathroom", battery="sensor.fern_battery")
    monitor, notifier = _monitor(tmp_path, [plant])
    monitor.states = _healthy_states("sensor.fern", FRIDAY_FOUR_PM_ET, battery=8)

    await monitor.evaluate_and_notify(now=FRIDAY_FOUR_PM_ET.astimezone(UTC))
    sent = await monitor.maybe_send_daily_alert(now=FRIDAY_FOUR_PM_ET.astimezone(UTC))

    assert sent is False
    assert notifier.weekly == []
    assert notifier.daily == []
    assert notifier.urgent == []
    assert not hasattr(monitor, "_weekly_loop")


async def test_restart_does_not_resend_the_same_daily_alert(tmp_path: Path) -> None:
    plant = _plant("boston_fern", "Boston Fern", "Bathroom", battery="sensor.fern_battery")
    state_path = tmp_path / "state.json"
    first, first_notifier = _monitor(tmp_path, [plant], state_path=state_path)
    first.states = _healthy_states("sensor.fern", NINE_AM_ET, battery=8)
    await first.evaluate_and_notify(now=NINE_AM_ET.astimezone(UTC))
    await first.maybe_send_daily_alert(now=NINE_AM_ET.astimezone(UTC))
    assert len(first_notifier.daily) == 1

    restarted, restarted_notifier = _monitor(
        tmp_path,
        [plant],
        state_path=state_path,
        state=RuntimeState.load(state_path),
    )
    restarted.states = _healthy_states("sensor.fern", NINE_AM_ET, battery=8)
    await restarted.evaluate_and_notify(now=NINE_AM_ET.astimezone(UTC) + timedelta(minutes=2))
    sent = await restarted.maybe_send_daily_alert(
        now=NINE_AM_ET.astimezone(UTC) + timedelta(minutes=2)
    )

    assert sent is False
    assert restarted_notifier.daily == []
    assert restarted_notifier.urgent == []


async def test_start_after_nine_am_does_not_send_immediately(tmp_path: Path) -> None:
    plant = _plant("boston_fern", "Boston Fern", "Bathroom", battery="sensor.fern_battery")
    monitor, notifier = _monitor(tmp_path, [plant])
    start = datetime(2026, 5, 2, 10, 15, tzinfo=ET)
    monitor.states = _healthy_states("sensor.fern", start, battery=8)

    await monitor.evaluate_and_notify(now=start.astimezone(UTC))
    sent = await monitor.maybe_send_daily_alert(now=start.astimezone(UTC))

    assert sent is False
    assert notifier.daily == []
    assert notifier.urgent == []
    assert notifier.weekly == []


async def test_daily_alert_uses_america_new_york_across_dst(tmp_path: Path) -> None:
    plant = _plant("boston_fern", "Boston Fern", "Bathroom", battery="sensor.fern_battery")
    spring = datetime(2026, 3, 8, 9, 0, tzinfo=ET)
    fall = datetime(2026, 11, 1, 9, 0, tzinfo=ET)

    spring_monitor, spring_notifier = _monitor(tmp_path / "spring", [plant])
    spring_monitor.states = _healthy_states("sensor.fern", spring, battery=8)
    await spring_monitor.maybe_send_daily_alert(now=spring.astimezone(UTC))
    assert len(spring_notifier.daily) == 1
    assert spring.astimezone(UTC).hour == 13

    fall_monitor, fall_notifier = _monitor(tmp_path / "fall", [plant])
    fall_monitor.states = _healthy_states("sensor.fern", fall, battery=8)
    await fall_monitor.maybe_send_daily_alert(now=fall.astimezone(UTC))
    assert len(fall_notifier.daily) == 1
    assert fall.astimezone(UTC).hour == 14


async def test_watering_lookback_does_not_send_after_daily_alert(tmp_path: Path) -> None:
    from plant_monitor.watering import SensorReading, _watering_lookback_job

    plant = _plant("boston_fern", "Boston Fern", "Bathroom", battery="sensor.fern_battery")
    monitor, notifier = _monitor(tmp_path, [plant])
    monitor.states = _healthy_states("sensor.fern", NINE_AM_ET, battery=8)
    await monitor.maybe_send_daily_alert(now=NINE_AM_ET.astimezone(UTC))
    assert len(notifier.daily) == 1

    watered_at = NINE_AM_ET.astimezone(UTC) + timedelta(hours=1)
    job = _watering_lookback_job(
        plant,
        watered_at,
        timedelta(hours=1),
        [SensorReading("moisture", "sensor.fern_moisture", 12.0, watered_at)],
    )
    monitor.state.scheduled_jobs = [job]
    monitor.watering.notifier = monitor.notifier
    monitor.watering.ha = cast(HomeAssistantClient, _LookbackHA(monitor.states))

    await monitor.watering.run_due_scheduled_jobs(now=watered_at + timedelta(hours=1, minutes=5))

    assert monitor.state.scheduled_jobs == []
    assert len(notifier.daily) == 1
    assert notifier.lookbacks == []
    assert notifier.urgent == []


def _monitor(
    tmp_path: Path,
    plants: list[PlantConfig],
    *,
    state_path: Path | None = None,
    state: RuntimeState | None = None,
) -> tuple[PlantMonitor, _FakeNotifier]:
    path = state_path or (tmp_path / "state.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    monitor = PlantMonitor(
        _config(path),
        plants,
        cast(HomeAssistantClient, _FakeHA()),
        state or RuntimeState(),
    )
    notifier = _FakeNotifier()
    monitor.notifier = cast(Notifier, notifier)
    return monitor, notifier


def _plant(plant_id: str, name: str, location: str, *, battery: str) -> PlantConfig:
    prefix = battery.rsplit("_", 1)[0]
    return PlantConfig(
        id=plant_id,
        name=name,
        location=location,
        species="boston_fern" if "fern" in plant_id else "golden_pothos",
        plant_entity=f"plant.{plant_id}",
        entities=EntityMap(
            moisture=f"{prefix}_moisture",
            temperature=f"{prefix}_temperature",
            humidity=f"{prefix}_humidity",
            battery=battery,
        ),
    )


def _healthy_states(prefix: str, updated: datetime, *, battery: float) -> dict[str, EntityState]:
    stamped = updated.astimezone(UTC)
    return {
        f"{prefix}_moisture": _state(f"{prefix}_moisture", 55, stamped),
        f"{prefix}_temperature": _state(f"{prefix}_temperature", 72, stamped),
        f"{prefix}_humidity": _state(f"{prefix}_humidity", 55, stamped),
        f"{prefix}_battery": _state(f"{prefix}_battery", battery, stamped),
    }


def _state(entity_id: str, value: float, updated: datetime) -> EntityState:
    return EntityState(
        entity_id=entity_id,
        state=str(value),
        attributes={},
        last_changed=updated,
        last_updated=updated,
    )


class _FakeHA:
    def add_event_handler(self, handler) -> None:
        self.handler = handler


class _LookbackHA:
    def __init__(self, states: dict[str, EntityState]) -> None:
        self.states = states

    def add_event_handler(self, handler) -> None:
        self.handler = handler

    async def get_states(self) -> dict[str, EntityState]:
        return self.states


class _FakeNotifier:
    def __init__(self) -> None:
        self.urgent: list[str] = []
        self.weekly: list[str] = []
        self.lookbacks: list[tuple[str, str]] = []
        self.daily: list[tuple[list[PlantConfig], list[PlantStatus], str]] = []

    async def send_urgent(self, plant: PlantConfig, status: PlantStatus, message=None) -> None:
        self.urgent.append(plant.id)

    async def send_watering_lookback(self, plant: PlantConfig, message: str) -> None:
        self.lookbacks.append((plant.id, message))

    async def send_weekly_digest(
        self, plants: list[PlantConfig], statuses: list[PlantStatus]
    ) -> None:
        self.weekly.append("weekly")

    async def send_daily_alert(
        self, plants: list[PlantConfig], statuses: list[PlantStatus]
    ) -> None:
        from plant_monitor.notify import format_digest

        self.daily.append((plants, statuses, format_digest(plants, statuses)))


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
        timezone="America/New_York",
    )
