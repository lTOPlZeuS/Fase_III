"""Observabilidad del servicio: métricas en formato Prometheus y detección de deriva.

Sin dependencias adicionales: el formato de exposición de Prometheus (texto, v0.0.4) es simple y
se genera aquí. La deriva se evalúa comparando una ventana deslizante de clasificaciones en
operación contra una distribución de REFERENCIA que viaja dentro del artefacto del modelo
(se calcula en la etapa `evaluar` del pipeline con casos redactados a mano).

Señales de deriva
-----------------
* Confianza del modelo y cobertura de vocabulario: PSI (índice de estabilidad poblacional) con
  bordes por cuantiles de la referencia. Regla práctica: < 0.10 estable, 0.10-0.25 cambio
  moderado, > 0.25 cambio importante.
* Mezcla de fracciones sugeridas: prueba χ² de homogeneidad. Con 20 clases y ~150 observaciones
  el PSI es demasiado ruidoso (ruido esperado ≈ (k-1)(1/n+1/m) ≈ 0.23), por eso no se usa aquí.
* Tasa de escalamiento: prueba z de dos proporciones.
"""
from __future__ import annotations

import math
import threading
import time
from bisect import bisect_left, bisect_right
from collections import Counter, deque

import numpy as np
from scipy import stats

BUCKETS_LATENCIA = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0)
ESTADOS_DERIVA = {"insuficiente": -1, "ok": 0, "advertencia": 1, "alerta": 2}


# --------------------------------------------------------------------------- deriva
def _asignar_bins(valores, bordes: list[float]) -> list[float]:
    """Proporción de valores por intervalo [-inf, b1), [b1, b2), ..., [bk, +inf)."""
    cuentas = [0] * (len(bordes) + 1)
    for v in valores:
        cuentas[bisect_right(bordes, v)] += 1
    total = max(len(valores), 1)
    return [c / total for c in cuentas]


def psi(esperado: list[float], observado: list[float], eps: float = 1e-4) -> float:
    """Índice de estabilidad poblacional entre dos distribuciones discretas."""
    total = 0.0
    for e, o in zip(esperado, observado, strict=False):
        e, o = max(e, eps), max(o, eps)
        total += (o - e) * math.log(o / e)
    return float(total)


def _bordes_por_cuantiles(valores: list[float], bins: int) -> list[float]:
    cuantiles = np.quantile(valores, [i / bins for i in range(1, bins)])
    unicos: list[float] = []
    for q in cuantiles:
        q = round(float(q), 6)
        if not unicos or q > unicos[-1]:
            unicos.append(q)
    return unicos


def construir_referencia(confianzas: list[float], coberturas: list[float], escaladas: list[bool],
                         fracciones: list[str], umbrales: dict) -> dict:
    """Distribución de referencia que se guarda dentro del artefacto del modelo."""
    bins = int(umbrales.get("bins_confianza", 5))
    b_conf = _bordes_por_cuantiles(confianzas, bins)
    b_cob = _bordes_por_cuantiles(coberturas, bins)
    return {
        "n": len(confianzas),
        "confianza": {"bordes": b_conf, "proporciones": _asignar_bins(confianzas, b_conf)},
        "cobertura": {"bordes": b_cob, "proporciones": _asignar_bins(coberturas, b_cob)},
        "clases": dict(Counter(fracciones)),
        "cobertura_media": float(np.mean(coberturas)),
        "confianza_media": float(np.mean(confianzas)),
        "tasa_escalamiento": float(np.mean(escaladas)),
        "umbrales": {k: umbrales[k] for k in ("psi_advertencia", "psi_alerta", "ventana_min", "ventana_max")
                     if k in umbrales},
    }


