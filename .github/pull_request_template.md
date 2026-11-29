## Qué cambia y por qué

## Tipo de cambio
- [ ] Código de la API / frontend
- [ ] Datos de entrenamiento o evaluación (`backend/ml/data/`)
- [ ] Parámetros del modelo o política de escalamiento (`backend/ml/params.yaml`)
- [ ] Despliegue (`deploy/`, workflows, Dockerfiles)

## Evidencia
- [ ] `make ci` pasa en local (o adjunto `docs/evidencias/fase3/ci/resumen.txt`)
- [ ] Si toca datos o parámetros: pegar el resultado de `python -m ml.pipeline todo --contra-produccion` (compuerta y no regresión)
- [ ] Si cambia la política de escalamiento: comparación en prueba con intervalo (`python -m ml.pipeline experimentos`)
- [ ] Si toca la auditoría o el monitoreo: pruebas nuevas que fallan sin el cambio

## Riesgos y reversión
<!-- ¿Qué puede salir mal? Revertir es `git revert` de esta fusión; Argo CD sincroniza el estado anterior. -->
