"""Etapa 1 · Validación de datos (pruebas automatizadas sobre los datos, no solo sobre el código).

Verifica esquema, calidad de etiquetas, balance, duplicados y, sobre todo, ausencia de FUGA de datos
(que una descripción de validación o prueba aparezca en el entrenamiento inflaría las métricas).
Cada verificación tiene severidad: un `error` detiene el pipeline; una `advertencia` se reporta.
"""
from __future__ import annotations

import csv
from collections import Counter, defaultdict
from pathlib import Path

from app import catalogo
from app.clasificador import normalizar

from .config import ARCHIVOS_DATOS, REPORTES, cargar_params, escribir_json, huellas_datos

COLUMNAS = {
    "entrenamiento": ["descripcion", "fraccion"], "validacion": ["descripcion", "fraccion"],
    "prueba": ["descripcion", "fraccion"], "fuera_catalogo_validacion": ["descripcion"],
    "fuera_catalogo_prueba": ["descripcion"],
}


def _leer(ruta: Path) -> tuple[list[str], list[dict]]:
    with open(ruta, encoding="utf-8", newline="") as f:
        lector = csv.DictReader(f)
        return list(lector.fieldnames or []), list(lector)


def _v(res: list[dict], id_: str, nombre: str, ok: bool, detalle: str, severidad: str = "error") -> None:
    res.append({"id": id_, "verificacion": nombre, "ok": bool(ok), "severidad": severidad, "detalle": detalle})


