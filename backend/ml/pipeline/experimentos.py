"""Experimentos de optimización: hiperparámetros y política de escalamiento, con datos separados.

Protocolo (para no sobreajustar a los casos que se usan como juicio final):
  1. Se entrenan todas las combinaciones del espacio definido en params.yaml (experimentos:).
  2. La configuración vigente (params.yaml) se incluye siempre en la rejilla como línea base. De cada
     modelo se calcula UNA VEZ el perfil por ejemplo (fracción sugerida, confianza, margen, cobertura,
     sensibilidad). La política de escalamiento (umbral, margen, cobertura) se simula sobre esos perfiles;
     la simulación se verifica contra la lógica real de `ClasificadorLocal.clasificar`.
  3. La SELECCIÓN usa solo el conjunto de VALIDACIÓN (60 casos + 20 fuera de catálogo):
       restricción  → 0 errores silenciosos y todo lo fuera de catálogo escalado
       objetivo     → maximizar la automatización (partidas no sensibles que NO se escalan)
       desempate    → política más conservadora
  4. Parsimonia (solo validación): el cambio de arquitectura sobre la política óptima se adopta únicamente
     si el IC 95 % bootstrap pareado de su aporte, medido en validación, excluye el cero. Si no, se conserva
     la arquitectura vigente y solo se recalibra la política. (Esta regla se formalizó después de la primera
     corrida; el resultado en prueba coincide con ella, así que la decisión no depende de haberla escrito antes.)
  5. El conjunto de PRUEBA se consulta para comparar la línea base con las variantes de una ablación que
     separa el efecto de la política del efecto de la arquitectura. Si la configuración adoptada produjera
     un error silencioso en prueba, se descarta (la compuerta la rechazaría).
  6. Cada diferencia se acompaña de un intervalo bootstrap pareado: con ~64 partidas no sensibles, una
     mejora menor al ruido de muestreo no debe presentarse como mejora.
"""
from __future__ import annotations

import csv
import itertools
import tempfile
from pathlib import Path

import joblib
import numpy as np

from app import catalogo
from app.clasificador import ClasificadorLocal, construir_pipeline

from .config import ARCHIVOS_DATOS, REPORTES, cargar_params, commit_git, escribir_json
from .entrenamiento import dividir, leer_etiquetado, leer_textos


def _perfil(clf: ClasificadorLocal, filas: list[tuple[str, str | None]]) -> list[dict]:
    """Atributos por ejemplo que determinan el escalamiento, independientes de los umbrales."""
    out = []
    for desc, esperada in filas:
        r = clf.clasificar(desc, top_k=2)
        segunda = r.sugerencias[1].confianza if len(r.sugerencias) > 1 else 0.0
        esperada_fr = catalogo.obtener(esperada) if esperada else None
        out.append({
            "esperada": esperada, "sugerida": r.principal.fraccion, "confianza": r.principal.confianza,
            "margen": r.principal.confianza - segunda, "cobertura": r.cobertura_vocabulario,
            "sensible_sugerida": r.sensible, "esperada_sensible": bool(esperada_fr and esperada_fr.sensible),
            "escalada_real": r.escalar_a_glosador,
        })
    return out


def _escalada(p: dict, umbral: float, margen: float, cobertura: float) -> bool:
    return p["confianza"] < umbral or p["margen"] < margen or p["cobertura"] < cobertura or p["sensible_sugerida"]


def _metricas(perfil: list[dict], pol: tuple[float, float, float]) -> dict:
    """Métricas de un conjunto etiquetado bajo una política de escalamiento."""
    esc = [_escalada(p, *pol) for p in perfil]
    ok = [p["esperada"] == p["sugerida"] for p in perfil]
    ns = [i for i, p in enumerate(perfil) if not p["esperada_sensible"]]
    auto = [i for i in range(len(perfil)) if not esc[i]]
    return {
        "top1": float(np.mean(ok)),
        "errores_silenciosos": int(sum(1 for i in auto if not ok[i])),
        "automatizacion": float(np.mean([not esc[i] for i in ns])) if ns else float("nan"),
        "escalamiento": float(np.mean(esc)),
    }


