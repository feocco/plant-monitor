# Configuration

Plant Monitor uses two local configuration files:

- `.env` for service/runtime settings.
- `plants.yaml` for reviewed plant mappings and thresholds.

Both files are ignored by git. Use `.env.example` and discovery output as
templates, then keep real values local or in the NAS deployment config.

## Environment

Required:

```bash
HA_URL=http://homeassistant.local:8123
HA_LONG_LIVED_TOKEN=replace_me
```

Notifications:

```bash
HOMELAB_FUNCTIONS_URL=http://homelab-functions:8091
HOMELAB_FUNCTIONS_TOKEN=replace_me
HA_PLANTS_DASHBOARD_URL=/lovelace/plants
```

Runtime paths and logging:

```bash
TZ=America/New_York
LOG_LEVEL=INFO
CONFIG_PATH=plants.yaml
STATE_PATH=data/state.json
DRY_RUN=false
```

Alert behavior:

```bash
ALERT_SNOOZE_HOURS=24
ALERT_REPEAT_HOURS=24
```

Unavailable, unknown, or missing sensor states must persist for 12 hours before
they can appear in the daily phone notification. That alert is "sensor offline,
check the battery", not RED. RED is reserved for real plant readings such as
low moisture. Automatic plant-health alerts send at most once a day at 9:00 AM
America/New_York. The service sends nothing when no plant needs attention, and
it does not send an immediate alert on start or deploy after 9:00 AM. Watering
results, snooze confirmations, and `plant status --notify` stay on-demand.

Callback and health server:

```bash
SERVICE_HOST=0.0.0.0
SERVICE_PORT=8088
SERVICE_CALLBACK_TOKEN=replace_with_random_string
```

`POST /water/{plant_id}` requires `SERVICE_CALLBACK_TOKEN`. An empty value
rejects every watering request. Clients send the token only in the
`X-Plant-Monitor-Token` header. A `token` query parameter is not accepted.
`GET /health`, `GET /docs`, and `GET /openapi.json` do not require the callback
token.

Optional LLM notification wording:

```bash
LLM_NOTIFICATION_TEXT=false
OPENAI_API_KEY=
OPENAI_MODEL=gpt-4.1-mini
```

The LLM only rewrites notification text. Rule decisions, severity, alert timing,
watering eligibility, tags, URLs, and buttons remain deterministic.

## Plant Config

Each plant is one object in `plants.yaml`.

```yaml
plants:
  - id: ficus_altissima_sun_room
    name: Ficus Altissima
    location: Sun room
    species: ficus_altissima
    plant_entity: plant.ficus_altissma_sun_room
    sensors:
      moisture: sensor.ficus_altissma_sun_room_moisture
      temperature: sensor.ficus_altissma_sun_room_temperature
      humidity: sensor.ficus_altissma_sun_room_humidity
      battery: sensor.ficus_altissma_sun_room_battery
      brightness: sensor.ficus_altissma_sun_room_illuminance
    watering:
      switch: switch.back_sun_room_watering_kit
      max_seconds: 10
      cooldown_hours: 48
    thresholds:
      moisture:
        min_green: 25
        min_orange: 15
      battery:
        orange: 30
        red: 15
```

Common fields:

- `id`: stable slug used in state, notification tags, and watering callbacks.
- `name`, `location`: human-facing labels.
- `species`: selects defaults from `plant_monitor/thresholds.py`.
- `plant_entity`: canonical Home Assistant `plant.*` entity when available;
  omit or leave blank for sensor-only plants.
- `sensors`: raw Home Assistant entities used for freshness, trends, and rules.
- `watering`: optional pump switch, max duration, and cooldown.
- `thresholds`: optional per-plant overrides.

Threshold sources, in order:

1. Per-plant overrides in `plants.yaml`.
2. Species defaults in `plant_monitor/thresholds.py`.
3. Conservative fallback defaults.

## Discovery Workflow

```bash
plant discover
```

Discovery writes `plants.discovered.yaml` by default. Review the proposed
mappings before copying them into `plants.yaml`.

Discovery uses Home Assistant `plant.*` entities when present. It also groups
unmatched moisture, temperature, and battery entities by physical Home
Assistant device to propose sensor-only plants. Existing reviewed entries are
preserved; discovery appends devices that are not already represented by a
configured entity.

Use `--write` only when you intentionally want discovery to replace the
configured plant file:

```bash
plant discover --write
```
