"""Validación estructural del pipeline de despliegue (GitHub Actions, Kustomize, Argo CD, alertas).

No sustituye a ejecutarlos: no hay clúster ni runners aquí. Comprueba las relaciones entre archivos que se rompen en silencio
(un objetivo de make que no existe, una imagen con otro nombre en el overlay, una alerta sobre una métrica inexistente).
"""
import re
from pathlib import Path

import yaml

RAIZ = Path(__file__).resolve().parents[2]
WF = RAIZ / ".github" / "workflows"
K8S = RAIZ / "deploy" / "k8s"
ENTORNOS = {"staging": "pedimento-staging", "production": "pedimento-produccion"}
IMAGENES = {"ghcr.io/ltoplzeus/pedimento-seguro-api", "ghcr.io/ltoplzeus/pedimento-seguro-web"}


def _yaml(ruta: Path):
    return yaml.safe_load(ruta.read_text(encoding="utf-8"))


def _yaml_multi(ruta: Path) -> list:
    return [d for d in yaml.safe_load_all(ruta.read_text(encoding="utf-8")) if d]


def _workflows() -> dict[str, dict]:
    return {p.name: _yaml(p) for p in sorted(WF.glob("*.yml"))}


def _pasos_run(wf: dict):
    for nombre, job in wf["jobs"].items():
        for paso in job["steps"]:
            if "run" in paso:
                yield nombre, paso["run"]


def _targets_makefile() -> set[str]:
    return set(re.findall(r"^([a-z-]+):", (RAIZ / "Makefile").read_text(encoding="utf-8"), re.M))


def _subcomandos_cli() -> set[str]:
    return set(re.findall(r'add_parser\("([a-z-]+)"', (RAIZ / "backend/ml/pipeline/__main__.py").read_text(encoding="utf-8")))


# ------------------------------------------------------------------ GitHub Actions
def test_todos_los_workflows_son_yaml_valido_con_jobs_y_permisos():
    wfs = _workflows()
    assert set(wfs) == {"ci.yml", "cd.yml", "promover-produccion.yml", "retrain.yml"}
    for nombre, wf in wfs.items():
        assert wf["jobs"], nombre
        assert "permissions" in wf, f"{nombre}: declarar permisos mínimos a nivel de workflow"
        for job_nombre, job in wf["jobs"].items():
            assert "runs-on" in job and job["steps"], f"{nombre}:{job_nombre}"


def test_needs_apunta_a_jobs_existentes_y_sin_ciclos():
    for nombre, wf in _workflows().items():
        jobs = wf["jobs"]
        for j, job in jobs.items():
            for dep in ([job["needs"]] if isinstance(job.get("needs"), str) else job.get("needs", [])):
                assert dep in jobs and dep != j, f"{nombre}:{j} depende de '{dep}' que no existe"


def test_los_workflows_solo_llaman_a_objetivos_de_make_y_comandos_que_existen():
    targets, cli = _targets_makefile(), _subcomandos_cli()
    for nombre, wf in _workflows().items():
        for job, run in _pasos_run(wf):
            for t in re.findall(r"\bmake\s+(?:-s\s+)?([a-z-]+)", run):
                assert t in targets, f"{nombre}:{job} usa 'make {t}', que no existe en el Makefile"
            for c in re.findall(r"ml\.pipeline\s+([a-z-]+)", run):
                assert c in cli, f"{nombre}:{job} usa 'ml.pipeline {c}', que no existe en el CLI"
            for ruta in re.findall(r"scripts/[A-Za-z_]+\.(?:sh|py)", run):
                assert (RAIZ / ruta).exists(), f"{nombre}:{job} usa {ruta}, que no existe"


def test_ci_cubre_los_pasos_exigidos_por_el_trabajo():
    ci = _workflows()["ci.yml"]
    texto = (WF / "ci.yml").read_text(encoding="utf-8")
    assert set(ci["jobs"]) == {"calidad", "datos-y-modelo", "contenedores", "seguridad"}
    for objetivo in ("make lint", "make test", "make datos", "make modelo", "make reproducibilidad", "smoke_test.sh"):
        assert objetivo in texto, f"CI no ejecuta {objetivo}"
    assert ci["jobs"]["seguridad"].get("continue-on-error") is True, "el análisis de seguridad no se ha probado: no debe bloquear"
    assert ci["jobs"]["contenedores"]["needs"] == "datos-y-modelo"
    disparadores = ci.get("on", ci.get(True))
    assert "deploy/**" in disparadores["push"]["paths-ignore"], "los commits de promoción no deben volver a disparar CI"


def test_acciones_con_version_fija_y_sin_entradas_inyectables_en_run():
    for nombre, wf in _workflows().items():
        texto = (WF / nombre).read_text(encoding="utf-8")
        for uso in re.findall(r"uses:\s*(\S+)", texto):
            assert re.search(r"@v\d+$", uso), f"{nombre}: acción sin versión fija: {uso}"
        for job, run in _pasos_run(wf):
            assert "${{ inputs." not in run and "${{ github.event.inputs" not in run, \
                f"{nombre}:{job}: una entrada del usuario dentro de run permite inyección; páselas por env"


