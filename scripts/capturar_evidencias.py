#!/usr/bin/env python3
"""Captura de pantalla de la interfaz contra una API y un frontend ya levantados (Playwright + Chromium).

Uso:  python scripts/capturar_evidencias.py --web http://localhost:8080 --salida docs/evidencias/fase3/capturas

Las capturas de Monitoreo y Auditoría solo muestran deriva y alertas si antes se corrió la simulación contra la
misma API en ejecución (scripts/simular_operacion.py); el monitor de deriva vive en memoria del proceso.
"""
import argparse
import json
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright


def esperar_verificacion_al_dia(api: str, maximo_s: int = 45) -> None:
    """La API reutiliza la verificación de la cadena hasta 30 s. Se espera a que el panel refleje todos los eventos,
    para que la captura no muestre una verificación hecha cuando la auditoría aún estaba vacía."""
    limite = time.monotonic() + maximo_s
    while time.monotonic() < limite:
        with urllib.request.urlopen(f"{api}/api/monitoreo", timeout=10) as r:
            integ = json.load(r)["integridad_auditoria"]
        if integ["eventos"] == integ["eventos_actuales"]:
            return
        time.sleep(3)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--web", default="http://localhost:8080")
    ap.add_argument("--salida", default="docs/evidencias/fase3/capturas")
    a = ap.parse_args()
    salida = Path(a.salida)
    salida.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as p:
        nav = p.chromium.launch()
        pag = nav.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=1.5, locale="es-MX")
        pag.goto(a.web, wait_until="networkidle")
        pag.wait_for_selector("#api-status.ok, #api-status:not(.err)", timeout=10000)

        def foto(nombre: str, completa: bool = True) -> None:
            pag.wait_for_timeout(500)
            pag.screenshot(path=str(salida / nombre), full_page=completa)
            print("captura", nombre)

        def pestana(clave: str) -> None:
            pag.click(f'button.tab[data-tab="{clave}"]')
            pag.wait_for_load_state("networkidle")

        # 1. Prevalidación de un ejemplo con discrepancias
        opciones = pag.eval_on_selector_all("#ejemplo option", "o => o.map(x => x.value).filter(Boolean)")
        pag.select_option("#ejemplo", opciones[1] if len(opciones) > 1 else opciones[0])
        pag.wait_for_timeout(300)
        pag.click("#btn-prevalidar")
        pag.wait_for_selector("#resultado:not(.hidden)", timeout=10000)
        foto("01_prevalidacion.png")

        # 2. Clasificador
        pestana("clasificar")
        pag.fill("#desc", "Válvula solenoide de latón 1/2 pulgada 24VDC")
        pag.click("#btn-clasificar")
        pag.wait_for_selector("#clasif-res *", timeout=10000)
        foto("02_clasificador.png")

        esperar_verificacion_al_dia(pag.evaluate("window.APP_CONFIG.apiBaseUrl"))

        # 3. Auditoría y alerta de sesgo de automatización (R3)
        pestana("auditoria")
        pag.wait_for_selector("#tabla-usuarios tbody tr", timeout=10000)
        foto("03_auditoria_r3.png", completa=False)   # el registro tiene cientos de filas: solo la parte superior

        # 4. Monitoreo: deriva e integridad de la auditoría
        pestana("monitoreo")
        pag.wait_for_selector("#mon-kpis *", timeout=10000)
        foto("04_monitoreo.png")

        # 5. Sistema
        pestana("sistema")
        pag.wait_for_selector("#sis-modelo dt", timeout=10000)
        foto("05_sistema.png")

        # 6. /metrics en formato Prometheus (texto sin formato, como lo raspa Prometheus)
        api = pag.evaluate("window.APP_CONFIG.apiBaseUrl")
        pag.goto(f"{api}/metrics")
        foto("06_metrics_prometheus.png")
        nav.close()


if __name__ == "__main__":
    main()