def validar_datos(params: dict | None = None, archivos: dict[str, Path] | None = None) -> dict:
    p = (params or cargar_params())["datos"]
    archivos = archivos or ARCHIVOS_DATOS
    res: list[dict] = []
    conjuntos: dict[str, list[dict]] = {}

    # D01 · Existencia y esquema
    for nombre, ruta in archivos.items():
        if not Path(ruta).exists():
            _v(res, "D01", f"Existe {nombre}", False, f"No se encontró {ruta}")
            continue
        cols, filas = _leer(Path(ruta))
        ok = cols == COLUMNAS[nombre]
        _v(res, "D01", f"Esquema de {nombre}", ok, f"columnas {cols}" + ("" if ok else f", se esperaba {COLUMNAS[nombre]}"))
        conjuntos[nombre] = filas
    if any(not r["ok"] and r["severidad"] == "error" for r in res):
        return _cerrar(res, conjuntos)

    # D02 · Descripciones no vacías y con longitud razonable
    malas = [(n, f["descripcion"][:40]) for n, filas in conjuntos.items() for f in filas
             if not (p["largo_min"] <= len(f["descripcion"].strip()) <= p["largo_max"])]
    _v(res, "D02", "Longitud de descripciones", not malas,
       f"{sum(len(f) for f in conjuntos.values())} descripciones revisadas; fuera de rango: {len(malas)} {malas[:3]}")

    # D03 · Etiquetas dentro del catálogo
    invalidas = sorted({f["fraccion"] for n in ("entrenamiento", "validacion", "prueba") for f in conjuntos[n]
                        if catalogo.obtener(f["fraccion"]) is None})
    _v(res, "D03", "Etiquetas en el catálogo", not invalidas, f"fracciones no catalogadas: {invalidas or 'ninguna'}")

    # D04 · Cobertura de clases
    clases = set(catalogo.CATALOGO)
    cuentas_tr = Counter(f["fraccion"] for f in conjuntos["entrenamiento"])
    faltan = {n: sorted(clases - {f["fraccion"] for f in conjuntos[n]}) for n in ("entrenamiento", "validacion", "prueba")}
    _v(res, "D04", "Todas las clases presentes en entrenamiento, validación y prueba",
       not any(faltan.values()), f"clases faltantes: { {k: v for k, v in faltan.items() if v} or 'ninguna'}")
    pocas = {c: n for c, n in cuentas_tr.items() if n < p["ejemplos_min_por_clase"]}
    _v(res, "D04b", "Ejemplos mínimos por clase en entrenamiento", not pocas,
       f"mínimo {min(cuentas_tr.values())} por clase (exigido {p['ejemplos_min_por_clase']}); clases con pocos: {pocas or 'ninguna'}")

    # D05 · Balance de clases
    balance = min(cuentas_tr.values()) / max(cuentas_tr.values())
    _v(res, "D05", "Balance de clases en entrenamiento", balance >= p["balance_minimo"],
       f"min/max = {balance:.2f} (exigido ≥ {p['balance_minimo']})")

    # D06 · Etiquetas contradictorias y duplicados en entrenamiento
    por_texto: dict[str, set[str]] = defaultdict(set)
    for f in conjuntos["entrenamiento"]:
        por_texto[normalizar(f["descripcion"])].add(f["fraccion"])
    contradict = [t for t, v in por_texto.items() if len(v) > 1]
    _v(res, "D06", "Sin etiquetas contradictorias en entrenamiento", not contradict,
       f"descripciones con más de una fracción: {len(contradict)} {contradict[:3]}")
    dup = len(conjuntos["entrenamiento"]) - len(por_texto)
    prop_dup = dup / len(conjuntos["entrenamiento"])
    _v(res, "D06b", "Duplicados exactos en entrenamiento", prop_dup <= p["duplicados_max"],
       f"{dup} duplicados ({prop_dup:.1%}; máximo {p['duplicados_max']:.0%}). Inflan la prueba sintética, "
       "por eso las decisiones se toman con los casos redactados a mano", severidad="advertencia")

    # D07 · Sin fuga de datos hacia el entrenamiento
    textos_tr = set(por_texto)
    for nombre in ("validacion", "prueba", "fuera_catalogo_validacion", "fuera_catalogo_prueba"):
        fuga = [f["descripcion"] for f in conjuntos[nombre] if normalizar(f["descripcion"]) in textos_tr]
        _v(res, "D07", f"Sin fuga: {nombre} no aparece en entrenamiento", not fuga,
           f"coincidencias exactas (normalizadas): {len(fuga)} {fuga[:3]}")

    # D08 · Los conjuntos de evaluación son disjuntos entre sí
    nombres = ["validacion", "prueba", "fuera_catalogo_validacion", "fuera_catalogo_prueba"]
    textos = {n: {normalizar(f["descripcion"]) for f in conjuntos[n]} for n in nombres}
    solapes = {f"{a}∩{b}": len(textos[a] & textos[b]) for i, a in enumerate(nombres) for b in nombres[i + 1:]
               if textos[a] & textos[b]}
    _v(res, "D08", "Conjuntos de evaluación disjuntos entre sí", not solapes, f"solapes: {solapes or 'ninguno'}")

    # D09 · Tamaños mínimos de los conjuntos de evaluación
    tam = {n: len(conjuntos[n]) for n in conjuntos}
    _v(res, "D09", "Tamaño de los conjuntos", tam["validacion"] >= 3 * len(clases) and tam["prueba"] >= 3 * len(clases),
       f"tamaños: {tam}")
    return _cerrar(res, conjuntos)


def _cerrar(res: list[dict], conjuntos: dict[str, list[dict]]) -> dict:
    errores = [r for r in res if not r["ok"] and r["severidad"] == "error"]
    return {
        "aprobada": not errores,
        "errores": len(errores),
        "advertencias": sum(1 for r in res if not r["ok"] and r["severidad"] == "advertencia"),
        "tamanos": {n: len(f) for n, f in conjuntos.items()},
        "huellas_sha256": huellas_datos(),
        "verificaciones": res,
    }


def ejecutar() -> int:
    informe = validar_datos()
    escribir_json(REPORTES / "datos.json", informe)
    for r in informe["verificaciones"]:
        marca = "PASA " if r["ok"] else ("AVISO" if r["severidad"] == "advertencia" else "FALLA")
        print(f"  {marca} {r['id']:<4} {r['verificacion']} — {r['detalle']}")
    print(f"Validación de datos: {'APROBADA' if informe['aprobada'] else 'RECHAZADA'} "
          f"({informe['errores']} errores, {informe['advertencias']} advertencias)")
    return 0 if informe["aprobada"] else 1
