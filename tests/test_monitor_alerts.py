from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import cast

from plant_monitor.ha import HomeAssistantClient
from plant_monitor.models import (
    EntityMap,
    EntityState,
    Issue,
    PlantConfig,
    PlantStatus,
    ServiceConfig,
    Severity,
)
from plant_monitor.monitor import (
    PlantMonitor,
    _alert_key,
    _next_alert_summary,
    _status_counts,
)
from plant_monitor.notify import Notifier
from plant_monitor.runtime_state import RuntimeState
from plant_monitor.watering import SensorReading, _watering_lookback_message

NOW = datetime(2026, 5, 2, 12, 0, tzinfo=UTC)


def test_alert_key_ignores_numeric_value_drift_for_same_issue() -> None:
    first = PlantStatus(
        plant_id="pothos",
        label=Severity.RED,
        issues=(Issue(Severity.RED, "moisture", "moisture is low at 14.5%."),),
        watering_recommended=False,
        summary="",
    )
    second = PlantStatus(
        plant_id="pothos",
        label=Severity.RED,
        issues=(Issue(Severity.RED, "moisture", "moisture is low at 13.9%."),),
        watering_recommended=False,
        summary="",
    )

    assert _alert_key(first) == _alert_key(second)


def test_status_counts_groups_green_orange_red() -> None:
    statuses = [
        PlantStatus("green", Severity.GREEN, (), False, "green"),
        PlantStatus("orange", Severity.ORANGE, (), False, "orange"),
        PlantStatus("red", Severity.RED, (), False, "red"),
        PlantStatus("red-water", Severity.RED, (), True, "red"),
    ]

    counts = _status_counts(statuses)

    assert counts[Severity.GREEN] == 1
    assert counts[Severity.ORANGE] == 1
    assert counts[Severity.RED] == 2


def test_next_alert_summary_reports_earliest_repeat() -> None:
    now = datetime(2026, 5, 2, 12, 0, tzinfo=UTC)
    plant = _plant()
    status = PlantStatus(
        plant.id,
        Severity.RED,
        (Issue(Severity.RED, "moisture", "moisture is low."),),
        False,
        "red",
    )
    state = RuntimeState(last_alert_sent_at={plant.id: now - timedelta(hours=22, minutes=30)})

    assert (
        _next_alert_summary([plant], [status], state, timezone="America/New_York", now=now)
        == "in 1h"
    )


def test_next_alert_summary_reports_none_when_all_green() -> None:
    now = datetime(2026, 5, 2, 12, 0, tzinfo=UTC)
    plant = _plant()
    status = PlantStatus(plant.id, Severity.GREEN, (), False, "green")

    assert (
        _next_alert_summary([plant], [status], RuntimeState(), timezone="America/New_York", now=now)
        == "none"
    )


def test_watering_lookback_message_reports_sensor_movement() -> None:
    before = [
        SensorReading("moisture", "sensor.moisture", 12.0, NOW),
        SensorReading("humidity", "sensor.humidity", 41.0, NOW),
    ]
    after = [
        SensorReading("moisture", "sensor.moisture", 15.5, NOW + timedelta(hours=1)),
        SensorReading("humidity", "sensor.humidity", 41.2, NOW + timedelta(hours=1)),
    ]

    message = _watering_lookback_message(before, after, timedelta(hours=1))

    assert "moisture: 12.0 -> 15.5 (+3.5)" in message
    assert "Result: measurable sensor movement detected." in message


async def test_many_evaluations_do_not_send_condition_notifications(tmp_path) -> None:
    plant = _plant(species="ficus_altissima")
    monitor = PlantMonitor(
        _config(tmp_path / "state.json"),
        [plant],
        cast(HomeAssistantClient, _FakeHA()),
        RuntimeState(),
    )
    notifier = _FakeNotifier()
    monitor.notifier = cast(Notifier, notifier)
    monitor.states = _states(moisture=20, updated=NOW)

    await monitor.evaluate_and_notify(now=NOW)
    monitor.states = _states(moisture=19, updated=NOW + timedelta(hours=24))
    statuses = await monitor.evaluate_and_notify(now=NOW + timedelta(hours=24))
    monitor.states = _states(moisture=18, updated=NOW + timedelta(hours=25))
    await monitor.evaluate_and_notify(now=NOW + timedelta(hours=25))

    assert statuses[0].label is Severity.RED
    assert notifier.urgent == []
    assert notifier.daily == []


