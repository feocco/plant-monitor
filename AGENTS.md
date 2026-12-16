# Agent notes

Repo facts for plant-monitor. Cross-repo rules are homelab-engineering-charter v1.2.

## Setup

One command from the repo root:

```bash
scripts/install_local.sh
```

That creates `.venv` and installs this package with the `dev` extra (pytest, ruff, and pyright). CI uses Python 3.12. The package requires Python >= 3.11.

## Test, lint, and type

These are the exact commands from `.github/workflows/tests.yml`. `.github/workflows/container.yml` runs the same pytest command on push to `main` and on `workflow_dispatch`.

Each Tests job creates `.venv`, then installs `.[test]` (pytest), `.[lint,test]` (ruff and pyright), or `.` (the verify job) before the command for that job. After `scripts/install_local.sh`, the same commands run from the venv that script created.

Test:

```bash
./.venv/bin/pytest -q
```

Lint:

```bash
./.venv/bin/ruff check .
./.venv/bin/ruff format --check .
```

Type:

```bash
./.venv/bin/pyright
```

## Verify skill

The skill is `.cursor/skills/verify-plant-monitor/SKILL.md`. It drives `plant status`, `plant monitor`, and the HTTP routes against the recorded Boston Fern snapshot. Home Assistant and homelab-functions are local stand-ins. No live Home Assistant, phone, or secrets.

From the repo root, with the package installed:

```bash
./.venv/bin/python .cursor/skills/verify-plant-monitor/verify.py prove
```

That is the verify job command in `.github/workflows/tests.yml`. `prove` launches, runs doctor, drives status, drives monitor, and cleans up. Recorded inputs are `.cursor/skills/verify-plant-monitor/fixtures/boston-fern.yaml` and `.cursor/skills/verify-plant-monitor/fixtures/boston-fern-states.json`. The feature map is `.cursor/skills/verify-plant-monitor/features/README.md`.

## Deployed health check

Homelab probes use `health_path: /health` (`services/plant-monitor/ops.yaml` in homelab-config) on `SERVICE_PORT` (default `8088`).

`GET /health` does not require `X-Plant-Monitor-Token`.

- HTTP 200 and `{"ok": true}` while the Home Assistant WebSocket is connected.
- HTTP 503 and `{"ok": false, "status": "degraded", "home_assistant": "disconnected"}` while it is not. The server keeps answering.

## Pull request evidence

homelab-engineering-charter v1.2 requires every PR body to include:

```text
Tier: normal | audited | major (why)
Changelog: New|Improved|Fixed|Security|Removed: one line of change, intent, and benefit
## Security
## Blast radius
## Rollback
## Verification
```

HTML comments do not count as section content. `Changelog: none` keeps a PR out of the changelog.

Open the pull request as a draft. Mark it ready only after `## Verification` holds real run output and at least one openable https link: the CI run on the head SHA. A statement that checks passed is not evidence.

Do not put secrets, tokens, cookies, or personal data in code, the PR, or logs. Do not use `[skip ci]`, merge with `--admin`, or bypass a ruleset.
