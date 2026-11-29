"""API REST de Pedimento Seguro (backend).

Ejecutar en local:  uvicorn app.main:app --host 0.0.0.0 --port 8000
Documentación interactiva:  /api/docs    Especificación OpenAPI:  /api/openapi.json
"""
from __future__ import annotations

import json
import logging
import time
import uuid
from contextlib import asynccontextmanager

from pydantic import BaseModel, ValidationError
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.middleware import Middleware
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, PlainTextResponse
from starlette.routing import Route

from . import __version__, catalogo, roi
from .auditoria import Auditoria
from .clasificador import ClasificadorLocal
from .config import BASE_DIR, get_settings
from .extractor import extraer_factura, texto_de_pdf
from .monitoreo import Metricas, VentanaDeriva, ruta_normalizada
from .pipeline import prevalidar as ejecutar_prevalidacion
from .schemas import ClasificarRequest, DecisionRequest, ExtraerRequest, PrevalidarRequest, ValidarRequest
from .validador import estado_global, validar

settings = get_settings()
logging.basicConfig(level=settings.log_level, format="%(message)s")
log = logging.getLogger("pedimento_seguro")


# ---------------------------------------------------------------- utilidades
async def _json(request: Request, modelo: type[BaseModel]) -> BaseModel:
    cuerpo = await request.body()
    if len(cuerpo) > settings.max_body_bytes:
        raise HTTPException(413, "El cuerpo de la solicitud excede el tamaño permitido")
    try:
        datos = json.loads(cuerpo or b"null")
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise HTTPException(400, "El cuerpo no es JSON válido") from None
    if not isinstance(datos, dict):
        raise HTTPException(400, "Se esperaba un objeto JSON")
    return modelo.model_validate(datos)


def _estado(request: Request):
    return request.app.state


# ---------------------------------------------------------------- endpoints
async def health(request: Request) -> JSONResponse:
    st = _estado(request)
    ok_modelo = st.clasificador is not None
    ok_db = st.auditoria.ping()
    cuerpo = {"status": "ok" if ok_modelo and ok_db else "degradado", "version": __version__,
              "entorno": settings.app_env, "modelo_cargado": ok_modelo, "base_de_datos": ok_db}
    return JSONResponse(cuerpo, status_code=200 if ok_modelo and ok_db else 503)


async def modelo_info(request: Request) -> JSONResponse:
    return JSONResponse(_estado(request).clasificador.info())


async def listar_catalogo(request: Request) -> JSONResponse:
    return JSONResponse({"aviso": "Catálogo ilustrativo; verificar contra la TIGIE vigente",
                         "fracciones": [f.to_dict() for f in catalogo.CATALOGO.values()]})


async def clasificar(request: Request) -> JSONResponse:
    req = await _json(request, ClasificarRequest)
    st = _estado(request)
    res = await run_in_threadpool(st.clasificador.clasificar, req.descripcion, req.top_k)
    cuerpo = res.to_dict()
    _observar_clasificacion(st, cuerpo)
    return JSONResponse({"descripcion": req.descripcion, **cuerpo})


async def extraer(request: Request) -> JSONResponse:
    tipo = request.headers.get("content-type", "")
    if tipo.startswith("multipart/form-data"):
        form = await request.form(max_files=1, max_fields=5)
        archivo = form.get("archivo")
        if archivo is None or not hasattr(archivo, "read"):
            raise HTTPException(400, "Adjunta el documento en el campo 'archivo'")
        contenido = await archivo.read()
        if len(contenido) > settings.max_body_bytes:
            raise HTTPException(413, "El archivo excede el tamaño permitido")
        if contenido.startswith(b"%PDF"):
            try:
                texto = await run_in_threadpool(texto_de_pdf, contenido)
            except Exception:
                raise HTTPException(422, "No se pudo leer el PDF (¿está dañado o protegido?)") from None
            if not texto.strip():
                raise HTTPException(422, "El PDF no tiene capa de texto (escaneo). Requiere OCR o captura manual")
        else:
            try:
                texto = contenido.decode("utf-8")
            except UnicodeDecodeError:
                raise HTTPException(415, "Formato no soportado: usa PDF con texto o .txt en UTF-8") from None
    else:
        texto = (await _json(request, ExtraerRequest)).texto
    return JSONResponse(extraer_factura(texto))


