---
name: verify-plant-monitor
description: "Drive the plant-monitor CLI and HTTP service against a recorded Home Assistant snapshot. Use to prove plant status, startup health, docs, and the watering guard without a live Home Assistant, phone, or secrets."
---

# Verify plant-monitor

Plant-monitor's user-facing surfaces are the `plant status` table, the long-running `plant monitor` process, and its HTTP routes `/health`, `/docs`, `/openapi.json`, and `POST /water/{plant_id}`. This skill runs those real processes. Home Assistant and homelab-functions are local stand-ins. They replay `fixtures/boston-fern-states.json` and record what the process sends. Two runs can proceed at once when each has its own `--run-id`.

The checked-in snapshot is a Boston Fern whose moisture, temperature, and humidity are in range and whose battery is `8`. The replay server stamps `last_changed`, `last_updated`, and `last_reported` at serve time so the snapshot does not age into a stale-sensor alert.

## Launch

From the repo root, with the package installed in the active interpreter (`pip install -e .` or `pip install -e '.[dev]'`):

```bash
python .cursor/skills/verify-plant-monitor/verify.py launch --run-id "$RUN_ID"
```

`$RUN_ID` is any new token you choose, such as `verify-1`. The command prints that same token when the edge is listening. It copies `fixtures/boston-fern.yaml` into an empty scratch directory and starts the replay server. It does not start `plant`. Ready means `doctor` prints `doctor ok` for that run id.

There is no migration step. An empty state file is the starting state, and `plant` creates it on first save.

## Doctor

```bash
python .cursor/skills/verify-plant-monitor/verify.py doctor --run-id "$RUN_ID"
```

Exit `0` prints `doctor ok run=<id> edge=127.0.0.1:<port> service_port=<port>`. The check requires the fixture files, a live edge pid, and a Home Assistant auth handshake that accepts the loopback token baked into the helper. Run doctor before every drive. Do not drive a run id this launch did not start.

## Drive

The helper speaks HTTP and a PTY. It does not import plant-monitor internals to fake a result.

```bash
python .cursor/skills/verify-plant-monitor/verify.py drive status --run-id "$RUN_ID"
python .cursor/skills/verify-plant-monitor/verify.py drive monitor --run-id "$RUN_ID"
```

`drive status` runs `plant status` once. Pass requires exit `0` and a table cell for Boston Fern whose reason is `battery is critically low at 8%`.

`drive monitor` runs `plant monitor` in a 200-column PTY until the log contains `Startup plant health: green=0 orange=0 red=1`. It then requests:

- `GET /health` returns `{"ok": true}`
- `GET /docs` contains `Plant Monitor Service Docs`
- `GET /openapi.json` reports `openapi` `3.1.0`
- `POST /water/boston_fern` with no token returns `401`
- `POST /water/boston_fern` with header `X-Plant-Monitor-Token: verify-callback-token` and body `{"seconds": 8}` returns `409` and reason `Moisture is not low enough for guarded watering.`

It also requires zero immediate `RED:` notifications on startup. Outside 9:00-9:05 America/New_York it requires zero plant-alert notifications. Inside that window it allows one combined daily alert whose message names Boston Fern and `battery is critically low at 8%`. The later watering refusal may still post a watering-result notification. It requires zero `switch.turn_on` calls in the Home Assistant stand-in. The monitor process is then signaled. Cleanup still kills it if the drive stops early.

`prove` launches, runs doctor, drives status, drives monitor, then cleans up:

```bash
python .cursor/skills/verify-plant-monitor/verify.py prove
```

Use `prove` for the end-to-end check. Use `launch`, `doctor`, and `drive` when you need one feature from the map.

## Evidence

Proof artifacts go to `/tmp/plant-monitor-verify-evidence/<run-id>/`. Capture the command output and the resulting state.

- `status.txt` is the status command's stdout and stderr.
- `monitor.log` is the PTY transcript up to the startup health line.
- `health.json`, `docs.html`, `openapi.json`, `water-unauthorized.json`, and `water-blocked.json` are the HTTP responses.
- `notifications.json` is what the process posted to `/v1/notify/joe`.
- `ha-service-calls.json` is the Home Assistant `call_service` traffic. For this fixture it stays `[]`.
- `summary.json` records each check as a boolean.

A passing monitor drive shows the startup line, the health body, the 409 watering body, and no immediate startup notification. A passing status drive shows the same battery sentence in the table. Do not treat `summary.json` alone as the proof. Open the response files.

The loopback tokens `verify-ha-token`, `verify-notify-token`, and `verify-callback-token` are not secrets. The stand-ins never call the network. `DRY_RUN` is `false` on purpose so the notification is posted to the local stand-in. Confirm `ha-service-calls.json` has no pump call. That is the observation that the watering refusal did not turn a switch on.

## Cleanup

```bash
python .cursor/skills/verify-plant-monitor/verify.py cleanup --run-id "$RUN_ID"
```

Cleanup sends `SIGTERM`, then `SIGKILL` if needed, to the edge pid and any plant pid recorded for that run id. It deletes `/tmp/plant-monitor-verify-run/<run-id>/` only. It does not delete `/tmp/plant-monitor-verify-evidence/<run-id>/`. After cleanup, the evidence directory must still contain the files the drive wrote. `prove` checks that.

Do not kill processes by name. A second run with a different `--run-id` has different pids and ports.

## Helpers

`.cursor/skills/verify-plant-monitor/verify.py` is the only helper. Invoke it with the interpreter that has plant-monitor installed:

```bash
python .cursor/skills/verify-plant-monitor/verify.py prove
python .cursor/skills/verify-plant-monitor/verify.py launch --run-id "$RUN_ID"
python .cursor/skills/verify-plant-monitor/verify.py doctor --run-id "$RUN_ID"
python .cursor/skills/verify-plant-monitor/verify.py drive status --run-id "$RUN_ID"
python .cursor/skills/verify-plant-monitor/verify.py drive monitor --run-id "$RUN_ID"
python .cursor/skills/verify-plant-monitor/verify.py cleanup --run-id "$RUN_ID"
```

Recorded inputs are `fixtures/boston-fern.yaml` and `fixtures/boston-fern-states.json`. The feature map is `features/README.md`.
