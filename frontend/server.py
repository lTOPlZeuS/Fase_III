"""Servidor del frontend de Pedimento Seguro.

Sirve la aplicación web estática y publica /config.js con la URL del backend,
tomada de la variable de entorno API_BASE_URL. Así la misma imagen funciona en
local, en docker-compose y en la nube sin recompilar.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from starlette.applications import Starlette
from starlette.responses import JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

STATIC = Path(__file__).parent / "static"
API_BASE_URL = os.getenv("API_BASE_URL", "http://localhost:8000").rstrip("/")


async def config_js(request):
    cuerpo = "window.APP_CONFIG = " + json.dumps({"apiBaseUrl": API_BASE_URL}) + ";\n"
    return Response(cuerpo, media_type="application/javascript",
                    headers={"Cache-Control": "no-store"})


async def healthz(request):
    return JSONResponse({"status": "ok", "apiBaseUrl": API_BASE_URL})


class Estaticos(StaticFiles):
    """Agrega cabeceras de seguridad básicas a los archivos estáticos."""

    async def get_response(self, path, scope):
        resp = await super().get_response(path, scope)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        return resp


app = Starlette(routes=[
    Route("/config.js", config_js),
    Route("/healthz", healthz),
    Mount("/", Estaticos(directory=STATIC, html=True), name="static"),
])
