# ---------------------------------------------------------------------------
# Pedimento Seguro · Backend (API REST + modelo de clasificación)
# Construir:  docker build -t pedimento-seguro-api ./backend
# Ejecutar:   docker run --rm -p 8000:8000 pedimento-seguro-api
# ---------------------------------------------------------------------------
ARG BASE_IMAGE=python:3.13-slim
FROM ${BASE_IMAGE}

LABEL org.opencontainers.image.title="pedimento-seguro-api" \
      org.opencontainers.image.description="API de prevalidación de pedimentos asistida por IA" \
      org.opencontainers.image.version="1.0.0"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    HOME=/tmp

WORKDIR /app

# 1) Dependencias primero para aprovechar la caché de capas
COPY requirements.txt .
RUN pip install -r requirements.txt

# 2) Código, datos de entrenamiento y ejemplos
COPY app ./app
COPY ml ./ml
COPY samples ./samples

# 3) El modelo se entrena durante el build: la imagen es reproducible a partir del código
RUN python -m ml.entrenar > /app/ml/entrenamiento.log \
    && mkdir -p /app/data \
    && chown -R 10001:10001 /app/data

# 4) Ejecutar sin privilegios de root
USER 10001:10001

ENV APP_ENV=contenedor \
    MODEL_PATH=/app/ml/artefactos/modelo.joblib \
    DB_PATH=/app/data/auditoria.db \
    PORT=8000 \
    WEB_CONCURRENCY=2

EXPOSE 8000
VOLUME ["/app/data"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/api/health' % os.environ.get('PORT','8000'), timeout=4)" || exit 1

# PORT lo inyectan plataformas como Cloud Run, Render o Azure Container Apps
CMD ["sh", "-c", "exec python -m uvicorn app.main:app --host 0.0.0.0 --port ${PORT} --workers ${WEB_CONCURRENCY} --proxy-headers --forwarded-allow-ips='*'"]
