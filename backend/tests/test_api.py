"""Pruebas de integración de la API (endpoints, contratos, errores y casos extremos)."""
import io
import threading

from pypdf import PdfWriter

from tests.conftest import SAMPLES

ORIGEN = {"Origin": "http://localhost:8080"}


# ------------------------------------------------------------ funcionales
def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    d = r.json()
    assert d["status"] == "ok" and d["modelo_cargado"] and d["base_de_datos"]
    assert "x-request-id" in r.headers


def test_modelo_y_catalogo(client):
    m = client.get("/api/modelo").json()
    assert m["clases"] == 20 and "casos_reales" in m["metricas"]
    c = client.get("/api/catalogo").json()
    assert len(c["fracciones"]) == 20


def test_clasificar(client):
    r = client.post("/api/clasificar", json={"descripcion": "Laptop 14 pulgadas Core i5"})
    assert r.status_code == 200
    d = r.json()
    assert d["fraccion_sugerida"] == "8471.30.01"
    assert d["decision"] == "PENDIENTE_REVISION_HUMANA"
    assert len(d["alternativas"]) == 2


def test_extraer_json_y_archivos(client, texto_factura_1):
    r = client.post("/api/extraer", json={"texto": texto_factura_1})
    assert r.status_code == 200 and len(r.json()["partidas"]) == 3
    pdf = (SAMPLES / "factura_01_electronica.pdf").read_bytes()
    r = client.post("/api/extraer", files={"archivo": ("f.pdf", pdf, "application/pdf")})
    assert r.status_code == 200 and r.json()["numero_factura"] == "INV-2026-0418"
    r = client.post("/api/extraer", files={"archivo": ("f.txt", texto_factura_1.encode(), "text/plain")})
    assert r.status_code == 200 and r.json()["total"] == 31480.0


def test_validar(client, texto_factura_1, pedimento_errores):
    factura = client.post("/api/extraer", json={"texto": texto_factura_1}).json()
    r = client.post("/api/validar", json={"factura": factura, "pedimento": pedimento_errores})
    assert r.status_code == 200
    assert r.json()["estado"] == "CON_DISCREPANCIAS"


def test_flujo_completo_prevalidar_decidir_auditar(client, texto_factura_1, pedimento_ok):
    r = client.post("/api/prevalidar", json={"texto_factura": texto_factura_1, "pedimento": pedimento_ok})
    assert r.status_code == 201
    d = r.json()
    assert d["estado"] == "LISTO_PARA_REVISION_FINAL"
    pid = d["prevalidacion_id"]
    for cl in d["clasificaciones"]:
        r = client.post("/api/decisiones", json={
            "prevalidacion_id": pid, "partida": cl["secuencia"], "valor_sugerido": cl["fraccion_sugerida"],
            "decision": "aceptar", "valor_final": cl["fraccion_sugerida"], "usuario": "analista01"})
        assert r.status_code == 201
    det = client.get(f"/api/auditoria/{pid}").json()
    assert len(det["decisiones"]) == 3 and det["estado"] == "LISTO_PARA_REVISION_FINAL"
    lista = client.get("/api/auditoria?limite=5").json()["prevalidaciones"]
    assert any(p["id"] == pid for p in lista)


def test_prevalidar_con_factura_estructurada(client, texto_factura_2, pedimento_textil):
    factura = client.post("/api/extraer", json={"texto": texto_factura_2}).json()
    r = client.post("/api/prevalidar", json={"factura": factura, "pedimento": pedimento_textil})
    assert r.status_code == 201 and r.json()["estado"] == "REQUIERE_GLOSADOR"


def test_ejemplos(client):
    d = client.get("/api/ejemplos").json()["ejemplos"]
    assert {e["id"] for e in d} == {"electronica_correcto", "electronica_errores", "textil_calzado"}
    for e in d:
        r = client.post("/api/prevalidar", json={"texto_factura": e["texto_factura"], "pedimento": e["pedimento"]})
        assert r.status_code == 201


