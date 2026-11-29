#!/usr/bin/env bash
# Prueba de humo de extremo a extremo contra los contenedores en ejecución.
# Uso: bash scripts/smoke_test.sh [URL_API] [URL_WEB]
set -uo pipefail

API="${1:-http://localhost:8000}"
WEB="${2:-http://localhost:8080}"
ORIGEN="${3:-http://localhost:8080}"
FALLAS=0
TOTAL=0

ok()    { TOTAL=$((TOTAL+1)); printf '  \033[32mPASA\033[0m  %s\n' "$1"; }
falla() { TOTAL=$((TOTAL+1)); FALLAS=$((FALLAS+1)); printf '  \033[31mFALLA\033[0m %s\n' "$1"; }
json()  { python3 -c "import sys,json; d=json.load(sys.stdin); print($1)"; }

echo "Prueba de humo · API=$API · WEB=$WEB"

# 1. Salud del backend
H=$(curl -fsS "$API/api/health") && [ "$(echo "$H" | json 'd["status"]')" = "ok" ] \
  && ok "GET /api/health → status ok, modelo y base de datos disponibles" || falla "GET /api/health"

# 2. Modelo cargado con métricas
M=$(curl -fsS "$API/api/modelo") && [ "$(echo "$M" | json 'd["clases"]')" = "20" ] \
  && ok "GET /api/modelo → 20 fracciones, top-1 casos reales $(echo "$M" | json 'd["metricas"]["casos_reales"]["exactitud_top1"]')" \
  || falla "GET /api/modelo"

# 3. Clasificación
C=$(curl -fsS -X POST "$API/api/clasificar" -H 'Content-Type: application/json' \
     -d '{"descripcion":"Laptop 14 pulgadas Intel Core i5 16GB"}')
[ "$(echo "$C" | json 'd["fraccion_sugerida"]')" = "8471.30.01" ] \
  && ok "POST /api/clasificar → 8471.30.01 (confianza $(echo "$C" | json 'd["confianza"]'))" || falla "POST /api/clasificar"

# 4. Prevalidación de los tres casos de ejemplo
EJ=$(curl -fsS "$API/api/ejemplos")
for i in 0 1 2; do
  CUERPO=$(echo "$EJ" | python3 -c "import sys,json; e=json.load(sys.stdin)['ejemplos'][$i]; print(json.dumps({'texto_factura':e['texto_factura'],'pedimento':e['pedimento']}))")
  NOMBRE=$(echo "$EJ" | json "d['ejemplos'][$i]['nombre']")
  R=$(curl -fsS -X POST "$API/api/prevalidar" -H 'Content-Type: application/json' -d "$CUERPO") \
    && ok "POST /api/prevalidar [$NOMBRE] → $(echo "$R" | json 'd["estado"]')" || falla "POST /api/prevalidar [$NOMBRE]"
  [ $i -eq 0 ] && PID=$(echo "$R" | json 'd["prevalidacion_id"]')
done

# 5. Decisión humana y auditoría
D=$(curl -fsS -X POST "$API/api/decisiones" -H 'Content-Type: application/json' \
     -d "{\"prevalidacion_id\":\"$PID\",\"partida\":1,\"decision\":\"aceptar\",\"valor_sugerido\":\"8471.30.01\",\"usuario\":\"smoke-test\"}") \
  && ok "POST /api/decisiones → registrada" || falla "POST /api/decisiones"
A=$(curl -fsS "$API/api/auditoria/$PID") && [ "$(echo "$A" | json 'len(d["decisiones"])')" -ge 1 ] \
  && ok "GET /api/auditoria/{id} → trazabilidad con decisión humana" || falla "GET /api/auditoria/{id}"

# 6. Modelo financiero (debe coincidir con el Excel de la Fase I)
ROI=$(curl -fsS "$API/api/roi/escenarios" | json 'round(d["base"]["indicadores"]["roi_3_anios"],4)')
[ "$ROI" = "1.2296" ] && ok "GET /api/roi/escenarios → ROI base 122.96 % (igual al Excel)" || falla "ROI base = $ROI"

# 7. Errores controlados
COD=$(curl -s -o /dev/null -w '%{http_code}' -X POST "$API/api/clasificar" -H 'Content-Type: application/json' -d '{"descripcion":""}')
[ "$COD" = "422" ] && ok "Entrada inválida → 422" || falla "Entrada inválida devolvió $COD"

# 8. Frontend e integración
curl -fsS "$WEB/" | grep -q "Pedimento Seguro" && ok "GET $WEB/ → interfaz web servida" || falla "Frontend index"
curl -fsS "$WEB/config.js" | grep -q "apiBaseUrl" && ok "GET /config.js → $(curl -fsS "$WEB/config.js" | tr -d '\n')" || falla "config.js"
CORS=$(curl -s -D - -o /dev/null -H "Origin: $ORIGEN" "$API/api/health" | tr -d '\r' | grep -i '^access-control-allow-origin' | cut -d' ' -f2)
[ "$CORS" = "$ORIGEN" ] && ok "CORS: la API acepta solicitudes del frontend ($ORIGEN)" || falla "CORS ($CORS)"

# 9. Operación (Fase III): métricas Prometheus, monitoreo y cadena de auditoría
curl -fsS "$API/metrics" | grep -q '^pedimento_http_requests_total' \
  && ok "GET /metrics → formato Prometheus con contadores de solicitudes" || falla "GET /metrics"
MON=$(curl -fsS "$API/api/monitoreo") && [ "$(echo "$MON" | json 'd["integridad_auditoria"]["integra"]')" = "True" ] \
  && ok "GET /api/monitoreo → modelo $(echo "$MON" | json 'd["modelo"]["version"]'), deriva: $(echo "$MON" | json 'd["deriva"]["estado"]')" \
  || falla "GET /api/monitoreo"
INT=$(curl -fsS "$API/api/auditoria/integridad") && [ "$(echo "$INT" | json 'd["integra"]')" = "True" ] \
  && ok "GET /api/auditoria/integridad → cadena íntegra ($(echo "$INT" | json 'd["eventos"]') eventos)" || falla "GET /api/auditoria/integridad"

# Política de escalamiento: la que aprobó la compuerta de calidad viaja con el modelo; nada debe sobrescribirla en silencio
[ "$(echo "$MON" | json 'd["modelo"]["politica_sobrescrita"]')" = "False" ] \
  && ok "Política de escalamiento: la del modelo aprobado (umbral $(echo "$MON" | json 'd["modelo"]["politica"]["umbral_confianza"]'), sin sobrescritura)" \
  || falla "Política de escalamiento sobrescrita: $(echo "$MON" | json 'd["modelo"]["politica_diferencias"]')"

# Opcional (CD): el modelo servido es exactamente el que el registro dice que debe estar desplegado
if [ -n "${MODELO_ESPERADO:-}" ]; then
  ACTUAL=$(curl -fsS "$API/api/modelo" | json 'd["version"]')
  [ "$ACTUAL" = "$MODELO_ESPERADO" ] && ok "Modelo desplegado = modelo esperado ($ACTUAL)" \
    || falla "Modelo desplegado '$ACTUAL' ≠ esperado '$MODELO_ESPERADO'"
fi

echo "Resultado: $((TOTAL-FALLAS))/$TOTAL verificaciones aprobadas"
[ "$FALLAS" -eq 0 ]
