/* Pedimento Seguro · frontend
 * Se comunica con el backend exclusivamente por la API REST (fetch + JSON).
 * La URL del backend llega en window.APP_CONFIG.apiBaseUrl (servida por /config.js).
 */
"use strict";

const API = ((window.APP_CONFIG && window.APP_CONFIG.apiBaseUrl) || "http://localhost:8000").replace(/\/$/, "");
const $ = (sel) => document.querySelector(sel);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const pct = (x, d = 0) => (x == null ? "—" : `${(x * 100).toFixed(d)}%`);
const mxn = (x) => (x == null ? "—" : new Intl.NumberFormat("es-MX", { style: "currency", currency: "MXN", maximumFractionDigits: 0 }).format(x));

const fmt = (v) => (v == null ? "ninguno" : esc(Array.isArray(v) ? v.join(", ") : v));
let ejemplos = [];
let ultimaPrevalidacion = null;

/* ------------------------------------------------------------ utilidades */
async function api(ruta, opciones = {}) {
  const init = { ...opciones, headers: { ...(opciones.headers || {}) } };
  if (init.body && !(init.body instanceof FormData)) {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(init.body);
  }
  let resp;
  try {
    resp = await fetch(API + ruta, init);
  } catch (e) {
    throw new Error(`No hay conexión con la API (${API}). ¿Está corriendo el backend?`);
  }
  const datos = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    const det = (datos.detalles || []).map((d) => `${d.campo}: ${d.mensaje}`).join("; ");
    throw new Error(`${datos.error || "Error " + resp.status}${det ? " — " + det : ""}`);
  }
  return datos;
}

function toast(msg, error = false) {
  const t = $("#toast");
  t.textContent = msg;
  t.className = "toast show" + (error ? " err" : "");
  clearTimeout(toast._t);
  toast._t = setTimeout(() => (t.className = "toast"), error ? 6000 : 2800);
}

async function conBoton(boton, fn) {
  boton.disabled = true;
  try { await fn(); } catch (e) { toast(e.message, true); } finally { boton.disabled = false; }
}

function kpi(valor, etiqueta, clase = "") {
  return `<div class="kpi ${clase}"><div class="v">${esc(valor)}</div><div class="l">${esc(etiqueta)}</div></div>`;
}

/* ------------------------------------------------------------ pestañas */
document.querySelectorAll(".tab").forEach((b) =>
  b.addEventListener("click", () => {
    document.querySelectorAll(".tab").forEach((x) => x.classList.toggle("active", x === b));
    document.querySelectorAll(".panel").forEach((p) => p.classList.toggle("active", p.id === "tab-" + b.dataset.tab));
    if (b.dataset.tab === "auditoria") cargarAuditoria();
    if (b.dataset.tab === "monitoreo") cargarMonitoreo();
    if (b.dataset.tab === "sistema") cargarSistema();
    if (b.dataset.tab === "roi" && !$("#roi-kpis").innerHTML) aplicarEscenario("base");
  })
);

/* ------------------------------------------------------------ estado de la API */
async function verificarApi() {
  const s = $("#api-status");
  try {
    const h = await api("/api/health");
    s.className = "status ok";
    s.querySelector(".label").textContent = `API ${h.status} · v${h.version}`;
  } catch (e) {
    s.className = "status err";
    s.querySelector(".label").textContent = "API no disponible";
  }
}

/* ------------------------------------------------------------ prevalidación */
async function cargarEjemplos() {
  try {
    ejemplos = (await api("/api/ejemplos")).ejemplos;
    const sel = $("#ejemplo");
    ejemplos.forEach((e) => sel.insertAdjacentHTML("beforeend", `<option value="${esc(e.id)}">${esc(e.nombre)}</option>`));
    if (ejemplos.length) usarEjemplo(ejemplos[0].id);
  } catch (e) { /* el estado de la API ya muestra el problema */ }
}

