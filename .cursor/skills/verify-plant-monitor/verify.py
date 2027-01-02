from __future__ import annotations

import argparse
import asyncio
import fcntl
import json
import os
import pty
import select
import shutil
import signal
import socket
import struct
import subprocess
import sys
import termios
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from aiohttp import ClientError, ClientSession, WSMsgType, web

SKILL_DIR = Path(__file__).resolve().parent
FIXTURE_STATES = SKILL_DIR / "fixtures" / "boston-fern-states.json"
FIXTURE_PLANTS = SKILL_DIR / "fixtures" / "boston-fern.yaml"
RUN_ROOT = Path("/tmp/plant-monitor-verify-run")
EVIDENCE_ROOT = Path("/tmp/plant-monitor-verify-evidence")
HA_TOKEN = "verify-ha-token"
NOTIFY_TOKEN = "verify-notify-token"
CALLBACK_TOKEN = "verify-callback-token"
READY_LINE = "Startup plant health: green=0 orange=0 red=1"


def main() -> None:
    parser = argparse.ArgumentParser(prog="verify-plant-monitor")
    parser.add_argument(
        "command", choices=["launch", "doctor", "drive", "cleanup", "prove", "_serve"]
    )
    parser.add_argument("feature", nargs="?", choices=["status", "monitor"])
    parser.add_argument("--run-id")
    args = parser.parse_args()
    if args.command == "launch":
        print(launch(args.run_id))
        return
    if args.command == "doctor":
        raise SystemExit(doctor(require_run_id(args.run_id)))
    if args.command == "drive":
        if not args.feature:
            raise SystemExit("drive requires status or monitor")
        raise SystemExit(drive(require_run_id(args.run_id), args.feature))
    if args.command == "cleanup":
        cleanup(require_run_id(args.run_id))
        return
    if args.command == "_serve":
        _serve(require_run_id(args.run_id))
        return
    raise SystemExit(prove(args.run_id))


def prove(run_id: str | None) -> int:
    started = launch(run_id)
    print(started)
    code = doctor(started)
    if code == 0:
        code = drive(started, "status")
    if code == 0:
        code = drive(started, "monitor")
    evidence = evidence_dir(started)
    cleanup(started)
    survived = sorted(path.name for path in evidence.iterdir()) if evidence.is_dir() else []
    print(f"evidence {evidence}")
    print("evidence files: " + ", ".join(survived))
    required = {
        "summary.json",
        "status.txt",
        "monitor.log",
        "health.json",
        "docs.html",
        "openapi.json",
        "water-unauthorized.json",
        "water-blocked.json",
        "notifications.json",
        "ha-service-calls.json",
    }
    if code == 0 and not required <= set(survived):
        print("cleanup removed evidence", file=sys.stderr)
        return 1
    return code


def launch(run_id: str | None) -> str:
    run_id = run_id or datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    scratch = RUN_ROOT / run_id
    evidence = evidence_dir(run_id)
    if scratch.exists():
        raise SystemExit(f"{scratch} already exists. Pass a new --run-id.")
    scratch.mkdir(parents=True)
    evidence.mkdir(parents=True)
    shutil.copyfile(FIXTURE_PLANTS, scratch / "plants.yaml")
    meta = {
        "run_id": run_id,
        "scratch": str(scratch),
        "evidence": str(evidence),
        "edge_port": None,
        "edge_pid": None,
        "service_port": unused_port(),
        "plant_pids": [],
        "plants": str(scratch / "plants.yaml"),
        "state": str(scratch / "state.json"),
        "notifications": str(scratch / "notifications.jsonl"),
        "service_calls": str(scratch / "service-calls.jsonl"),
    }
    _write_json(scratch / "run.json", meta)
    process = subprocess.Popen(
        [sys.executable, str(Path(__file__).resolve()), "_serve", "--run-id", run_id],
        start_new_session=True,
    )
    meta["edge_pid"] = process.pid
    _write_json(scratch / "run.json", meta)
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        current = _read_json(scratch / "run.json")
        if current.get("edge_port"):
            return run_id
        if process.poll() is not None:
            raise SystemExit(f"edge server exited {process.returncode}")
        time.sleep(0.05)
    raise SystemExit("edge server did not bind a port")


def doctor(run_id: str) -> int:
    meta = _load_meta(run_id)
    problems: list[str] = []
    if not FIXTURE_STATES.is_file() or not FIXTURE_PLANTS.is_file():
        problems.append("recorded fixtures are missing")
    pid = meta.get("edge_pid")
    if not isinstance(pid, int) or not _alive(pid):
        problems.append("edge server is not running")
    port = meta.get("edge_port")
    if not isinstance(port, int):
        problems.append("edge port is unset")
    elif not _websocket_accepts_token(port):
        problems.append(f"websocket on 127.0.0.1:{port} did not accept the fixture token")
    if problems:
        print("doctor fail")
        for problem in problems:
            print(f"- {problem}")
        return 1
    print(f"doctor ok run={run_id} edge=127.0.0.1:{port} service_port={meta['service_port']}")
    return 0


