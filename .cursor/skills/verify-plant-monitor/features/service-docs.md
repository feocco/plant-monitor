# Service docs

The monitor process serves a health check, an HTML page, and an OpenAPI document on the port it logged at startup. None of those three routes require the callback token.

## Sub-features

- `http-health` returns the readiness JSON.
- `http-docs` returns the HTML page titled `Plant Monitor Service Docs`.
- `http-openapi` returns the `3.1.0` contract.

## How to get to it (user POV)

- Open `http://127.0.0.1:<service_port>/health`.
- Open `http://127.0.0.1:<service_port>/docs`.
- Open `http://127.0.0.1:<service_port>/openapi.json`.

`<service_port>` is the port in the `doctor ok` line and in the log line `Callback server listening on 127.0.0.1:<service_port>`.

## Driving it with verify-plant-monitor

Preconditions:

- `drive monitor` has reached `Callback server listening`, or you send the requests before that drive stops the process.
- `prove` and `drive monitor` save the responses and then stop the process. To click the pages yourself, launch, start `plant monitor` with the printed environment, and leave it running.

- **Read health.** During `drive monitor`, the helper `GET`s `/health`. `/tmp/plant-monitor-verify-evidence/$RUN_ID/health.json` has status `200` and body `{"ok": true}`.
- **Read the page.** `docs.html` contains `<title>Plant Monitor Service Docs</title>`.
- **Read the contract.** `openapi.json` has `body.openapi` equal to `3.1.0` and `body.info.title` equal to `Plant Monitor`.
- **Proof.** Those three files are the responses. The listening line in `monitor.log` shows which port served them.

## Gotchas

- `drive monitor` stops the process after it saves the responses. A later browser open of that port fails because the process is gone. Read the saved files, or start a new run and leave `plant monitor` up.
- `/health` stays `{"ok": true}` when the Boston Fern is red. Health means the process is up. It does not mean every plant is green.
