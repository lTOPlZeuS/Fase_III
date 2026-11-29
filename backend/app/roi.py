"""Modelo financiero de la Fase I (Modelo_ROI_PedimentoSeguro.xlsx) llevado a código.

Replica las fórmulas de las hojas Supuestos, Modelo y Escenarios del Excel.
Las pruebas automatizadas comparan los resultados con los valores calculados
por Excel (ROI base 122.96 %, VPN 2,171,238.88, TIR 100.68 %, 13.58 meses).
"""
from __future__ import annotations

from pydantic import BaseModel, Field

ESCENARIOS = {
    "pesimista": {"reduccion_tiempo": 0.20, "reduccion_errores": 0.25, "adopcion_anio1": 0.40,
                  "multiplicador_inversion": 1.2, "multiplicador_costos": 1.2},
    "base": {"reduccion_tiempo": 0.40, "reduccion_errores": 0.50, "adopcion_anio1": 0.60,
             "multiplicador_inversion": 1.0, "multiplicador_costos": 1.0},
    "optimista": {"reduccion_tiempo": 0.50, "reduccion_errores": 0.65, "adopcion_anio1": 0.75,
                  "multiplicador_inversion": 1.0, "multiplicador_costos": 1.0},
}


class Supuestos(BaseModel):
    """Entradas del modelo (hoja Supuestos). Valores por defecto = escenario base."""
    pedimentos_anuales: float = Field(14_400, gt=0, le=10_000_000)
    minutos_por_pedimento: float = Field(55, gt=0, le=1_440)
    costo_mensual_analista: float = Field(28_000, ge=0)
    horas_productivas_mes: float = Field(160, gt=0, le=744)
    tasa_rectificacion: float = Field(0.06, ge=0, le=1)
    costo_rectificacion: float = Field(1_800, ge=0)
    tasa_multa: float = Field(0.005, ge=0, le=1)
    multa_promedio: float = Field(12_000, ge=0)
    inversion_inicial: float = Field(1_000_000, ge=0)
    costos_recurrentes: float = Field(496_000, ge=0)
    tasa_descuento: float = Field(0.12, ge=0, le=1)
    reduccion_tiempo: float = Field(0.40, ge=0, le=1)
    reduccion_errores: float = Field(0.50, ge=0, le=1)
    adopcion_anio1: float = Field(0.60, ge=0, le=1)
    multiplicador_inversion: float = Field(1.0, gt=0, le=10)
    multiplicador_costos: float = Field(1.0, gt=0, le=10)

    model_config = {"extra": "forbid"}


def vpn(tasa: float, flujos: list[float]) -> float:
    """Equivale a  flujo0 + NPV(tasa, flujo1..n)  de Excel."""
    return flujos[0] + sum(f / (1 + tasa) ** t for t, f in enumerate(flujos[1:], start=1))


def tir(flujos: list[float], bajo: float = -0.99, alto: float = 10.0, tol: float = 1e-10) -> float | None:
    """TIR por bisección. Regresa None si no hay cambio de signo (Excel: #NUM → 'n/a')."""
    f_bajo, f_alto = vpn(bajo, flujos), vpn(alto, flujos)
    if f_bajo * f_alto > 0:
        return None
    for _ in range(300):
        medio = (bajo + alto) / 2
        f_medio = vpn(medio, flujos)
        if abs(f_medio) < tol:
            return medio
        if f_bajo * f_medio < 0:
            alto, f_alto = medio, f_medio
        else:
            bajo, f_bajo = medio, f_medio
    return (bajo + alto) / 2


def recuperacion_meses(flujos: list[float]) -> float | None:
    """Fórmula del Excel (interpolación lineal dentro del año en que el acumulado cruza cero)."""
    acumulado = flujos[0]
    for anio, f in enumerate(flujos[1:], start=1):
        if acumulado + f >= 0:
            if f == 0:
                return float((anio - 1) * 12)
            return (anio - 1) * 12 - acumulado / f * 12
        acumulado += f
    return None


def calcular(s: Supuestos) -> dict:
    costo_hora = s.costo_mensual_analista / s.horas_productivas_mes
    horas_liberadas = s.pedimentos_anuales * s.minutos_por_pedimento * s.reduccion_tiempo / 60
    b_horas = horas_liberadas * costo_hora
    rect_evitadas = s.pedimentos_anuales * s.tasa_rectificacion * s.reduccion_errores
    b_rect = rect_evitadas * s.costo_rectificacion
    multas_evitadas = s.pedimentos_anuales * s.tasa_multa * s.reduccion_errores
    b_multas = multas_evitadas * s.multa_promedio
    beneficio_anual = b_horas + b_rect + b_multas

    adopcion = [0.0, s.adopcion_anio1, 1.0, 1.0]
    beneficios = [beneficio_anual * a for a in adopcion]
    inversion = s.inversion_inicial * s.multiplicador_inversion
    recurrente = s.costos_recurrentes * s.multiplicador_costos
    costos = [inversion, recurrente, recurrente, recurrente]
    flujo = [b - c for b, c in zip(beneficios, costos, strict=False)]
    acumulado = [sum(flujo[: i + 1]) for i in range(4)]
    total_b, total_c = sum(beneficios), sum(costos)

    return {
        "beneficio_anual_estable": {
            "horas_liberadas": round(horas_liberadas, 2),
            "beneficio_horas": round(b_horas, 2),
            "rectificaciones_evitadas": round(rect_evitadas, 2),
            "beneficio_rectificaciones": round(b_rect, 2),
            "multas_evitadas": round(multas_evitadas, 2),
            "beneficio_multas": round(b_multas, 2),
            "total": round(beneficio_anual, 2),
        },
        "flujo": {
            "anios": ["Año 0", "Año 1", "Año 2", "Año 3"],
            "beneficios": [round(x, 2) for x in beneficios],
            "costos": [round(x, 2) for x in costos],
            "flujo_neto": [round(x, 2) for x in flujo],
            "flujo_acumulado": [round(x, 2) for x in acumulado],
        },
        "indicadores": {
            "roi_3_anios": (total_b - total_c) / total_c if total_c else None,
            "vpn": vpn(s.tasa_descuento, flujo),
            "tir": tir(flujo),
            "recuperacion_meses": recuperacion_meses(flujo),
            "beneficio_costo": total_b / total_c if total_c else None,
        },
        "supuestos": s.model_dump(),
    }


def escenario(nombre: str, base: Supuestos | None = None) -> dict:
    if nombre not in ESCENARIOS:
        raise KeyError(nombre)
    datos = (base or Supuestos()).model_dump()
    datos.update(ESCENARIOS[nombre])
    return calcular(Supuestos(**datos))


def sensibilidad(base: Supuestos | None = None) -> dict:
    """Tabla de la hoja Escenarios: ROI según reducción de tiempo (filas) y de errores (columnas)."""
    s = base or Supuestos()
    tiempos = [0, 0.1, 0.2, 0.3, 0.4, 0.5]
    errores = [0, 0.15, 0.25, 0.4, 0.5, 0.65]
    filas = []
    for t in tiempos:
        fila = []
        for e in errores:
            d = s.model_dump()
            d.update(reduccion_tiempo=t, reduccion_errores=e)
            fila.append(round(calcular(Supuestos(**d))["indicadores"]["roi_3_anios"], 6))
        filas.append(fila)
    return {"reduccion_tiempo": tiempos, "reduccion_errores": errores, "roi": filas}