def test_nunca_se_publica_latest_y_las_etiquetas_son_inmutables():
    texto = (WF / "cd.yml").read_text(encoding="utf-8")
    assert ":latest" not in texto and "sha-${SHA::7}" in texto


def test_produccion_exige_entorno_protegido_y_pull_request():
    wf = _workflows()["promover-produccion.yml"]
    job = wf["jobs"]["pr-produccion"]
    assert job["environment"] == "production"
    texto = (WF / "promover-produccion.yml").read_text(encoding="utf-8")
    assert "gh pr create" in texto and "git push origin HEAD:main" not in texto, "producción no se escribe directo en main"
    assert "gitops_promote.py production" in texto


def test_cd_no_despliega_directamente_solo_escribe_el_estado_deseado():
    texto = (WF / "cd.yml").read_text(encoding="utf-8")
    assert "kubectl" not in texto and "helm" not in texto, "GitOps: el clúster lo sincroniza Argo CD, no el pipeline"
    assert "gitops_promote.py staging" in texto and "[skip ci]" in texto


def test_el_workflow_de_reentrenamiento_nunca_promueve_solo():
    texto = (WF / "retrain.yml").read_text(encoding="utf-8")
    assert "gh pr create" in texto and "promover" not in texto


# ------------------------------------------------------------------ Kustomize
def test_la_base_lista_recursos_que_existen():
    k = _yaml(K8S / "base" / "kustomization.yaml")
    for r in k["resources"]:
        assert (K8S / "base" / r).exists(), r


def test_las_imagenes_de_los_overlays_coinciden_con_las_de_la_base():
    base = {c["image"].rsplit(":", 1)[0] for f in ("api.yaml", "web.yaml")
            for d in _yaml_multi(K8S / "base" / f) if d["kind"] == "Deployment"
            for c in d["spec"]["template"]["spec"]["containers"]}
    assert base == IMAGENES
    for ent in ENTORNOS:
        k = _yaml(K8S / "overlays" / ent / "kustomization.yaml")
        assert {i["name"] for i in k["images"]} == IMAGENES
        assert all(re.fullmatch(r"sha-[0-9a-f]{7,40}", i["newTag"]) for i in k["images"]), f"{ent}: etiqueta mutable"
        assert k["namespace"] == ENTORNOS[ent]
        assert "../../base" in k["resources"] and (K8S / "overlays" / ent / "ingress.yaml").exists()


def test_la_base_cumple_buenas_practicas_minimas():
    for f in ("api.yaml", "web.yaml"):
        for d in [d for d in _yaml_multi(K8S / "base" / f) if d["kind"] == "Deployment"]:
            spec = d["spec"]["template"]["spec"]
            assert spec["securityContext"]["runAsNonRoot"] is True
            c = spec["containers"][0]
            assert c["readinessProbe"] and c["livenessProbe"]
            assert c["resources"]["requests"] and c["resources"]["limits"]
            assert c["securityContext"]["allowPrivilegeEscalation"] is False and c["securityContext"]["capabilities"]["drop"] == ["ALL"]


def test_la_api_es_de_replica_unica_porque_la_auditoria_es_sqlite():
    api = next(d for d in _yaml_multi(K8S / "base" / "api.yaml") if d["kind"] == "Deployment")
    assert api["spec"]["replicas"] == 1 and api["spec"]["strategy"]["type"] == "Recreate"
    assert any(v.get("persistentVolumeClaim") for v in api["spec"]["template"]["spec"]["volumes"])


def test_las_sondas_apuntan_a_rutas_que_existen():
    api = next(d for d in _yaml_multi(K8S / "base" / "api.yaml") if d["kind"] == "Deployment")
    assert api["spec"]["template"]["spec"]["containers"][0]["readinessProbe"]["httpGet"]["path"] == "/api/health"
    codigo_api = (RAIZ / "backend/app/main.py").read_text(encoding="utf-8")
    codigo_web = (RAIZ / "frontend/server.py").read_text(encoding="utf-8")
    assert '"/api/health"' in codigo_api and '"/metrics"' in codigo_api and '"/healthz"' in codigo_web


def test_la_politica_de_escalamiento_no_se_fija_en_ningun_archivo_de_despliegue():
    """La política viaja dentro del modelo aprobado; fijarla aquí la desincroniza de lo que evaluó la compuerta."""
    archivos = [*K8S.rglob("*.yaml"), RAIZ / "docker-compose.yml", RAIZ / "render.yaml"]
    for ruta in archivos:
        texto = ruta.read_text(encoding="utf-8")
        for var in ("CONFIDENCE_THRESHOLD", "MARGIN_MIN", "COVERAGE_MIN"):
            for ln in texto.splitlines():
                if var in ln and not ln.lstrip().startswith("#"):
                    # en compose solo se admite el paso directo "- VAR" (sin valor); nunca un valor fijo
                    assert re.fullmatch(rf"\s*-\s*{var}\s*", ln), f"{ruta.name} fija {var}: {ln.strip()}"


