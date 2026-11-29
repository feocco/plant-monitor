# Status table

`plant status` prints one row per configured plant from the current Home Assistant snapshot. The recorded Boston Fern row is red because the battery is at 8 percent.

## Sub-features

- `status-row` shows the plant name, location, and the battery reason.
- `status-exit` leaves the shell with exit code `0` after the table.

## How to get to it (user POV)

- Run `plant status` in a terminal.

## Driving it with verify-plant-monitor

Preconditions:

- `doctor` printed `doctor ok` for this `--run-id`.
- The scratch state file may already exist. Status still reads the live snapshot from the edge.

- **Print the table.** Run `python .cursor/skills/verify-plant-monitor/verify.py drive status --run-id "$RUN_ID"`. Exit code is `0`. Stdout contains `Boston Fern`, `Bathroom`, and `battery is critically low at 8%`.
- **Proof.** Keep `/tmp/plant-monitor-verify-evidence/$RUN_ID/status.txt`. It is the table the command printed.

## Gotchas

- The table's Water column is empty for this snapshot. Moisture is 55, so watering is not recommended. Do not treat a blank Water cell as a missing row.
- Status writes `state.json` in the scratch directory. That write is local state, not a Home Assistant change.