async def test_seven_days_unavailable_does_not_send_offline_alerts(tmp_path) -> None:
    plant = _plant()
    monitor = PlantMonitor(
        _config(tmp_path / "state.json"),
        [plant],
        cast(HomeAssistantClient, _FakeHA()),
        RuntimeState(),
    )
    notifier = _FakeNotifier()
    monitor.notifier = cast(Notifier, notifier)
    monitor.states = _unavailable_states(NOW)

    await monitor.evaluate_and_notify(now=NOW)
    assert notifier.urgent == []

    start = NOW + timedelta(hours=12)
    await monitor.evaluate_and_notify(now=start)
    statuses = await monitor.evaluate_and_notify(now=start)
    assert statuses[0].label is not Severity.RED
    assert any("sensor offline, check the battery" in issue.message for issue in statuses[0].issues)
    assert notifier.urgent == []

    now = start
    for _day in range(7):
        now = now + timedelta(days=1)
        monitor.states = _unavailable_states(now)
        await monitor.evaluate_and_notify(now=now)

    assert notifier.urgent == []
    assert notifier.daily == []


async def test_unavailable_sensor_status_returns_after_it_recovers_and_drops(tmp_path) -> None:
    plant = _plant()
    monitor = PlantMonitor(
        _config(tmp_path / "state.json"),
        [plant],
        cast(HomeAssistantClient, _FakeHA()),
        RuntimeState(),
    )
    notifier = _FakeNotifier()
    monitor.notifier = cast(Notifier, notifier)

    monitor.states = _unavailable_states(NOW)
    await monitor.evaluate_and_notify(now=NOW)
    statuses = await monitor.evaluate_and_notify(now=NOW + timedelta(hours=12))
    assert any("sensor offline, check the battery" in issue.message for issue in statuses[0].issues)

    recovered = NOW + timedelta(hours=13)
    monitor.states = _states(moisture=40, updated=recovered)
    recovered_statuses = await monitor.evaluate_and_notify(now=recovered)
    assert recovered_statuses[0].label is Severity.GREEN

    second_outage = recovered + timedelta(minutes=1)
    monitor.states = _unavailable_states(second_outage)
    await monitor.evaluate_and_notify(now=second_outage)
    statuses = await monitor.evaluate_and_notify(now=second_outage + timedelta(hours=12))
    assert any("sensor offline, check the battery" in issue.message for issue in statuses[0].issues)
    assert notifier.urgent == []


async def test_real_red_reading_stays_red_without_immediate_push(tmp_path) -> None:
    plant = _plant(species="ficus_altissima")
    monitor = PlantMonitor(
        _config(tmp_path / "state.json"),
        [plant],
        cast(HomeAssistantClient, _FakeHA()),
        RuntimeState(),
    )
    notifier = _FakeNotifier()
    monitor.notifier = cast(Notifier, notifier)
    monitor.states = _states(moisture=20, updated=NOW)
    await monitor.evaluate_and_notify(now=NOW)
    statuses = await monitor.evaluate_and_notify(now=NOW + timedelta(hours=24))
    assert statuses[0].label is Severity.RED
    assert notifier.urgent == []

    monitor.states = _states(moisture=19, updated=NOW + timedelta(hours=48))
    statuses = await monitor.evaluate_and_notify(now=NOW + timedelta(hours=48))
    assert statuses[0].label is Severity.RED
    assert notifier.urgent == []
    assert notifier.daily == []


async def test_restart_while_red_sends_no_immediate_push(tmp_path) -> None:
    plant = _ficus_plant()
    state_path = tmp_path / "state.json"
    notified_at = datetime.now(UTC)
    first = PlantMonitor(
        _config(state_path),
        [plant],
        cast(HomeAssistantClient, _FakeHA()),
        RuntimeState(),
    )
    first_notifier = _YieldingNotifier()
    first.notifier = cast(Notifier, first_notifier)
    first.states = _ficus_red_states(notified_at)
    statuses = await first.evaluate_and_notify(now=notified_at)
    assert statuses[0].label is Severity.RED
    assert first_notifier.urgent == []

    restarted = PlantMonitor(
        _config(state_path),
        [plant],
        cast(HomeAssistantClient, _FakeHA()),
        RuntimeState.load(state_path),
    )
    restarted_notifier = _YieldingNotifier()
    restarted.notifier = cast(Notifier, restarted_notifier)
    restarted.states = _ficus_red_states(datetime.now(UTC))
    await _restart_event_burst(restarted)
    assert restarted_notifier.urgent == []
    assert restarted_notifier.daily == []


async def test_unavailable_reconnect_keeps_red_status_without_a_push(tmp_path) -> None:
    plant = _ficus_plant()
    monitor = PlantMonitor(
        _config(tmp_path / "state.json"),
        [plant],
        cast(HomeAssistantClient, _FakeHA()),
        RuntimeState(),
    )
    notifier = _FakeNotifier()
    monitor.notifier = cast(Notifier, notifier)
    monitor.states = _ficus_red_states(NOW)
    statuses = await monitor.evaluate_and_notify(now=NOW)
    assert statuses[0].label is Severity.RED

    unavailable_at = NOW + timedelta(minutes=5)
    monitor.states = _ficus_unavailable_states(unavailable_at)
    await monitor.evaluate_and_notify(now=unavailable_at)

    reconnected_at = unavailable_at + timedelta(seconds=2)
    monitor.states = _ficus_red_states(reconnected_at)
    statuses = await monitor.evaluate_and_notify(now=reconnected_at)

    assert statuses[0].label is Severity.RED
    assert notifier.urgent == []