async def validar_endpoint(request: Request) -> JSONResponse:
    req = await _json(request, ValidarRequest)
    factura, pedimento = req.factura.model_dump(), req.pedimento.model_dump()
    hallazgos = validar(factura, pedimento)
    return JSONResponse({"estado": estado_global(hallazgos, 0), "hallazgos": hallazgos})


async def prevalidar(request: Request) -> JSONResponse:
    req = await _json(request, PrevalidarRequest)
    st = _estado(request)
    resultado = await run_in_threadpool(
        ejecutar_prevalidacion, st.clasificador, st.auditoria, req.pedimento.model_dump(),
        req.texto_factura, req.factura.model_dump() if req.factura else None)
    for c in resultado["clasificaciones"]:
        _observar_clasificacion(st, c)
    st.metricas.observar_prevalidacion(resultado["estado"])
    return JSONResponse(resultado, status_code=201)


async def registrar_decision(request: Request) -> JSONResponse:
    req = await _json(request, DecisionRequest)
    st = _estado(request)
    if not st.auditoria.obtener(req.prevalidacion_id):
        raise HTTPException(404, "La prevalidación no existe")
    did = st.auditoria.registrar_decision(req.prevalidacion_id, req.partida, req.campo, req.valor_sugerido,
                                          req.decision, req.valor_final, req.usuario, req.comentario)
    st.metricas.observar_decision(req.decision)
    return JSONResponse({"id": did, "registrado": True}, status_code=201)


async def listar_auditoria(request: Request) -> JSONResponse:
    try:
        limite = min(max(int(request.query_params.get("limite", 50)), 1), 500)
    except ValueError:
        raise HTTPException(400, "'limite' debe ser un número entero") from None
    return JSONResponse({"prevalidaciones": _estado(request).auditoria.listar(limite)})


async def detalle_auditoria(request: Request) -> JSONResponse:
    d = _estado(request).auditoria.obtener(request.path_params["pid"])
    if not d:
        raise HTTPException(404, "La prevalidación no existe")
    return JSONResponse(d)


def _error_esperado(clasificador) -> float | None:
    """Error del modelo en datos retenidos (validación + casos reales), con piso de 1 % para no volver
    infalible a un modelo que acertó los pocos casos disponibles."""
    try:
        m = clasificador.info()["metricas"]
        n_err = sum(m[k]["ejemplos"] * (1 - m[k]["exactitud_top1"]) for k in ("validacion", "casos_reales"))
        n_tot = sum(m[k]["ejemplos"] for k in ("validacion", "casos_reales"))
    except (KeyError, TypeError, ZeroDivisionError):
        return None                                   # modelo de Fase II sin validación: regla de umbral fijo
    return max(0.01, n_err / n_tot)


async def metricas(request: Request) -> JSONResponse:
    est = _estado(request)
    return JSONResponse(est.auditoria.metricas(settings.alerta_aceptacion, error_esperado=_error_esperado(est.clasificador)))


def _observar_clasificacion(st, c: dict) -> None:
    """Alimenta métricas y ventana de deriva con una clasificación en operación."""
    st.metricas.observar_clasificacion(c["confianza"], c["escalar_a_glosador"])
    st.ventana.registrar(c["confianza"], c["justificacion"]["cobertura_vocabulario"],
                         c["escalar_a_glosador"], c["fraccion_sugerida"])


def _integridad_cacheada(st, ttl: float = 30.0) -> dict:
    """La verificación recorre toda la cadena (O(n)); se reutiliza unos segundos entre scrapes."""
    ahora = time.monotonic()
    if st.integridad_cache is None or ahora - st.integridad_cache[0] > ttl:
        st.integridad_cache = (ahora, st.auditoria.verificar_integridad())
    return st.integridad_cache[1]


