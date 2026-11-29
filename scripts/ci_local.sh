#!/usr/bin/env bash
# Ejecuta en local los mismos pasos que .github/workflows/ci.yml y guarda un registro por paso.
# No puede ejecutar los pasos que requieren Docker (construcción de imágenes, docker compose) ni el análisis de
# seguridad: en su lugar levanta la API y el frontend de forma nativa y corre la misma prueba de humo.
# Uso:  bash scripts/ci_local.sh [DIRECTORIO_DE_REGISTROS]
set -uo pipefail
RAIZ="$(cd "$(dirname "$0")/.." && pwd)"
SALIDA="${1:-$RAIZ/docs/evidencias/fase3/ci}"
mkdir -p "$SALIDA"
rm -f "$SALIDA"/[0-9][0-9]_*.log "$SALIDA/resumen.txt"
cd "$RAIZ"
export GIT_SHA="${GIT_SHA:-$(git rev-parse HEAD)}"
TMP="$(mktemp -d)"
trap 'kill ${API_PID:-0} ${WEB_PID:-0} 2>/dev/null || true; rm -rf "$TMP"' EXIT

FALLAS=0
RESUMEN="$SALIDA/resumen.txt"
{
  echo "CI local · commit $GIT_SHA · $(date -u +%Y-%m-%dT%H:%M:%SZ) · python $(python3 --version | cut -d' ' -f2)"
  printf '%-4s %-62s %-7s %s\n' "Paso" "Descripción" "Estado" "Segundos"
} > "$RESUMEN"

paso() {  # paso NN "descripción" comando...
  local n="$1" desc="$2"; shift 2
  local log="$SALIDA/${n}_$(echo "$desc" | python3 -c 'import sys,unicodedata as u,re;t=u.normalize("NFKD",sys.stdin.read());print(re.sub(r"[^A-Za-z0-9]+","_",t.encode("ascii","ignore").decode()).strip("_")[:40])').log"
  local t0=$SECONDS
  echo "▶ $n $desc"
  if "$@" > "$log" 2>&1; then estado="PASA"; else estado="FALLA"; FALLAS=$((FALLAS+1)); tail -15 "$log"; fi
  sed -i 's/\x1b\[[0-9;]*m//g' "$log"          # registros legibles: sin códigos de color
  printf '%-4s %-62s %-7s %s\n' "$n" "$desc" "$estado" "$((SECONDS-t0))" >> "$RESUMEN"
  echo "  $estado ($((SECONDS-t0)) s)"
}

paso 01 "Análisis estático (make lint)"                           make -s lint
paso 02 "Pruebas de la suite completa (make test)"                make -s test
paso 03 "Pruebas de datos (make datos)"                           make -s datos
paso 04 "Entrenamiento, evaluación y compuerta (make modelo)"     make -s modelo
paso 05 "Reproducibilidad del modelo (make reproducibilidad)"     make -s reproducibilidad
paso 06 "Estado del registro de modelos (make estado)"            make -s estado

levantar() {
  (cd "$RAIZ/backend" && DB_PATH="$TMP/ci.db" APP_ENV=ci-local CORS_ORIGINS=http://localhost:8080 \
     exec python3 -m uvicorn app.main:app --port 8000 > "$TMP/api.log" 2>&1) & API_PID=$!
  (cd "$RAIZ/frontend" && API_BASE_URL=http://localhost:8000 \
     exec python3 -m uvicorn server:app --port 8080 > "$TMP/web.log" 2>&1) & WEB_PID=$!
  for _ in $(seq 1 40); do curl -fsS http://localhost:8000/api/health >/dev/null 2>&1 \
     && curl -fsS http://localhost:8080/healthz >/dev/null 2>&1 && return 0; sleep 0.5; done
  cat "$TMP/api.log" "$TMP/web.log"; return 1
}
paso 07 "Levantar API y frontend nativos (sustituye a docker compose)" levantar
VERSION_MODELO="$(cd backend && python3 -m ml.pipeline version 2>/dev/null)"
paso 08 "Prueba de humo de extremo a extremo (17 verificaciones; 18 con MODELO_ESPERADO)"   env MODELO_ESPERADO="$VERSION_MODELO" bash scripts/smoke_test.sh

{
  echo
  echo "No ejecutado aquí: construcción de imágenes y docker compose (sin daemon Docker), pip-audit y Trivy (sin red),"
  echo "workflows en GitHub Actions y sincronización de Argo CD. Ver README, sección CI/CD."
  [ "$FALLAS" -eq 0 ] && echo "RESULTADO: todos los pasos pasaron." || echo "RESULTADO: $FALLAS paso(s) fallaron."
} >> "$RESUMEN"
cat "$RESUMEN"
exit "$FALLAS"