function usarEjemplo(id) {
  const e = ejemplos.find((x) => x.id === id);
  if (!e) return;
  $("#factura").value = e.texto_factura;
  $("#pedimento").value = JSON.stringify(e.pedimento, null, 2);
  $("#ejemplo").value = id;
}

$("#ejemplo").addEventListener("change", (ev) => usarEjemplo(ev.target.value));

$("#archivo").addEventListener("change", async (ev) => {
  const f = ev.target.files[0];
  if (!f) return;
  const fd = new FormData();
  fd.append("archivo", f);
  $("#archivo-info").textContent = `Leyendo ${f.name}…`;
  try {
    const datos = await api("/api/extraer", { method: "POST", body: fd });
    const lineas = [
      `Invoice No: ${datos.numero_factura ?? ""}`, `Seller: ${datos.proveedor ?? ""}`,
      `Country of origin: ${datos.pais_origen ?? ""}`, `Incoterm: ${datos.incoterm ?? ""}`,
      `Currency: ${datos.moneda ?? ""}`, `Gross weight: ${datos.peso_bruto_kg ?? ""} kg`,
      `Net weight: ${datos.peso_neto_kg ?? ""} kg`, "",
      ...datos.partidas.map((p) => `${p.secuencia} | ${p.descripcion} | ${p.cantidad} | ${p.unidad} | ${p.precio_unitario} | ${p.importe}`),
      "", `Total: ${datos.total ?? ""}`,
    ];
    $("#factura").value = lineas.join("\n");
    const q = datos.calidad_extraccion;
    $("#archivo-info").textContent = `${f.name}: ${q.campos_encontrados}/${q.campos_obligatorios} campos, ${q.partidas_detectadas} partidas.`;
  } catch (e) {
    $("#archivo-info").textContent = "No se pudo leer el archivo.";
    toast(e.message, true);
  } finally {
    ev.target.value = "";
  }
});

$("#btn-prevalidar").addEventListener("click", (ev) =>
  conBoton(ev.currentTarget, async () => {
    let pedimento;
    try { pedimento = JSON.parse($("#pedimento").value); } catch { throw new Error("El pedimento no es JSON válido"); }
    const r = await api("/api/prevalidar", { method: "POST", body: { texto_factura: $("#factura").value, pedimento } });
    ultimaPrevalidacion = { ...r, pedimento };
    pintarResultado();
  })
);

const ESTADOS = {
  LISTO_PARA_REVISION_FINAL: ["ok", "Listo para revisión final del agente"],
  REQUIERE_GLOSADOR: ["warn", "Requiere revisión del glosador"],
  CON_DISCREPANCIAS: ["err", "Con discrepancias: corregir antes de firmar"],
};

