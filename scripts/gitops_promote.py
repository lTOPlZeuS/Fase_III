#!/usr/bin/env python3
"""Escribe el estado deseado de un entorno en Git (GitOps): etiquetas de imagen y versión del modelo.

  python scripts/gitops_promote.py staging    --tag sha-1a2b3c4 --modelo 2026.11.29-72689e8e
  python scripts/gitops_promote.py production --tag sha-1a2b3c4 --modelo 2026.11.29-72689e8e

Reglas (se hacen cumplir aquí, no por convención):
  · La etiqueta debe tener la forma sha-<hex de 7 a 40 caracteres>: nunca `latest` ni etiquetas mutables.
  · A producción solo pasa lo que YA está en staging: misma etiqueta de imagen y misma versión de modelo.
  · Solo se modifican las líneas `newTag` de las dos imágenes y la anotación del modelo; el resto del archivo no se toca.
  · Es idempotente: repetir la promoción no cambia nada.
Revertir es `git revert` del commit de promoción: Argo CD sincroniza el estado anterior.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
IMAGENES = {"api": "ghcr.io/ltoplzeus/pedimento-seguro-api", "web": "ghcr.io/ltoplzeus/pedimento-seguro-web"}
ANOTACION = "pedimento-seguro/modelo"
_TAG = re.compile(r"^sha-[0-9a-f]{7,40}$")
_MODELO = re.compile(r"^\d{4}\.\d{2}\.\d{2}-[0-9a-f]{8}$")


class ErrorPromocion(Exception):
    """Violación de una regla de promoción (código de salida 2)."""


def ruta_overlay(entorno: str, raiz: Path = RAIZ) -> Path:
    if entorno not in ("staging", "production"):
        raise ErrorPromocion(f"Entorno inválido '{entorno}'")
    return raiz / "deploy" / "k8s" / "overlays" / entorno / "kustomization.yaml"


def leer_estado(texto: str) -> dict:
    """Etiquetas de imagen y modelo declarados en un kustomization.yaml."""
    estado: dict = {"api": None, "web": None, "modelo": None}
    lineas = texto.splitlines()
    for i, ln in enumerate(lineas):
        for clave, imagen in IMAGENES.items():
            if re.fullmatch(rf"\s*-\s*name:\s*{re.escape(imagen)}\s*", ln):
                m = re.fullmatch(r"\s*newTag:\s*(\S+)\s*", lineas[i + 1]) if i + 1 < len(lineas) else None
                estado[clave] = m.group(1) if m else None
        m = re.fullmatch(rf'\s*{re.escape(ANOTACION)}:\s*"?([^"\s]+)"?\s*', ln)
        if m:
            estado["modelo"] = m.group(1)
    return estado


def aplicar(texto: str, tag: str, modelo: str | None) -> str:
    lineas = texto.splitlines()
    for i, ln in enumerate(lineas):
        for imagen in IMAGENES.values():
            if re.fullmatch(rf"\s*-\s*name:\s*{re.escape(imagen)}\s*", ln):
                if i + 1 >= len(lineas) or not re.fullmatch(r"\s*newTag:\s*\S+\s*", lineas[i + 1]):
                    raise ErrorPromocion(f"Falta la línea newTag justo después de la imagen {imagen}")
                sangria = re.match(r"\s*", lineas[i + 1]).group(0)
                lineas[i + 1] = f"{sangria}newTag: {tag}"
        if modelo is not None and re.fullmatch(rf'\s*{re.escape(ANOTACION)}:.*', ln):
            sangria = re.match(r"\s*", ln).group(0)
            lineas[i] = f'{sangria}{ANOTACION}: "{modelo}"'
    return "\n".join(lineas) + ("\n" if texto.endswith("\n") else "")


def promover(entorno: str, tag: str, modelo: str | None = None, raiz: Path = RAIZ, simular: bool = False) -> dict:
    if not _TAG.match(tag):
        raise ErrorPromocion(f"Etiqueta inválida '{tag}': debe ser sha-<hex 7-40>; no se aceptan etiquetas mutables como latest")
    if modelo is not None and not _MODELO.match(modelo):
        raise ErrorPromocion(f"Versión de modelo inválida '{modelo}' (esperado AAAA.MM.DD-xxxxxxxx)")
    ruta = ruta_overlay(entorno, raiz)
    antes = ruta.read_text(encoding="utf-8")
    previo = leer_estado(antes)
    if None in (previo["api"], previo["web"]):
        raise ErrorPromocion(f"{ruta} no declara las dos imágenes con newTag")

    if entorno == "production":
        en_staging = leer_estado(ruta_overlay("staging", raiz).read_text(encoding="utf-8"))
        if en_staging["api"] != tag or en_staging["web"] != tag:
            raise ErrorPromocion(f"La etiqueta {tag} no está desplegada en staging (api={en_staging['api']}, web={en_staging['web']}): "
                                 "a producción solo se promueve lo que ya pasó por staging")
        if modelo is not None and en_staging["modelo"] != modelo:
            raise ErrorPromocion(f"El modelo {modelo} no coincide con el de staging ({en_staging['modelo']})")

    despues = aplicar(antes, tag, modelo)
    nuevo = leer_estado(despues)
    cambio = despues != antes
    if cambio and not simular:
        ruta.write_text(despues, encoding="utf-8")
    return {"entorno": entorno, "archivo": str(ruta.relative_to(raiz)), "antes": previo, "despues": nuevo, "cambio": cambio,
            "simulado": simular}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("entorno", choices=["staging", "production"])
    ap.add_argument("--tag", required=True)
    ap.add_argument("--modelo")
    ap.add_argument("--raiz", type=Path, default=RAIZ)
    ap.add_argument("--simular", action="store_true", help="muestra el cambio sin escribirlo")
    a = ap.parse_args(argv)
    try:
        r = promover(a.entorno, a.tag, a.modelo, a.raiz, a.simular)
    except ErrorPromocion as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    print(json.dumps(r, ensure_ascii=False, indent=2))
    print("Sin cambios (ya estaba en ese estado)." if not r["cambio"] else
          ("Cambio simulado, no escrito." if a.simular else f"Escrito en {r['archivo']}."))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
