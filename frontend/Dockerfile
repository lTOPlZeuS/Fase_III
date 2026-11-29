# ---------------------------------------------------------------------------
# Pedimento Seguro · Frontend (aplicación web estática + /config.js)
# Construir:  docker build -t pedimento-seguro-web ./frontend
# Ejecutar:   docker run --rm -p 8080:8080 -e API_BASE_URL=http://localhost:8000 pedimento-seguro-web
# ---------------------------------------------------------------------------
ARG BASE_IMAGE=python:3.13-slim
FROM ${BASE_IMAGE}

LABEL org.opencontainers.image.title="pedimento-seguro-web" \
      org.opencontainers.image.version="2.0.0"

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 HOME=/tmp
WORKDIR /web

COPY requirements.txt .
RUN pip install -r requirements.txt
COPY server.py .
COPY static ./static

USER 10001:10001
ENV PORT=8080 API_BASE_URL=http://localhost:8000
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/healthz' % os.environ.get('PORT','8080'), timeout=4)" || exit 1

CMD ["sh", "-c", "exec python -m uvicorn server:app --host 0.0.0.0 --port ${PORT} --proxy-headers --forwarded-allow-ips='*'"]