async def test_recovered_battery_red_returns_after_a_real_recovery(tmp_path) -> None:
    plant = _ficus_plant()
    monitor = PlantMonitor(
        _config(tmp_path / "state.json"),
        [plant],
        cast(HomeAssistantClient, _FakeHA()),
        RuntimeState(),
    )
    notifier = _FakeNotifier()
    monitor.notifier = cast(Notifier, notifier)
    monitor.states = _ficus_red_states(NOW)
    statuses = await monitor.evaluate_and_notify(now=NOW)
    assert statuses[0].label is Severity.RED

    recovered_at = NOW + timedelta(hours=1)
    recovered = _ficus_red_states(recovered_at)
    recovered["sensor.ficus_battery"] = _state("sensor.ficus_battery", 80, recovered_at)
    monitor.states = recovered
    statuses = await monitor.evaluate_and_notify(now=recovered_at)
    assert statuses[0].label is Severity.GREEN

    red_again_at = recovered_at + timedelta(minutes=10)
    monitor.states = _ficus_red_states(red_again_at)
    statuses = await monitor.evaluate_and_notify(now=red_again_at)

    assert statuses[0].label is Severity.RED
    assert notifier.urgent == []


async def test_recovered_temperature_red_returns_after_a_real_recovery(tmp_path) -> None:
    plant = _ficus_plant()
    monitor = PlantMonitor(
        _config(tmp_path / "state.json"),
        [plant],
        cast(HomeAssistantClient, _FakeHA()),
        RuntimeState(),
    )
    notifier = _FakeNotifier()
    monitor.notifier = cast(Notifier, notifier)
    monitor.states = _ficus_temperature_red_states(NOW)
    await monitor.evaluate_and_notify(now=NOW)
    statuses = await monitor.evaluate_and_notify(now=NOW + timedelta(hours=2))
    assert statuses[0].label is Severity.RED

    recovered_at = NOW + timedelta(hours=3)
    monitor.states = _ficus_healthy_states(recovered_at)
    statuses = await monitor.evaluate_and_notify(now=recovered_at)
    assert statuses[0].label is Severity.GREEN

    red_again_at = recovered_at + timedelta(hours=1)
    monitor.states = _ficus_temperature_red_states(red_again_at)
    await monitor.evaluate_and_notify(now=red_again_at)
    statuses = await monitor.evaluate_and_notify(now=red_again_at + timedelta(hours=2))

    assert statuses[0].label is Severity.RED
    assert notifier.urgent == []


async def test_non_numeric_battery_reading_keeps_red_status(tmp_path) -> None:
    plant = _ficus_plant()
    monitor = PlantMonitor(
        _config(tmp_path / "state.json"),
        [plant],
        cast(HomeAssistantClient, _FakeHA()),
        RuntimeState(),
    )
    notifier = _FakeNotifier()
    monitor.notifier = cast(Notifier, notifier)
    monitor.states = _ficus_red_states(NOW)
    statuses = await monitor.evaluate_and_notify(now=NOW)
    assert statuses[0].label is Severity.RED

    garbled_at = NOW + timedelta(minutes=5)
    garbled = _ficus_red_states(garbled_at)
    garbled["sensor.ficus_battery"] = EntityState(
        entity_id="sensor.ficus_battery",
        state="not-a-number",
        attributes={},
        last_changed=garbled_at,
        last_updated=garbled_at,
    )
    monitor.states = garbled
    await monitor.evaluate_and_notify(now=garbled_at)

    red_again_at = garbled_at + timedelta(seconds=2)
    monitor.states = _ficus_red_states(red_again_at)
    statuses = await monitor.evaluate_and_notify(now=red_again_at)

    assert statuses[0].label is Severity.RED
    assert notifier.urgent == []


def _unavailable_states(updated: datetime) -> dict[str, EntityState]:
    return {
        entity_id: EntityState(
            entity_id=entity_id,
            state="unavailable",
            attributes={},
            last_changed=updated,
            last_updated=updated,
        )
        for entity_id in (
            "sensor.moisture",
            "sensor.temperature",
            "sensor.humidity",
            "sensor.battery",
        )
    }


