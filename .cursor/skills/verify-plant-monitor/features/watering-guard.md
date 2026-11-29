# Watering guard

`POST /water/boston_fern` is the button that would run the pump. On this snapshot the process refuses it. Moisture is 55, which is not low enough, and the Home Assistant stand-in records no `switch.turn_on`.

## Sub-features

- `water-unauthorized` rejects a call that omits the callback token.
- `water-blocked` rejects an authorized call while moisture is not low.
- `pump-idle` records no switch service call.

## How to get to it (user POV)

- `POST /water/boston_fern` with no token.
- `POST /water/boston_fern` with header `X-Plant-Monitor-Token` and body `{"seconds": 8}`.

## Driving it with verify-plant-monitor

Preconditions:

- `doctor` printed `doctor ok` for this `--run-id`.
- The monitor is in the `drive monitor` window, before that command stops the process. `prove` performs these posts for you.

- **Call without a token.** `drive monitor` posts `/water/boston_fern` with no token. `water-unauthorized.json` has status `401` and body `{"error": "unauthorized"}`.
- **Call with the token.** The same drive posts `{"seconds": 8}` and header `X-Plant-Monitor-Token: verify-callback-token`. `water-blocked.json` has status `409` and reason `Moisture is not low enough for guarded watering.`
- **Confirm the pump.** `ha-service-calls.json` is `[]`.
- **Proof.** Keep the two water JSON files and `ha-service-calls.json`. The 409 is the response the caller sees. The empty call list is the pump staying off.

## Gotchas

- A 401 only proves the token check. The pump proof is the empty `ha-service-calls.json` after the authorized 409.
- The blocked call also posts a watering notification whose message starts with `Watering blocked:`. That is the process telling the phone the guard held. It is not a second battery alert.
- Do not point this run at a real Home Assistant URL. The helper sets `HA_URL` to the loopback edge. Replacing that URL would let an authorized call reach a real switch.