function pintarResultado() {
  const r = ultimaPrevalidacion;
  $("#resultado").classList.remove("hidden");
  const [cls, txt] = ESTADOS[r.estado] || ["", r.estado];
  const b = $("#estado");
  b.className = "badge " + cls;
  b.textContent = txt;
  const s = r.resumen;
  $("#resumen").innerHTML =
    kpi(s.partidas, "partidas analizadas") +
    kpi(s.errores, "errores", s.errores ? "err" : "ok") +
    kpi(s.advertencias, "advertencias", s.advertencias ? "warn" : "ok") +
    kpi(s.partidas_escaladas, "partidas escaladas al glosador", s.partidas_escaladas ? "warn" : "ok") +
    kpi(`${r.duracion_ms} ms`, "tiempo de análisis");

  const declaradas = Object.fromEntries((r.pedimento.partidas || []).map((p, i) => [i, p.fraccion]));
  const filas = r.clasificaciones.map((c, i) => {
    const desc = (r.factura_extraida.partidas[i] || {}).descripcion || "";
    const decl = declaradas[i] || "—";
    const difiere = decl !== "—" && decl.replace(/\D/g, "") !== c.fraccion_sugerida.replace(/\D/g, "");
    const motivos = c.escalar_a_glosador
      ? c.motivos_escalamiento.map((m) => `<span class="chip warn">${esc(m)}</span>`).join("")
      : `<span class="chip ok">Sin escalamiento</span>`;
    const terminos = c.justificacion.terminos_clave.map((t) => `<span class="chip muted">${esc(t)}</span>`).join("");
    return `<tr class="${difiere ? "mismatch" : ""}">
      <td>${c.secuencia}</td>
      <td>${esc(desc)}<div>${terminos}</div></td>
      <td class="mono declarada">${esc(decl)}</td>
      <td class="mono">${esc(c.fraccion_sugerida)}<div class="hint">${esc(c.descripcion_tarifa)}</div></td>
      <td>${pct(c.confianza, 1)}<div class="bar"><i style="width:${(c.confianza * 100).toFixed(0)}%"></i></div></td>
      <td>${motivos}</td>
      <td><div class="acciones" data-sec="${c.secuencia}" data-sug="${esc(c.fraccion_sugerida)}">
        <button data-d="aceptar">Aceptar</button><button data-d="corregir">Corregir</button><button data-d="rechazar">Rechazar</button>
      </div></td></tr>`;
  });
  $("#tabla-partidas tbody").innerHTML = filas.join("");

  $("#hallazgos").innerHTML = r.hallazgos.length
    ? r.hallazgos.map((h) => `<li class="${esc(h.severidad)}"><span class="r">${esc(h.regla)}</span><div>
        ${h.partida ? `<b>Partida ${h.partida}:</b> ` : ""}${esc(h.mensaje)}
        ${h.esperado != null || h.encontrado != null ? `<div class="det">Esperado: ${fmt(h.esperado)} · Encontrado: ${fmt(h.encontrado)}</div>` : ""}
      </div></li>`).join("")
    : `<li class="info"><span class="r">OK</span><div>Sin discrepancias entre la factura y el pedimento.</div></li>`;
  $("#nota").textContent = `${r.nota} · ID de auditoría: ${r.prevalidacion_id}`;
}

$("#tabla-partidas").addEventListener("click", async (ev) => {
  const btn = ev.target.closest("button[data-d]");
  if (!btn) return;
  const cont = btn.parentElement;
  const decision = btn.dataset.d;
  let valor_final = cont.dataset.sug;
  if (decision === "corregir") {
    valor_final = prompt("Fracción correcta (8 dígitos):", cont.dataset.sug);
    if (!valor_final) return;
  }
  if (decision === "rechazar") valor_final = null;
  try {
    await api("/api/decisiones", {
      method: "POST",
      body: {
        prevalidacion_id: ultimaPrevalidacion.prevalidacion_id, partida: Number(cont.dataset.sec),
        campo: "fraccion", valor_sugerido: cont.dataset.sug, decision, valor_final,
        usuario: $("#usuario").value || "analista",
      },
    });
    cont.innerHTML = `<span class="hecho">✓ ${esc(decision)}${decision === "corregir" ? " → " + esc(valor_final) : ""}</span>`;
    toast("Decisión registrada en la bitácora de auditoría");
  } catch (e) { toast(e.message, true); }
});

