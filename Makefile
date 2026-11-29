# Pedimento Seguro · tareas de desarrollo y CI. Los workflows de GitHub Actions llaman a estos mismos objetivos,
# de modo que lo que corre en CI se puede reproducir en local con el mismo comando.
SHELL := /bin/bash
PY ?= python3
BACKEND := backend
# ruff como módulo de Python si está instalado con pip (CI); si no, el ejecutable `ruff` del PATH.
RUFF ?= $(shell $(PY) -m ruff --version >/dev/null 2>&1 && echo "$(PY) -m ruff" || echo ruff)
export GIT_SHA ?= $(shell git rev-parse HEAD 2>/dev/null)

.PHONY: help instalar lint test datos modelo reproducibilidad estado experimentos smoke ci ci-local simulacion clean

help:  ## Muestra esta ayuda
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-17s %s\n", $$1, $$2}'

instalar:  ## Instala dependencias de ejecución y desarrollo
	$(PY) -m pip install -r $(BACKEND)/requirements-dev.txt

lint:  ## Análisis estático (ruff) de backend y scripts
	$(RUFF) check --config $(BACKEND)/pyproject.toml $(BACKEND) scripts

test:  ## Suite de pruebas completa
	cd $(BACKEND) && $(PY) -m pytest -q

datos:  ## Pruebas de datos: esquema, etiquetas, balance, duplicados y fuga
	cd $(BACKEND) && $(PY) -m ml.pipeline datos

modelo:  ## Entrena, evalúa y aplica la compuerta de calidad (incluye no regresión contra producción)
	cd $(BACKEND) && $(PY) -m ml.pipeline todo --sin-registro --contra-produccion

reproducibilidad:  ## El modelo construido se reproduce a partir del repositorio (si ya está registrado)
	cd $(BACKEND) && $(PY) -m ml.pipeline verificar --omitir-si-no-registrada

estado:  ## Registro de modelos (candidato, staging, producción)
	cd $(BACKEND) && $(PY) -m ml.pipeline estado

experimentos:  ## Barrido de hiperparámetros y política de escalamiento
	cd $(BACKEND) && $(PY) -m ml.pipeline experimentos

smoke:  ## Prueba de humo contra una API ya levantada (API=http://localhost:8000 WEB=http://localhost:8080)
	bash scripts/smoke_test.sh $(API) $(WEB)

ci: lint test datos modelo reproducibilidad  ## Los pasos de CI que no requieren servidores ni Docker

ci-local:  ## CI completo en local (incluye servidores nativos y prueba de humo); guarda registros en docs/evidencias/fase3/ci/
	bash scripts/ci_local.sh

simulacion:  ## Reproduce la simulación de operación y su evidencia
	bash scripts/simulacion_completa.sh

clean:  ## Borra artefactos generados (no toca el registro de modelos)
	rm -rf $(BACKEND)/ml/artefactos $(BACKEND)/ml/reportes $(BACKEND)/.pytest_cache $(BACKEND)/.ruff_cache
