# ---------------------------------------------------------------------------
# Pedimento Seguro · Backend (API REST + modelo de clasificación)
# Construir:  docker build -t pedimento-seguro-api ./backend
# Ejecutar:   docker run --rm -p 8000:8000 pedimento-seguro-api
# ---------------------------------------------------------------------------
ARG BASE_IMAGE=python:3.13-slim
FROM ${BASE_IMAGE}

# Commit que origina la imagen (lo inyecta CI). Sin él, el linaje del modelo declara commit "desconocido" y árbol sucio.
ARG GIT_SHA=""

LABEL org.opencontainers.image.title="pedimento-seguro-api" \
      org.opencontainers.image.description="API de prevalidación de pedimentos asistida por IA" \
      org.opencontainers.image.version="2.0.0" \
      org.opencontainers.image.revision="${GIT_SHA}"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    HOME=/tmp \
    GIT_SHA=${GIT_SHA}

WORKDIR /app

# 1) Dependencias primero para aprovechar la caché de capas
COPY requirements.txt .
RUN pip install -r requirements.txt

# 2) Código, datos de entrenamiento y ejemplos
COPY app ./app
COPY ml ./ml
COPY samples ./samples

# 3) Pipeline de datos → entrenamiento → evaluación → compuerta de calidad (y no regresión contra producción).
#    Si algún criterio falla, el build falla: una imagen con un modelo que no pasó la compuerta no llega a existir.
RUN python -m ml.pipeline todo --sin-registro --contra-produccion > /app/ml/pipeline.log 2>&1 \
    || (cat /app/ml/pipeline.log; exit 1)
RUN mkdir -p /app/data && chown -R 10001:10001 /app/data

# 4) Ejecutar sin privilegios de root
USER 10001:10001

ENV APP_ENV=contenedor \
    MODEL_PATH=/app/ml/artefactos/modelo.joblib \
    DB_PATH=/app/data/auditoria.db \
    PORT=8000 \
    WEB_CONCURRENCY=1

EXPOSE 8000
VOLUME ["/app/data"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/api/health' % os.environ.get('PORT','8000'), timeout=4)" || exit 1

# WEB_CONCURRENCY=1: las métricas Prometheus y la ventana de deriva viven en memoria por proceso; con varios
# workers cada scrape vería solo una parte del tráfico. Para escalar use réplicas (cada una con su /metrics).
# PORT lo inyectan plataformas como Cloud Run, Render o Azure Container Apps
CMD ["sh", "-c", "exec python -m uvicorn app.main:app --host 0.0.0.0 --port ${PORT} --workers ${WEB_CONCURRENCY} --proxy-headers --forwarded-allow-ips='*'"]