/* ------------------------------------------------------------ clasificador */
async function clasificar() {
  const descripcion = $("#desc").value.trim();
  const r = await api("/api/clasificar", { method: "POST", body: { descripcion, top_k: 3 } });
  const items = [{ fraccion: r.fraccion_sugerida, descripcion: r.descripcion_tarifa, confianza: r.confianza }, ...r.alternativas];
  $("#clasif-res").innerHTML = `<div class="sug">${items.map((s) => `
      <div class="sug-item"><span class="mono">${esc(s.fraccion)}</span><span>${esc(s.descripcion)}</span>
      <span>${pct(s.confianza, 1)}<div class="bar"><i style="width:${(s.confianza * 100).toFixed(0)}%"></i></div></span></div>`).join("")}
    </div>
    <h3>Justificación</h3>
    <div>${r.justificacion.terminos_clave.map((t) => `<span class="chip muted">${esc(t)}</span>`).join("") || "<span class='hint'>Sin términos reconocidos</span>"}
    <span class="hint"> · cobertura de vocabulario ${pct(r.justificacion.cobertura_vocabulario)}</span></div>
    <h3>Revisión</h3>
    <div>${r.escalar_a_glosador ? r.motivos_escalamiento.map((m) => `<span class="chip warn">${esc(m)}</span>`).join("") : '<span class="chip ok">Puede validarla el analista</span>'}
    ${r.rrna_esperadas.length ? `<div class="hint" style="margin-top:6px">RRNA esperadas: ${r.rrna_esperadas.map(esc).join(", ")}</div>` : ""}</div>`;
}
$("#btn-clasificar").addEventListener("click", (ev) => conBoton(ev.currentTarget, clasificar));
$("#desc").addEventListener("keydown", (ev) => { if (ev.key === "Enter") $("#btn-clasificar").click(); });

/* ------------------------------------------------------------ ROI */
const SLIDERS = [
  ["reduccion_tiempo", "Reducción de tiempo por pedimento", 0, 0.8, 0.05],
  ["reduccion_errores", "Reducción de errores", 0, 0.9, 0.05],
  ["adopcion_anio1", "Adopción en el año 1", 0, 1, 0.05],
  ["multiplicador_inversion", "Multiplicador de inversión", 0.5, 2, 0.1],
  ["multiplicador_costos", "Multiplicador de costos recurrentes", 0.5, 2, 0.1],
];
const ESCENARIOS = {
  pesimista: { reduccion_tiempo: 0.2, reduccion_errores: 0.25, adopcion_anio1: 0.4, multiplicador_inversion: 1.2, multiplicador_costos: 1.2 },
  base: { reduccion_tiempo: 0.4, reduccion_errores: 0.5, adopcion_anio1: 0.6, multiplicador_inversion: 1, multiplicador_costos: 1 },
  optimista: { reduccion_tiempo: 0.5, reduccion_errores: 0.65, adopcion_anio1: 0.75, multiplicador_inversion: 1, multiplicador_costos: 1 },
};

$("#sliders").innerHTML = SLIDERS.map(([k, l, min, max, step]) => `
  <div class="slider"><label for="s-${k}">${l} <b id="v-${k}"></b></label>
  <input type="range" id="s-${k}" data-k="${k}" min="${min}" max="${max}" step="${step}"></div>`).join("");

function valoresSliders() {
  return Object.fromEntries(SLIDERS.map(([k]) => [k, Number($("#s-" + k).value)]));
}
function etiquetas() {
  SLIDERS.forEach(([k]) => {
    const v = Number($("#s-" + k).value);
    $("#v-" + k).textContent = k.startsWith("multiplicador") ? `×${v.toFixed(1)}` : pct(v);
  });
}
function aplicarEscenario(nombre) {
  Object.entries(ESCENARIOS[nombre]).forEach(([k, v]) => ($("#s-" + k).value = v));
  document.querySelectorAll("#escenarios button").forEach((b) => b.classList.toggle("on", b.dataset.esc === nombre));
  recalcularRoi();
}
let roiTimer;
document.querySelectorAll("#sliders input").forEach((i) => i.addEventListener("input", () => {
  document.querySelectorAll("#escenarios button").forEach((b) => b.classList.remove("on"));
  etiquetas();
  clearTimeout(roiTimer);
  roiTimer = setTimeout(recalcularRoi, 150);
}));
document.querySelectorAll("#escenarios button").forEach((b) => b.addEventListener("click", () => aplicarEscenario(b.dataset.esc)));

