from __future__ import annotations

import hmac
import json
import logging
from collections.abc import Awaitable, Callable

from aiohttp import web

LOGGER = logging.getLogger(__name__)
WaterCallback = Callable[[str, int | None], Awaitable[tuple[int, dict]]]
HealthStatus = Callable[[], bool]
CALLBACK_TOKEN_KEY: web.AppKey[str] = web.AppKey("callback_token")
HA_CONNECTED_KEY: web.AppKey[HealthStatus] = web.AppKey("ha_connected")
WATER_CALLBACK_KEY: web.AppKey[WaterCallback] = web.AppKey("water_callback")


class CallbackServer:
    def __init__(
        self,
        host: str,
        port: int,
        token: str,
        water_callback: WaterCallback,
        ha_connected: HealthStatus | None = None,
    ) -> None:
        self.host = host
        self.port = port
        self.token = token
        self.water_callback = water_callback
        self.ha_connected = ha_connected
        self._runner: web.AppRunner | None = None

    async def start(self) -> None:
        app = create_app(
            token=self.token,
            water_callback=self.water_callback,
            ha_connected=self.ha_connected,
        )
        self._runner = web.AppRunner(app)
        await self._runner.setup()
        site = web.TCPSite(self._runner, self.host, self.port)
        await site.start()
        LOGGER.info("Callback server listening on %s:%s", self.host, self.port)

    async def stop(self) -> None:
        if self._runner:
            await self._runner.cleanup()
            self._runner = None


def create_app(
    token: str,
    water_callback: WaterCallback,
    ha_connected: HealthStatus | None = None,
) -> web.Application:
    app = web.Application()
    app[CALLBACK_TOKEN_KEY] = token
    app[HA_CONNECTED_KEY] = ha_connected or (lambda: True)
    app[WATER_CALLBACK_KEY] = water_callback
    app.add_routes(
        [
            web.get("/health", _health),
            web.get("/docs", _docs),
            web.get("/openapi.json", _openapi_json, name="openapi"),
            web.post("/water/{plant_id}", _water),
        ]
    )
    return app


async def _health(request: web.Request) -> web.Response:
    if not request.app[HA_CONNECTED_KEY]():
        return web.json_response(
            {"ok": False, "status": "degraded", "home_assistant": "disconnected"},
            status=503,
        )
    return web.json_response({"ok": True})


async def _docs(request: web.Request) -> web.Response:
    callback_note = _callback_note(request.app[CALLBACK_TOKEN_KEY])
    openapi_url = request.app.router["openapi"].url_for()
    html = f"""<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Plant Monitor Service Docs</title>
    <style>
      :root {{
        color-scheme: light dark;
        font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
      }}
      body {{
        margin: 0;
        background: #f6f7fb;
        color: #172033;
      }}
      main {{
        max-width: 900px;
        margin: 0 auto;
        padding: 32px 20px 48px;
      }}
      h1, h2 {{
        margin-bottom: 0.4rem;
      }}
      p, li {{
        line-height: 1.5;
      }}
      code, pre {{
        font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
      }}
      .endpoint {{
        background: #ffffff;
        border: 1px solid #d8deeb;
        border-radius: 8px;
        padding: 16px;
        margin: 16px 0;
      }}
      .method {{
        display: inline-block;
        min-width: 58px;
        padding: 4px 8px;
        border-radius: 6px;
        font-weight: 600;
        color: #ffffff;
        background: #0b6bcb;
      }}
      .path {{
        margin-left: 10px;
        font-weight: 600;
      }}
      pre {{
        overflow-x: auto;
        background: #101827;
        color: #f8fafc;
        border-radius: 8px;
        padding: 12px;
      }}
      a {{
        color: #0b6bcb;
      }}
    </style>
  </head>
  <body>
    <main>
      <h1>Plant Monitor Service Docs</h1>
      <p>Small operational docs for the callback and health surface exposed by Plant Monitor.</p>

      <section class="endpoint">
        <h2>GET /health</h2>
        <p>Readiness endpoint used by local runtime checks and homelab health probes.</p>
        <p>Returns HTTP 200 with <code>{{"ok": true}}</code> while the Home Assistant WebSocket is connected. While Home Assistant is unreachable it returns HTTP 503 with <code>status: degraded</code>; the server keeps answering and the monitor keeps retrying.</p>
        <pre>{{"ok": true}}</pre>
      </section>

      <section class="endpoint">
        <h2>POST /water/{{plant_id}}</h2>
        <p>Manual watering callback for a configured plant id. Request body may include an optional <code>seconds</code> integer.</p>
        <p>{callback_note}</p>
        <ul>
          <li><code>X-Plant-Monitor-Token: &lt;token&gt;</code></li>
        </ul>
        <pre>{json.dumps({"seconds": 7}, indent=2)}</pre>
      </section>

      <section>
        <p>Machine-readable contract: <a href="{openapi_url}">{openapi_url}</a></p>
      </section>
    </main>
  </body>
</html>"""
    return web.Response(text=html, content_type="text/html")


