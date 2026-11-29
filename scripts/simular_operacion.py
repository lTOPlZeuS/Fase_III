#!/usr/bin/env python3
"""Simulación de operación contra una API en ejecución (solo biblioteca estándar).

Genera tráfico sintético y toma instantáneas de /api/monitoreo para producir evidencia de operación:

  Etapa A · operación normal   facturas con descripciones muestreadas de los casos de referencia, con ruido
                               benigno (mayúsculas, typos, códigos); ~10 % de las fracciones declaradas llevan
                               un error de captura inyectado; tres analistas con comportamientos guionados.
  Etapa B · deriva de contenido  un proveedor nuevo envía productos de otro sector (fuera de catálogo) mezclados
                               con algo de tráfico normal; se mide cuántas observaciones tarda el monitor en
                               pasar de ok a advertencia/alerta.

IMPORTANTE: el tráfico y los analistas son SINTÉTICOS. Sirven para demostrar que los mecanismos de monitoreo,
auditoría y detección funcionan y para medir su sensibilidad, no para estimar métricas de negocio reales.

Uso:  python scripts/simular_operacion.py --api http://localhost:8000 --salida docs/evidencias/fase3/operacion
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import statistics
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
DATOS = RAIZ / "backend" / "ml" / "data"

# Guiones de comportamiento: probabilidad de aceptar sin revisar cuando la sugerencia es incorrecta
ANALISTAS = {
    "ana.revisora": {"peso": 0.40, "acepta_sin_revisar": 0.00},      # revisa todo
    "beto.apresurado": {"peso": 0.35, "acepta_sin_revisar": 1.00},   # acepta todo (riesgo R3)
    "carla.mixta": {"peso": 0.25, "acepta_sin_revisar": 0.10},
}


# ------------------------------------------------------------------ utilidades puras (probadas)
def leer_csv(nombre: str) -> list[dict]:
    with open(DATOS / nombre, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def ruido(texto: str, rng: random.Random, activo: bool = True) -> str:
    """Perturbación benigna que no cambia el significado: mayúsculas, errata, código de referencia."""
    if not activo:
        return texto
    t = texto
    r = rng.random()
    if r < 0.20:
        t = t.upper()
    elif r < 0.35:
        t = t.lower()
    if rng.random() < 0.25:
        palabras = t.split()
        i = rng.randrange(len(palabras))
        w = palabras[i]
        if len(w) > 4:
            j = rng.randrange(1, len(w) - 2)
            palabras[i] = w[:j] + w[j + 1] + w[j] + w[j + 2:]       # intercambia dos letras contiguas
        t = " ".join(palabras)
    if rng.random() < 0.20:
        t = f"{t} REF {rng.randrange(1000, 9999)}"
    return t


def elegir_analista(rng: random.Random) -> str:
    x, acum = rng.random(), 0.0
    for nombre, cfg in ANALISTAS.items():
        acum += cfg["peso"]
        if x < acum:
            return nombre
    return next(reversed(ANALISTAS))


def construir_documentos(casos: list[dict], catalogo: dict[str, dict], rng: random.Random, n_partidas: int,
                         tasa_error: float, serie: int, con_ruido: bool = True) -> tuple[dict, dict, dict[int, dict]]:
    """Factura + pedimento sintéticos. Devuelve (factura, pedimento, verdad por partida)."""
    elegidos = [rng.choice(casos) for _ in range(n_partidas)]
    partidas_f, partidas_p, verdad = [], [], {}
    total = 0.0
    for i, caso in enumerate(elegidos, start=1):
        cant = rng.choice([10, 20, 50, 100, 200, 500])
        precio = round(rng.uniform(0.8, 450.0), 2)
        importe = round(cant * precio, 2)
        total += importe
        real = caso["fraccion"]
        declarada, inyectado = real, False
        if rng.random() < tasa_error:
            declarada = rng.choice([c for c in catalogo if c != real])
            inyectado = True
        fr = catalogo[declarada]
        partidas_f.append({"secuencia": i, "descripcion": ruido(caso["descripcion"], rng, con_ruido), "cantidad": cant,
                           "unidad": "PCS", "precio_unitario": precio, "importe": importe})
        partidas_p.append({"secuencia": i, "fraccion": declarada, "nico": fr["nico"], "descripcion": fr["descripcion"][:60],
                           "cantidad": cant, "umt": fr["umt"], "valor_usd": importe, "permisos": list(fr["rrna"])})
        verdad[i] = {"real": real, "declarada": declarada, "error_inyectado": inyectado}
    factura = {"numero_factura": f"SIM-{serie:04d}", "fecha": "2026-11-20", "proveedor": "Proveedor Simulado Ltd.",
               "comprador": "Importadora Demo S.A. de C.V.", "pais_origen": "CN", "incoterm": "FOB", "moneda": "USD",
               "peso_bruto_kg": 100.0, "peso_neto_kg": 90.0, "total": round(total, 2), "partidas": partidas_f}
    pedimento = {"numero": f"26 47 3456 {serie:07d}", "clave": "A1", "incoterm": "FOB", "pais_origen": "CN", "moneda": "USD",
                 "tipo_cambio": 18.25, "peso_bruto_kg": 100.0, "partidas": partidas_p}
    return factura, pedimento, verdad


def decidir(analista: str, sugerida: str, real: str, rng: random.Random) -> tuple[str, str]:
    """Decisión guionada: (decision, valor_final)."""
    if sugerida == real:
        return "aceptar", sugerida
    if rng.random() < ANALISTAS[analista]["acepta_sin_revisar"]:
        return "aceptar", sugerida               # acepta una sugerencia incorrecta (sesgo de automatización)
    return "corregir", real


# ------------------------------------------------------------------ cliente HTTP
class Cliente:
    def __init__(self, base: str):
        self.base = base.rstrip("/")
        self.latencias_ms: list[float] = []

    def _pedir(self, metodo: str, ruta: str, cuerpo: dict | None = None, medir: bool = True):
        datos = json.dumps(cuerpo).encode() if cuerpo is not None else None
        req = urllib.request.Request(self.base + ruta, data=datos, method=metodo, headers={"Content-Type": "application/json"})
        t0 = time.perf_counter()
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                bruto = r.read()
                if medir:
                    self.latencias_ms.append((time.perf_counter() - t0) * 1000)
                return r.status, bruto
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def json(self, metodo: str, ruta: str, cuerpo: dict | None = None):
        st, bruto = self._pedir(metodo, ruta, cuerpo)
        if st >= 400:
            raise RuntimeError(f"{metodo} {ruta} → {st}: {bruto[:200]!r}")
        return json.loads(bruto)

    def texto(self, ruta: str) -> str:
        return self._pedir("GET", ruta, medir=False)[1].decode()


def p95(valores: list[float]) -> float:
    return statistics.quantiles(valores, n=20)[18] if len(valores) >= 20 else max(valores, default=0.0)


def instantanea(c: Cliente) -> dict:
    m = c.json("GET", "/api/monitoreo")
    d = m["deriva"]
    return {"observaciones": d["observaciones"], "estado": d["estado"], "psi_confianza": d.get("psi_confianza"),
            "psi_cobertura": d.get("psi_cobertura"), "p_valor_clases": d.get("p_valor_clases"),
            "p_valor_escalamiento": d.get("p_valor_escalamiento"), "senales": d.get("senales", [])}


# ------------------------------------------------------------------ etapas
def etapa_a(c: Cliente, rng: random.Random, n_prev: int, n_partidas: int, tasa_error: float, con_ruido: bool) -> dict:
    casos = leer_csv("casos_validacion.csv") + leer_csv("casos_reales.csv")
    catalogo = {x["codigo"]: x for x in c.json("GET", "/api/catalogo")["fracciones"]}
    inyectados = detectados = partidas = sugerencias_ok = escaladas = 0
    decisiones = {"aceptar": 0, "corregir": 0, "rechazar": 0}
    silenciosos_aceptados = 0               # sugerencia incorrecta aceptada por el analista
    for serie in range(1, n_prev + 1):
        factura, pedimento, verdad = construir_documentos(casos, catalogo, rng, n_partidas, tasa_error, serie, con_ruido)
        r = c.json("POST", "/api/prevalidar", {"factura": factura, "pedimento": pedimento})
        hallazgos_r14 = {h["partida"] for h in r["hallazgos"] if h["regla"] == "R14"}
        analista = elegir_analista(rng)
        for cl in r["clasificaciones"]:
            sec = cl["secuencia"]
            v = verdad[sec]
            partidas += 1
            sugerencias_ok += cl["fraccion_sugerida"] == v["real"]
            escaladas += bool(cl["escalar_a_glosador"])
            if v["error_inyectado"]:
                inyectados += 1
                detectados += sec in hallazgos_r14
            decision, final = decidir(analista, cl["fraccion_sugerida"], v["real"], rng)
            decisiones[decision] += 1
            silenciosos_aceptados += decision == "aceptar" and final != v["real"]
            c.json("POST", "/api/decisiones", {"prevalidacion_id": r["prevalidacion_id"], "partida": sec, "campo": "fraccion",
                                               "valor_sugerido": cl["fraccion_sugerida"], "decision": decision, "valor_final": final,
                                               "usuario": analista, "comentario": None})
    return {"prevalidaciones": n_prev, "partidas": partidas, "exactitud_sugerencia": round(sugerencias_ok / partidas, 4),
            "tasa_escalamiento": round(escaladas / partidas, 4), "errores_captura_inyectados": inyectados,
            "errores_captura_detectados_R14": detectados,
            "sensibilidad_deteccion": round(detectados / inyectados, 4) if inyectados else None,
            "decisiones": decisiones, "sugerencias_incorrectas_aceptadas": silenciosos_aceptados}


def etapa_b(c: Cliente, rng: random.Random, n_desviadas: int, paso: int, fraccion_normal: float, con_ruido: bool) -> dict:
    ood = [x["descripcion"] for x in leer_csv("fuera_de_catalogo.csv") + leer_csv("fuera_de_catalogo_validacion.csv")]
    normales = [x["descripcion"] for x in leer_csv("casos_validacion.csv") + leer_csv("casos_reales.csv")]
    serie, enviadas, escaladas_desv = [], 0, 0
    while enviadas < n_desviadas:
        for _ in range(paso):
            usa_normal = rng.random() < fraccion_normal
            texto = ruido(rng.choice(normales if usa_normal else ood), rng, con_ruido)
            r = c.json("POST", "/api/clasificar", {"descripcion": texto, "top_k": 3})
            if not usa_normal:
                enviadas += 1
                escaladas_desv += bool(r["escalar_a_glosador"])
        s = instantanea(c)
        s["observaciones_desviadas_acumuladas"] = enviadas
        serie.append(s)
    return {"desviadas_enviadas": enviadas, "desviadas_escaladas": escaladas_desv,
            "fraccion_desviadas_escaladas": round(escaladas_desv / enviadas, 4), "serie_deteccion": serie}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--api", default="http://localhost:8000")
    ap.add_argument("--salida", type=Path, default=RAIZ / "docs" / "evidencias" / "fase3" / "operacion")
    ap.add_argument("--semilla", type=int, default=7)
    ap.add_argument("--prevalidaciones", type=int, default=100)
    ap.add_argument("--permitir-trafico-previo", action="store_true",
                    help="no abortar si el servidor ya tiene observaciones (la evidencia deja de ser un escenario aislado)")
    ap.add_argument("--sin-ruido", action="store_true", help="descripciones tal como están en los casos de referencia")
    ap.add_argument("--partidas", type=int, default=4)
    ap.add_argument("--tasa-error", type=float, default=0.10)
    ap.add_argument("--desviadas", type=int, default=160)
    ap.add_argument("--paso", type=int, default=20)
    ap.add_argument("--fraccion-normal-en-deriva", type=float, default=0.20)
    a = ap.parse_args()

    rng, c = random.Random(a.semilla), Cliente(a.api)
    args = {k: (str(v) if isinstance(v, Path) else v) for k, v in vars(a).items()}
    salida = {"tipo": "simulación sintética", "ruido_superficial": not a.sin_ruido, "parametros": args,
              "modelo": c.json("GET", "/api/health").get("modelo"), "inicio": instantanea(c)}
    if salida["inicio"]["observaciones"] > 0 and not a.permitir_trafico_previo:
        print(f"ERROR: el servidor ya tiene {salida['inicio']['observaciones']} observaciones; el escenario no estaría aislado. "
              "Use una API nueva (scripts/simulacion_completa.sh) o --permitir-trafico-previo.", file=sys.stderr)
        return 2
    print(f"Etapa A · operación normal ({a.prevalidaciones} prevalidaciones × {a.partidas} partidas)…")
    salida["etapa_a"] = etapa_a(c, rng, a.prevalidaciones, a.partidas, a.tasa_error, not a.sin_ruido)
    salida["tras_a"] = instantanea(c)
    print(f"  deriva tras A: {salida['tras_a']['estado']} ({salida['tras_a']['observaciones']} observaciones)")
    print(f"Etapa B · deriva de contenido ({a.desviadas} observaciones desviadas)…")
    salida["etapa_b"] = etapa_b(c, rng, a.desviadas, a.paso, a.fraccion_normal_en_deriva, not a.sin_ruido)
    salida["tras_b"] = instantanea(c)
    print(f"  deriva tras B: {salida['tras_b']['estado']}")
    # Primera señal RELATIVA a la línea base: si el nivel ya estaba presente antes de la deriva (p. ej. por ruido
    # superficial), no se atribuye a la deriva.
    base, orden = salida["tras_a"]["estado"], {"ok": 0, "advertencia": 1, "alerta": 2}
    primero: dict = {"estado_antes_de_la_deriva": base}
    for nivel in ("advertencia", "alerta"):
        if orden.get(base, 0) >= orden[nivel]:
            primero[nivel] = None                                   # ya estaba presente antes
            continue
        primero[nivel] = next((s["observaciones_desviadas_acumuladas"] for s in salida["etapa_b"]["serie_deteccion"]
                               if orden.get(s["estado"], 0) >= orden[nivel]), None)
    salida["etapa_b"]["desviadas_hasta_primera_senal"] = primero
    salida["cliente"] = {"solicitudes": len(c.latencias_ms), "latencia_p50_ms": round(statistics.median(c.latencias_ms), 1),
                         "latencia_p95_ms": round(p95(c.latencias_ms), 1)}
    salida["metricas_uso"] = c.json("GET", "/api/metricas")
    salida["integridad_auditoria"] = c.json("GET", "/api/auditoria/integridad")
    salida["monitoreo_final"] = c.json("GET", "/api/monitoreo")

    a.salida.mkdir(parents=True, exist_ok=True)
    (a.salida / "simulacion.json").write_text(json.dumps(salida, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (a.salida / "metrics.prom").write_text(c.texto("/metrics"), encoding="utf-8")
    ea, eb = salida["etapa_a"], salida["etapa_b"]
    print(f"\nA: exactitud {ea['exactitud_sugerencia']:.1%} · escalamiento {ea['tasa_escalamiento']:.1%} · errores de captura detectados "
          f"{ea['errores_captura_detectados_R14']}/{ea['errores_captura_inyectados']}")
    print(f"B: desviadas escaladas {eb['fraccion_desviadas_escaladas']:.1%} · primera señal {eb['desviadas_hasta_primera_senal']}")
    print(f"Integridad de la auditoría: {salida['integridad_auditoria']['integra']} ({salida['integridad_auditoria']['eventos']} eventos)")
    print(f"Guardado en {a.salida}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
