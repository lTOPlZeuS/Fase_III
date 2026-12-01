# Pedimento Seguro · Prevalidación de pedimentos asistida por IA

Proyecto Fases II y III · Gestión de proyectos de inteligencia artificial · Universidad Tecmilenio
Autor: Jesús Antonio Rocha Vicente · Noviembre 2026

La **Fase II** entregó el prototipo (API, modelo, reglas, interfaz y auditoría). La **Fase III** lo lleva a
operación: pipeline MLOps reproducible con compuerta de calidad, registro de modelos versionado en Git,
CI/CD con GitOps, monitoreo con detección de deriva y auditoría con cadena de hashes. Ver
[Fase III · pipeline MLOps + GitOps](#fase-iii--pipeline-mlops--gitops).

Prototipo funcional y desplegable del copiloto descrito en el business case de la Fase I: lee la
factura comercial, **sugiere la fracción arancelaria** de cada partida con su confianza y
justificación, **valida de forma cruzada** la factura contra el borrador del pedimento y deja un
**registro de auditoría** de cada decisión humana. La IA nunca transmite ni firma: el analista
valida y el agente aduanal firma.

> La organización (Grupo Aduanal Frontera) y el catálogo de fracciones son **ilustrativos**.
> Antes de un uso real, verificar fracciones, NICO y regulaciones contra la TIGIE vigente.

![Interfaz: prevalidación con discrepancias](docs/evidencias/03_prevalidacion_con_errores.png)

## Arquitectura

```mermaid
flowchart LR
    U[Analista / glosador<br>navegador] -->|HTTP :8080| W[Contenedor web<br>Starlette · HTML/JS]
    U -->|fetch JSON · CORS<br>HTTP :8000| A[Contenedor api<br>Starlette + Uvicorn]
    W -.->|"/config.js con API_BASE_URL"| U
    subgraph api [Backend]
      A --> E[Extractor de facturas<br>texto / PDF]
      A --> C[Clasificador<br>TF-IDF + regresión logística]
      A --> V[Motor de reglas<br>R01–R14]
      A --> R[Modelo ROI Fase I]
      A --> D[(SQLite · auditoría<br>volumen /app/data)]
    end
```

| Componente | Tecnología | Responsabilidad |
|---|---|---|
| `frontend/` | HTML + CSS + JavaScript sin dependencias, servido por Starlette | Interfaz de prevalidación, clasificador, ROI, auditoría y estado del sistema |
| `backend/app/` | Python 3.13, Starlette 1.7, Uvicorn, Pydantic 2 | API REST, validación de entradas, orquestación y auditoría |
| `backend/ml/` | scikit-learn 1.9 | Generación de datos, entrenamiento y evaluación del modelo |
| `docker-compose.yml` | Docker Compose | Levanta los dos servicios con red, volumen y healthchecks |

El frontend y el backend solo se comunican por la API REST (JSON). La URL del backend se inyecta
en tiempo de ejecución (`API_BASE_URL`), por lo que la misma imagen sirve en local y en la nube.

## Inicio rápido (Docker)

Requisitos: Docker 24+ con Docker Compose v2.

```bash
git clone https://github.com/lTOPlZeuS/Fase_III.git
cd Fase_III
cp .env.example .env            # opcional: ajustar puertos u orígenes
docker compose up --build -d --wait
```

- Interfaz web: <http://localhost:8080>
- API: <http://localhost:8000/api/health>
- Documentación interactiva (Swagger): <http://localhost:8000/api/docs>
- Prueba de humo: `bash scripts/smoke_test.sh`

Para detener: `docker compose down` (agrega `-v` para borrar la auditoría).

### Solo el backend

```bash
docker build -t pedimento-seguro-api ./backend
docker run --rm -p 8000:8000 pedimento-seguro-api
```

## Ejecución local sin Docker

```bash
cd backend
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
python -m ml.entrenar                               # genera ml/artefactos/modelo.joblib
python -m pytest                                    # 223 pruebas
uvicorn app.main:app --reload --port 8000

# en otra terminal
cd frontend && pip install -r requirements.txt
API_BASE_URL=http://localhost:8000 uvicorn server:app --port 8080
```

## API

| Método | Ruta | Descripción |
|---|---|---|
| GET | `/api/health` | Estado del servicio, modelo y base de datos |
| GET | `/api/modelo` | Algoritmo, umbrales y métricas de evaluación |
| GET | `/api/catalogo` | Fracciones, unidad de medida, RRNA y sectores sensibles |
| POST | `/api/clasificar` | Sugerencia de fracción (top-k, confianza, justificación, escalamiento) |
| POST | `/api/extraer` | Datos estructurados de una factura (JSON `{texto}` o archivo PDF/TXT) |
| POST | `/api/validar` | Reglas de validación cruzada factura vs. pedimento |
| POST | `/api/prevalidar` | Flujo completo + registro en auditoría |
| POST | `/api/decisiones` | Decisión humana: aceptar, corregir o rechazar |
| GET | `/api/auditoria`, `/api/auditoria/{id}` | Trazabilidad de prevalidaciones y decisiones |
| GET | `/api/metricas` | Uso y alerta de sesgo de automatización (riesgo R3) |
| GET/POST | `/api/roi/escenarios`, `/api/roi`, `/api/roi/sensibilidad` | Modelo financiero de la Fase I |
| GET | `/api/ejemplos` | Casos de demostración |
| GET | `/api/openapi.json`, `/api/docs` | Especificación OpenAPI 3.1 y Swagger UI |

Ejemplo:

```bash
curl -X POST http://localhost:8000/api/clasificar \
  -H "Content-Type: application/json" \
  -d '{"descripcion": "Válvula solenoide de latón 1/2 pulgada 24VDC"}'
```

## Modelo y resultados

| Conjunto de evaluación | Métrica | Resultado |
|---|---|---|
| Casos redactados a mano (80) | Exactitud top-1 / top-3 | 97.5 % / 100 % |
| Casos redactados a mano | Precisión en partidas no escaladas | 100 % |
| Mercancías fuera del catálogo (20) | Escaladas al glosador | 100 % |
| Prueba sintética (560) | Exactitud | 100 % (optimista: misma distribución que el entrenamiento) |
| Modelo financiero | ROI, VPN, TIR y recuperación vs. Excel Fase I | Idénticos (diferencia < 0.01 MXN) |

Detalle en `docs/evidencias/metricas_modelo.json` y en el documento de validación y pruebas.

## Fase III · pipeline MLOps + GitOps

Todo lo que corre en CI se puede reproducir en local con el mismo comando (`make help` lista los objetivos).

```mermaid
flowchart LR
    P[Pull request] --> CI
    subgraph CI [CI · ci.yml]
      L[ruff] --> T[223 pruebas] --> D[Pruebas de datos<br>D01–D09] --> M[Entrenar + evaluar<br>compuerta G01–G13] --> R[Reproducibilidad<br>del modelo registrado]
      R --> C[Imágenes + prueba de humo<br>17 verificaciones]
    end
    CI -->|merge a main| CD
    subgraph CD [CD · cd.yml]
      I[Imágenes GHCR<br>etiqueta sha-commit] --> S[gitops_promote.py staging<br>escribe el estado deseado en Git]
    end
    S --> G[(Git: deploy/k8s)]
    G -->|Argo CD sincroniza| ST[Staging]
    ST -->|promover-produccion.yml<br>PR + aprobación del entorno + CODEOWNERS| G
    G -->|Argo CD sincroniza| PR[Producción]
    M -. registro de modelos .-> G
```

### Pipeline de datos y modelo (`python -m ml.pipeline`, desde `backend/`)

| Comando | Qué hace |
|---|---|
| `datos` | Pruebas de datos D01–D09: esquema, etiquetas válidas, balance, duplicados, fuga entre conjuntos |
| `entrenar` / `evaluar` | Entrena con `ml/params.yaml` (única fuente de verdad) y evalúa en validación y prueba |
| `compuerta` | Compuerta de calidad G01–G13 (exactitud, errores silenciosos, fuera de catálogo, no regresión contra producción); código de salida 1 bloquea el pipeline |
| `registrar` / `promover` / `revertir` | Registro de modelos en Git (`ml/registro/registro.json`): candidato → staging → producción → archivado; la promoción es idempotente y la reversión es un commit |
| `verificar` | Reconstruye el modelo desde el repositorio y comprueba que el hash de los pesos coincide con el registrado |
| `experimentos` | Barrido de hiperparámetros y de la política de escalamiento (selección solo en validación, bootstrap pareado, regla de parsimonia) |
| `exportar-retroalimentacion` | Exporta las correcciones del analista como datos para reentrenar (humano en el circuito) |
| `todo` | Datos → entrenar → evaluar → compuerta → registrar |

Cada versión registrada guarda su **linaje**: huella de datos y parámetros, hash de los pesos, commit de Git, si el
árbol de trabajo estaba limpio y el entorno. La política de escalamiento (umbral de confianza, margen, cobertura)
viaja **dentro del artefacto del modelo**; si un despliegue la sobrescribe con variables de entorno, el servicio lo
declara en `/api/monitoreo` y en la métrica `pedimento_politica_sobrescrita`.

### CI/CD y GitOps

| Archivo | Función |
|---|---|
| `.github/workflows/ci.yml` | Lint, pruebas, pruebas de datos, compuerta de calidad, reproducibilidad, imágenes y prueba de humo; análisis de seguridad no bloqueante |
| `.github/workflows/cd.yml` | Publica imágenes con etiqueta inmutable `sha-<commit>` (nunca `latest`) y escribe el estado deseado de **staging** en Git; no despliega |
| `.github/workflows/promover-produccion.yml` | Abre un pull request que lleva a producción lo que ya está en staging; exige aprobación del entorno `production` |
| `.github/workflows/retrain.yml` | Reentrenamiento programado o manual; abre un pull request, **nunca promueve solo** |
| `deploy/k8s/` | Kustomize: `base/` y `overlays/{staging,production}` |
| `deploy/argocd/` | Aplicaciones de Argo CD con `automated sync` y `selfHeal`; el clúster converge a lo que dice Git |
| `deploy/monitoring/` | Configuración de Prometheus y reglas de alerta (`page` para auditoría rota y deriva en alerta; `ticket` para advertencias) |
| `scripts/gitops_promote.py` | Escribe etiquetas y versión de modelo en un overlay; rechaza `latest`, etiquetas mal formadas y producción sin pasar por staging |
| `scripts/ci_local.sh` | CI completo en local con servidores nativos y prueba de humo; guarda los registros en `docs/evidencias/fase3/ci/` |

Reversión: es un `git revert` del commit de promoción; Argo CD devuelve el clúster al estado anterior. El modelo se
revierte con `python -m ml.pipeline revertir`.

Configuración requerida en GitHub (una vez): proteger `main` (revisión obligatoria y CODEOWNERS) permitiendo que
`github-actions[bot]` la omita para el commit de promoción a staging (`cd.yml` escribe ahí con un push directo; producción
siempre va por pull request), crear el entorno `production` con revisores requeridos y permitir a Actions abrir pull requests. Los workflows, Kustomize y Argo CD apuntan al repositorio
<https://github.com/lTOPlZeuS/Fase_III> y a las imágenes `ghcr.io/ltoplzeus/pedimento-seguro-{api,web}`.

### Operación y monitoreo

- **Métricas:** `/metrics` (Prometheus) y `/api/monitoreo` (estado del modelo, deriva, integridad de la auditoría).
- **Deriva:** PSI de confianza y de cobertura, χ² de la mezcla de clases y z de dos proporciones para escalamiento.
  Solo `PSI ≥ 0.25` genera *alerta*; el resto es *advertencia*.
- **Auditoría:** cadena de hashes SHA-256 verificable (`/api/auditoria/integridad`). El recorte de la cola solo se
  detecta con un ancla externa (documentado).
- **Sesgo de automatización (R3):** prueba binomial contra el error esperado del modelo (α = 0.05), compartida por la
  API y el exportador.
- **Simulación:** `make simulacion` reproduce la operación sintética (tráfico limpio y ruidoso, auditoría manipulada,
  simulacro de reversión) y deja la evidencia en `docs/evidencias/fase3/`.

### Comandos útiles

```bash
make ci            # lint + pruebas + datos + compuerta + reproducibilidad (sin servidores)
make ci-local      # CI completo con servidores nativos y prueba de humo
make experimentos  # barrido de hiperparámetros y política
make estado        # registro de modelos
make simulacion    # simulación de operación
```

Una versión de modelo se nombra `<fecha>-<huella>`. Si el registro ya contiene una versión con la misma huella
(datos + parámetros + política + entorno), reconstruir el modelo otro día **conserva ese nombre**: así la
reproducibilidad se verifica contra la versión registrada y el reentrenamiento semanal no abre candidatos duplicados.

## Estructura

```
pedimento-seguro/
├── backend/            API, modelo, reglas, pruebas (Dockerfile propio)
│   ├── app/            main.py, clasificador.py, extractor.py, validador.py, roi.py, auditoria.py…
│   ├── ml/             params.yaml, pipeline/ (MLOps), registro/ (modelos versionados), data/
│   ├── samples/        facturas y pedimentos de ejemplo
│   └── tests/          221 pruebas automatizadas (pytest)
├── frontend/           interfaz web (Dockerfile propio)
├── scripts/            smoke_test.sh, ci_local.sh, gitops_promote.py, simular_operacion.py…
├── deploy/             Kustomize (base y overlays), Argo CD, Prometheus
├── docs/evidencias/    capturas, reportes de pruebas y bitácoras de ejecución (fase3/ = esta fase)
├── docker-compose.yml  orquestación local
├── render.yaml         despliegue en Render (PaaS)
├── Makefile            los mismos pasos que corre CI
└── .github/            workflows (CI, CD, promoción, reentrenamiento), CODEOWNERS, Dependabot
```

## Despliegue en la nube

Ver el **Manual de despliegue** (Word/PDF) entregado con el proyecto. Resumen de opciones:

- **Render (PaaS):** `render.yaml` crea los dos servicios desde los Dockerfiles.
- **Google Cloud Run / Azure Container Apps:** construir y publicar las imágenes en un registro y
  desplegar cada servicio con su variable `PORT`, `CORS_ORIGINS` y `API_BASE_URL`.
- **Máquina virtual con Docker:** `docker compose up -d` detrás de un proxy con HTTPS.

## Limitaciones conocidas

- El clasificador es un modelo clásico entrenado con datos sintéticos; sustituye al LLM con RAG del
  business case y se conecta por la misma interfaz (`ClasificadorBase`).
- El extractor espera facturas con etiquetas y una tabla de partidas; los PDF escaneados requieren OCR.
- SQLite basta para un piloto con una sola instancia; para varias réplicas usar una base administrada. Por eso la API
  se despliega con **una réplica** (estrategia `Recreate`) y `WEB_CONCURRENCY=1` (las métricas son por proceso).
- Los workflows y manifiestos se validaron de forma estructural (pruebas en `tests/test_despliegue.py`) y sus pasos se
  ejecutaron en local con `scripts/ci_local.sh`; no se han ejecutado en GitHub Actions ni aplicado en un clúster. Los
  trabajos de análisis de seguridad no se han probado y por eso no bloquean.
- El tráfico, los analistas y la deriva de la simulación son sintéticos; las cifras de operación demuestran el
  mecanismo, no el desempeño con datos reales.
- La prueba de sesgo de automatización tiene poca potencia con pocas decisiones; se recomienda sembrar casos de control
  conocidos como mejora futura.
- No incluye autenticación de usuarios; en producción se colocaría detrás de un proveedor de identidad.
# EXAMPLE
