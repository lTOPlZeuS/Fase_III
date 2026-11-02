#!/usr/bin/env bash
# Casos extremos contra los contenedores en ejecución (docker compose up).
# Uso: bash scripts/casos_extremos_contenedor.sh [URL_API]
API="${1:-http://localhost:8000}"
J='Content-Type: application/json'
echo "== Casos extremos contra los contenedores en ejecución ($API) =="

echo; echo "1) 100 solicitudes concurrentes (10 en paralelo) a /api/clasificar"
inicio=$(date +%s.%N)
seq 100 | xargs -P 10 -I{} curl -s -o /dev/null -w "%{http_code}\n" -X POST "$API/api/clasificar" -H "$J" \
  -d '{"descripcion":"Smartphone 5G 128GB dual SIM"}' | sort | uniq -c | awk '{print "   " $1 " respuestas HTTP " $2}'
fin=$(date +%s.%N); echo "   tiempo total: $(python3 -c "print(round($fin-$inicio,2))") s"

echo; echo "2) Cuerpo de 6 MB (límite 5 MB) → esperado 413"
head -c 6000000 /dev/zero | tr '\0' 'a' > /tmp/grande.txt
curl -s -o /dev/null -w "   HTTP %{http_code}\n" -X POST "$API/api/extraer" -H "$J" --data-binary @/tmp/grande.txt

echo; echo "3) JSON mal formado → esperado 400"
curl -s -w "  · HTTP %{http_code}\n" -X POST "$API/api/clasificar" -H "$J" -d '{descripcion:' | sed 's/^/   /'

echo; echo "4) Mercancía fuera de catálogo → debe escalarse al glosador"
curl -s -X POST "$API/api/clasificar" -H "$J" -d '{"descripcion":"Café verde sin tostar en sacos de 60 kg"}' | python3 -c "
import sys,json; d=json.load(sys.stdin)
print('   sugerida', d['fraccion_sugerida'], '· confianza', d['confianza'], '· escalar', d['escalar_a_glosador'])
[print('   -', m) for m in d['motivos_escalamiento']]"

echo; echo "5) Origen no autorizado (CORS) → la API no devuelve Access-Control-Allow-Origin"
if curl -s -D - -o /dev/null -H "Origin: https://sitio-no-autorizado.example" "$API/api/health" | grep -qi "access-control-allow-origin"; then
  echo "   FALLA: la API aceptó el origen"; else echo "   OK: sin Access-Control-Allow-Origin (el navegador bloquea la respuesta)"; fi

echo; echo "6) Persistencia: reiniciar el contenedor de la API conserva la auditoría (volumen)"
antes=$(curl -s "$API/api/metricas" | python3 -c "import sys,json; print(json.load(sys.stdin)['prevalidaciones'])")
docker compose restart api >/dev/null 2>&1; sleep 8
despues=$(curl -s "$API/api/metricas" | python3 -c "import sys,json; print(json.load(sys.stdin)['prevalidaciones'])")
echo "   prevalidaciones antes: $antes · después del reinicio: $despues"

echo; echo "7) Configuración por variable de entorno: CONFIDENCE_THRESHOLD=0.999"
docker run --rm -d --name api-umbral -p 8001:8000 -e CONFIDENCE_THRESHOLD=0.999 pedimento-seguro-api:1.0.0 >/dev/null; sleep 7
curl -s -X POST http://localhost:8001/api/clasificar -H "$J" -d '{"descripcion":"Laptop 14 pulgadas Core i5"}' | python3 -c "
import sys,json; d=json.load(sys.stdin); print('   confianza', d['confianza'], '· escalar', d['escalar_a_glosador'], '·', d['motivos_escalamiento'])"
docker rm -f api-umbral >/dev/null