def test_roi_endpoints(client):
    esc = client.get("/api/roi/escenarios").json()
    assert set(esc) == {"pesimista", "base", "optimista"}
    assert round(esc["base"]["indicadores"]["roi_3_anios"], 4) == 1.2296
    r = client.post("/api/roi", json={"reduccion_tiempo": 0.5, "reduccion_errores": 0.65, "adopcion_anio1": 0.75})
    assert r.status_code == 200 and round(r.json()["indicadores"]["roi_3_anios"], 4) == 2.0147
    assert len(client.get("/api/roi/sensibilidad").json()["roi"]) == 6


def test_openapi_y_docs(client):
    spec = client.get("/api/openapi.json").json()
    assert spec["openapi"].startswith("3.") and "/api/prevalidar" in spec["paths"]
    assert "PrevalidarRequest" in spec["components"]["schemas"]
    assert client.get("/api/docs").status_code == 200


def test_cors(client):
    r = client.options("/api/clasificar", headers={**ORIGEN, "Access-Control-Request-Method": "POST"})
    assert r.headers.get("access-control-allow-origin") == "http://localhost:8080"
    r = client.get("/api/health", headers={"Origin": "http://sitio-no-autorizado.com"})
    assert "access-control-allow-origin" not in r.headers


def test_metricas_alerta_sesgo_automatizacion(client, texto_factura_1, pedimento_ok):
    pid = client.post("/api/prevalidar", json={"texto_factura": texto_factura_1,
                                               "pedimento": pedimento_ok}).json()["prevalidacion_id"]
    # Con ~3 % de error esperado, aceptar 25 veces seguidas es plausible (p ≈ 0.5); 250 ya no lo es (p < 0.01).
    for _ in range(250):
        client.post("/api/decisiones", json={"prevalidacion_id": pid, "partida": 1, "decision": "aceptar",
                                             "usuario": "analista_confiado"})
    usuarios = {u["usuario"]: u for u in client.get("/api/metricas").json()["usuarios"]}
    assert usuarios["analista_confiado"]["alerta_sesgo_automatizacion"] is True
    assert usuarios["analista_confiado"]["p_sin_correcciones"] < 0.01


# ------------------------------------------------------------ errores y casos extremos
def test_json_mal_formado(client):
    r = client.post("/api/clasificar", content=b"{no es json", headers={"content-type": "application/json"})
    assert r.status_code == 400


def test_json_que_no_es_objeto(client):
    assert client.post("/api/clasificar", json=["laptop"]).status_code == 400


def test_cuerpo_vacio(client):
    assert client.post("/api/clasificar", content=b"").status_code == 400


def test_campos_invalidos_422(client):
    for cuerpo in ({}, {"descripcion": ""}, {"descripcion": "ab"}, {"descripcion": "12345 678"},
                   {"descripcion": "laptop", "top_k": 10}, {"descripcion": "laptop", "extra": 1},
                   {"descripcion": "x" * 2001}):
        r = client.post("/api/clasificar", json=cuerpo)
        assert r.status_code == 422, cuerpo
        assert "detalles" in r.json()


def test_tipos_incorrectos(client):
    assert client.post("/api/clasificar", json={"descripcion": 12345}).status_code == 422
    assert client.post("/api/roi", json={"tasa_descuento": "doce"}).status_code == 422


def test_prevalidar_sin_fuente(client, pedimento_ok):
    assert client.post("/api/prevalidar", json={"pedimento": pedimento_ok}).status_code == 422


def test_pedimento_sin_partidas(client, texto_factura_1, pedimento_ok):
    pedimento_ok["partidas"] = []
    r = client.post("/api/prevalidar", json={"texto_factura": texto_factura_1, "pedimento": pedimento_ok})
    assert r.status_code == 422


def test_decision_invalida_y_prevalidacion_inexistente(client):
    base = {"prevalidacion_id": "00000000-0000-0000-0000-000000000000", "partida": 1, "usuario": "ana"}
    assert client.post("/api/decisiones", json={**base, "decision": "ignorar"}).status_code == 422
    assert client.post("/api/decisiones", json={**base, "decision": "corregir"}).status_code == 422
    assert client.post("/api/decisiones", json={**base, "decision": "aceptar"}).status_code == 404


