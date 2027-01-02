# Plant-monitor verification map

This directory is the maintained source for verifying the user-facing behavior of plant-monitor. Read the index before driving the app, then use the matching feature file as the recipe.

## Baseline preconditions

- Install the package into the interpreter you will use. `pip install -e .` is enough.
- Launch with `python .cursor/skills/verify-plant-monitor/verify.py launch --run-id <id>` so the run gets its own ports, plant file, and state file.
- The recorded plant is Bathroom Boston Fern. Moisture is `55`, battery is `8`.
- Run `doctor` and require `doctor ok` plus the edge address printed for that run id.
- Never drive an instance that was not started by this verification run.

## Driving conventions

- Start every recipe from the baseline state unless its preconditions say otherwise.
- Treat every command as literal. Keep the run id, plant id, and token unchanged.
- Run actions through `verify.py drive` or the `curl` commands in the feature file against the printed `service_port`.
- Record the feature id and entry point used with every artifact.
- Report an unreachable path with the attempted command and the unmet precondition.
- Do not report a skipped entry point as verified through a different path.

## Proof and skip reporting

- Capture the user action and the resulting state, not only the final screen.
- CLI proof includes the command, stdout, stderr, and exit code.
- HTTP proof includes the status and the response body.
- Notification proof includes `notifications.json`. Pump proof includes `ha-service-calls.json`.
- Restore nothing in the fixture. The scratch directory is disposable. Do not remove proof artifacts during cleanup.

## Feature entry contract

Each feature file starts with an H1 title and one paragraph describing the user-visible behavior. It then uses exactly four H2 sections in this order.

1. `Sub-features` lists short IDs with one line for each behavior.
2. `How to get to it (user POV)` lists every user entry point.
3. `Driving it with verify-plant-monitor` starts with `Preconditions:` and uses labeled bullets that pair each user action with an exact command and observable result.
4. `Gotchas` lists traps that can waste or invalidate a verification run.

## Features

- [Startup from a recorded snapshot](./monitor-startup.md) covers the long-running process, the startup health line, and the quiet startup notification path.
- [Status table](./status-table.md) covers `plant status` for the same snapshot.
- [Service docs](./service-docs.md) covers `/health`, `/docs`, and `/openapi.json`.
- [Watering guard](./watering-guard.md) covers the refused watering callback and the untouched pump.