async function recalcularRoi() {
  etiquetas();
  try {
    const r = await api("/api/roi", { method: "POST", body: valoresSliders() });
    const i = r.indicadores;
    $("#roi-kpis").innerHTML =
      kpi(pct(i.roi_3_anios), "ROI a 3 años", i.roi_3_anios >= 0 ? "ok" : "err") +
      kpi(mxn(i.vpn), "VPN (12%)", i.vpn >= 0 ? "ok" : "err") +
      kpi(i.tir == null ? "n/a" : pct(i.tir), "TIR") +
      kpi(i.recuperacion_meses == null ? "> 36" : i.recuperacion_meses.toFixed(1), "meses para recuperar");
    graficaFlujo(r.flujo);
  } catch (e) { toast(e.message, true); }
}

function graficaFlujo(f) {
  const W = 640, H = 290, m = { t: 22, r: 16, b: 56, l: 84 };
  const vals = f.flujo_acumulado;
  const max = Math.max(...vals, 0), min = Math.min(...vals, 0);
  const span = max - min || 1;
  const y = (v) => m.t + (max - v) / span * (H - m.t - m.b);
  const bw = (W - m.l - m.r) / vals.length;
  const ticks = 4;
  let g = "";
  for (let k = 0; k <= ticks; k++) {
    const v = min + span * k / ticks;
    g += `<line x1="${m.l}" x2="${W - m.r}" y1="${y(v)}" y2="${y(v)}" stroke="#e6e9ee"/>
          <text x="${m.l - 8}" y="${y(v) + 4}" text-anchor="end" font-size="11" fill="#5d6a78">${(v / 1e6).toFixed(1)} M</text>`;
  }
  vals.forEach((v, i) => {
    const x = m.l + i * bw + bw * 0.22, w = bw * 0.56;
    const y0 = y(Math.max(v, 0)), h = Math.abs(y(v) - y(0));
    g += `<rect x="${x}" y="${y0}" width="${w}" height="${Math.max(h, 1)}" rx="3" fill="${v >= 0 ? "#1b6f83" : "#b42318"}"><title>${f.anios[i]}: ${mxn(v)}</title></rect>
          <text x="${x + w / 2}" y="${H - 8}" text-anchor="middle" font-size="12" fill="#18212b">${f.anios[i]}</text>
          <text x="${x + w / 2}" y="${v >= 0 ? y0 - 6 : y0 + h + 14}" text-anchor="middle" font-size="11" fill="#5d6a78">${(v / 1e6).toFixed(2)} M</text>`;
  });
  g += `<line x1="${m.l}" x2="${W - m.r}" y1="${y(0)}" y2="${y(0)}" stroke="#18212b"/>`;
  $("#roi-chart").innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Flujo acumulado por año">${g}</svg>`;
}