def test_un_solo_proceso_por_defecto_en_todos_los_entornos():
    cm = _yaml(K8S / "base" / "configmap.yaml")
    assert cm["data"]["WEB_CONCURRENCY"] == "1"
    assert "WEB_CONCURRENCY=1" in (RAIZ / "backend/Dockerfile").read_text(encoding="utf-8")
    assert "WEB_CONCURRENCY:-1" in (RAIZ / "docker-compose.yml").read_text(encoding="utf-8")


def test_el_ingress_apunta_a_servicios_y_puertos_de_la_base():
    servicios = {d["metadata"]["name"]: [p["name"] for p in d["spec"]["ports"]]
                 for f in ("api.yaml", "web.yaml") for d in _yaml_multi(K8S / "base" / f) if d["kind"] == "Service"}
    for ent in ENTORNOS:
        ing = _yaml(K8S / "overlays" / ent / "ingress.yaml")
        for regla in ing["spec"]["rules"]:
            for p in regla["http"]["paths"]:
                svc = p["backend"]["service"]
                assert svc["name"] in servicios and svc["port"]["name"] in servicios[svc["name"]]


# ------------------------------------------------------------------ Argo CD
def test_las_aplicaciones_de_argocd_apuntan_a_overlays_y_namespaces_coherentes():
    proyecto = _yaml(RAIZ / "deploy/argocd/proyecto.yaml")
    permitidos = {d["namespace"] for d in proyecto["spec"]["destinations"]}
    for ent, ns in ENTORNOS.items():
        app = _yaml(RAIZ / "deploy/argocd" / f"app-{ent}.yaml")
        assert (RAIZ / app["spec"]["source"]["path"]).is_dir() and app["spec"]["source"]["path"].endswith(f"overlays/{ent}")
        assert app["spec"]["destination"]["namespace"] == ns in permitidos
        assert app["spec"]["source"]["repoURL"] in proyecto["spec"]["sourceRepos"]
        auto = app["spec"]["syncPolicy"]["automated"]
        assert auto["selfHeal"] is True and auto["prune"] is True


# ------------------------------------------------------------------ Prometheus
def _metricas_expuestas(client) -> set[str]:
    nombres = set()
    for ln in client.get("/metrics").text.splitlines():
        if ln.startswith("# TYPE"):
            nombres.add(ln.split()[2])
    return nombres


def _reglas() -> list[dict]:
    return [r for g in _yaml(RAIZ / "deploy/monitoring/alertas.yml")["groups"] for r in g["rules"]]


def test_toda_alerta_usa_metricas_que_la_api_realmente_expone(client):
    expuestas = _metricas_expuestas(client)
    for regla in _reglas():
        usadas = {re.sub(r"_(bucket|sum|count)$", "", m) for m in re.findall(r"\bpedimento_[a-z0-9_]+", regla["expr"])}
        if not usadas:       # `up` es la métrica integrada de Prometheus para el estado del scrape, no la expone la API
            assert re.search(r"\bup\{job=\"pedimento-api\"\}", regla["expr"]), f"{regla['alert']} no usa ninguna métrica conocida"
            continue
        faltan = usadas - expuestas
        assert not faltan, f"{regla['alert']} usa métricas que /metrics no expone: {sorted(faltan)}"


def test_cada_alerta_tiene_severidad_runbook_y_resumen():
    nombres = [r["alert"] for r in _reglas()]
    assert len(nombres) == len(set(nombres))
    for r in _reglas():
        assert r["labels"]["severity"] in {"page", "ticket"}
        assert re.fullmatch(r"RB-0[1-7]", r["annotations"]["runbook"]) and r["annotations"]["resumen"]


def test_las_alertas_que_despiertan_a_alguien_son_las_que_afectan_decisiones():
    severidad = {r["alert"]: r["labels"]["severity"] for r in _reglas()}
    assert severidad["PedimentoAuditoriaRota"] == "page" and severidad["PedimentoDerivaAlerta"] == "page"
    assert severidad["PedimentoDerivaAdvertencia"] == "ticket", "la advertencia de deriva no despierta a nadie"


def test_prometheus_carga_las_reglas_y_raspa_el_endpoint_correcto():
    prom = _yaml(RAIZ / "deploy/monitoring/prometheus.yml")
    assert prom["rule_files"] == ["alertas.yml"] and (RAIZ / "deploy/monitoring/alertas.yml").exists()
    assert prom["scrape_configs"][0]["metrics_path"] == "/metrics"
