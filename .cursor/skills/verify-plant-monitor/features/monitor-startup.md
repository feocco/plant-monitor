# Startup from a recorded snapshot

`plant monitor` connects to Home Assistant, prints one startup health line, and sends a phone notification when a condition is already due. On the recorded Boston Fern snapshot the line counts one red plant and the notification names the battery.

## Sub-features

- `monitor-connect` reaches a usable HTTP port after the Home Assistant handshake.
- `monitor-health-line` reports `green=0 orange=0 red=1`.
- `monitor-battery-notify` posts one critical-battery notification to the local stand-in.

## How to get to it (user POV)

- Run `plant monitor` and read the process log.
- Read the phone notification the process emits for that startup.

## Driving it with verify-plant-monitor

Preconditions:

- `doctor` printed `doctor ok` for this `--run-id`.
- No other `plant monitor` is using this run's `service_port`.

- **Start the monitor.** Run `python .cursor/skills/verify-plant-monitor/verify.py drive monitor --run-id "$RUN_ID"`. The PTY log contains `Startup plant health: green=0 orange=0 red=1`.
- **Read the notification.** Open `/tmp/plant-monitor-verify-evidence/$RUN_ID/notifications.json`. One object has title `RED: Bathroom Boston Fern` and message `- battery is critically low at 8%`.
- **Proof.** Keep `monitor.log` and `notifications.json`. The log shows the action. The JSON shows the notification that left the process.

## Gotchas

- Rich clips the startup line when stdout is a narrow pipe. The helper uses a 200-column PTY. A hand-run without that width can hide `red=1`.
- `next_alert=in 23h 59m` on that same line means the battery notification was just recorded. It is not a sign that the alert was skipped.
- The replay stamps sensor timestamps when the edge starts. Do not put old timestamps in the fixture and expect a fresh reading.
- This snapshot does not make moisture low. A missing battery notification is a failure, not a quiet plant.