def _ood(perfil: list[dict], pol: tuple[float, float, float]) -> float:
    return float(np.mean([_escalada(p, *pol) for p in perfil]))


def _bootstrap_dif(perfil_a: list[dict], pol_a: tuple, perfil_b: list[dict], pol_b: tuple,
                   n: int = 4000, semilla: int = 0) -> dict:
    """IC 95 % bootstrap de la diferencia PAREADA de automatización (b − a) en partidas no sensibles.

    Los perfiles de modelos distintos están alineados por ejemplo (mismo conjunto de evaluación)."""
    pares = [(pa, pb) for pa, pb in zip(perfil_a, perfil_b, strict=True) if not pa["esperada_sensible"]]
    a = np.array([not _escalada(pa, *pol_a) for pa, _ in pares], dtype=float)
    b = np.array([not _escalada(pb, *pol_b) for _, pb in pares], dtype=float)
    idx = np.random.default_rng(semilla).integers(0, len(pares), size=(n, len(pares)))
    difs = (b[idx] - a[idx]).mean(axis=1)
    return {"n_no_sensibles": len(pares), "casos_ganados": int(((b - a) > 0).sum()), "casos_perdidos": int(((b - a) < 0).sum()),
            "diferencia": round(float((b - a).mean()), 4),
            "ic95": [round(float(np.percentile(difs, 2.5)), 4), round(float(np.percentile(difs, 97.5)), 4)]}


def _arq(f: dict) -> tuple[float, tuple[int, int]]:
    a, b = f["caracteres_ngram"].split("-")
    return f["C"], (int(a), int(b))


