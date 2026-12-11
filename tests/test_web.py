from __future__ import annotations

from collections.abc import Awaitable, Callable

from aiohttp.test_utils import TestClient, TestServer
from plant_monitor.web import create_app


async def test_health_response_is_unchanged() -> None:
    app = create_app(token="", water_callback=_water_callback)
    async with TestServer(app) as server, TestClient(server) as client:
        response = await client.get("/health")

        assert response.status == 200
        assert response.headers["Content-Type"] == "application/json; charset=utf-8"
        assert await response.json() == {"ok": True}


async def test_docs_returns_browser_friendly_html() -> None:
    app = create_app(token="", water_callback=_water_callback)
    async with TestServer(app) as server, TestClient(server) as client:
        response = await client.get("/docs")

        assert response.status == 200
        assert response.headers["Content-Type"] == "text/html; charset=utf-8"
        text = await response.text()
        assert "<title>Plant Monitor Service Docs</title>" in text
        assert "GET /health" in text
        assert "POST /water/{plant_id}" in text
        assert "X-Plant-Monitor-Token" in text
        assert "rejects every request" in text
        assert "?token=" not in text


async def test_docs_with_token_mentions_header_only() -> None:
    app = create_app(token="secret", water_callback=_water_callback)
    async with TestServer(app) as server, TestClient(server) as client:
        response = await client.get("/docs")
        text = await response.text()

        assert "X-Plant-Monitor-Token" in text
        assert "query parameter is not accepted" in text
        assert "?token=" not in text


async def test_openapi_returns_valid_service_contract() -> None:
    app = create_app(token="secret", water_callback=_water_callback)
    async with TestServer(app) as server, TestClient(server) as client:
        response = await client.get("/openapi.json")

        assert response.status == 200
        assert response.headers["Content-Type"] == "application/json; charset=utf-8"
        payload = await response.json()
        assert payload["openapi"] == "3.1.0"
        assert payload["info"]["title"] == "Plant Monitor"
        assert payload["paths"]["/health"]["get"]["responses"]["200"]["content"]["application/json"]
        water = payload["paths"]["/water/{plant_id}"]["post"]
        assert water["security"] == [{"PlantMonitorTokenHeader": []}]
        assert water["parameters"] == [
            {
                "name": "plant_id",
                "in": "path",
                "required": True,
                "schema": {"type": "string"},
            }
        ]
        assert "query" not in {item["in"] for item in water["parameters"]}
        assert "PlantMonitorTokenQuery" not in payload["components"]["securitySchemes"]
        assert "empty SERVICE_CALLBACK_TOKEN" in water["description"]


async def test_callback_requires_token_when_configured() -> None:
    calls: list[tuple[str, int | None]] = []
    app = create_app(token="secret", water_callback=_recording_callback(calls))
    async with TestServer(app) as server, TestClient(server) as client:
        response = await client.post("/water/fern")

        assert response.status == 401
        assert await response.json() == {"error": "unauthorized"}
        assert calls == []


async def test_empty_token_rejects_callback() -> None:
    calls: list[tuple[str, int | None]] = []
    app = create_app(token="   ", water_callback=_recording_callback(calls))
    async with TestServer(app) as server, TestClient(server) as client:
        response = await client.post(
            "/water/fern",
            headers={"X-Plant-Monitor-Token": "   "},
        )

        assert response.status == 401
        assert await response.json() == {"error": "unauthorized"}
        assert calls == []


async def test_callback_accepts_header_token_and_seconds_body() -> None:
    calls: list[tuple[str, int | None]] = []
    app = create_app(token="secret", water_callback=_recording_callback(calls))
    async with TestServer(app) as server, TestClient(server) as client:
        response = await client.post(
            "/water/fern",
            headers={"X-Plant-Monitor-Token": "secret"},
            json={"seconds": 7},
        )

        assert response.status == 202
        assert await response.json() == {"plant_id": "fern", "seconds": 7}
        assert calls == [("fern", 7)]


async def test_callback_rejects_query_token() -> None:
    calls: list[tuple[str, int | None]] = []
    app = create_app(token="secret", water_callback=_recording_callback(calls))
    async with TestServer(app) as server, TestClient(server) as client:
        response = await client.post("/water/fern?token=secret")

        assert response.status == 401
        assert await response.json() == {"error": "unauthorized"}
        assert calls == []


async def test_callback_ignores_query_when_header_matches() -> None:
    calls: list[tuple[str, int | None]] = []
    app = create_app(token="secret", water_callback=_recording_callback(calls))
    async with TestServer(app) as server, TestClient(server) as client:
        response = await client.post(
            "/water/fern?token=wrong",
            headers={"X-Plant-Monitor-Token": "secret"},
        )

        assert response.status == 202
        assert calls == [("fern", None)]


def _recording_callback(
    calls: list[tuple[str, int | None]],
) -> Callable[[str, int | None], Awaitable[tuple[int, dict]]]:
    async def water_callback(plant_id: str, seconds: int | None) -> tuple[int, dict]:
        calls.append((plant_id, seconds))
        return 202, {"plant_id": plant_id, "seconds": seconds}

    return water_callback


async def _water_callback(plant_id: str, seconds: int | None) -> tuple[int, dict]:
    return 202, {"plant_id": plant_id, "seconds": seconds}


async def test_health_reports_degraded_while_home_assistant_is_disconnected() -> None:
    app = create_app(token="", water_callback=_water_callback, ha_connected=lambda: False)
    async with TestServer(app) as server, TestClient(server) as client:
        response = await client.get("/health")

        assert response.status == 503
        assert await response.json() == {
            "ok": False,
            "status": "degraded",
            "home_assistant": "disconnected",
        }


async def test_health_returns_ok_while_home_assistant_is_connected() -> None:
    app = create_app(token="", water_callback=_water_callback, ha_connected=lambda: True)
    async with TestServer(app) as server, TestClient(server) as client:
        response = await client.get("/health")

        assert response.status == 200
        assert await response.json() == {"ok": True}