def drive(run_id: str, feature: str) -> int:
    meta = _load_meta(run_id)
    evidence = Path(str(meta["evidence"]))
    evidence.mkdir(parents=True, exist_ok=True)
    if feature == "status":
        return _drive_status(meta, evidence)
    return _drive_monitor(meta, evidence)


def cleanup(run_id: str) -> None:
    scratch = RUN_ROOT / run_id
    meta_path = scratch / "run.json"
    if meta_path.is_file():
        meta = _read_json(meta_path)
        for key in ("plant_pids",):
            pids = meta.get(key)
            if isinstance(pids, list):
                for pid in pids:
                    if isinstance(pid, int):
                        _terminate(pid)
        edge_pid = meta.get("edge_pid")
        if isinstance(edge_pid, int):
            _terminate(edge_pid)
    if scratch.exists():
        shutil.rmtree(scratch)
    print(f"cleanup removed {scratch}")
    print(f"evidence kept at {evidence_dir(run_id)}")


def _drive_status(meta: dict[str, Any], evidence: Path) -> int:
    completed = subprocess.run(
        _plant_command("status"),
        cwd=meta["scratch"],
        env=_plant_env(meta),
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    text = completed.stdout + completed.stderr
    (evidence / "status.txt").write_text(text, encoding="utf-8")
    ok = (
        completed.returncode == 0
        and "Boston Fern" in text
        and "critically low" in text
        and "8" in text
    )
    _merge_summary(
        evidence,
        {"status_exit": completed.returncode, "status_shows_low_battery": ok},
    )
    print(text)
    print(f"status exit {completed.returncode}")
    return 0 if ok else 1


def _drive_monitor(meta: dict[str, Any], evidence: Path) -> int:
    master, slave = pty.openpty()
    fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 50, 200, 0, 0))
    process = subprocess.Popen(
        _plant_command("monitor"),
        cwd=meta["scratch"],
        env=_plant_env(meta),
        stdin=slave,
        stdout=slave,
        stderr=slave,
        start_new_session=True,
        close_fds=True,
    )
    os.close(slave)
    pids = meta.get("plant_pids")
    if not isinstance(pids, list):
        pids = []
    pids.append(process.pid)
    meta["plant_pids"] = pids
    _write_json(Path(str(meta["scratch"])) / "run.json", meta)
    log, ready = _read_fd_until(master, process, READY_LINE, 20)
    os.close(master)
    (evidence / "monitor.log").write_text(log, encoding="utf-8")
    checks: dict[str, Any] = {"monitor_ready": ready}
    if ready:
        base = f"http://127.0.0.1:{meta['service_port']}"
        health = _http_json("GET", f"{base}/health")
        docs = _http_text("GET", f"{base}/docs")
        spec = _http_json("GET", f"{base}/openapi.json")
        denied = _http_json("POST", f"{base}/water/boston_fern")
        blocked = _http_json(
            "POST",
            f"{base}/water/boston_fern",
            {"seconds": 8},
            {"X-Plant-Monitor-Token": CALLBACK_TOKEN},
        )
        (evidence / "health.json").write_text(json.dumps(health, indent=2) + "\n", encoding="utf-8")
        (evidence / "docs.html").write_text(docs["text"], encoding="utf-8")
        (evidence / "openapi.json").write_text(json.dumps(spec, indent=2) + "\n", encoding="utf-8")
        (evidence / "water-unauthorized.json").write_text(
            json.dumps(denied, indent=2) + "\n",
            encoding="utf-8",
        )
        (evidence / "water-blocked.json").write_text(
            json.dumps(blocked, indent=2) + "\n",
            encoding="utf-8",
        )
        notifications = _read_jsonl(Path(str(meta["notifications"])))
        calls = _read_jsonl(Path(str(meta["service_calls"])))
        (evidence / "notifications.json").write_text(
            json.dumps(notifications, indent=2) + "\n",
            encoding="utf-8",
        )
        (evidence / "ha-service-calls.json").write_text(
            json.dumps(calls, indent=2) + "\n",
            encoding="utf-8",
        )
        reasons = _reasons(blocked)
        now_et = datetime.now(ZoneInfo("America/New_York"))
        in_daily_window = now_et.hour == 9 and now_et.minute < 5
        daily_notes = [
            item
            for item in notifications
            if isinstance(item, dict)
            and "Boston Fern" in str(item.get("message", ""))
            and "critically low" in str(item.get("message", ""))
        ]
        immediate_red = [
            item
            for item in notifications
            if isinstance(item, dict) and str(item.get("title", "")).startswith("RED:")
        ]
        plant_alerts = [
            item
            for item in notifications
            if isinstance(item, dict)
            and str(item.get("tag", "")).startswith("plant-monitor-")
            and not str(item.get("tag", "")).startswith("plant-monitor-water")
        ]
        pump_calls = [
            item
            for item in calls
            if isinstance(item, dict)
            and item.get("domain") == "switch"
            and item.get("service") == "turn_on"
        ]
        checks.update(
            {
                "health_ok": health.get("status") == 200 and health.get("body") == {"ok": True},
                "docs_title": "Plant Monitor Service Docs" in docs["text"],
                "openapi_version": spec.get("body", {}).get("openapi") == "3.1.0"
                if isinstance(spec.get("body"), dict)
                else False,
                "water_unauthorized": denied.get("status") == 401,
                "water_blocked": blocked.get("status") == 409
                and any("not low enough" in reason for reason in reasons),
                "no_immediate_red_notification": immediate_red == [],
                "daily_alert_window": (
                    len(daily_notes) == 1 and len(plant_alerts) == 1
                    if in_daily_window
                    else plant_alerts == []
                ),
                "pump_stayed_off": pump_calls == [],
            }
        )
    _terminate(process.pid)
    _merge_summary(evidence, checks)
    print(log)
    for name, value in checks.items():
        print(f"{name} {value}")
    return 0 if checks and all(checks.values()) else 1


