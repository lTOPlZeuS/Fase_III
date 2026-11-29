"""La cadena de hashes debe sobrevivir a varios PROCESOS escribiendo a la vez (uvicorn --workers N)."""
import multiprocessing as mp

import pytest

from app.auditoria import Auditoria

PROCESOS, POR_PROCESO = 4, 30


def _escribir(ruta: str, idx: int, listo: "mp.synchronize.Barrier") -> None:
    a = Auditoria(ruta)
    listo.wait()                                   # arrancan todos a la vez para maximizar la contención
    for i in range(POR_PROCESO):
        pid = a.registrar_prevalidacion(f"F-{idx}-{i}", f"h{idx}{i}", "CON_DISCREPANCIAS", {"p": idx, "i": i})
        a.registrar_decision(pid, 1, "fraccion", "8471.30.01", "aceptar", None, f"user{idx}")


def test_varios_procesos_escribiendo_no_bifurcan_la_cadena(tmp_path):
    ruta = str(tmp_path / "multi.db")
    Auditoria(ruta)                                # crea el esquema una sola vez
    ctx = mp.get_context("spawn")
    barrera = ctx.Barrier(PROCESOS)
    procesos = [ctx.Process(target=_escribir, args=(ruta, i, barrera)) for i in range(PROCESOS)]
    [p.start() for p in procesos]
    [p.join(timeout=120) for p in procesos]
    assert all(p.exitcode == 0 for p in procesos), [p.exitcode for p in procesos]
    r = Auditoria(ruta).verificar_integridad()
    esperados = PROCESOS * POR_PROCESO * 2
    assert r["eventos"] == esperados, f"se perdieron eventos: {r['eventos']} de {esperados}"
    assert r["integra"] is True, r["primer_error"]


@pytest.mark.parametrize("n", [1])
def test_un_solo_proceso_sigue_siendo_integro(tmp_path, n):
    a = Auditoria(str(tmp_path / "uno.db"))
    for i in range(10):
        a.registrar_prevalidacion(f"F-{i}", "h", "X", {})
    assert a.verificar_integridad()["integra"]