/* ------------------------------------------------------------ auditoría */
async function cargarAuditoria() {
  try {
    const [met, aud, integ] = await Promise.all([api("/api/metricas"), api("/api/auditoria?limite=50"),
      api("/api/auditoria/integridad")]);
    const pe = met.por_estado || {};
    $("#met-kpis").innerHTML =
      kpi(met.prevalidaciones, "prevalidaciones") +
      kpi(pe.LISTO_PARA_REVISION_FINAL || 0, "listas para firma", "ok") +
      kpi(pe.REQUIERE_GLOSADOR || 0, "requieren glosador", "warn") +
      kpi(pe.CON_DISCREPANCIAS || 0, "con discrepancias", "err") +
      kpi(integ.integra ? "Íntegra" : "ROTA", `cadena de hashes · ${etiquetaEventos(integ)}`, integ.integra ? "ok" : "err");
    $("#tabla-usuarios tbody").innerHTML = met.usuarios.map((u) => {
      const corr = u.correcciones === undefined ? "—" : `${u.correcciones} <span class="hint">(esperadas ≈ ${u.correcciones_esperadas})</span>`;
      const tip = u.p_sin_correcciones === undefined ? "" : ` title="Probabilidad de ver tan pocas correcciones si se revisara con diligencia: ${u.p_sin_correcciones}"`;
      return `<tr><td>${esc(u.usuario)}</td><td>${u.decisiones}</td><td>${pct(u.tasa_aceptacion, 1)}</td><td>${corr}</td>
      <td${tip}>${u.alerta_sesgo_automatizacion ? '<span class="chip warn">Casi sin correcciones: auditar</span>' : '<span class="chip ok">Normal</span>'}</td></tr>`;
    }).join("")
      || `<tr><td colspan="5" class="hint">Aún no hay decisiones registradas.</td></tr>`;
    $("#tabla-auditoria tbody").innerHTML = aud.prevalidaciones.map((p) => {
      const [cls, txt] = ESTADOS[p.estado] || ["", p.estado];
      return `<tr><td>${esc(p.creado_en.replace("T", " ").replace("+00:00", ""))}</td><td>${esc(p.numero_factura || "—")}</td>
        <td><span class="badge ${cls}">${esc(txt)}</span></td><td>${p.decisiones}</td><td class="mono">${esc(p.id.slice(0, 8))}…</td></tr>`;
    }).join("") || `<tr><td colspan="5" class="hint">Sin registros.</td></tr>`;
  } catch (e) { toast(e.message, true); }
}
$("#btn-auditoria").addEventListener("click", cargarAuditoria);

/* ------------------------------------------------------------ monitoreo */
// La verificación completa se reutiliza unos segundos: si hay eventos más nuevos que los verificados, se dice.
const etiquetaEventos = (i) => {
  const vivos = i.eventos_actuales ?? i.eventos;
  return vivos === i.eventos ? `${vivos} eventos` : `${i.eventos} de ${vivos} eventos verificados`;
};
const ESTADO_DERIVA = {
  ok: ["ok", "Estable"], advertencia: ["warn", "Advertencia"], alerta: ["err", "Alerta de deriva"],
  insuficiente: ["", "Datos insuficientes"],
};

// Medidor de PSI: barra de 0 a 0.5 con marcas en 0.10 (advertencia) y 0.25 (alerta)
function medidorPsi(valor, adv = 0.1, alerta = 0.25) {
  if (valor == null) return `<div class="hint">sin evaluar</div>`;
  const clase = valor >= alerta ? "err" : valor >= adv ? "warn" : "ok";
  const w = Math.min(valor / 0.5, 1) * 100;
  return `<div class="gauge"><i class="${clase}" style="width:${w}%"></i><b style="left:${adv / 0.5 * 100}%"></b><b style="left:${alerta / 0.5 * 100}%"></b></div>
    <div class="gauge-l"><span class="mono">PSI ${valor.toFixed(3)}</span><span>0.10 · 0.25</span></div>`;
}

