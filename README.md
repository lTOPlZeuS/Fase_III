# Pedimento Seguro · Prevalidación de pedimentos asistida por IA

Proyecto Fase II · Gestión de proyectos de inteligencia artificial · Universidad Tecmilenio
Autor: Jesús Antonio Rocha Vicente · Noviembre 2026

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
git clone https://github.com/<tu-usuario>/pedimento-seguro.git
cd pedimento-seguro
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
python -m pytest                                    # 85 pruebas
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

## Estructura

```
pedimento-seguro/
├── backend/            API, modelo, reglas, pruebas (Dockerfile propio)
│   ├── app/            main.py, clasificador.py, extractor.py, validador.py, roi.py, auditoria.py…
│   ├── ml/             generar_dataset.py, entrenar.py, data/
│   ├── samples/        facturas y pedimentos de ejemplo
│   └── tests/          85 pruebas automatizadas (pytest)
├── frontend/           interfaz web (Dockerfile propio)
├── scripts/            smoke_test.sh, casos_extremos_contenedor.sh
├── docs/evidencias/    capturas, reportes de pruebas y bitácoras de ejecución
├── docker-compose.yml  orquestación local
├── render.yaml         despliegue en Render (PaaS)
└── .github/workflows/  CI: pruebas, build de imágenes y prueba de humo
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
- SQLite basta para un piloto con una sola instancia; para varias réplicas usar una base administrada.
- No incluye autenticación de usuarios; en producción se colocaría detrás de un proveedor de identidad.
