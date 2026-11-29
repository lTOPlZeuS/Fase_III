"""Pruebas de integridad de la auditoría (cadena de hashes) y de la retroalimentación humana."""
import csv
import sqlite3
import threading

import pytest

from app.auditoria import Auditoria
from app.pipeline import prevalidar as ejecutar_prevalidacion
from ml.pipeline import retroalimentacion


@pytest.fixture
def aud(tmp_path):
    return Auditoria(str(tmp_path / "auditoria.db")), tmp_path / "auditoria.db"


def _llenar(a: Auditoria, n_prev=3, n_dec=2):
    pids = [a.registrar_prevalidacion(f"F-{i}", f"hash{i}", "CON_DISCREPANCIAS", {"i": i}) for i in range(n_prev)]
    for i in range(n_dec):
        a.registrar_decision(pids[0], i + 1, "fraccion", "8471.30.01", "aceptar", None, "ana")
    return pids


def _sql(ruta, consulta, *args):
    con = sqlite3.connect(ruta)
    con.execute(consulta, args)
    con.commit()
    con.close()


def test_cadena_integra_tras_operacion_normal(aud):
    a, _ = aud
    _llenar(a)
    r = a.verificar_integridad()
    assert r["integra"] and r["eventos"] == 5 and r["primer_error"] is None and r["registros_sin_cadena"] == 0


def test_base_vacia_es_integra(aud):
    assert aud[0].verificar_integridad()["integra"]


def test_detecta_registro_modificado(aud):
    a, ruta = aud
    pids = _llenar(a)
    _sql(ruta, "UPDATE prevalidaciones SET estado = 'LISTO_PARA_REVISION_FINAL' WHERE id = ?", pids[1])
    r = a.verificar_integridad()
    assert not r["integra"]
    assert r["primer_error"]["registro_id"] == pids[1] and "modificado" in r["primer_error"]["motivo"]


def test_detecta_decision_alterada(aud):
    a, ruta = aud
    _llenar(a)
    _sql(ruta, "UPDATE decisiones SET decision = 'rechazar'")
    r = a.verificar_integridad()
    assert not r["integra"] and r["primer_error"]["tipo"] == "decision"


def test_detecta_registro_eliminado(aud):
    a, ruta = aud
    pids = _llenar(a, n_dec=0)
    _sql(ruta, "DELETE FROM prevalidaciones WHERE id = ?", pids[1])
    r = a.verificar_integridad()
    assert not r["integra"] and "eliminado" in r["primer_error"]["motivo"]


def test_detecta_evento_de_cadena_eliminado(aud):
    a, ruta = aud
    _llenar(a)
    _sql(ruta, "DELETE FROM cadena WHERE seq = 2")
    r = a.verificar_integridad()
    assert not r["integra"]


def test_detecta_registro_insertado_sin_cadena(aud):
    a, ruta = aud
    _llenar(a)
    _sql(ruta, "INSERT INTO prevalidaciones VALUES ('falso','2099-01-01T00:00:00+00:00','F-X','h','CON_DISCREPANCIAS','{}')")
    r = a.verificar_integridad()
    assert not r["integra"] and r["registros_sin_cadena"] == 1


def test_registros_legado_de_la_fase_ii_no_rompen_la_integridad(tmp_path):
    """Una base de la Fase II (sin cadena) se migra: sus filas se reportan como legado, no como fraude."""
    ruta = tmp_path / "legado.db"
    a = Auditoria(str(ruta))
    _sql(ruta, "INSERT INTO prevalidaciones VALUES ('viejo','2026-11-01T10:00:00+00:00','F-0','h','CON_DISCREPANCIAS','{}')")
    a.registrar_prevalidacion("F-1", "h1", "CON_DISCREPANCIAS", {})
    r = a.verificar_integridad()
    assert r["integra"] and r["registros_legado"] == 1 and r["eventos"] == 1


def test_cadena_soporta_concurrencia(aud):
    a, _ = aud
    hilos = [threading.Thread(target=lambda i=i: a.registrar_prevalidacion(f"F-{i}", "h", "X", {"i": i})) for i in range(40)]
    [h.start() for h in hilos]
    [h.join() for h in hilos]
    r = a.verificar_integridad()
    assert r["integra"] and r["eventos"] == 40


def test_endpoint_integridad_y_linaje_del_modelo(client, texto_factura_1, pedimento_ok):
    r = client.post("/api/prevalidar", json={"texto_factura": texto_factura_1, "pedimento": pedimento_ok}).json()
    assert r["modelo"]["version"] and r["modelo"]["huella"]
    guardado = client.get(f"/api/auditoria/{r['prevalidacion_id']}").json()
    assert guardado["resultado"]["modelo"] == r["modelo"], "el linaje queda dentro del registro encadenado"
    integridad = client.get("/api/auditoria/integridad").json()
    assert integridad["integra"] and integridad["eventos"] >= 1 and len(integridad["ultimo_hash"]) == 64


# ------------------------------------------------------------------ retroalimentación humana
def test_exportar_retroalimentacion(aud, clf, texto_factura_1, pedimento_ok, tmp_path):
    a, ruta = aud
    r = ejecutar_prevalidacion(clf, a, pedimento_ok, texto_factura_1)
    pid = r["prevalidacion_id"]
    sec = [c["secuencia"] for c in r["clasificaciones"]]
    descs = {p["secuencia"]: p["descripcion"] for p in r["factura_extraida"]["partidas"]}
    a.registrar_decision(pid, sec[0], "fraccion", r["clasificaciones"][0]["fraccion_sugerida"], "aceptar", None, "ana")
    a.registrar_decision(pid, sec[1], "fraccion", "8504.40.99", "corregir", "8536.50.99", "ana")
    a.registrar_decision(pid, sec[2], "fraccion", "8504.40.99", "rechazar", None, "ana")
    # analista con sesgo de automatización: acepta todo → sus etiquetas no son confiables
    for _ in range(25):
        a.registrar_decision(pid, sec[0], "fraccion", "9999.99.99", "aceptar", None, "apresurado")
    salida = tmp_path / "retro.csv"
    res = retroalimentacion.exportar(ruta, salida)
    filas = list(csv.DictReader(open(salida, encoding="utf-8")))
    esperado = {descs[sec[0]]: r["clasificaciones"][0]["fraccion_sugerida"], descs[sec[1]]: "8536.50.99"}
    assert {f["descripcion"]: f["fraccion"] for f in filas} == esperado
    assert res["rechazadas"] == 1 and res["excluidas_por_sesgo"] == 25 and res["usuarios_con_sesgo"] == ["apresurado"]
    assert res["etiquetas_exportadas"] == 2