class VentanaDeriva:
    """Ventana deslizante (en memoria, segura entre hilos) de clasificaciones en operación."""

    def __init__(self, maxlen: int = 2000):
        self._obs: deque[tuple[float, float, bool, str]] = deque(maxlen=maxlen)
        self._lock = threading.Lock()

    def registrar(self, confianza: float, cobertura: float, escalada: bool, fraccion: str) -> None:
        with self._lock:
            self._obs.append((float(confianza), float(cobertura), bool(escalada), str(fraccion)))

    def reiniciar(self) -> None:
        with self._lock:
            self._obs.clear()

    def __len__(self) -> int:
        return len(self._obs)

    def evaluar(self, referencia: dict | None) -> dict:
        with self._lock:
            obs = list(self._obs)
        n = len(obs)
        base = {"observaciones": n, "estado": "insuficiente", "psi_confianza": None, "psi_cobertura": None,
                "p_valor_clases": None, "p_valor_escalamiento": None, "senales": []}
        if not referencia:
            base["senales"].append("El modelo no incluye distribución de referencia")
            return base
        u = referencia.get("umbrales", {})
        minimo = int(u.get("ventana_min", 100))
        base["ventana_minima"] = minimo
        if n < minimo:
            base["senales"].append(f"Se requieren {minimo} observaciones para evaluar (hay {n})")
            return base

        conf = [o[0] for o in obs]
        cob = [o[1] for o in obs]
        esc = [o[2] for o in obs]
        fr = [o[3] for o in obs]

        psi_conf = psi(referencia["confianza"]["proporciones"],
                       _asignar_bins(conf, referencia["confianza"]["bordes"]))
        psi_cob = psi(referencia["cobertura"]["proporciones"],
                      _asignar_bins(cob, referencia["cobertura"]["bordes"]))

        # Mezcla de clases: χ² de homogeneidad entre referencia y ventana
        ref_clases = referencia["clases"]
        obs_clases = Counter(fr)
        todas = sorted(set(ref_clases) | set(obs_clases))
        tabla = np.array([[ref_clases.get(c, 0) for c in todas], [obs_clases.get(c, 0) for c in todas]])
        tabla = tabla[:, tabla.sum(axis=0) > 0]
        p_clases = float(stats.chi2_contingency(tabla)[1]) if tabla.shape[1] > 1 else 1.0

        # Tasa de escalamiento: z de dos proporciones
        p1, n1 = referencia["tasa_escalamiento"], referencia["n"]
        p2 = float(np.mean(esc))
        p_comb = (p1 * n1 + p2 * n) / (n1 + n)
        err = math.sqrt(max(p_comb * (1 - p_comb) * (1 / n1 + 1 / n), 1e-12))
        p_esc = float(2 * (1 - stats.norm.cdf(abs(p2 - p1) / err)))

        adv, alerta = float(u.get("psi_advertencia", 0.10)), float(u.get("psi_alerta", 0.25))
        senales = []
        nivel = "ok"
        psi_max = max(psi_conf, psi_cob)
        if psi_max >= alerta:
            nivel = "alerta"
        elif psi_max >= adv:
            nivel = "advertencia"
        if psi_conf >= adv:
            senales.append(f"Distribución de confianza cambió (PSI {psi_conf:.3f})")
        if psi_cob >= adv:
            senales.append(f"Cobertura de vocabulario cambió (PSI {psi_cob:.3f}): llegan descripciones con términos nuevos")
        if p_clases < 0.001:
            senales.append(f"Cambió la mezcla de fracciones sugeridas (χ² p={p_clases:.1e})")
            nivel = max(nivel, "advertencia", key=lambda e: ESTADOS_DERIVA[e])
        if p_esc < 0.001:
            senales.append(f"Cambió la tasa de escalamiento: {p1:.0%} → {p2:.0%} (p={p_esc:.1e})")
            nivel = max(nivel, "advertencia", key=lambda e: ESTADOS_DERIVA[e])
        base.update({
            "estado": nivel, "psi_confianza": round(psi_conf, 4), "psi_cobertura": round(psi_cob, 4),
            "p_valor_clases": p_clases, "p_valor_escalamiento": p_esc,
            "tasa_escalamiento_ventana": round(p2, 4), "tasa_escalamiento_referencia": round(p1, 4),
            "cobertura_media_ventana": round(float(np.mean(cob)), 4),
            "cobertura_media_referencia": round(referencia["cobertura_media"], 4),
            "confianza_media_ventana": round(float(np.mean(conf)), 4),
            "confianza_media_referencia": round(referencia["confianza_media"], 4),
            "senales": senales,
        })
        return base


