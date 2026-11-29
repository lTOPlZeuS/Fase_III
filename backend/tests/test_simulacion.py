"""El simulador de operación es parte de la evidencia: sus funciones puras se prueban como cualquier otro código."""
import importlib.util
import random
from pathlib import Path

import pytest

_RUTA = Path(__file__).resolve().parents[2] / "scripts" / "simular_operacion.py"
_spec = importlib.util.spec_from_file_location("simular_operacion", _RUTA)
sim = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sim)

CATALOGO = {c: {"codigo": c, "nico": "00", "descripcion": f"desc {c}", "umt": "PIEZA", "rrna": ["NOM-X"] if i % 2 else []}
            for i, c in enumerate(["8471.30.01", "8517.13.01", "6403.99.01", "0306.17.01"])}
CASOS = [{"descripcion": "Laptop 14 pulgadas core i5", "fraccion": "8471.30.01"},
         {"descripcion": "Smartphone 6.1 pulgadas 128GB", "fraccion": "8517.13.01"}]


def test_ruido_es_determinista_y_se_puede_apagar():
    t = "Laptop 14 pulgadas core i5 16GB"
    assert sim.ruido(t, random.Random(1)) == sim.ruido(t, random.Random(1))
    assert sim.ruido(t, random.Random(1), activo=False) == t
    cambiados = sum(sim.ruido(t, random.Random(s)) != t for s in range(200))
    assert 60 < cambiados < 200, "el ruido debe alterar una fracción notable de las descripciones, no todas"


def test_ruido_no_cambia_el_significado_de_la_primera_palabra_mas_de_lo_razonable():
    r = random.Random(3)
    salidas = [sim.ruido("Laptop 14 pulgadas core i5", r) for _ in range(300)]
    assert all(len(s) >= len("Laptop 14 pulgadas core i5") for s in salidas)


def test_documentos_son_coherentes_con_el_esquema_y_la_verdad():
    f, p, verdad = sim.construir_documentos(CASOS, CATALOGO, random.Random(5), 4, 0.0, 1, con_ruido=False)
    assert len(f["partidas"]) == len(p["partidas"]) == 4 == len(verdad)
    assert all(v["real"] == v["declarada"] and not v["error_inyectado"] for v in verdad.values())
    assert f["total"] == pytest.approx(sum(x["importe"] for x in f["partidas"]))
    assert all(pp["valor_usd"] == ff["importe"] for pp, ff in zip(p["partidas"], f["partidas"], strict=True))


def test_error_inyectado_declara_otra_fraccion_del_catalogo():
    _, p, verdad = sim.construir_documentos(CASOS, CATALOGO, random.Random(9), 50, 1.0, 1)
    assert all(v["error_inyectado"] and v["declarada"] != v["real"] for v in verdad.values())
    assert all(pp["fraccion"] == verdad[pp["secuencia"]]["declarada"] for pp in p["partidas"])


def test_tasa_de_error_inyectado_es_la_pedida():
    rng, inyectados, total = random.Random(11), 0, 0
    for i in range(200):
        _, _, v = sim.construir_documentos(CASOS, CATALOGO, rng, 4, 0.10, i)
        inyectados += sum(x["error_inyectado"] for x in v.values())
        total += len(v)
    assert 0.07 < inyectados / total < 0.13


def test_decisiones_guionadas():
    r = random.Random(0)
    assert sim.decidir("ana.revisora", "A", "A", r) == ("aceptar", "A")           # sugerencia correcta: se acepta
    assert sim.decidir("ana.revisora", "B", "A", r) == ("corregir", "A")          # revisora corrige
    assert sim.decidir("beto.apresurado", "B", "A", r) == ("aceptar", "B")        # apresurado acepta el error
    corregidas = sum(sim.decidir("carla.mixta", "B", "A", random.Random(s))[0] == "corregir" for s in range(500))
    assert 400 < corregidas < 490                                                  # ~90 % corrige


def test_reparto_de_analistas_sigue_los_pesos():
    r = random.Random(2)
    n = 4000
    cuentas = {k: 0 for k in sim.ANALISTAS}
    for _ in range(n):
        cuentas[sim.elegir_analista(r)] += 1
    for nombre, cfg in sim.ANALISTAS.items():
        assert abs(cuentas[nombre] / n - cfg["peso"]) < 0.03
    assert sum(c["peso"] for c in sim.ANALISTAS.values()) == pytest.approx(1.0)
