#!/usr/bin/env bash
# Reproduce la evidencia de operación: dos escenarios (limpio y ruidoso), cada uno contra una API y una base nuevas,
# más la demostración de manipulación de la auditoría y la exportación de retroalimentación humana.
# Uso:  bash scripts/simulacion_completa.sh [DIRECTORIO_SALIDA]        (requiere Python con las dependencias del backend)
set -euo pipefail
RAIZ="$(cd "$(dirname "$0")/.." && pwd)"
SALIDA="${1:-$RAIZ/docs/evidencias/fase3/operacion}"
PUERTO="${PUERTO_SIM:-8000}"
TMP="$(mktemp -d)"
trap 'kill "${PID:-0}" 2>/dev/null || true; rm -rf "$TMP"' EXIT

for escenario in limpio ruidoso; do
  echo "=================== escenario: $escenario"
  if curl -fsS "http://localhost:$PUERTO/api/health" >/dev/null 2>&1; then
    echo "ERROR: ya hay un servidor en el puerto $PUERTO; los escenarios deben correr contra una API nueva." >&2; exit 1
  fi
  # exec: el PID guardado es el de uvicorn (no el de un subshell), para poder detenerlo de verdad
  (cd "$RAIZ/backend" && DB_PATH="$TMP/$escenario.db" APP_ENV=produccion-simulada \
     exec python3 -m uvicorn app.main:app --port "$PUERTO" > "$TMP/api_$escenario.log" 2>&1) &
  PID=$!
  for _ in $(seq 1 30); do curl -fsS "http://localhost:$PUERTO/api/health" >/dev/null 2>&1 && break; sleep 0.5; done
  banderas=""; [ "$escenario" = limpio ] && banderas="--sin-ruido"
  python3 "$RAIZ/scripts/simular_operacion.py" --api "http://localhost:$PUERTO" --salida "$SALIDA/$escenario" $banderas
  kill "$PID"; wait "$PID" 2>/dev/null || true
  cp "$TMP/$escenario.db" "$SALIDA/$escenario/auditoria_simulada.db"
done

echo "=================== manipulación de la auditoría"
(cd "$RAIZ/backend" && python3 ../scripts/demo_auditoria_manipulada.py "$SALIDA/ruidoso/auditoria_simulada.db" \
   "$SALIDA/auditoria_manipulacion.json") | tee "$SALIDA/auditoria_manipulacion.log"

echo "=================== retroalimentación humana"
(cd "$RAIZ/backend" && python3 -m ml.pipeline exportar-retroalimentacion --db "$SALIDA/ruidoso/auditoria_simulada.db" \
   --salida "$SALIDA/retroalimentacion_exportada.csv") | tee "$SALIDA/retroalimentacion_resumen.json"