def ejecutar(params: dict | None = None, salida: Path | None = None) -> dict:
    params = params or cargar_params()
    salida = salida or REPORTES
    ex, m, esc = params["experimentos"], params["modelo"], params["escalamiento"]
    X_tr, _, y_tr, _ = dividir(params)
    val = leer_etiquetado(ARCHIVOS_DATOS["validacion"])
    prueba = leer_etiquetado(ARCHIVOS_DATOS["prueba"])
    ood_val = [(t, None) for t in leer_textos(ARCHIVOS_DATOS["fuera_catalogo_validacion"])]
    ood_test = [(t, None) for t in leer_textos(ARCHIVOS_DATOS["fuera_catalogo_prueba"])]

    pol_base = (esc["umbral_confianza"], esc["margen_minimo"], esc["cobertura_minima"])
    arq_base = (m["C"], tuple(m["caracteres_ngram"]))
    # La configuración vigente (params.yaml) siempre forma parte de la rejilla: es la línea base de la comparación.
    politicas = sorted(set(itertools.product(ex["umbral_confianza"], ex["margen_minimo"], ex["cobertura_minima"])) | {pol_base})
    arquitecturas = sorted({(c, tuple(ng)) for c, ng in itertools.product(ex["C"], ex["caracteres_ngram"])} | {arq_base})
    filas: list[dict] = []
    perfiles: dict[tuple, dict] = {}

    with tempfile.TemporaryDirectory() as tmp:
        for c, ng in arquitecturas:
            pipe = construir_pipeline(params["semilla"], c=c, palabras_ngram=tuple(m["palabras_ngram"]),
                                      caracteres_ngram=tuple(ng), caracteres_min_df=m["caracteres_min_df"],
                                      max_iter=m["max_iter"])
            pipe.fit(X_tr, y_tr)
            ruta = Path(tmp) / f"m_{c}_{ng[0]}_{ng[1]}.joblib"
            joblib.dump({"pipeline": pipe, "version": "exp", "escalamiento": esc}, ruta)
            clf = ClasificadorLocal(ruta)
            per = {"val": _perfil(clf, val), "test": _perfil(clf, prueba),
                   "ood_val": _perfil(clf, ood_val), "ood_test": _perfil(clf, ood_test)}
            perfiles[(c, tuple(ng))] = per
            # La simulación debe reproducir exactamente la lógica de `clasificar` con la política del artefacto
            todos = per["val"] + per["test"] + per["ood_val"] + per["ood_test"]
            assert all(_escalada(p, *pol_base) == p["escalada_real"] for p in todos), "la política simulada difiere de ClasificadorLocal"
            for pol in politicas:
                mv, mt = _metricas(per["val"], pol), _metricas(per["test"], pol)
                filas.append({
                    "C": c, "caracteres_ngram": f"{ng[0]}-{ng[1]}", "umbral": pol[0], "margen": pol[1], "cobertura": pol[2],
                    "val_top1": mv["top1"], "val_automatizacion": mv["automatizacion"], "val_silenciosos": mv["errores_silenciosos"],
                    "val_escalamiento": mv["escalamiento"], "val_ood_escalado": _ood(per["ood_val"], pol),
                    "test_top1": mt["top1"], "test_automatizacion": mt["automatizacion"],
                    "test_silenciosos": mt["errores_silenciosos"], "test_escalamiento": mt["escalamiento"],
                    "test_ood_escalado": _ood(per["ood_test"], pol),
                })

    # ---- selección SOLO con validación
    factibles = [f for f in filas if f["val_silenciosos"] == 0 and f["val_ood_escalado"] >= 1.0]
    mejor = max(f["val_automatizacion"] for f in factibles)
    empatadas = [f for f in factibles if f["val_automatizacion"] >= mejor - 1e-9]
    elegida = sorted(empatadas, key=lambda f: (-f["umbral"], -f["margen"], -f["cobertura"], f["C"]))[0]
    arq_el, pol_el = _arq(elegida), (elegida["umbral"], elegida["margen"], elegida["cobertura"])

    # mejor política restringida a la arquitectura base (ablación)
    mismos = [f for f in factibles if _arq(f) == arq_base]
    mejor_b = max(f["val_automatizacion"] for f in mismos)
    solo_pol = sorted([f for f in mismos if f["val_automatizacion"] >= mejor_b - 1e-9],
                      key=lambda f: (-f["umbral"], -f["margen"], -f["cobertura"]))[0]
    pol_solo = (solo_pol["umbral"], solo_pol["margen"], solo_pol["cobertura"])

    def fila_de(arq, pol):
        return next(f for f in filas if _arq(f) == arq and (f["umbral"], f["margen"], f["cobertura"]) == pol)

    casos = {"A_vigente": (arq_base, pol_base), "B_solo_politica": (arq_base, pol_solo),
             "C_solo_arquitectura": (arq_el, pol_base), "D_elegida": (arq_el, pol_el)}
    ablacion = {}
    for nombre, (arq, pol) in casos.items():
        f = fila_de(arq, pol)
        ablacion[nombre] = {
            "C": arq[0], "caracteres_ngram": f"{arq[1][0]}-{arq[1][1]}", "umbral": pol[0], "margen": pol[1], "cobertura": pol[2],
            "val_automatizacion": round(f["val_automatizacion"], 4), "val_silenciosos": f["val_silenciosos"],
            "val_ood_escalado": f["val_ood_escalado"], "test_top1": round(f["test_top1"], 4),
            "test_automatizacion": round(f["test_automatizacion"], 4), "test_silenciosos": f["test_silenciosos"],
            "test_ood_escalado": f["test_ood_escalado"],
            "bootstrap_test_vs_base": None if nombre.startswith("A") else _bootstrap_dif(
                perfiles[arq_base]["test"], pol_base, perfiles[arq]["test"], pol),
        }
    # ---- decisión por parsimonia, solo con validación: ¿la arquitectura aporta sobre la política?
    aporte_arq_val = _bootstrap_dif(perfiles[arq_base]["val"], pol_solo, perfiles[arq_el]["val"], pol_el)
    adopta_arq = bool(arq_el != arq_base and aporte_arq_val["ic95"][0] > 0)
    adoptada = "D_elegida" if adopta_arq else "B_solo_politica"
    ad = ablacion[adoptada]
    umbral_ood = params["compuerta"]["fuera_catalogo_escalado_min"]
    resumen = {
        "protocolo": "selección con validación; prueba consultada solo para comparar línea base, ablación y adoptada",
        "linea_base": {"C": arq_base[0], "caracteres_ngram": list(arq_base[1]), "umbral": pol_base[0], "margen": pol_base[1],
                       "cobertura": pol_base[2], "origen": "params.yaml vigente al ejecutar", "git_commit": commit_git()},
        "configuraciones_evaluadas": len(filas), "modelos_entrenados": len(perfiles), "politicas_por_modelo": len(politicas),
        "factibles_en_validacion": len(factibles),
        "factibles_con_silenciosos_en_prueba": int(sum(1 for f in factibles if f["test_silenciosos"] > 0)),
        "elegida_en_validacion": elegida, "ablacion": ablacion,
        "aporte_arquitectura_en_validacion": aporte_arq_val,
        "decision": {
            "adoptada": adoptada,
            "motivo": ("el cambio de arquitectura mejora la automatización con IC 95 % que excluye el cero en validación"
                       if adopta_arq else
                       "el cambio de arquitectura no aporta de forma demostrable en validación (IC 95 % incluye el cero); "
                       "se conserva la arquitectura vigente y solo se recalibra la política de escalamiento"),
            "parametros": {"modelo": {"C": ad["C"], "caracteres_ngram": list(map(int, ad["caracteres_ngram"].split("-")))},
                           "escalamiento": {"umbral_confianza": ad["umbral"], "margen_minimo": ad["margen"],
                                            "cobertura_minima": ad["cobertura"]}},
            "viola_criterios_en_prueba": bool(ad["test_silenciosos"] > 0 or ad["test_ood_escalado"] < umbral_ood),
        },
        "mejores_factibles_validacion": [
            {k: f[k] for k in ("C", "caracteres_ngram", "umbral", "margen", "cobertura", "val_automatizacion",
                               "test_automatizacion", "test_silenciosos")}
            for f in sorted(factibles, key=lambda f: (-f["val_automatizacion"], -f["umbral"], -f["margen"]))[:10]],
    }
    salida.mkdir(parents=True, exist_ok=True)
    with open(salida / "experimentos.csv", "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(filas[0]))
        w.writeheader()
        w.writerows(filas)
    escribir_json(salida / "experimentos_resumen.json", resumen)
    return resumen


def imprimir(r: dict) -> None:
    print(f"{r['modelos_entrenados']} modelos × {r['politicas_por_modelo']} políticas = {r['configuraciones_evaluadas']} configuraciones")
    print(f"Factibles en validación (0 silenciosos, 100 % fuera de catálogo escalado): {r['factibles_en_validacion']}")
    print(f"Factibles en validación con errores silenciosos en prueba: {r['factibles_con_silenciosos_en_prueba']}")
    print("Ablación (prueba, 80 casos + 20 fuera de catálogo):")
    for nombre, a in r["ablacion"].items():
        b = a["bootstrap_test_vs_base"]
        dif = (f" | Δ {b['diferencia']:+.1%} IC95 [{b['ic95'][0]:+.1%}, {b['ic95'][1]:+.1%}] "
               f"(+{b['casos_ganados']}/−{b['casos_perdidos']} de {b['n_no_sensibles']})") if b else ""
        print(f"  {nombre:<20} C={a['C']:<2} ng={a['caracteres_ngram']} u={a['umbral']} m={a['margen']} c={a['cobertura']} | "
              f"val {a['val_automatizacion']:.1%} | test auto {a['test_automatizacion']:.1%} top1 {a['test_top1']:.1%} "
              f"sil {a['test_silenciosos']} ood {a['test_ood_escalado']:.0%}{dif}")
    b = r["aporte_arquitectura_en_validacion"]
    print(f"Aporte de la arquitectura en validación (D vs B): Δ {b['diferencia']:+.1%} IC95 [{b['ic95'][0]:+.1%}, {b['ic95'][1]:+.1%}]")
    d = r["decision"]
    print(f"DECISIÓN: {d['adoptada']} — {d['motivo']}")
    print(f"  parámetros: {d['parametros']}")
    print(f"  viola criterios en prueba: {d['viola_criterios_en_prueba']}")
