"""Etapa 5 · Registro de modelos versionado en Git (GitOps para modelos).

`ml/registro/registro.json` es la fuente de verdad de QUÉ modelo está en cada etapa. Registrar,
promover o revertir son cambios de ese archivo, y por tanto pasan por pull request, revisión y
bitácora de Git. El binario no se versiona: se reconstruye de forma determinista a partir de
(código, datos, parámetros); el registro guarda las huellas para comprobarlo.

Ciclo de vida:  candidato → staging → produccion → archivado  (revertir regresa al anterior).
"""
from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import joblib

from .config import REGISTRO, sha256_archivo

ESQUEMA = 1
ETAPAS = ("staging", "produccion")


class ErrorRegistro(Exception):
    """Operación no permitida por el ciclo de vida del modelo."""


def _ahora() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def cargar(ruta: Path | None = None) -> dict:
    ruta = Path(ruta or REGISTRO)
    if not ruta.exists():
        return {"esquema": ESQUEMA, "staging": None, "produccion": None, "versiones": {}}
    return json.loads(ruta.read_text(encoding="utf-8"))


def guardar(registro: dict, ruta: Path | None = None) -> None:
    ruta = Path(ruta or REGISTRO)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(json.dumps(registro, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def version_registrada(huella: str, ruta_registro: Path | None = None) -> str | None:
    """Versión ya registrada con la misma huella de entradas (datos + parámetros + política + entorno).

    El nombre de una versión lleva la fecha en que se entrenó. Sin esta búsqueda, el mismo modelo reconstruido otro
    día recibiría otro nombre: la verificación de reproducibilidad se omitiría por «versión no registrada», el
    reentrenamiento semanal propondría cada vez un candidato duplicado y la prueba de humo del CD compararía contra
    un nombre que no es el del registro. Si varias versiones comparten huella, se prefiere la de producción."""
    reg = cargar(ruta_registro)
    coincidencias = [v for v, e in reg["versiones"].items() if e.get("huella") == huella]
    if not coincidencias:
        return None
    return reg["produccion"] if reg.get("produccion") in coincidencias else coincidencias[-1]


def entrada_produccion(registro: dict) -> dict | None:
    v = registro.get("produccion")
    return {"version": v, **registro["versiones"][v]} if v else None


def _compactas(m: dict) -> dict:
    claves = ("ejemplos", "exactitud_top1", "exactitud_top3", "tasa_escalamiento", "precision_no_escaladas",
              "errores_silenciosos", "automatizacion_no_sensibles", "escalamiento_sensibles")
    return {
        "validacion": {k: m["validacion"].get(k) for k in claves},
        "casos_reales": {k: m["casos_reales"].get(k) for k in claves},
        "fuera_de_catalogo": m["fuera_de_catalogo"]["tasa_escalamiento"],
        "fuera_de_catalogo_validacion": m["fuera_de_catalogo_validacion"]["tasa_escalamiento"],
        "prueba_sintetica": m["prueba_sintetica"]["exactitud"],
        "latencia_p95_ms": m["latencia_ms"]["p95"],
        "tamano_modelo_mb": m["tamano_modelo_mb"],
        "politica_escalamiento": m["politica_escalamiento"],
    }


def registrar(ruta_modelo: Path, metricas: dict, compuerta: dict, ruta_registro: Path | None = None) -> tuple[str, bool]:
    """Registra el modelo como candidato. Exige compuerta aprobada. Idempotente por versión."""
    if not compuerta.get("aprobada"):
        raise ErrorRegistro("La compuerta de calidad no está aprobada: el modelo no puede registrarse")
    art = joblib.load(ruta_modelo)
    version, linaje = art["version"], art["linaje"]
    reg = cargar(ruta_registro)
    if version in reg["versiones"]:
        return version, False
    reg["versiones"][version] = {
        "estado": "candidato",
        "registrado_en": _ahora(),
        "huella": linaje["huella"],
        "pesos_sha256": linaje["pesos_sha256"],
        "artefacto_sha256": sha256_archivo(ruta_modelo),
        "git_commit": linaje["git_commit"],
        "git_arbol_limpio": linaje.get("git_arbol_limpio"),
        "datos_sha256": linaje["datos_sha256"],
        "params_sha256": linaje["params_sha256"],
        "entorno": linaje["entorno"],
        "metricas": _compactas(metricas),
        "compuerta": {"aprobada": True, "criterios": len(compuerta["verificaciones"]),
                      "contra_produccion": compuerta.get("contra_produccion")},
        "historial": [{"fecha": _ahora(), "evento": "registrado como candidato"}],
    }
    guardar(reg, ruta_registro)
    return version, True


def promover(version: str, destino: str, ruta_registro: Path | None = None) -> dict:
    """candidato → staging → produccion. El modelo reemplazado queda archivado y enlazado para revertir."""
    if destino not in ETAPAS:
        raise ErrorRegistro(f"Destino inválido '{destino}'; use {ETAPAS}")
    reg = cargar(ruta_registro)
    if version not in reg["versiones"]:
        raise ErrorRegistro(f"La versión {version} no existe en el registro")
    e = reg["versiones"][version]
    if e["estado"] == destino and reg.get(destino) == version:
        return reg                       # idempotente: reintentar un job de CD no debe fallar ni duplicar el historial
    requerido = "candidato" if destino == "staging" else "staging"
    if e["estado"] != requerido:
        raise ErrorRegistro(f"Para promover a {destino} la versión debe estar en '{requerido}' (está en '{e['estado']}')")
    if not e["compuerta"]["aprobada"]:
        raise ErrorRegistro("La versión no tiene la compuerta de calidad aprobada")
    anterior = reg.get(destino)
    reemplazado = None
    if anterior and anterior != version and reg["versiones"][anterior]["estado"] == destino:
        # Solo se archiva a quien sigue ocupando ESTA etapa: una versión que ya avanzó (p. ej. a producción)
        # y dejó un apuntador de staging obsoleto no se toca.
        reemplazado = anterior
        reg["versiones"][anterior]["estado"] = "archivado"
        reg["versiones"][anterior]["historial"].append({"fecha": _ahora(), "evento": f"reemplazado por {version} en {destino}"})
    e["estado"] = destino
    e["reemplaza"] = reemplazado
    e["historial"].append({"fecha": _ahora(), "evento": f"promovido a {destino}"})
    reg[destino] = version
    if destino == "produccion" and reg.get("staging") == version:
        reg["staging"] = None            # la etapa de staging queda libre: la versión ya avanzó
    guardar(reg, ruta_registro)
    return reg


def revertir(ruta_registro: Path | None = None) -> dict:
    """Regresa producción a la versión que reemplazó la actual (rollback inmediato)."""
    reg = cargar(ruta_registro)
    actual = reg.get("produccion")
    if not actual:
        raise ErrorRegistro("No hay versión en producción")
    previa = reg["versiones"][actual].get("reemplaza")
    if not previa:
        raise ErrorRegistro("La versión en producción no reemplazó a ninguna otra: no hay a qué revertir")
    reg["versiones"][actual]["estado"] = "archivado"
    reg["versiones"][actual]["historial"].append({"fecha": _ahora(), "evento": f"revertido; producción vuelve a {previa}"})
    reg["versiones"][previa]["estado"] = "produccion"
    reg["versiones"][previa]["historial"].append({"fecha": _ahora(), "evento": f"restaurado a producción desde {actual}"})
    reg["produccion"] = previa
    guardar(reg, ruta_registro)
    return reg


def verificar(version: str, ruta_modelo: Path, metricas: dict, ruta_registro: Path | None = None,
              tolerancia: float = 1e-6) -> dict:
    """Comprueba que un modelo reconstruido coincide con el registrado (reproducibilidad).

    Entre entornos distintos la huella de pesos puede variar por redondeo numérico; por eso el
    veredicto se basa en la huella de entradas y en las métricas, y los pesos se informan aparte."""
    reg = cargar(ruta_registro)
    if version not in reg["versiones"]:
        raise ErrorRegistro(f"La versión {version} no existe en el registro")
    e = reg["versiones"][version]
    linaje = joblib.load(ruta_modelo)["linaje"]
    comp = _compactas(metricas)
    checks = [
        {"verificacion": "Misma huella de entradas (datos + parámetros + política)", "ok": linaje["huella"] == e["huella"]},
        {"verificacion": "Mismas métricas de prueba (|Δ| ≤ tolerancia)",
         "ok": all(abs((comp["casos_reales"][k] or 0) - (e["metricas"]["casos_reales"][k] or 0)) <= tolerancia
                   for k in ("exactitud_top1", "exactitud_top3", "tasa_escalamiento"))},
    ]
    return {"version": version, "reproducible": all(c["ok"] for c in checks), "verificaciones": checks,
            "pesos_identicos": linaje["pesos_sha256"] == e["pesos_sha256"]}


def resumen(ruta_registro: Path | None = None) -> str:
    reg = cargar(ruta_registro)
    lineas = [f"Producción: {reg.get('produccion') or '—'} · Staging: {reg.get('staging') or '—'} · "
              f"{len(reg['versiones'])} versión(es)"]
    for v, e in reg["versiones"].items():
        m = e["metricas"]["casos_reales"]
        lineas.append(f"  {v:<22} {e['estado']:<11} top-1 {m['exactitud_top1']:.1%} · silenciosos {m['errores_silenciosos']} "
                      f"· commit {e['git_commit'][:7]}{'' if e.get('git_arbol_limpio', True) else ' (ÁRBOL SUCIO)'}")
    return "\n".join(lineas)