def test_rutas_y_metodos(client):
    assert client.get("/api/no-existe").status_code == 404
    assert client.get("/api/clasificar").status_code == 405
    assert client.get("/api/auditoria/no-existe").status_code == 404
    assert client.get("/api/auditoria?limite=abc").status_code == 400


def test_cuerpo_demasiado_grande(client):
    r = client.post("/api/extraer", content=b"x" * (1024 * 1024 + 10), headers={"content-type": "application/json"})
    assert r.status_code == 413


def test_pdf_escaneado_y_pdf_danado(client):
    w = PdfWriter()
    w.add_blank_page(612, 792)
    buf = io.BytesIO()
    w.write(buf)
    r = client.post("/api/extraer", files={"archivo": ("scan.pdf", buf.getvalue(), "application/pdf")})
    assert r.status_code == 422 and "OCR" in r.json()["error"]
    r = client.post("/api/extraer", files={"archivo": ("x.pdf", b"%PDF-1.4 basura", "application/pdf")})
    assert r.status_code == 422


def test_archivo_binario_no_soportado(client):
    r = client.post("/api/extraer", files={"archivo": ("img.png", b"\x89PNG\r\n\x1a\n\x00\xff\xfe", "image/png")})
    assert r.status_code == 415


def test_multipart_sin_archivo(client):
    r = client.post("/api/extraer", files={"otro": ("a.txt", b"hola", "text/plain")})
    assert r.status_code == 400


def test_inyeccion_sql_se_guarda_como_texto(client, texto_factura_1, pedimento_ok):
    pid = client.post("/api/prevalidar", json={"texto_factura": texto_factura_1,
                                               "pedimento": pedimento_ok}).json()["prevalidacion_id"]
    malicioso = "x'); DROP TABLE decisiones; --"
    r = client.post("/api/decisiones", json={"prevalidacion_id": pid, "partida": 1, "decision": "rechazar",
                                             "usuario": "qa", "comentario": malicioso})
    assert r.status_code == 201
    det = client.get(f"/api/auditoria/{pid}").json()
    assert det["decisiones"][-1]["comentario"] == malicioso
    assert client.get("/api/health").json()["base_de_datos"] is True


def test_unicode_y_emoji(client):
    r = client.post("/api/clasificar", json={"descripcion": "Laptop 💻 portátil «edición» niño"})
    assert r.status_code == 200


def test_solicitudes_concurrentes(client):
    resultados = []

    def llamar():
        r = client.post("/api/clasificar", json={"descripcion": "Smartphone 5G 256GB"})
        resultados.append((r.status_code, r.json()["fraccion_sugerida"]))

    hilos = [threading.Thread(target=llamar) for _ in range(30)]
    for h in hilos:
        h.start()
    for h in hilos:
        h.join()
    assert resultados == [(200, "8517.13.01")] * 30


def test_factura_con_muchas_partidas(client):
    lineas = ["Invoice No: BIG-1", "Country of origin: CN", "Incoterm: FOB", "Currency: USD",
              "Seller: Proveedor", "Gross weight: 1000 kg"]
    partidas = []
    for i in range(1, 201):
        lineas.append(f"{i} | Tornillo hexagonal acero M8 lote {i} | 10 | KG | 2.00 | 20.00")
        partidas.append({"secuencia": i, "fraccion": "7318.15.99", "cantidad": 10, "umt": "KILO",
                         "valor_usd": 20.0,
                         "permisos": ["Aviso automático de importación de productos siderúrgicos"]})
    lineas.append("Total: 4000.00")
    ped = {"incoterm": "FOB", "pais_origen": "CN", "moneda": "USD", "tipo_cambio": 18.2,
           "peso_bruto_kg": 1000, "partidas": partidas}
    r = client.post("/api/prevalidar", json={"texto_factura": "\n".join(lineas), "pedimento": ped})
    assert r.status_code == 201
    d = r.json()
    assert d["resumen"]["partidas"] == 200 and d["estado"] == "LISTO_PARA_REVISION_FINAL"
    assert d["duracion_ms"] < 5000