async def _openapi_json(request: web.Request) -> web.Response:
    return web.json_response(_openapi_document())


async def _water(request: web.Request) -> web.Response:
    if not _header_token_matches(request):
        return web.json_response({"error": "unauthorized"}, status=401)
    body = await _json_or_empty(request)
    seconds = _coerce_seconds(body.get("seconds"))
    water_callback = request.app[WATER_CALLBACK_KEY]
    status, payload = await water_callback(request.match_info["plant_id"], seconds)
    return web.json_response(payload, status=status)


def _openapi_document() -> dict:
    return {
        "openapi": "3.1.0",
        "info": {
            "title": "Plant Monitor",
            "version": "0.1.0",
            "description": (
                "Operational API surface for Plant Monitor health checks and manual watering callbacks."
            ),
        },
        "paths": {
            "/health": {
                "get": {
                    "summary": "Health check",
                    "responses": {
                        "200": {
                            "description": "Service is running and connected to Home Assistant.",
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "type": "object",
                                        "properties": {"ok": {"type": "boolean"}},
                                        "required": ["ok"],
                                        "additionalProperties": False,
                                    },
                                    "example": {"ok": True},
                                }
                            },
                        }
                    },
                }
            },
            "/water/{plant_id}": {
                "post": {
                    "summary": "Run a guarded watering callback",
                    "description": (
                        "Requires the X-Plant-Monitor-Token header. "
                        "An empty SERVICE_CALLBACK_TOKEN rejects every request. "
                        "The token query parameter is not accepted."
                    ),
                    "parameters": [
                        {
                            "name": "plant_id",
                            "in": "path",
                            "required": True,
                            "schema": {"type": "string"},
                        },
                    ],
                    "security": [
                        {"PlantMonitorTokenHeader": []},
                    ],
                    "requestBody": {
                        "required": False,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "properties": {
                                        "seconds": {
                                            "type": "integer",
                                            "minimum": 1,
                                            "description": "Optional requested watering duration in seconds.",
                                        }
                                    },
                                    "additionalProperties": True,
                                }
                            }
                        },
                    },
                    "responses": {
                        "200": {"description": "Watering request accepted or completed."},
                        "401": {"description": "Missing or invalid callback token."},
                        "404": {"description": "Unknown plant id."},
                    },
                }
            },
        },
        "components": {
            "securitySchemes": {
                "PlantMonitorTokenHeader": {
                    "type": "apiKey",
                    "in": "header",
                    "name": "X-Plant-Monitor-Token",
                },
            }
        },
    }


async def _json_or_empty(request: web.Request) -> dict:
    if not request.can_read_body:
        return {}
    try:
        value = await request.json()
    except (json.JSONDecodeError, UnicodeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _callback_note(token: str) -> str:
    if _token_configured(token):
        return (
            "Callers must send the callback token in the X-Plant-Monitor-Token header. "
            "The token query parameter is not accepted."
        )
    return (
        "SERVICE_CALLBACK_TOKEN is empty, so POST /water rejects every request "
        "until a token is configured."
    )


def _header_token_matches(request: web.Request) -> bool:
    configured = request.app[CALLBACK_TOKEN_KEY]
    if not _token_configured(configured):
        return False
    supplied = request.headers.get("X-Plant-Monitor-Token", "")
    return hmac.compare_digest(supplied, configured)


def _token_configured(token: str) -> bool:
    return bool(token.strip())


def _coerce_seconds(value: object) -> int | None:
    if value is None or value == "":
        return None
    if not isinstance(value, int | float | str):
        return None
    try:
        return int(value)
    except ValueError:
        return None