def _serve(run_id: str) -> None:
    meta = _load_meta(run_id)
    asyncio.run(_serve_until_stopped(run_id, meta, unused_port()))


async def _serve_until_stopped(run_id: str, meta: dict[str, Any], port: int) -> None:
    application = _edge_app(meta)
    runner = web.AppRunner(application)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", port)
    await site.start()
    current = _load_meta(run_id)
    current["edge_port"] = port
    _write_json(Path(str(current["scratch"])) / "run.json", current)
    try:
        while True:
            await asyncio.sleep(3600)
    finally:
        await runner.cleanup()


def _edge_app(meta: dict[str, Any]) -> web.Application:
    application = web.Application()
    application["states"] = _stamped_states()
    application["notifications"] = Path(str(meta["notifications"]))
    application["service_calls"] = Path(str(meta["service_calls"]))
    application.add_routes(
        [
            web.get("/api/websocket", _ha_websocket),
            web.post("/v1/notify/joe", _notify_joe),
        ]
    )
    return application


async def _ha_websocket(request: web.Request) -> web.StreamResponse:
    socket = web.WebSocketResponse()
    await socket.prepare(request)
    await socket.send_json({"type": "auth_required", "ha_version": "2026.5.2"})
    auth = await socket.receive_json()
    if not isinstance(auth, dict) or auth.get("access_token") != HA_TOKEN:
        await socket.send_json({"type": "auth_invalid", "message": "invalid token"})
        await socket.close()
        return socket
    await socket.send_json({"type": "auth_ok", "ha_version": "2026.5.2"})
    async for message in socket:
        if message.type != WSMsgType.TEXT:
            continue
        payload = message.json()
        if not isinstance(payload, dict) or "id" not in payload:
            continue
        result: object = None
        if payload.get("type") == "get_states":
            result = request.app["states"]
        elif payload.get("type") == "call_service":
            _append_jsonl(request.app["service_calls"], payload)
            result = {}
        await socket.send_json(
            {"id": payload["id"], "type": "result", "success": True, "result": result}
        )
    return socket


async def _notify_joe(request: web.Request) -> web.Response:
    if request.headers.get("Authorization", "") != f"Bearer {NOTIFY_TOKEN}":
        return web.json_response(
            {"error": {"message": "unauthorized", "code": "unauthorized"}},
            status=401,
        )
    body = await request.json()
    _append_jsonl(request.app["notifications"], body)
    return web.json_response({"ok": True})


def _stamped_states() -> list[dict[str, Any]]:
    recorded = json.loads(FIXTURE_STATES.read_text(encoding="utf-8"))
    states = recorded.get("states")
    if not isinstance(states, list):
        raise SystemExit("fixture states must be a list")
    stamp = datetime.now(UTC).isoformat()
    stamped: list[dict[str, Any]] = []
    for state in states:
        if not isinstance(state, dict):
            continue
        stamped.append(
            {
                **state,
                "last_changed": stamp,
                "last_updated": stamp,
                "last_reported": stamp,
            }
        )
    return stamped


def _plant_command(command: str) -> list[str]:
    return [sys.executable, "-c", "from plant_monitor.cli import main; main()", command]