# --------------------------------------------------------------------------- métricas
class Metricas:
    """Contadores e histogramas del servicio (seguros entre hilos)."""

    def __init__(self):
        self._lock = threading.Lock()
        self._inicio = time.time()
        self.http = Counter()                       # (metodo, ruta, status) -> n
        self.lat_cuentas = [0] * (len(BUCKETS_LATENCIA) + 1)
        self.lat_suma = 0.0
        self.lat_n = 0
        self.clasif = Counter()                     # escalada(bool) -> n
        self.clasif_conf_suma = 0.0
        self.prevalidaciones = Counter()            # estado -> n
        self.decisiones = Counter()                 # decision -> n

    def observar_http(self, metodo: str, ruta: str, status: int, segundos: float) -> None:
        with self._lock:
            self.http[(metodo, ruta, int(status))] += 1
            self.lat_cuentas[bisect_left(BUCKETS_LATENCIA, segundos)] += 1  # semántica le (<=) de Prometheus
            self.lat_suma += segundos
            self.lat_n += 1

    def observar_clasificacion(self, confianza: float, escalada: bool) -> None:
        with self._lock:
            self.clasif[bool(escalada)] += 1
            self.clasif_conf_suma += float(confianza)

    def observar_prevalidacion(self, estado: str) -> None:
        with self._lock:
            self.prevalidaciones[estado] += 1

    def observar_decision(self, decision: str) -> None:
        with self._lock:
            self.decisiones[decision] += 1

    # -- lectura
    def _percentil_aprox(self, p: float) -> float | None:
        """Percentil aproximado (segundos) por interpolación lineal dentro del bucket."""
        if self.lat_n == 0:
            return None
        objetivo = p * self.lat_n
        acumulado = 0
        limites = (0.0,) + BUCKETS_LATENCIA
        for i, c in enumerate(self.lat_cuentas):
            if acumulado + c >= objetivo and c > 0:
                inferior = limites[i]
                superior = BUCKETS_LATENCIA[i] if i < len(BUCKETS_LATENCIA) else BUCKETS_LATENCIA[-1] * 2
                return inferior + (superior - inferior) * (objetivo - acumulado) / c
            acumulado += c
        return BUCKETS_LATENCIA[-1]

    def resumen(self) -> dict:
        with self._lock:
            total = sum(self.http.values())
            e5 = sum(n for (_, _, s), n in self.http.items() if s >= 500)
            e4 = sum(n for (_, _, s), n in self.http.items() if 400 <= s < 500)
            n_clasif = sum(self.clasif.values())
            p50, p95 = self._percentil_aprox(0.50), self._percentil_aprox(0.95)
            return {
                "tiempo_activo_s": round(time.time() - self._inicio, 1),
                "solicitudes": total, "errores_4xx": e4, "errores_5xx": e5,
                "tasa_5xx": round(e5 / total, 4) if total else 0.0,
                "latencia_ms": {"p50": round(p50 * 1000, 1) if p50 is not None else None,
                                "p95": round(p95 * 1000, 1) if p95 is not None else None,
                                "promedio": round(self.lat_suma / self.lat_n * 1000, 2) if self.lat_n else None},
                "clasificaciones": {"total": n_clasif, "escaladas": self.clasif[True],
                                    "tasa_escalamiento": round(self.clasif[True] / n_clasif, 4) if n_clasif else 0.0,
                                    "confianza_media": round(self.clasif_conf_suma / n_clasif, 4) if n_clasif else None},
                "prevalidaciones_por_estado": dict(self.prevalidaciones),
                "decisiones": dict(self.decisiones),
            }

    def render_prometheus(self, modelo: dict, deriva: dict, integridad: dict | None, version_app: str) -> str:
        L: list[str] = []

        def definir(nombre: str, tipo: str, ayuda: str) -> None:
            L.append(f"# HELP {nombre} {ayuda}")
            L.append(f"# TYPE {nombre} {tipo}")

        def esc(v: str) -> str:
            return str(v).replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")

        with self._lock:
            definir("pedimento_http_requests_total", "counter", "Solicitudes HTTP por método, ruta y código")
            for (m, r, s), n in sorted(self.http.items()):
                L.append(f'pedimento_http_requests_total{{metodo="{m}",ruta="{esc(r)}",status="{s}"}} {n}')

            definir("pedimento_http_request_duration_seconds", "histogram", "Duración de las solicitudes HTTP")
            acumulado = 0
            for borde, c in zip(BUCKETS_LATENCIA, self.lat_cuentas, strict=False):
                acumulado += c
                L.append(f'pedimento_http_request_duration_seconds_bucket{{le="{borde}"}} {acumulado}')
            L.append(f'pedimento_http_request_duration_seconds_bucket{{le="+Inf"}} {self.lat_n}')
            L.append(f"pedimento_http_request_duration_seconds_sum {self.lat_suma:.6f}")
            L.append(f"pedimento_http_request_duration_seconds_count {self.lat_n}")

            definir("pedimento_clasificaciones_total", "counter", "Partidas clasificadas, por escalamiento al glosador")
            for escalada in (False, True):
                L.append(f'pedimento_clasificaciones_total{{escalada="{str(escalada).lower()}"}} {self.clasif[escalada]}')

            definir("pedimento_prevalidaciones_total", "counter", "Prevalidaciones completadas por estado")
            for estado, n in sorted(self.prevalidaciones.items()):
                L.append(f'pedimento_prevalidaciones_total{{estado="{esc(estado)}"}} {n}')

            definir("pedimento_decisiones_total", "counter", "Decisiones humanas registradas")
            for dec, n in sorted(self.decisiones.items()):
                L.append(f'pedimento_decisiones_total{{decision="{esc(dec)}"}} {n}')

        definir("pedimento_info", "gauge", "Versión de la aplicación y del modelo en servicio")
        L.append(f'pedimento_info{{version="{esc(version_app)}",modelo="{esc(modelo.get("version", ""))}",'
                 f'sha256="{esc(modelo.get("sha256", ""))}"}} 1')

        definir("pedimento_politica_sobrescrita", "gauge",
                "1 si la política de escalamiento en servicio difiere de la que la compuerta de calidad aprobó")
        L.append(f"pedimento_politica_sobrescrita {1 if modelo.get('politica_sobrescrita') else 0}")

        definir("pedimento_deriva_estado", "gauge", "Estado de deriva: -1 insuficiente, 0 ok, 1 advertencia, 2 alerta")
        L.append(f"pedimento_deriva_estado {ESTADOS_DERIVA[deriva['estado']]}")
        definir("pedimento_deriva_psi", "gauge", "PSI de la ventana en operación contra la referencia del modelo")
        for var, clave in (("confianza", "psi_confianza"), ("cobertura", "psi_cobertura")):
            if deriva.get(clave) is not None:
                L.append(f'pedimento_deriva_psi{{variable="{var}"}} {deriva[clave]}')
        definir("pedimento_deriva_ventana_observaciones", "gauge", "Observaciones en la ventana de deriva")
        L.append(f"pedimento_deriva_ventana_observaciones {deriva['observaciones']}")

        if integridad is not None:
            definir("pedimento_auditoria_integra", "gauge", "1 si la cadena de hashes de la auditoría es íntegra, 0 si no")
            L.append(f"pedimento_auditoria_integra {1 if integridad['integra'] else 0}")
            definir("pedimento_auditoria_eventos", "gauge", "Eventos encadenados en la bitácora de auditoría")
            L.append(f"pedimento_auditoria_eventos {integridad.get('eventos_actuales', integridad['eventos'])}")
            definir("pedimento_auditoria_verificacion_edad_segundos", "gauge",
                    "Antigüedad de la última verificación completa de la cadena (se reutiliza unos segundos)")
            L.append(f"pedimento_auditoria_verificacion_edad_segundos {integridad.get('verificado_hace_s', 0)}")

        definir("pedimento_uptime_seconds", "gauge", "Segundos desde el inicio del proceso")
        L.append(f"pedimento_uptime_seconds {time.time() - self._inicio:.1f}")
        return "\n".join(L) + "\n"


_PROPIAS = {"/api/health", "/api/modelo", "/api/catalogo", "/api/clasificar", "/api/extraer", "/api/validar",
            "/api/prevalidar", "/api/decisiones", "/api/auditoria", "/api/auditoria/integridad", "/api/metricas",
            "/api/monitoreo", "/api/ejemplos", "/api/roi/escenarios", "/api/roi", "/api/roi/sensibilidad",
            "/api/openapi.json", "/api/docs", "/metrics"}


def ruta_normalizada(path: str) -> str:
    """Ruta con cardinalidad acotada para etiquetas de métricas (sin identificadores)."""
    if path in _PROPIAS:
        return path
    if path.startswith("/api/auditoria/"):
        return "/api/auditoria/{pid}"
    return "otras"