async def integridad_auditoria(request: Request) -> JSONResponse:
    return JSONResponse(await run_in_threadpool(_estado(request).auditoria.verificar_integridad))


async def monitoreo(request: Request) -> JSONResponse:
    """Resumen operativo para el panel: modelo en servicio, tráfico, deriva e integridad de la auditoría."""
    st = _estado(request)
    deriva = st.ventana.evaluar(st.clasificador.referencia_deriva)
    return JSONResponse({
        "version_app": __version__, "entorno": settings.app_env,
        "modelo": {**st.clasificador.identidad(), "politica": {
            "umbral_confianza": st.clasificador.umbral_confianza, "margen_minimo": st.clasificador.margen_minimo,
            "cobertura_minima": st.clasificador.cobertura_minima}},
        "trafico": st.metricas.resumen(),
        "deriva": deriva,
        "integridad_auditoria": await run_in_threadpool(_integridad_cacheada, st),
    })


async def prometheus(request: Request) -> PlainTextResponse:
    st = _estado(request)
    cuerpo = st.metricas.render_prometheus(st.clasificador.identidad(), st.ventana.evaluar(st.clasificador.referencia_deriva),
                                           await run_in_threadpool(_integridad_cacheada, st), __version__)
    return PlainTextResponse(cuerpo, media_type="text/plain; version=0.0.4; charset=utf-8")


async def ejemplos(request: Request) -> JSONResponse:
    """Facturas y pedimentos de ejemplo para la demostración del frontend."""
    carpeta = BASE_DIR / "samples"
    casos = [
        ("electronica_correcto", "Electrónica · pedimento correcto", "factura_01_electronica.txt", "pedimento_01_correcto.json"),
        ("electronica_errores", "Electrónica · pedimento con errores", "factura_01_electronica.txt", "pedimento_02_con_errores.json"),
        ("textil_calzado", "Textil y calzado · sector sensible", "factura_02_textil_calzado.txt", "pedimento_03_textil_calzado.json"),
    ]
    salida = []
    for clave, nombre, fac, ped in casos:
        try:
            salida.append({"id": clave, "nombre": nombre,
                           "texto_factura": (carpeta / fac).read_text(encoding="utf-8"),
                           "pedimento": json.loads((carpeta / ped).read_text(encoding="utf-8"))})
        except FileNotFoundError:
            continue
    return JSONResponse({"ejemplos": salida})


async def roi_escenarios(request: Request) -> JSONResponse:
    return JSONResponse({n: roi.escenario(n) for n in roi.ESCENARIOS})


async def roi_calcular(request: Request) -> JSONResponse:
    s = await _json(request, roi.Supuestos)
    return JSONResponse(roi.calcular(s))


async def roi_sensibilidad(request: Request) -> JSONResponse:
    return JSONResponse(roi.sensibilidad())


async def openapi(request: Request) -> JSONResponse:
    return JSONResponse(construir_openapi())


async def docs(request: Request) -> HTMLResponse:
    return HTMLResponse("""<!doctype html><html lang="es"><head><meta charset="utf-8">
<title>Pedimento Seguro · API</title>
<link rel="stylesheet" href="https://unpkg.com/swagger-ui-dist@5/swagger-ui.css"></head>
<body><div id="ui"></div><script src="https://unpkg.com/swagger-ui-dist@5/swagger-ui-bundle.js"></script>
<script>SwaggerUIBundle({url: "/api/openapi.json", dom_id: "#ui"});</script></body></html>""")