async def _restart_event_burst(monitor: PlantMonitor) -> None:
    events = (
        ("sensor.ficus_moisture", 40),
        ("sensor.ficus_temperature", 72),
        ("sensor.ficus_humidity", 55),
        ("sensor.ficus_battery", 8),
        ("sensor.ficus_brightness", 200),
    )
    event_tasks = []
    for index in range(12):
        entity_id, value = events[index % len(events)]
        stamped = datetime.now(UTC) + timedelta(seconds=index)
        event_tasks.append(
            monitor.handle_event(
                {
                    "event_type": "state_changed",
                    "data": {
                        "new_state": {
                            "entity_id": entity_id,
                            "state": str(value),
                            "attributes": {},
                            "last_changed": stamped.isoformat(),
                            "last_updated": stamped.isoformat(),
                        }
                    },
                }
            )
        )
    await asyncio.gather(monitor.evaluate_and_notify(), *event_tasks)


def _ficus_plant() -> PlantConfig:
    return PlantConfig(
        id="ficus_altissma_sun_room",
        name="Ficus Altissima",
        location="Sun room",
        species="ficus_altissima",
        plant_entity="plant.ficus_altissma_sun_room",
        entities=EntityMap(
            moisture="sensor.ficus_moisture",
            temperature="sensor.ficus_temperature",
            humidity="sensor.ficus_humidity",
            battery="sensor.ficus_battery",
            brightness="sensor.ficus_brightness",
        ),
    )


def _ficus_red_states(updated: datetime) -> dict[str, EntityState]:
    return {
        "sensor.ficus_moisture": _state("sensor.ficus_moisture", 40, updated),
        "sensor.ficus_temperature": _state("sensor.ficus_temperature", 72, updated),
        "sensor.ficus_humidity": _state("sensor.ficus_humidity", 55, updated),
        "sensor.ficus_battery": _state("sensor.ficus_battery", 8, updated),
        "sensor.ficus_brightness": _state("sensor.ficus_brightness", 200, updated),
    }


def _ficus_healthy_states(updated: datetime) -> dict[str, EntityState]:
    states = _ficus_red_states(updated)
    states["sensor.ficus_battery"] = _state("sensor.ficus_battery", 80, updated)
    states["sensor.ficus_temperature"] = _state("sensor.ficus_temperature", 72, updated)
    return states


def _ficus_temperature_red_states(updated: datetime) -> dict[str, EntityState]:
    states = _ficus_healthy_states(updated)
    states["sensor.ficus_temperature"] = _state("sensor.ficus_temperature", 45, updated)
    return states


def _ficus_unavailable_states(updated: datetime) -> dict[str, EntityState]:
    return {
        entity_id: EntityState(
            entity_id=entity_id,
            state="unavailable",
            attributes={},
            last_changed=updated,
            last_updated=updated,
        )
        for entity_id in _ficus_red_states(updated)
    }


def _plant(species: str = "golden_pothos") -> PlantConfig:
    return PlantConfig(
        id="office_shelf_golden_pothos",
        name="Golden Pothos",
        location="Office shelf",
        species=species,
        plant_entity="plant.office_shelf_golden_pothos",
        entities=EntityMap(
            moisture="sensor.moisture",
            temperature="sensor.temperature",
            humidity="sensor.humidity",
            battery="sensor.battery",
        ),
    )


def _states(moisture: float, updated: datetime) -> dict[str, EntityState]:
    return {
        "sensor.moisture": _state("sensor.moisture", moisture, updated),
        "sensor.temperature": _state("sensor.temperature", 72, updated),
        "sensor.humidity": _state("sensor.humidity", 55, updated),
        "sensor.battery": _state("sensor.battery", 88, updated),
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


class _FakeNotifier:
    def __init__(self) -> None:
        self.urgent: list[tuple[str, Severity]] = []
        self.daily: list[str] = []
        self.titles: list[str] = []
        self.messages: list[str] = []

    async def send_urgent(self, plant: PlantConfig, status: PlantStatus, message=None) -> None:
        from plant_monitor.notify import urgent_message, urgent_title

        self.urgent.append((plant.id, status.label))
        self.titles.append(urgent_title(plant, status))
        self.messages.append(message or urgent_message(status))

    async def send_daily_alert(
        self, plants: list[PlantConfig], statuses: list[PlantStatus]
    ) -> None:
        self.daily.append("daily")

    async def send_weekly_digest(
        self, plants: list[PlantConfig], statuses: list[PlantStatus]
    ) -> None:
        self.daily.append("weekly")


class _YieldingNotifier(_FakeNotifier):
    async def send_urgent(self, plant: PlantConfig, status: PlantStatus, message=None) -> None:
        await asyncio.sleep(0)
        await super().send_urgent(plant, status, message)

    async def send_daily_alert(
        self, plants: list[PlantConfig], statuses: list[PlantStatus]
    ) -> None:
        await asyncio.sleep(0)
        await super().send_daily_alert(plants, statuses)


def _config(state_path) -> ServiceConfig:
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
