# Startup from a recorded snapshot

`plant monitor` connects to Home Assistant, prints one startup health line, and does not send a phone notification just because a condition is already due. On the recorded Boston Fern snapshot the line counts one red plant. The battery issue waits for the 9:00 AM America/New_York daily alert.

## Sub-features

- `monitor-connect` reaches a usable HTTP port after the Home Assistant handshake.
- `monitor-health-line` reports `green=0 orange=0 red=1`.
- `monitor-no-startup-notify` posts no immediate phone notification for that startup.

## How to get to it (user POV)

- Run `plant monitor` and read the process log.
- Confirm the phone stays quiet at startup unless the clock is inside the 9:00 AM America/New_York send window.

## Driving it with verify-plant-monitor

Preconditions:

- `doctor` printed `doctor ok` for this `--run-id`.
- No other `plant monitor` is using this run's `service_port`.

- **Start the monitor.** Run `python .cursor/skills/verify-plant-monitor/verify.py drive monitor --run-id "$RUN_ID"`. The PTY log contains `Startup plant health: green=0 orange=0 red=1`.
- **Read the notifications.** Open `/tmp/plant-monitor-verify-evidence/$RUN_ID/notifications.json`. Outside 9:00-9:05 America/New_York there is no plant-alert notification. Inside that window it holds at most one combined daily alert whose message names Boston Fern and `battery is critically low at 8%`. The later watering refusal may still add a watering-result notification.
- **Proof.** Keep `monitor.log` and `notifications.json`. The log shows the action. The JSON shows that startup did not emit a per-plant `RED:` alert.

## Gotchas

- Rich clips the startup line when stdout is a narrow pipe. The helper uses a 200-column PTY. A hand-run without that width can hide `red=1`.
- `next_alert` on that same line names the next 9:00 AM America/New_York send, or `none` when every plant is green.
- The replay stamps sensor timestamps when the edge starts. Do not put old timestamps in the fixture and expect a fresh reading.
- This snapshot does make the battery red. A missing red count is a failure. An immediate `RED:` notification is also a failure.
