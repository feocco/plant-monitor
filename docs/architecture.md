# Architecture

Plant Monitor is a long-running Home Assistant-backed service.

## System Context

```mermaid
flowchart LR
    subgraph Input["Input"]
        HAIn["Home Assistant<br/>plant entities, sensors, events"]
    end

    PM["Plant Monitor"]

    subgraph Output["Output"]
        HF["homelab-functions<br/>phone notifications"]
        HAOut["Home Assistant<br/>notification actions, switch service calls"]
        Pump["Watering kit switches"]
    end

    RuntimeState["local runtime state<br/>condition windows, samples, alert history"]

    HAIn -->|"WebSocket get_states + events"| PM
    PM -->|"notify Joe"| HF
    PM -->|"call Home Assistant services"| HAOut
    HAOut -->|"switch.turn_on/off"| Pump
    PM <-->|"persist between restarts"| RuntimeState
```

Plant Monitor is the domain service. Home Assistant remains the source of
truth for current entity state and device actions. `homelab-functions` is only
the shared notification path. The local runtime state file is not a database; it
is a small persisted state file so condition windows, recent samples, alert
history, snoozes, and watering lookbacks survive restarts.

## Runtime Data Flow

```mermaid
flowchart TD
    Startup["startup"]
    LoadConfig["load .env and plants.yaml"]
    LoadState["load data/state.json"]
    Connect["connect to Home Assistant WebSocket"]
    InitialStates["get_states initial snapshot"]
    Cache["in-memory entity state cache"]
    Events["state_changed events"]
    Reconcile["hourly get_states reconciliation"]
    Conditions["condition_engine: samples, hold windows, active conditions"]
    Statuses["plant statuses"]
    DailyAlert["daily 9 AM alert"]
    Notify["Notifier"]
    SaveState["save data/state.json"]
    Web["callback and health server"]
    Scheduled["scheduled jobs"]
    Watering["WateringService"]

    Startup --> LoadConfig --> Connect
    Startup --> LoadState --> Conditions
    Connect --> InitialStates --> Cache
    Connect --> Events --> Cache
    Reconcile --> Cache
    Cache --> Conditions --> Statuses --> DailyAlert
    DailyAlert --> Notify
    Conditions --> SaveState
    DailyAlert --> SaveState
    Startup --> Web
    Web --> Watering
    Scheduled --> Watering
    Watering --> SaveState
    Watering --> Notify
```

The monitor updates the cache from live Home Assistant events and also refreshes
it with periodic reconciliation so missed events do not permanently stale the
local view. The condition engine owns rule state. The daily alert decides at
9:00 AM America/New_York whether any plant needs a phone notification.

## Components

- `plant_monitor/cli.py`: `plant discover`, `plant status`, `plant monitor`.
- `plant_monitor/config.py`: `.env` and `plants.yaml` loading.
- `plant_monitor/discovery.py`: live Home Assistant discovery.
- `plant_monitor/ha.py`: Home Assistant WebSocket adapter.
- `plant_monitor/monitor.py`: orchestration, reconnects, loops, event handling.
- `plant_monitor/condition_engine.py`: samples, hold windows, condition lifecycle.
- `plant_monitor/policy.py`: shared threshold and sensor helpers.
- `plant_monitor/thresholds.py`: species defaults.
- `plant_monitor/notification_planner.py`: previous per-plant due-alert planner. The monitor send path uses the daily alert.
- `plant_monitor/notify.py`: combined daily alert and phone notification formatting/sending.
- `plant_monitor/watering.py`: watering guard, pump execution, watering lookbacks.
- `plant_monitor/web.py`: health, service docs, OpenAPI, and callback server.
- `plant_monitor/runtime_state.py`: persisted `data/state.json`.

## Alert Model

Phone alerts are intentionally quiet:

- Raw readings create condition candidates immediately.
- Candidates become active only after their hold window passes.
- Missing, `unknown`, `unavailable`, or other non-numeric sensor states are
  treated as no data. They do not resolve an active reading condition. A real
  recovered reading is what resolves it.
- Missing or `unavailable` sensor states must persist for 12 hours before
  they can appear in the daily phone alert, which filters short connectivity
  dropouts. That issue is "sensor offline, check the battery". It does not set
  the plant status to RED. RED stays reserved for real readings.
- Freshness uses Home Assistant `last_reported` when available, falling back to
  `last_updated`. Battery percentage can remain unchanged for a long time, so a
  stale battery timestamp is ignored when another sensor for the same plant is
  reporting fresh data; low-battery percentage alerts still apply.
- Automatic plant-health notifications send at most once a day at 9:00 AM
  America/New_York as one combined alert for every plant that needs attention.
  Startup, sensor events, reconnects, and watering lookbacks update conditions
  or the service log and do not send a phone alert. A watering request, a
  snooze action, or `plant status --notify` can still send an on-demand
  notification.
- Numeric drift inside the same active condition does not keep retriggering.
- Lower-priority observations can appear in status without becoming a phone
  alert. The daily alert includes watering, battery, offline sensors, and the
  other issues that currently need attention.

The persisted state file keeps condition records, recent samples, alert
timestamps, snoozes, watering history, and scheduled lookbacks. Restarting the
container preserves windowing as long as `data/state.json` is mounted.

## Watering

Watering is guarded:

- Watering is never automatic.
- A water button appears only when an active moisture-low condition is high
  confidence and the watering guard passes.
- Watering is blocked for stale moisture data, missing pump mapping, active pump
  cooldown, or a duration above the configured cap.
- After watering, dry alerts are suppressed briefly and wet/soggy observations
  are suppressed longer.
- The service schedules 1-hour and 4-hour lookbacks to record whether moisture
  or humidity changed after watering. Those lookbacks stay in the service log
  and do not send a phone notification.

## Service HTTP Surface

The built-in `aiohttp` server exposes four routes:

- `GET /health`: unchanged readiness response for probes and local checks.
- `GET /docs`: browser-friendly operational docs for the service surface.
- `GET /openapi.json`: OpenAPI 3.1 contract for the same surface.
- `POST /water/{plant_id}`: guarded watering callback. The route requires
  `X-Plant-Monitor-Token`. An empty `SERVICE_CALLBACK_TOKEN` rejects every
  request. The `token` query parameter is not accepted.

Do not restart the container while a pump is actively running. Outside an active
watering event, restart is expected to be safe.