# ---------------------------------------------------------------- OpenAPI
_DOC_RUTAS = [
    ("get", "/api/health", "Estado del servicio, del modelo y de la base de datos", None),
    ("get", "/api/modelo", "Información y métricas del modelo de clasificación", None),
    ("get", "/api/catalogo", "Catálogo de fracciones (ilustrativo) con RRNA y sectores sensibles", None),
    ("post", "/api/clasificar", "Sugiere la fracción arancelaria de una descripción", ClasificarRequest),
    ("post", "/api/extraer", "Extrae datos estructurados de una factura (JSON {texto} o multipart 'archivo' PDF/TXT)", ExtraerRequest),
    ("post", "/api/validar", "Valida una factura estructurada contra un borrador de pedimento", ValidarRequest),
    ("post", "/api/prevalidar", "Flujo completo: extracción, clasificación, validación y registro en auditoría", PrevalidarRequest),
    ("post", "/api/decisiones", "Registra la decisión humana (aceptar/corregir/rechazar) sobre una sugerencia", DecisionRequest),
    ("get", "/api/auditoria", "Lista las prevalidaciones registradas (?limite=50)", None),
    ("get", "/api/auditoria/{pid}", "Detalle de una prevalidación con sus decisiones", None),
    ("get", "/api/metricas", "Métricas de uso y alerta de sesgo de automatización (riesgo R3)", None),
    ("get", "/api/auditoria/integridad", "Verifica la cadena de hashes de la bitácora de auditoría", None),
    ("get", "/api/monitoreo", "Resumen operativo: modelo en servicio, tráfico, deriva e integridad de la auditoría", None),
    ("get", "/metrics", "Métricas en formato Prometheus (scrape)", None),
    ("get", "/api/ejemplos", "Facturas y pedimentos de ejemplo para demostración", None),
    ("get", "/api/roi/escenarios", "ROI, VPN, TIR y recuperación de los tres escenarios de la Fase I", None),
    ("post", "/api/roi", "Recalcula el modelo financiero con supuestos personalizados", roi.Supuestos),
    ("get", "/api/roi/sensibilidad", "Tabla de sensibilidad ROI (tiempo × errores)", None),
]


def construir_openapi() -> dict:
    componentes: dict = {}
    paths: dict = {}
    for metodo, ruta, resumen, modelo in _DOC_RUTAS:
        op: dict = {"summary": resumen, "responses": {
            "200": {"description": "OK"}, "201": {"description": "Creado"},
            "400": {"description": "Solicitud mal formada"}, "404": {"description": "No encontrado"},
            "422": {"description": "Error de validación de datos"}}}
        if modelo is not None:
            esquema = modelo.model_json_schema(ref_template="#/components/schemas/{model}")
            for nombre, d in esquema.pop("$defs", {}).items():
                componentes[nombre] = d
            componentes[modelo.__name__] = esquema
            op["requestBody"] = {"required": True, "content": {"application/json": {
                "schema": {"$ref": f"#/components/schemas/{modelo.__name__}"}}}}
        if "{pid}" in ruta:
            op["parameters"] = [{"name": "pid", "in": "path", "required": True, "schema": {"type": "string"}}]
        paths.setdefault(ruta, {})[metodo] = op
    return {"openapi": "3.1.0",
            "info": {"title": "Pedimento Seguro API", "version": __version__,
                     "description": "Prevalidación de pedimentos asistida por IA. La decisión final es humana."},
            "paths": paths, "components": {"schemas": componentes}}


# ---------------------------------------------------------------- errores
async def _error_validacion(request: Request, exc: ValidationError) -> JSONResponse:
    detalles = [{"campo": ".".join(str(x) for x in e["loc"]), "mensaje": e["msg"]} for e in exc.errors()]
    return JSONResponse({"error": "Datos de entrada no válidos", "detalles": detalles}, status_code=422)


async def _error_http(request: Request, exc: HTTPException) -> JSONResponse:
    return JSONResponse({"error": exc.detail}, status_code=exc.status_code)


async def _error_general(request: Request, exc: Exception) -> JSONResponse:
    rid = getattr(request.state, "request_id", "-")
    log.exception("error_no_controlado request_id=%s", rid)
    return JSONResponse({"error": "Error interno", "request_id": rid}, status_code=500)