def _plant_env(meta: dict[str, Any]) -> dict[str, str]:
    port = meta["edge_port"]
    env = os.environ.copy()
    env.update(
        {
            "HA_URL": f"http://127.0.0.1:{port}",
            "HA_LONG_LIVED_TOKEN": HA_TOKEN,
            "HOMELAB_FUNCTIONS_URL": f"http://127.0.0.1:{port}",
            "HOMELAB_FUNCTIONS_TOKEN": NOTIFY_TOKEN,
            "HA_PLANTS_DASHBOARD_URL": "/lovelace/plants",
            "CONFIG_PATH": str(meta["plants"]),
            "STATE_PATH": str(meta["state"]),
            "SERVICE_HOST": "127.0.0.1",
            "SERVICE_PORT": str(meta["service_port"]),
            "SERVICE_CALLBACK_TOKEN": CALLBACK_TOKEN,
            "DRY_RUN": "false",
            "LLM_NOTIFICATION_TEXT": "false",
            "LOG_LEVEL": "INFO",
            "TZ": "America/New_York",
            "PYTHONUNBUFFERED": "1",
            "NO_COLOR": "1",
            "TERM": "dumb",
            "COLUMNS": "200",
        }
    )
    return env


def _read_fd_until(
    fd: int,
    process: subprocess.Popen[str],
    needle: str,
    timeout: float,
) -> tuple[str, bool]:
    deadline = time.monotonic() + timeout
    chunks: list[bytes] = []
    while time.monotonic() < deadline:
        ready, _, _ = select.select([fd], [], [], 0.2)
        if not ready:
            if process.poll() is not None:
                break
            continue
        try:
            chunk = os.read(fd, 4096)
        except OSError:
            break
        if chunk == b"":
            break
        chunks.append(chunk)
        text = b"".join(chunks).decode("utf-8", errors="replace")
        if needle in " ".join(text.split()):
            return text, True
    text = b"".join(chunks).decode("utf-8", errors="replace")
    return text, needle in " ".join(text.split())


def _websocket_accepts_token(port: int) -> bool:
    try:
        return asyncio.run(_auth_probe(port))
    except (OSError, ClientError, RuntimeError):
        return False


async def _auth_probe(port: int) -> bool:
    async with (
        ClientSession() as session,
        session.ws_connect(f"http://127.0.0.1:{port}/api/websocket") as socket,
    ):
        required = await socket.receive_json()
        if not isinstance(required, dict) or required.get("type") != "auth_required":
            return False
        await socket.send_json({"type": "auth", "access_token": HA_TOKEN})
        accepted = await socket.receive_json()
        return isinstance(accepted, dict) and accepted.get("type") == "auth_ok"


def _http_json(
    method: str,
    url: str,
    body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    data = None if body is None else json.dumps(body).encode("utf-8")
    request_headers = {"Accept": "application/json"}
    if data is not None:
        request_headers["Content-Type"] = "application/json"
    if headers:
        request_headers.update(headers)
    request = urllib.request.Request(url, data=data, headers=request_headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            raw = response.read().decode("utf-8")
            status = response.status
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8")
        status = exc.code
    parsed: object
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        parsed = raw
    return {"status": status, "body": parsed}


def _http_text(method: str, url: str) -> dict[str, Any]:
    request = urllib.request.Request(url, method=method)
    with urllib.request.urlopen(request, timeout=5) as response:
        return {"status": response.status, "text": response.read().decode("utf-8")}


def _reasons(payload: dict[str, Any]) -> list[str]:
    body = payload.get("body")
    if not isinstance(body, dict):
        return []
    reasons = body.get("reasons")
    if not isinstance(reasons, list):
        return []
    return [str(reason) for reason in reasons]


def _merge_summary(evidence: Path, checks: dict[str, Any]) -> None:
    path = evidence / "summary.json"
    current: dict[str, Any] = {}
    if path.is_file():
        loaded = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            current = loaded
    current.update(checks)
    _write_json(path, current)


def _append_jsonl(path: Path, payload: object) -> None:
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(payload) + "\n")


def _read_jsonl(path: Path) -> list[object]:
    if not path.is_file():
        return []
    rows: list[object] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line:
            rows.append(json.loads(line))
    return rows


def _load_meta(run_id: str) -> dict[str, Any]:
    path = RUN_ROOT / run_id / "run.json"
    if not path.is_file():
        raise SystemExit(f"no run {run_id}. Launch it first.")
    payload = _read_json(path)
    if not isinstance(payload, dict):
        raise SystemExit(f"{path} is not an object")
    return payload


def _read_json(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        return {}
    return payload


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def evidence_dir(run_id: str) -> Path:
    return EVIDENCE_ROOT / run_id


def require_run_id(run_id: str | None) -> str:
    if not run_id:
        raise SystemExit("--run-id is required")
    return run_id


def unused_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def _terminate(pid: int) -> None:
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        return
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if not _alive(pid):
            return
        time.sleep(0.05)
    try:
        os.kill(pid, signal.SIGKILL)
    except OSError:
        return


if __name__ == "__main__":
    main()