async function cargarMonitoreo() {
  try {
    const d = await api("/api/monitoreo");
    $("#enlace-metrics").href = API + "/metrics";
    const t = d.trafico, c = t.clasificaciones, ia = d.integridad_auditoria;
    $("#mon-kpis").innerHTML =
      kpi(t.solicitudes, "solicitudes atendidas") +
      kpi(t.latencia_ms.p95 == null ? "—" : `${t.latencia_ms.p95} ms`, "latencia p95") +
      kpi(pct(t.tasa_5xx, 1), "errores 5xx", t.errores_5xx ? "err" : "ok") +
      kpi(c.total, "partidas clasificadas") +
      kpi(pct(c.tasa_escalamiento, 0), "escaladas al glosador", "warn") +
      kpi(ia.integra ? "Íntegra" : "ROTA", `auditoría · ${etiquetaEventos(ia)}`, ia.integra ? "ok" : "err");
    const dv = d.deriva, [cls, txt] = ESTADO_DERIVA[dv.estado] || ["", dv.estado];
    $("#mon-deriva-estado").innerHTML = `<span class="badge ${cls}">${esc(txt)}</span>`;
    $("#mon-deriva").innerHTML = dv.estado === "insuficiente"
      ? `<p class="hint">${esc(dv.senales.join(" · ") || "Sin datos")}</p><p class="hint">Observaciones en la ventana: <b>${dv.observaciones}</b></p>`
      : `<p class="hint">Ventana: <b>${dv.observaciones}</b> clasificaciones recientes frente a la referencia del modelo.</p>
         <h3>Confianza del modelo</h3>${medidorPsi(dv.psi_confianza)}
         <h3>Cobertura de vocabulario</h3>${medidorPsi(dv.psi_cobertura)}
         <dl class="dl"><dt>Escalamiento</dt><dd>${pct(dv.tasa_escalamiento_referencia, 0)} referencia → ${pct(dv.tasa_escalamiento_ventana, 0)} ventana</dd>
         <dt>Cobertura media</dt><dd>${dv.cobertura_media_referencia} → ${dv.cobertura_media_ventana}</dd></dl>
         ${dv.senales.length ? `<ul class="hallazgos">${dv.senales.map((s) => `<li class="advertencia">${esc(s)}</li>`).join("")}</ul>` : '<p class="hint">Sin señales de cambio.</p>'}`;
    const dl = (obj) => Object.entries(obj).map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join("");
    $("#mon-modelo").innerHTML = dl({
      "Versión del modelo": d.modelo.version, "SHA-256 (16)": d.modelo.sha256, "Huella de entradas": (d.modelo.huella || "—").slice(0, 16),
      "Umbral de confianza": pct(d.modelo.politica.umbral_confianza), "Margen mínimo": d.modelo.politica.margen_minimo,
      "Cobertura mínima": d.modelo.politica.cobertura_minima, "Aplicación": `v${d.version_app} · ${d.entorno}`,
      "Cadena de auditoría": ia.integra ? "íntegra" : `ROTA en el evento ${ia.primer_error ? ia.primer_error.seq : "?"}`,
      "Último hash": ia.ultimo_hash.slice(0, 16) + "…", "Registros legado": ia.registros_legado,
    });
  } catch (e) { toast(e.message, true); }
}
$("#btn-monitoreo").addEventListener("click", cargarMonitoreo);

/* ------------------------------------------------------------ sistema */
async function cargarSistema() {
  try {
    const [h, m] = await Promise.all([api("/api/health"), api("/api/modelo")]);
    const dl = (obj) => Object.entries(obj).map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join("");
    $("#sis-servicio").innerHTML = dl({
      "URL de la API": API, Estado: h.status, Versión: h.version, Entorno: h.entorno,
      "Modelo cargado": h.modelo_cargado ? "sí" : "no", "Base de datos": h.base_de_datos ? "sí" : "no",
    }) + `<dt>Documentación</dt><dd><a href="${esc(API)}/api/docs" target="_blank" rel="noopener">${esc(API)}/api/docs</a></dd>`;
    const cr = m.metricas.casos_reales || {}, fc = m.metricas.fuera_de_catalogo || {};
    $("#sis-modelo").innerHTML = dl({
      Motor: m.motor, Algoritmo: m.algoritmo, Versión: m.version, Fracciones: m.clases,
      "Umbral de confianza": pct(m.umbral_confianza),
      "Exactitud top-1 (casos reales)": pct(cr.exactitud_top1, 1),
      "Exactitud top-3 (casos reales)": pct(cr.exactitud_top3, 1),
      "Precisión en no escaladas": pct(cr.precision_no_escaladas, 1),
      "Escalamiento fuera de catálogo": pct(fc.tasa_escalamiento, 1),
    });
  } catch (e) { toast(e.message, true); }
}

/* ------------------------------------------------------------ inicio */
verificarApi();
cargarEjemplos();
setInterval(verificarApi, 30000);