# ---------------------------------------------------------------- middleware
class LimiteYBitacora:
    """Rechaza cuerpos demasiado grandes y registra cada solicitud en formato JSON."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = dict(scope.get("headers") or [])
        largo = headers.get(b"content-length")
        if largo and largo.isdigit() and int(largo) > settings.max_body_bytes:
            resp = JSONResponse({"error": "El cuerpo de la solicitud excede el tamaño permitido"}, status_code=413)
            return await resp(scope, receive, send)
        rid = headers.get(b"x-request-id", b"").decode()[:64] or uuid.uuid4().hex[:12]
        scope.setdefault("state", {})["request_id"] = rid
        t0 = time.perf_counter()
        estado = {"code": 500}

        async def _send(msg):
            if msg["type"] == "http.response.start":
                estado["code"] = msg["status"]
                msg.setdefault("headers", []).append((b"x-request-id", rid.encode()))
            await send(msg)

        try:
            await self.app(scope, receive, _send)
        finally:
            seg = time.perf_counter() - t0
            m = getattr(scope.get("app"), "state", None) and getattr(scope["app"].state, "metricas", None)
            if m is not None and scope["path"] != "/metrics":
                m.observar_http(scope["method"], ruta_normalizada(scope["path"]), estado["code"], seg)
            log.info(json.dumps({"request_id": rid, "metodo": scope["method"], "ruta": scope["path"],
                                 "status": estado["code"], "ms": round(seg * 1000, 1)}))


@asynccontextmanager
async def lifespan(app: Starlette):
    app.state.auditoria = Auditoria(settings.db_path)
    app.state.clasificador = ClasificadorLocal(settings.model_path, umbral_confianza=settings.umbral_confianza,
                                               margen_minimo=settings.margen_minimo,
                                               cobertura_minima=settings.cobertura_minima)
    ref = app.state.clasificador.referencia_deriva or {}
    app.state.metricas = Metricas()
    app.state.ventana = VentanaDeriva(int(ref.get("umbrales", {}).get("ventana_max", 2000)))
    app.state.integridad_cache = None
    log.info(json.dumps({"evento": "inicio", "version": __version__, "entorno": settings.app_env,
                         "modelo": app.state.clasificador.identidad()}))
    yield


routes = [
    Route("/api/health", health, methods=["GET"]),
    Route("/api/modelo", modelo_info, methods=["GET"]),
    Route("/api/catalogo", listar_catalogo, methods=["GET"]),
    Route("/api/clasificar", clasificar, methods=["POST"]),
    Route("/api/extraer", extraer, methods=["POST"]),
    Route("/api/validar", validar_endpoint, methods=["POST"]),
    Route("/api/prevalidar", prevalidar, methods=["POST"]),
    Route("/api/decisiones", registrar_decision, methods=["POST"]),
    Route("/api/auditoria", listar_auditoria, methods=["GET"]),
    Route("/api/auditoria/integridad", integridad_auditoria, methods=["GET"]),
    Route("/api/auditoria/{pid}", detalle_auditoria, methods=["GET"]),
    Route("/api/monitoreo", monitoreo, methods=["GET"]),
    Route("/metrics", prometheus, methods=["GET"]),
    Route("/api/metricas", metricas, methods=["GET"]),
    Route("/api/ejemplos", ejemplos, methods=["GET"]),
    Route("/api/roi/escenarios", roi_escenarios, methods=["GET"]),
    Route("/api/roi", roi_calcular, methods=["POST"]),
    Route("/api/roi/sensibilidad", roi_sensibilidad, methods=["GET"]),
    Route("/api/openapi.json", openapi, methods=["GET"]),
    Route("/api/docs", docs, methods=["GET"]),
]

app = Starlette(
    routes=routes,
    middleware=[
        Middleware(LimiteYBitacora),
        Middleware(CORSMiddleware, allow_origins=settings.cors_origins,
                   allow_methods=["GET", "POST", "OPTIONS"], allow_headers=["*"],
                   expose_headers=["x-request-id"]),
    ],
    exception_handlers={ValidationError: _error_validacion, HTTPException: _error_http,
                        Exception: _error_general},
    lifespan=lifespan,
)
