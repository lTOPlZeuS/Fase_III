"""CLI del pipeline:  python -m ml.pipeline <comando>   (ejecutar desde backend/)

  datos                      valida los datos (esquema, etiquetas, balance, fuga)
  entrenar                   entrena y guarda el artefacto con su linaje
  evaluar                    evalúa en validación, prueba y fuera de catálogo
  compuerta [--contra-produccion]   aplica los criterios de calidad (código de salida 1 si falla)
  registrar                  registra el modelo aprobado como candidato en ml/registro/registro.json
  promover VERSION --a staging|produccion
  revertir                   regresa producción a la versión anterior
  verificar [VERSION]        comprueba que el modelo reconstruido coincide con el registrado
  estado                     muestra el registro
  version                    imprime la versión del modelo construido (la usa el CD)
  experimentos               barrido de hiperparámetros y política (selección en validación, comparación en prueba)
  exportar-retroalimentacion --db RUTA --salida CSV
  todo [--sin-registro] [--contra-produccion]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import compuerta, datos, entrenamiento, evaluacion, experimentos, flujo, registro, retroalimentacion
from .config import ARTEFACTOS, REPORTES, cargar_params


def _metricas_guardadas() -> dict:
    ruta = REPORTES / "metricas.json"
    if not ruta.exists():
        sys.exit("No hay métricas: ejecute primero `evaluar`")
    return json.loads(ruta.read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m ml.pipeline", description="Pipeline MLOps de Pedimento Seguro")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("datos")
    sub.add_parser("entrenar")
    sub.add_parser("evaluar")
    c = sub.add_parser("compuerta")
    c.add_argument("--contra-produccion", action="store_true")
    sub.add_parser("registrar")
    p = sub.add_parser("promover")
    p.add_argument("version")
    p.add_argument("--a", dest="destino", required=True, choices=registro.ETAPAS)
    sub.add_parser("revertir")
    v = sub.add_parser("verificar")
    v.add_argument("version", nargs="?")
    v.add_argument("--omitir-si-no-registrada", action="store_true",
                   help="(CI) una versión nueva aún no registrada no es un error: se verificará al registrarla")
    sub.add_parser("estado")
    sub.add_parser("version", help="imprime la versión del modelo construido (artefacto actual)")
    sub.add_parser("experimentos")
    r = sub.add_parser("exportar-retroalimentacion")
    r.add_argument("--db", required=True)
    r.add_argument("--salida", required=True)
    t = sub.add_parser("todo")
    t.add_argument("--sin-registro", action="store_true")
    t.add_argument("--contra-produccion", action="store_true")
    a = ap.parse_args(argv)

    try:
        if a.cmd == "datos":
            return datos.ejecutar()
        if a.cmd == "entrenar":
            entrenamiento.entrenar(cargar_params())
            return 0
        if a.cmd == "evaluar":
            evaluacion.evaluar(params=cargar_params())
            return 0
        if a.cmd == "compuerta":
            return compuerta.ejecutar(_metricas_guardadas(), contra_produccion=a.contra_produccion)[0]
        if a.cmd == "registrar":
            informe = json.loads((REPORTES / "compuerta.json").read_text(encoding="utf-8"))
            version, nuevo = registro.registrar(Path(ARTEFACTOS / "modelo.joblib"), _metricas_guardadas(), informe)
            print(f"Versión {version}: {'registrada como candidato' if nuevo else 'ya existía (sin cambios)'}")
            return 0
        if a.cmd == "promover":
            registro.promover(a.version, a.destino)
            print(f"Versión {a.version} promovida a {a.destino}\n{registro.resumen()}")
            return 0
        if a.cmd == "revertir":
            registro.revertir()
            print(f"Rollback aplicado\n{registro.resumen()}")
            return 0
        if a.cmd == "verificar":
            import joblib
            version = a.version or joblib.load(ARTEFACTOS / "modelo.joblib")["version"]
            if a.omitir_si_no_registrada and version not in registro.cargar()["versiones"]:
                print(f"Versión {version} aún no registrada: la reproducibilidad se verifica al registrarla (omitido).")
                return 0
            res = registro.verificar(version, ARTEFACTOS / "modelo.joblib", _metricas_guardadas())
            for chk in res["verificaciones"]:
                print(f"  {'PASA ' if chk['ok'] else 'FALLA'} {chk['verificacion']}")
            print(f"Pesos idénticos bit a bit: {res['pesos_identicos']} · Reproducible: {res['reproducible']}")
            return 0 if res["reproducible"] else 1
        if a.cmd == "experimentos":
            experimentos.imprimir(experimentos.ejecutar(cargar_params()))
            return 0
        if a.cmd == "version":
            import joblib
            print(joblib.load(ARTEFACTOS / "modelo.joblib")["version"])
            return 0
        if a.cmd == "estado":
            print(registro.resumen())
            return 0
        if a.cmd == "exportar-retroalimentacion":
            import joblib

            from app.auditoria import error_esperado_de_metricas
            modelo = ARTEFACTOS / "modelo.joblib"
            err = error_esperado_de_metricas(joblib.load(modelo).get("metricas", {})) if modelo.exists() else None
            print(json.dumps(retroalimentacion.exportar(a.db, a.salida, error_esperado=err), ensure_ascii=False, indent=2))
            return 0
        if a.cmd == "todo":
            return flujo.todo(registrar=not a.sin_registro, contra_produccion=a.contra_produccion)
    except registro.ErrorRegistro as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
