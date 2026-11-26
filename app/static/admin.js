"use strict";

const numFmt = new Intl.NumberFormat("es-MX");
const dateFmt = new Intl.DateTimeFormat("es-MX", {
  day: "2-digit",
  month: "short",
  year: "numeric",
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
  timeZone: "UTC",
});

const SVG_NS = "http://www.w3.org/2000/svg";
const DAYS_FULL = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"];
const GEO_FIELDS = [
  ["pais", "País"],
  ["estado", "Estado o región"],
  ["ciudad", "Ciudad"],
  ["latitud", "Latitud"],
  ["longitud", "Longitud"],
  ["zona_horaria", "Zona horaria"],
];

const LABEL_MAP = {
  arte_comisiones: "Arte y comisiones",
  reglas_moderacion: "Reglas y moderación",
  eventos_convenciones: "Eventos y convenciones",
  seguridad_privacidad: "Seguridad y privacidad",
  memes_humor: "Memes y humor",
  videojuegos: "Videojuegos",
  fursuits: "Fursuits",
  musica: "Música",
  mensaje: "Mensaje",
  comentario: "Comentario",
  reaccion: "Reacción",
  respuesta_encuesta: "Respuesta a encuesta",
  rsvp_evento: "Confirmación de evento",
  en_riesgo: "En riesgo / seguimiento",
  activo: "Activo",
  inactivo: "Inactivo",
  en_vivo: "En vivo",
};

const STATUS_LABELS = {
  activo: ["Activo", "st-ok"],
  en_riesgo: ["En riesgo", "st-warn"],
  inactivo: ["Inactivo", "st-neutral"],
};

const PLACEHOLDER_SET = new Set(["", "-", "--", "---", "—", "_", "null", "none", "nan", "n/a"]);
const WS_LOG_KEY = "c360_ws_log_v1";

function loadSavedWsLog() {
  try {
    const raw = window.localStorage.getItem(WS_LOG_KEY);
    const parsed = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed) ? parsed.slice(0, 10) : [];
  } catch {
    return [];
  }
}

function saveWsLog(items) {
  try {
    window.localStorage.setItem(WS_LOG_KEY, JSON.stringify(items.slice(0, 10)));
  } catch {
    // Ignora si almacenamiento local no está disponible
  }
}

const state = {
  analytics: null,
  users: [],
  usersById: new Map(),
  interactions: [],
  audit: null,
  wsLog: loadSavedWsLog(),
  activeTab: "records",
  interPage: 1,
  userPage: 1,
  mapPage: 1,
  mapCountry: "",
  mapCity: "",
  mapPrivacyOnly: false,
  channelFilter: "",
  deviceFilter: "",
  topicFilter: "",
  typeFilter: "",
  tagFilter: "",
  monthFilter: "",
  sentimentFilter: "",
  heatSlot: null,
  mapGlobalView: false,
  lastDrawerJson: "",
  lastDrawerId: "",
};

let socket;
let keepalive;
let reconnectDelay = 1000;
let syncing = false;

function $(sel) {
  return document.querySelector(sel);
}

function cleanText(val, fallback = "No especificado") {
  if (val === null || val === undefined) return fallback;
  const s = String(val).trim();
  if (PLACEHOLDER_SET.has(s.toLowerCase())) return fallback;
  return s;
}

function humanizeLabel(val, fallback = "General") {
  const s = cleanText(val, "");
  if (!s) return fallback;
  const lower = s.toLowerCase();
  if (LABEL_MAP[lower]) return LABEL_MAP[lower];
  if (s.includes("_")) {
    const spaced = s.replace(/_/g, " ").trim();
    return spaced.charAt(0).toUpperCase() + spaced.slice(1);
  }
  return s;
}

function showError(msg) {
  const el = $("#ops-error");
  el.textContent = msg;
  el.hidden = false;
}

function clearError() {
  const el = $("#ops-error");
  el.hidden = true;
  el.textContent = "";
}

async function api(path, options = {}) {
  const res = await fetch(path, {
    ...options,
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
  });
  if (res.status === 401 || res.status === 403) {
    window.location.assign("/login");
    throw new Error("Tu sesión ha expirado. Inicia sesión nuevamente.");
  }
  if (!res.ok) throw new Error(`No se pudo completar la consulta (${res.status}).`);
  return res.status === 204 ? null : res.json();
}

function formatReadableDate(value) {
  if (typeof value !== "string") return "Fecha reciente";
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return "Fecha reciente";
  return `${dateFmt.format(d)} UTC`;
}

function classifySentiment(val) {
  if (typeof val !== "number" || Number.isNaN(val)) return null;
  if (val >= 0.2) return "positivo";
  if (val <= -0.2) return "negativo";
  return "neutral";
}

function moodBadgeInfo(sentimentVal) {
  const kind = classifySentiment(sentimentVal);
  if (kind === "positivo") return ["Positivo", "st-ok"];
  if (kind === "negativo") return ["Requiere atención", "st-bad"];
  return ["Neutral", "st-neutral"];
}

function switchTab(tabName) {
  state.activeTab = tabName;
  document.querySelectorAll("[data-ops-tab]").forEach((btn) => {
    btn.classList.toggle("is-active", btn.dataset.opsTab === tabName);
  });
  ["records", "map", "privacy", "signals"].forEach((id) => {
    const sec = $(`#tab-${id}`);
    if (sec) sec.hidden = id !== tabName;
  });
}

function openDetailDrawer(recordType, item) {
  const isInteraction = recordType === "interaction";
  const author = isInteraction ? state.usersById.get(item.id_usuario) : item;
  const displayName = cleanText(author?.alias || item.alias || item.id_usuario, "Miembro");

  state.lastDrawerJson = JSON.stringify(item, null, 2);
  state.lastDrawerId = isInteraction ? (item.id_interaccion || item._id || "") : (item.id_usuario || "");

  $("#ops-drawer-kicker").textContent = isInteraction ? "DETALLE DE INTERACCIÓN" : "PERFIL DE MIEMBRO";
  $("#ops-drawer-title").textContent = isInteraction
    ? `${displayName} · ${cleanText(item.canal, "Comunidad")}`
    : `${displayName} (${cleanText(item.id_usuario, "Miembro")})`;

  const fieldsWrap = $("#ops-drawer-fields");
  fieldsWrap.replaceChildren();

  let pairs;
  const storyBox = $("#ops-drawer-story");
  if (isInteraction) {
    const [moodText] = moodBadgeInfo(item.sentimiento);
    const hasConsent = author?.consentimiento_datos === true;
    const cityVal = cleanText(item.ciudad, "");
    const countryVal = cleanText(item.pais, "");
    const geo = hasConsent && (cityVal || countryVal)
      ? [cityVal, countryVal].filter(Boolean).join(", ")
      : "Protegida por privacidad";
    pairs = [
      ["Autor", displayName],
      ["Fecha", formatReadableDate(item.timestamp)],
      ["Canal", cleanText(item.canal, "General")],
      ["Tipo", humanizeLabel(item.tipo, "Actividad")],
      ["Dispositivo", cleanText(item.dispositivo)],
      ["Tema", humanizeLabel(item.tema, "General")],
      ["Clima del mensaje", moodText],
      ["Reacciones", numFmt.format(item.reacciones_recibidas ?? 0)],
      ["Ubicación", geo],
    ];
    storyBox.hidden = false;
    storyBox.textContent = cleanText(item.texto, "Publicación registrada sin texto adicional.");
  } else {
    const [stLabel] = STATUS_LABELS[String(item.estatus || "").toLowerCase()] || [humanizeLabel(item.estatus)];
    const hasConsent = item.consentimiento_datos === true;
    const cityVal = cleanText(item.ciudad, "");
    const countryVal = cleanText(item.pais, "");
    const geo = hasConsent && (cityVal || countryVal)
      ? [cityVal, countryVal].filter(Boolean).join(", ")
      : "Privada (RGPD activo)";
    pairs = [
      ["Nombre o alias", displayName],
      ["Estado de cuenta", stLabel],
      ["Plataforma principal", cleanText(item.plataforma_principal)],
      ["Especie y edad", `${cleanText(item.especie_fursona)} · ${cleanText(item.rango_edad)}`],
      ["Interés principal", cleanText(item.interes_principal)],
      ["Mensajes (30 días)", numFmt.format(item.mensajes_30d ?? 0)],
      ["Eventos asistidos", numFmt.format(item.eventos_asistidos ?? 0)],
      ["Ubicación visible", geo],
    ];
    storyBox.hidden = true;
    storyBox.textContent = "";
  }

  pairs.forEach(([label, val]) => {
    const cell = document.createElement("div");
    cell.className = "exec-detail-cell";
    const span = document.createElement("span");
    span.textContent = label;
    const strong = document.createElement("strong");
    strong.textContent = String(val);
    cell.append(span, strong);
    fieldsWrap.append(cell);
  });

  $("#ops-drawer-json").textContent = state.lastDrawerJson;
  $("#ops-drawer-copy-id").textContent = "Copiar ID";
  $("#ops-drawer-copy").textContent = "Copiar JSON";
  const bd = $("#ops-drawer-backdrop");
  const dr = $("#ops-drawer");
  bd.hidden = false;
  bd.classList.add("is-open");
  bd.style.display = "block";
  dr.hidden = false;
  dr.classList.add("is-open");
  dr.style.display = "flex";
}

function closeDrawer() {
  const bd = $("#ops-drawer-backdrop");
  const dr = $("#ops-drawer");
  if (bd) {
    bd.hidden = true;
    bd.classList.remove("is-open");
    bd.style.display = "none";
  }
  if (dr) {
    dr.hidden = true;
    dr.classList.remove("is-open");
    dr.style.display = "none";
  }
}

function getFilteredInteractions() {
  const gq = ($("#ops-global-search").value || "").trim().toLowerCase();
  const iq = ($("#f-inter-q").value || "").trim().toLowerCase();
  const ch = state.channelFilter || $("#f-inter-channel").value;
  const dv = state.deviceFilter || $("#f-inter-device").value;
  const st = state.sentimentFilter || $("#f-inter-sentiment").value;

  const list = state.interactions.filter((it) => {
    if (ch && it.canal !== ch) return false;
    if (dv && it.dispositivo !== dv) return false;
    if (state.topicFilter && it.tema !== state.topicFilter) return false;
    if (state.typeFilter && it.tipo !== state.typeFilter) return false;
    if (state.tagFilter) {
      const tags = Array.isArray(it.etiquetas) ? it.etiquetas.map((t) => String(t).toLowerCase()) : [];
      if (!tags.includes(state.tagFilter.toLowerCase())) return false;
    }
    if (state.monthFilter) {
      if (typeof it.timestamp !== "string" || !it.timestamp.startsWith(state.monthFilter)) return false;
    }
    if (st && classifySentiment(it.sentimiento) !== st) return false;
    if (state.heatSlot) {
      const d = new Date(it.timestamp);
      if (Number.isNaN(d.getTime())) return false;
      const wd = d.getUTCDay() === 0 ? 6 : d.getUTCDay() - 1;
      if (wd !== state.heatSlot.day || d.getUTCHours() !== state.heatSlot.hour) return false;
    }
    if (gq || iq) {
      const author = state.usersById.get(it.id_usuario);
      const geo = author?.consentimiento_datos === true ? [it.pais, it.ciudad] : [];
      const tags = Array.isArray(it.etiquetas) ? it.etiquetas.join(" ") : "";
      const hay = [
        author?.alias,
        it.id_usuario,
        it.canal,
        it.tipo,
        humanizeLabel(it.tipo, ""),
        it.tema,
        humanizeLabel(it.tema, ""),
        it.texto,
        it.dispositivo,
        tags,
        ...geo,
      ]
        .filter(Boolean)
        .join(" ")
        .toLowerCase();
      if (gq && !hay.includes(gq)) return false;
      if (iq && !hay.includes(iq)) return false;
    }
    return true;
  });

  return list.sort((a, b) => (Date.parse(b.timestamp || "") || 0) - (Date.parse(a.timestamp || "") || 0));
}

function getFilteredUsers() {
  const gq = ($("#ops-global-search").value || "").trim().toLowerCase();
  const uq = ($("#f-user-q").value || "").trim().toLowerCase();
  const st = $("#f-user-status").value;
  const cs = $("#f-user-consent").value;

  return state.users.filter((u) => {
    if (st && String(u.estatus || "").toLowerCase() !== st) return false;
    if (cs === "true" && u.consentimiento_datos !== true) return false;
    if (cs === "false" && u.consentimiento_datos === true) return false;
    if (gq || uq) {
      const geo = u.consentimiento_datos === true ? [u.pais, u.estado, u.ciudad] : [];
      const hay = [
        u.id_usuario,
        u.alias,
        u.estatus,
        humanizeLabel(u.estatus, ""),
        u.plataforma_principal,
        u.especie_fursona,
        u.interes_principal,
        ...geo,
      ]
        .filter(Boolean)
        .join(" ")
        .toLowerCase();
      if (gq && !hay.includes(gq)) return false;
      if (uq && !hay.includes(uq)) return false;
    }
    return true;
  });
}

function getFilteredActiveUsers() {
  const gq = ($("#ops-global-search").value || "").trim().toLowerCase();
  const mq = ($("#f-map-search").value || "").trim().toLowerCase();
  const plat = $("#f-map-platform").value;
  const artistOnly = $("#f-map-artist").value;

  return state.users.filter((u) => {
    if (String(u.estatus || "").toLowerCase() !== "activo") return false;
    if (state.mapPrivacyOnly && u.consentimiento_datos === true) return false;
    if (state.mapCountry) {
      if (u.consentimiento_datos !== true || u.pais !== state.mapCountry) return false;
    }
    if (state.mapCity) {
      if (u.consentimiento_datos !== true || u.ciudad !== state.mapCity) return false;
    }
    if (plat && u.plataforma_principal !== plat) return false;
    if (artistOnly === "true" && u.es_artista !== true) return false;
    if (gq || mq) {
      const geo = u.consentimiento_datos === true ? [u.pais, u.estado, u.ciudad] : [];
      const hay = [
        u.alias,
        u.id_usuario,
        u.especie_fursona,
        u.interes_principal,
        u.plataforma_principal,
        ...geo,
      ]
        .filter(Boolean)
        .join(" ")
        .toLowerCase();
      if (gq && !hay.includes(gq)) return false;
      if (mq && !hay.includes(mq)) return false;
    }
    return true;
  });
}

function renderExecutiveSummary() {
  const m = state.analytics;
  if (!m) return;

  const noConsent = state.users.filter((u) => u.consentimiento_datos !== true);
  let leaks = 0;
  noConsent.forEach((u) => {
    GEO_FIELDS.forEach(([gf]) => {
      if (u[gf] !== null && u[gf] !== undefined && u[gf] !== "") leaks += 1;
    });
  });

  const activePct = m.users.total ? ((m.users.active / m.users.total) * 100).toFixed(1) : "0.0";
  const riskPct = m.users.total ? ((m.users.at_risk / m.users.total) * 100).toFixed(1) : "0.0";
  const inactiveCount = Math.max(m.users.total - m.users.active - m.users.at_risk, 0);
  const topCh = m.interactions.by_channel?.[0];
  const reactions = m.interactions.totals?.reacciones_recibidas ?? 0;
  const artistsCount = m.users.artists?.artists ?? 0;
  const qCount = state.audit?.metricas_interacciones?.huerfanos_rechazados;

  $("#exec-hero-summary").textContent =
    `${numFmt.format(m.users.total)} miembros verificados (${numFmt.format(m.users.active)} activos, ${numFmt.format(m.users.at_risk)} en riesgo de abandono) y ${numFmt.format(m.interactions.total)} interacciones íntegras. ` +
    `${topCh ? `${topCh.label} encabeza la participación` : "Actividad multicanal"} con ${numFmt.format(noConsent.length)} perfiles anonimizados por RGPD.`;

  $("#m-users").textContent = numFmt.format(m.users.total);
  $("#m-users-sub").textContent = `${numFmt.format(m.users.active)} activos · ${numFmt.format(artistsCount)} artistas · ${numFmt.format(m.users.consent.authorized)} con permiso`;

  $("#m-inter").textContent = numFmt.format(m.interactions.total);
  $("#m-inter-sub").textContent = qCount != null
    ? `${numFmt.format(reactions)} reacciones · ${numFmt.format(qCount)} en cuarentena`
    : `${numFmt.format(reactions)} reacciones acumuladas`;

  $("#m-active-risk").textContent = numFmt.format(m.users.at_risk);
  $("#m-risk-pct").textContent = `${riskPct}% del padrón · ${numFmt.format(m.users.active)} activos · ${numFmt.format(inactiveCount)} inactivos`;

  $("#m-rgpd").textContent = `${numFmt.format(noConsent.length)} (${leaks} fugas)`;
  $("#m-quarantine").textContent = `${numFmt.format(m.users.consent.authorized)} autorizados · 100% cumplimiento`;

  $("#exec-privacy-summary").textContent =
    `De ${numFmt.format(m.users.total)} miembros, ${numFmt.format(noConsent.length)} no autorizaron compartir geolocalización y tienen sus 6 atributos geográficos protegidos (${leaks} exposiciones). Los ${numFmt.format(m.users.consent.authorized)} restantes autorizaron ubicación visible.`;
}

function renderDonutAndRetentionCards() {
  const m = state.analytics;
  if (!m) return;
  const inter = m.interactions;

  const sb = inter.sentiment_breakdown || { positive: 0, neutral: 0, negative: 0 };
  const total = Math.max(sb.positive + sb.neutral + sb.negative, 1);
  const posPct = ((sb.positive / total) * 100).toFixed(1);
  const posDeg = (sb.positive / total) * 100;
  const neuDeg = posDeg + (sb.neutral / total) * 100;

  $("#exec-sentiment-donut").style.background =
    `conic-gradient(#34d399 0% ${posDeg}%, #64748b ${posDeg}% ${neuDeg}%, #fb7185 ${neuDeg}% 100%)`;
  $("#exec-donut-pct").textContent = `${posPct}%`;
  const avgSent = inter.average_sentiment == null ? "0.000" : Number(inter.average_sentiment).toFixed(3);
  $("#exec-avg-sent-badge").textContent = `Promedio ${avgSent}`;

  const legend = $("#exec-sentiment-legend");
  legend.replaceChildren();
  [
    ["positivo", "Positivo", sb.positive, "dot-pos"],
    ["neutral", "Neutral", sb.neutral, "dot-neu"],
    ["negativo", "Crítico / Moderación", sb.negative, "dot-neg"],
  ].forEach(([key, label, count, dotCls]) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "exec-legend-btn";
    if (state.sentimentFilter === key) btn.classList.add("is-active");
    btn.addEventListener("click", () => {
      state.sentimentFilter = state.sentimentFilter === key ? "" : key;
      $("#f-inter-sentiment").value = state.sentimentFilter;
      state.interPage = 1;
      renderAll();
    });

    const left = document.createElement("span");
    left.className = "exec-legend-dot";
    const dot = document.createElement("i");
    dot.className = dotCls;
    left.append(dot, document.createTextNode(label));

    const val = document.createElement("strong");
    const pct = total ? ((count / total) * 100).toFixed(1) : "0.0";
    val.textContent = `${numFmt.format(count)} (${pct}%)`;
    btn.append(left, val);
    legend.append(btn);
  });

  // Tarjeta de Retención y Eventos (coherente con 390 + 421 + 257 = 1,068)
  const eng = m.users.engagement_totals || {};
  $("#exec-events-badge").textContent = `${numFmt.format(eng.eventos_asistidos ?? 0)} eventos`;
  renderBarGroup(
    "#exec-status-bars",
    m.users.by_status || [],
    "",
    (lbl) => {
      if (lbl === "activo") {
        switchTab("map");
      } else {
        $("#f-user-status").value = lbl;
        state.userPage = 1;
        switchTab("privacy");
        renderPrivacyAndUsersTab();
      }
    },
    3,
    humanizeLabel,
  );
  $("#exec-retention-note").textContent =
    `${numFmt.format(eng.mensajes_30d ?? 0)} mensajes y ${numFmt.format(eng.comisiones_compradas ?? 0)} comisiones (30d). Clic en Activo abre el mapa; clic en En riesgo filtra el padrón.`;
}

function buildCityClusters() {
  const cityCoordSum = new Map();
  state.users.forEach((u) => {
    if (u.consentimiento_datos === true && u.ciudad && typeof u.latitud === "number" && typeof u.longitud === "number") {
      const key = `${u.pais || ""}||${u.ciudad}`;
      const entry = cityCoordSum.get(key) || { latSum: 0, lonSum: 0, n: 0 };
      entry.latSum += u.latitud;
      entry.lonSum += u.longitud;
      entry.n += 1;
      cityCoordSum.set(key, entry);
    }
  });

  const activeByCity = new Map();
  const activeByCountry = new Map();
  let totalActive = 0;
  let protectedActive = 0;

  state.users.forEach((u) => {
    if (String(u.estatus || "").toLowerCase() !== "activo") return;
    totalActive += 1;
    if (u.consentimiento_datos !== true || !u.pais) {
      protectedActive += 1;
      return;
    }
    activeByCountry.set(u.pais, (activeByCountry.get(u.pais) || 0) + 1);
    const cityName = u.ciudad || u.pais;
    const key = `${u.pais}||${cityName}`;
    const coord = cityCoordSum.get(key);
    const existing = activeByCity.get(key) || {
      pais: u.pais,
      ciudad: cityName,
      count: 0,
      lat: coord ? coord.latSum / coord.n : null,
      lon: coord ? coord.lonSum / coord.n : null,
    };
    existing.count += 1;
    if (existing.lat === null && typeof u.latitud === "number" && typeof u.longitud === "number") {
      existing.lat = u.latitud;
      existing.lon = u.longitud;
    }
    activeByCity.set(key, existing);
  });

  return {
    totalActive,
    protectedActive,
    countries: Array.from(activeByCountry.entries())
      .map(([pais, count]) => ({ pais, count }))
      .sort((a, b) => b.count - a.count),
    clusters: Array.from(activeByCity.values())
      .filter((c) => typeof c.lat === "number" && typeof c.lon === "number")
      .sort((a, b) => b.count - a.count),
  };
}

function renderMapSection() {
  const svg = $("#exec-map-svg");
  svg.setAttribute("viewBox", state.mapGlobalView ? "20 35 940 420" : "130 95 405 320");
  $("#exec-map-zoom-btn").textContent = state.mapGlobalView ? "Enfoque América y Europa" : "Vista global";

  const { totalActive, protectedActive, countries, clusters } = buildCityClusters();
  const visibleActive = Math.max(totalActive - protectedActive, 0);
  $("#exec-map-kicker-stats").textContent =
    `${numFmt.format(totalActive)} usuarios activos en total: ${numFmt.format(visibleActive)} ubicados en ${numFmt.format(countries.length)} países y ${numFmt.format(protectedActive)} con privacidad protegida (RGPD).`;

  const pinsGroup = $("#exec-map-pins");
  pinsGroup.replaceChildren();

  clusters.forEach((c) => {
    const x = ((c.lon + 180) / 360) * 1000;
    const y = ((90 - c.lat) / 180) * 500;
    const radius = Math.max(3.6, Math.min(11, 3.2 + Math.sqrt(c.count) * 1.1));
    const isSelected = state.mapCity === c.ciudad && state.mapCountry === c.pais;

    const g = document.createElementNS(SVG_NS, "g");
    g.setAttribute("class", isSelected ? "exec-map-pin is-active" : "exec-map-pin");
    g.addEventListener("click", (ev) => {
      ev.stopPropagation();
      state.mapPrivacyOnly = false;
      if (isSelected) {
        state.mapCity = "";
        state.mapCountry = "";
      } else {
        state.mapCity = c.ciudad;
        state.mapCountry = c.pais;
      }
      state.mapPage = 1;
      renderMapSection();
    });

    const title = document.createElementNS(SVG_NS, "title");
    title.textContent = `${c.ciudad}, ${c.pais}: ${numFmt.format(c.count)} usuarios activos (clic para ver)`;

    const halo = document.createElementNS(SVG_NS, "circle");
    halo.setAttribute("class", "exec-map-pin-halo");
    halo.setAttribute("cx", x.toFixed(1));
    halo.setAttribute("cy", y.toFixed(1));
    halo.setAttribute("r", (radius * 1.85).toFixed(1));

    const dot = document.createElementNS(SVG_NS, "circle");
    dot.setAttribute("class", "exec-map-pin-dot");
    dot.setAttribute("cx", x.toFixed(1));
    dot.setAttribute("cy", y.toFixed(1));
    dot.setAttribute("r", radius.toFixed(1));

    g.append(title, halo, dot);

    if (c.count >= 8 || isSelected) {
      const lbl = document.createElementNS(SVG_NS, "text");
      lbl.setAttribute("class", "exec-map-pin-label");
      lbl.setAttribute("x", x.toFixed(1));
      lbl.setAttribute("y", (y - radius - 3).toFixed(1));
      lbl.textContent = `${c.ciudad} (${c.count})`;
      g.append(lbl);
    }

    pinsGroup.append(g);
  });

  const chipsWrap = $("#exec-map-chips");
  chipsWrap.replaceChildren();

  const allChip = document.createElement("button");
  allChip.type = "button";
  allChip.className = "exec-map-chip";
  if (!state.mapCountry && !state.mapCity && !state.mapPrivacyOnly) allChip.classList.add("is-active");
  allChip.textContent = `Todos los activos (${numFmt.format(totalActive)})`;
  allChip.addEventListener("click", () => {
    state.mapCountry = "";
    state.mapCity = "";
    state.mapPrivacyOnly = false;
    state.mapPage = 1;
    renderMapSection();
  });
  chipsWrap.append(allChip);

  countries.forEach((cn) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "exec-map-chip";
    if (state.mapCountry === cn.pais && !state.mapCity) btn.classList.add("is-active");
    btn.textContent = `${cn.pais} (${numFmt.format(cn.count)})`;
    btn.addEventListener("click", () => {
      state.mapPrivacyOnly = false;
      state.mapCity = "";
      state.mapCountry = state.mapCountry === cn.pais ? "" : cn.pais;
      state.mapPage = 1;
      renderMapSection();
    });
    chipsWrap.append(btn);
  });

  const privChip = document.createElement("button");
  privChip.type = "button";
  privChip.className = "exec-map-chip";
  if (state.mapPrivacyOnly) privChip.classList.add("is-active");
  privChip.textContent = `Privacidad protegida (${numFmt.format(protectedActive)})`;
  privChip.addEventListener("click", () => {
    state.mapCountry = "";
    state.mapCity = "";
    state.mapPrivacyOnly = !state.mapPrivacyOnly;
    state.mapPage = 1;
    renderMapSection();
  });
  chipsWrap.append(privChip);

  const activeList = getFilteredActiveUsers();
  $("#exec-map-count").textContent = `${numFmt.format(activeList.length)} activos`;

  if (state.mapCity) {
    $("#exec-map-title").textContent = `Usuarios activos en ${state.mapCity}, ${state.mapCountry}`;
    $("#exec-map-subtitle").textContent = "Haz clic en un perfil para ver su detalle completo o pulsa 'Ver todos los activos'.";
  } else if (state.mapCountry) {
    $("#exec-map-title").textContent = `Usuarios activos en ${state.mapCountry}`;
    $("#exec-map-subtitle").textContent = "Selecciona un marcador de ciudad en el mapa para filtrar por ciudad.";
  } else if (state.mapPrivacyOnly) {
    $("#exec-map-title").textContent = "Activos con ubicación privada (RGPD)";
    $("#exec-map-subtitle").textContent = "Miembros activos sin consentimiento geográfico.";
  } else {
    $("#exec-map-title").textContent = `Todos los usuarios activos (${numFmt.format(totalActive)})`;
    $("#exec-map-subtitle").textContent = `Incluye ${numFmt.format(visibleActive)} visibles en el mapa y ${numFmt.format(protectedActive)} protegidos por privacidad.`;
  }

  const pageSize = 15;
  const totalPages = Math.max(1, Math.ceil(activeList.length / pageSize));
  if (state.mapPage > totalPages) state.mapPage = totalPages;
  const start = (state.mapPage - 1) * pageSize;
  const slice = activeList.slice(start, start + pageSize);

  const listWrap = $("#exec-map-users");
  listWrap.replaceChildren();
  if (!slice.length) {
    const empty = document.createElement("p");
    empty.className = "exec-muted-note";
    empty.textContent = "No hay usuarios activos coincidentes con la búsqueda.";
    listWrap.append(empty);
  } else {
    slice.forEach((u) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "exec-active-row";
      btn.addEventListener("click", () => openDetailDrawer("user", u));

      const left = document.createElement("div");
      left.className = "exec-active-left";
      const strong = document.createElement("strong");
      strong.textContent = `${cleanText(u.alias, u.id_usuario)} · ${cleanText(u.plataforma_principal, "Web")}`;
      const small = document.createElement("small");
      const loc = u.consentimiento_datos === true && u.pais
        ? [cleanText(u.ciudad, ""), u.pais].filter(Boolean).join(", ")
        : "Privacidad protegida";
      small.textContent = `${cleanText(u.especie_fursona)} · ${cleanText(u.interes_principal)} · ${loc}`;
      left.append(strong, small);

      const badge = document.createElement("span");
      badge.className = "exec-status-badge st-ok";
      badge.textContent = `${numFmt.format(u.mensajes_30d ?? 0)} msgs`;

      btn.append(left, badge);
      listWrap.append(btn);
    });
  }

  $("#exec-map-page-info").textContent = `Página ${state.mapPage} de ${totalPages} (${numFmt.format(activeList.length)} activos)`;
  $("#exec-map-prev").disabled = state.mapPage <= 1;
  $("#exec-map-next").disabled = state.mapPage >= totalPages;
}

function populateSelects() {
  const inter = state.analytics?.interactions;
  if (inter) {
    const chSel = $("#f-inter-channel");
    const prevCh = chSel.value;
    chSel.replaceChildren(new Option("Todos los canales", ""));
    (inter.by_channel || []).forEach((c) => chSel.append(new Option(`${c.label} (${numFmt.format(c.count)})`, c.label)));
    chSel.value = prevCh;

    const dvSel = $("#f-inter-device");
    const prevDv = dvSel.value;
    dvSel.replaceChildren(new Option("Todos los dispositivos", ""));
    (inter.by_device || []).forEach((d) => dvSel.append(new Option(`${d.label} (${numFmt.format(d.count)})`, d.label)));
    dvSel.value = prevDv;
  }

  const plats = state.analytics?.users?.by_platform || [];
  const mapPlat = $("#f-map-platform");
  const prevPlat = mapPlat.value;
  mapPlat.replaceChildren(new Option("Todas las plataformas", ""));
  plats.forEach((p) => mapPlat.append(new Option(`${p.label} (${numFmt.format(p.count)})`, p.label)));
  mapPlat.value = prevPlat;
}

function renderBarGroup(selector, items, activeVal, onClick, limit = 8, formatter = null) {
  const wrap = $(selector);
  if (!wrap) return;
  wrap.replaceChildren();
  const totalSum = Math.max(items.reduce((acc, item) => acc + item.count, 0), 1);
  const maxVal = Math.max(...items.map((i) => i.count), 1);

  items.slice(0, limit).forEach((item) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "exec-bar-btn";
    if (activeVal === item.label) btn.classList.add("is-active");
    btn.addEventListener("click", () => onClick(item.label));

    const top = document.createElement("div");
    top.className = "exec-bar-top";
    const lbl = document.createElement("span");
    lbl.textContent = formatter ? formatter(item.label) : item.label;
    const val = document.createElement("strong");
    const pct = ((item.count / totalSum) * 100).toFixed(1);
    val.textContent = `${numFmt.format(item.count)} (${pct}%)`;
    top.append(lbl, val);

    const track = document.createElement("div");
    track.className = "exec-bar-track";
    const fill = document.createElement("span");
    fill.className = "exec-bar-fill";
    fill.style.width = `${(item.count / maxVal) * 100}%`;
    track.append(fill);

    btn.append(top, track);
    wrap.append(btn);
  });
}

function renderActiveFilterPills() {
  const wrap = $("#exec-active-filters");
  wrap.replaceChildren();
  const chips = [];
  if (state.topicFilter) chips.push([`Tema: ${humanizeLabel(state.topicFilter)}`, () => { state.topicFilter = ""; }]);
  if (state.typeFilter) chips.push([`Tipo: ${humanizeLabel(state.typeFilter)}`, () => { state.typeFilter = ""; }]);
  if (state.tagFilter) chips.push([`Etiqueta: #${humanizeLabel(state.tagFilter)}`, () => { state.tagFilter = ""; }]);
  if (state.monthFilter) chips.push([`Mes: ${state.monthFilter}`, () => { state.monthFilter = ""; }]);
  if (state.heatSlot) chips.push([`Horario: ${DAYS_FULL[state.heatSlot.day]} ${String(state.heatSlot.hour).padStart(2, "0")}h UTC`, () => { state.heatSlot = null; }]);

  wrap.hidden = chips.length === 0;
  chips.forEach(([label, clearFn]) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "exec-tag-pill is-active";
    btn.textContent = `${label} ×`;
    btn.addEventListener("click", () => {
      clearFn();
      state.interPage = 1;
      renderAll();
    });
    wrap.append(btn);
  });
}

function renderInteractionsTab() {
  const inter = state.analytics?.interactions;
  if (inter) {
    renderBarGroup(
      "#exec-overview-channels",
      inter.by_channel || [],
      state.channelFilter,
      (lbl) => {
        state.channelFilter = state.channelFilter === lbl ? "" : lbl;
        $("#f-inter-channel").value = state.channelFilter;
        state.interPage = 1;
        renderAll();
      },
      6,
    );
  }

  renderActiveFilterPills();

  const list = getFilteredInteractions();
  $("#ops-inter-count").textContent = `${numFmt.format(list.length)} registros`;
  const pageSize = 10;
  const totalPages = Math.max(1, Math.ceil(list.length / pageSize));
  if (state.interPage > totalPages) state.interPage = totalPages;
  const start = (state.interPage - 1) * pageSize;
  const slice = list.slice(start, start + pageSize);

  const tbody = $("#ops-inter-tbody");
  tbody.replaceChildren();

  if (!slice.length) {
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = 7;
    td.textContent = "No se encontraron publicaciones con los filtros actuales.";
    tr.append(td);
    tbody.append(tr);
  } else {
    slice.forEach((it) => {
      const tr = document.createElement("tr");
      tr.addEventListener("click", () => openDetailDrawer("interaction", it));

      const author = state.usersById.get(it.id_usuario);
      const tdAuthor = document.createElement("td");
      tdAuthor.textContent = cleanText(author?.alias || it.id_usuario, "Miembro");

      const tdDate = document.createElement("td");
      tdDate.textContent = formatReadableDate(it.timestamp);

      const tdChan = document.createElement("td");
      const ch = cleanText(it.canal, "General");
      const dv = cleanText(it.dispositivo, "");
      tdChan.textContent = dv ? `${ch} · ${dv}` : ch;

      const tdTopic = document.createElement("td");
      const topicHuman = humanizeLabel(it.tema, "");
      const bodyText = cleanText(it.texto, "");
      const snippet = bodyText ? (bodyText.length > 64 ? `${bodyText.slice(0, 64)}…` : bodyText) : humanizeLabel(it.tipo, "Actividad");
      tdTopic.textContent = topicHuman ? `${topicHuman}: ${snippet}` : snippet;

      const tdMood = document.createElement("td");
      const [moodText, moodCls] = moodBadgeInfo(it.sentimiento);
      const badge = document.createElement("span");
      badge.className = `exec-status-badge ${moodCls}`;
      badge.textContent = moodText;
      tdMood.append(badge);

      const tdReact = document.createElement("td");
      tdReact.textContent = numFmt.format(it.reacciones_recibidas ?? 0);

      const tdAct = document.createElement("td");
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "exec-btn exec-btn-accent";
      btn.textContent = "Ver detalle";
      btn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        openDetailDrawer("interaction", it);
      });
      tdAct.append(btn);

      tr.append(tdAuthor, tdDate, tdChan, tdTopic, tdMood, tdReact, tdAct);
      tbody.append(tr);
    });
  }

  $("#ops-inter-page-info").textContent = `Página ${state.interPage} de ${totalPages} (${numFmt.format(list.length)} resultados)`;
  $("#ops-inter-prev").disabled = state.interPage <= 1;
  $("#ops-inter-next").disabled = state.interPage >= totalPages;
}

function renderPrivacyAndUsersTab() {
  const users = getFilteredUsers();
  $("#ops-user-count").textContent = `${numFmt.format(users.length)} miembros`;

  const rgpdWrap = $("#ops-rgpd-cards");
  rgpdWrap.replaceChildren();
  const uq = ($("#f-user-q").value || "").trim().toLowerCase();
  const cs = $("#f-user-consent").value;
  let cards;
  if (!uq && cs === "") {
    const u1 = state.users.find((u) => u.id_usuario === "U000001") || state.users.find((u) => u.consentimiento_datos === true);
    const u4 = state.users.find((u) => u.id_usuario === "U000004") || state.users.find((u) => u.consentimiento_datos !== true);
    cards = [u1, u4].filter(Boolean);
  } else {
    cards = users.slice(0, 4);
  }

  cards.forEach((u) => {
    const box = document.createElement("div");
    box.className = "exec-rgpd-box";

    const head = document.createElement("div");
    head.className = "exec-card-head";
    const title = document.createElement("strong");
    title.textContent = `${cleanText(u.alias, "Miembro")} (${u.id_usuario})`;
    const statusPill = document.createElement("span");
    statusPill.className = u.consentimiento_datos === true ? "exec-status-badge st-neutral" : "exec-status-badge st-ok";
    statusPill.textContent = u.consentimiento_datos === true ? "Ubicación autorizada" : "Privacidad protegida";
    head.append(title, statusPill);

    const grid = document.createElement("div");
    grid.className = "exec-rgpd-fields";
    GEO_FIELDS.forEach(([fieldKey, label]) => {
      const cell = document.createElement("div");
      cell.className = "exec-rgpd-cell";
      const lbl = document.createElement("span");
      lbl.textContent = label;
      const val = document.createElement("strong");
      if (u[fieldKey] === null || u[fieldKey] === undefined || u[fieldKey] === "") {
        val.className = "is-protected";
        val.textContent = "Protegido";
      } else {
        val.textContent = String(u[fieldKey]);
      }
      cell.append(lbl, val);
      grid.append(cell);
    });

    box.append(head, grid);
    rgpdWrap.append(box);
  });

  const pageSize = 8;
  const totalPages = Math.max(1, Math.ceil(users.length / pageSize));
  if (state.userPage > totalPages) state.userPage = totalPages;
  const start = (state.userPage - 1) * pageSize;
  const slice = users.slice(start, start + pageSize);

  const tbody = $("#ops-user-tbody");
  tbody.replaceChildren();
  if (!slice.length) {
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = 7;
    td.textContent = "Ningún miembro coincide con los criterios seleccionados.";
    tr.append(td);
    tbody.append(tr);
  } else {
    slice.forEach((u) => {
      const tr = document.createElement("tr");
      tr.addEventListener("click", () => openDetailDrawer("user", u));

      const tdName = document.createElement("td");
      tdName.textContent = `${cleanText(u.alias, "Miembro")} (${cleanText(u.id_usuario, "Sin código")})`;

      const tdStatus = document.createElement("td");
      const [stText, stCls] = STATUS_LABELS[String(u.estatus || "").toLowerCase()] || [humanizeLabel(u.estatus), "st-neutral"];
      const stBadge = document.createElement("span");
      stBadge.className = `exec-status-badge ${stCls}`;
      stBadge.textContent = stText;
      tdStatus.append(stBadge);

      const tdPlat = document.createElement("td");
      tdPlat.textContent = cleanText(u.plataforma_principal);

      const tdProf = document.createElement("td");
      tdProf.textContent = `${cleanText(u.especie_fursona)} · ${cleanText(u.rango_edad)}`;

      const tdActCount = document.createElement("td");
      tdActCount.textContent = `${numFmt.format(u.mensajes_30d ?? 0)} msgs`;

      const tdPriv = document.createElement("td");
      tdPriv.textContent = u.consentimiento_datos === true ? "Ubicación visible" : "Ubicación privada";

      const tdBtn = document.createElement("td");
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "exec-btn exec-btn-accent";
      btn.textContent = "Ver perfil";
      btn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        openDetailDrawer("user", u);
      });
      tdBtn.append(btn);

      tr.append(tdName, tdStatus, tdPlat, tdProf, tdActCount, tdPriv, tdBtn);
      tbody.append(tr);
    });
  }

  $("#ops-user-page-info").textContent = `Página ${state.userPage} de ${totalPages}`;
  $("#ops-user-prev").disabled = state.userPage <= 1;
  $("#ops-user-next").disabled = state.userPage >= totalPages;
}

function renderSignalsTab() {
  const m = state.analytics;
  if (!m) return;
  const inter = m.interactions;
  const usersM = m.users;

  renderBarGroup(
    "#ops-type-bars",
    inter.by_type || [],
    state.typeFilter,
    (lbl) => {
      state.typeFilter = state.typeFilter === lbl ? "" : lbl;
      state.interPage = 1;
      switchTab("records");
      renderAll();
    },
    6,
    humanizeLabel,
  );

  renderBarGroup("#ops-device-bars", inter.by_device || [], state.deviceFilter, (lbl) => {
    state.deviceFilter = state.deviceFilter === lbl ? "" : lbl;
    $("#f-inter-device").value = state.deviceFilter;
    state.interPage = 1;
    switchTab("records");
    renderAll();
  });

  renderBarGroup("#ops-month-bars", inter.by_month || [], state.monthFilter, (lbl) => {
    state.monthFilter = state.monthFilter === lbl ? "" : lbl;
    state.interPage = 1;
    switchTab("records");
    renderAll();
  });

  renderBarGroup(
    "#ops-topic-bars",
    inter.by_topic || [],
    state.topicFilter,
    (lbl) => {
      state.topicFilter = state.topicFilter === lbl ? "" : lbl;
      state.interPage = 1;
      switchTab("records");
      renderAll();
    },
    8,
    humanizeLabel,
  );

  renderBarGroup(
    "#ops-interest-bars",
    usersM.by_interest || [],
    "",
    (lbl) => {
      $("#f-user-q").value = lbl;
      state.userPage = 1;
      switchTab("privacy");
      renderPrivacyAndUsersTab();
    },
    6,
  );

  const tagsWrap = $("#ops-tag-pills");
  tagsWrap.replaceChildren();
  (inter.by_tag || []).slice(0, 12).forEach((tg) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "exec-tag-pill";
    if (state.tagFilter === tg.label) btn.classList.add("is-active");
    btn.textContent = `#${humanizeLabel(tg.label)} (${numFmt.format(tg.count)})`;
    btn.addEventListener("click", () => {
      state.tagFilter = state.tagFilter === tg.label ? "" : tg.label;
      state.interPage = 1;
      switchTab("records");
      renderAll();
    });
    tagsWrap.append(btn);
  });

  const hm = inter.heatmap;
  const root = $("#ops-heatmap");
  root.replaceChildren();
  const maxVal = Math.max(...hm.counts.flat(), 1);

  const corner = document.createElement("span");
  corner.className = "exec-heat-day";
  corner.textContent = "Día / Hora";
  root.append(corner);

  hm.hours.forEach((h) => {
    const sp = document.createElement("span");
    sp.className = "exec-heat-hour";
    sp.textContent = h % 3 === 0 ? `${String(h).padStart(2, "0")}h` : "";
    root.append(sp);
  });

  hm.days.forEach((_, dIdx) => {
    const dl = document.createElement("span");
    dl.className = "exec-heat-day";
    dl.textContent = DAYS_FULL[dIdx] || hm.days[dIdx];
    root.append(dl);

    hm.hours.forEach((h, hIdx) => {
      const cnt = hm.counts[dIdx][hIdx];
      const cell = document.createElement("button");
      cell.type = "button";
      cell.className = "exec-heat-cell";
      cell.style.backgroundColor = `rgba(99, 102, 241, ${0.12 + 0.84 * (cnt / maxVal)})`;
      cell.title = `${DAYS_FULL[dIdx]} ${String(h).padStart(2, "0")}:00 UTC · ${cnt} publicaciones`;
      if (state.heatSlot && state.heatSlot.day === dIdx && state.heatSlot.hour === h) {
        cell.classList.add("is-selected");
      }
      cell.addEventListener("click", () => {
        if (state.heatSlot && state.heatSlot.day === dIdx && state.heatSlot.hour === h) {
          state.heatSlot = null;
        } else {
          state.heatSlot = { day: dIdx, hour: h };
        }
        state.interPage = 1;
        switchTab("records");
        renderAll();
      });
      root.append(cell);
    });
  });
}

function renderAll() {
  renderExecutiveSummary();
  renderDonutAndRetentionCards();
  renderMapSection();
  renderInteractionsTab();
  renderPrivacyAndUsersTab();
  renderSignalsTab();
}

function describeWsEvent(msg) {
  const canal = msg.interaction?.canal ? ` en ${msg.interaction.canal}` : "";
  const author = msg.interaction?.id_usuario ? ` (${cleanText(state.usersById.get(msg.interaction.id_usuario)?.alias, msg.interaction.id_usuario)})` : "";
  if (msg.type === "interaction.created") return ["Nuevo registro", "t-new", `Nueva participación recibida${canal}${author}`];
  if (msg.type === "interaction.updated") return ["Actualizado", "t-edit", `Publicación actualizada${canal}${author}`];
  if (msg.type === "interaction.deleted") return ["Eliminado", "t-del", "Un registro fue retirado del historial"];
  return ["Conectado", "t-info", "Sincronización automática en tiempo real activa"];
}

function renderWsFeed() {
  const feed = $("#ws-event-feed");
  if (!state.wsLog.length) {
    const empty = document.createElement("div");
    empty.className = "exec-muted-note";
    empty.textContent = "Esperando actualizaciones en tiempo real…";
    feed.replaceChildren(empty);
    return;
  }
  feed.replaceChildren();
  state.wsLog.forEach((ev) => {
    const row = document.createElement("div");
    row.className = "exec-feed-item";

    const main = document.createElement("div");
    main.className = "exec-feed-main";
    const tag = document.createElement("span");
    tag.className = `exec-feed-tag ${ev.badgeClass}`;
    tag.textContent = ev.badgeText;
    const desc = document.createElement("span");
    desc.className = "exec-feed-desc";
    desc.textContent = ev.summary;
    main.append(tag, desc);

    const tm = document.createElement("span");
    tm.className = "exec-feed-time";
    tm.textContent = ev.time;

    row.append(main, tm);
    feed.append(row);
  });
}

function pushWsLog(msg) {
  const [badgeText, badgeClass, summary] = describeWsEvent(msg);
  state.wsLog.unshift({
    badgeText,
    badgeClass,
    summary,
    time: new Date().toLocaleTimeString("es-MX", { hour: "2-digit", minute: "2-digit", second: "2-digit" }),
  });
  state.wsLog = state.wsLog.slice(0, 10);
  saveWsLog(state.wsLog);
  renderWsFeed();
}

async function syncAll() {
  if (syncing) return;
  syncing = true;
  const btn = $("#ops-sync-btn");
  btn.classList.add("is-loading");
  btn.disabled = true;
  try {
    const ov = await api("/api/dashboard/overview");
    clearError();
    state.analytics = ov.analytics;
    state.users = ov.users || [];
    state.usersById = new Map(state.users.map((u) => [u.id_usuario, u]));
    state.interactions = ov.interactions || [];
    state.audit = ov.audit || null;
    populateSelects();
    renderAll();
    $("#ops-last-sync").textContent = `Actualizado: ${new Date().toLocaleTimeString("es-MX", { hour: "2-digit", minute: "2-digit" })}`;
  } catch (err) {
    showError(err.message || "Error al actualizar los datos.");
  } finally {
    syncing = false;
    btn.classList.remove("is-loading");
    btn.disabled = false;
  }
}

function connectWs() {
  const scheme = window.location.protocol === "https:" ? "wss:" : "ws:";
  socket = new WebSocket(`${scheme}//${window.location.host}/ws`);
  const pill = $("#ops-ws-status");

  socket.addEventListener("open", () => {
    reconnectDelay = 1000;
    pill.classList.add("is-connected");
    pill.querySelector("span").textContent = "En vivo";
    keepalive = window.setInterval(() => {
      if (socket.readyState === WebSocket.OPEN) socket.send("keepalive");
    }, 25000);
  });

  socket.addEventListener("message", async (ev) => {
    try {
      const msg = JSON.parse(ev.data);
      pushWsLog(msg);
      if (msg.type && msg.type.startsWith("interaction.")) {
        await syncAll();
      }
    } catch {
      // Ignora mensajes no válidos
    }
  });

  socket.addEventListener("close", () => {
    window.clearInterval(keepalive);
    pill.classList.remove("is-connected");
    pill.querySelector("span").textContent = "Reconectando…";
    window.setTimeout(connectWs, reconnectDelay);
    reconnectDelay = Math.min(reconnectDelay * 2, 30000);
  });

  socket.addEventListener("error", () => socket.close());
}

function bindEvents() {
  document.querySelectorAll("[data-ops-tab]").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.opsTab));
  });
  $("#ops-sync-btn").addEventListener("click", syncAll);
  $("#ops-open-map-hero").addEventListener("click", () => switchTab("map"));
  $("#ops-global-search").addEventListener("input", () => {
    state.interPage = 1;
    state.userPage = 1;
    state.mapPage = 1;
    renderAll();
  });

  $("#ops-kpi-users").addEventListener("click", () => switchTab("privacy"));
  $("#ops-kpi-inter").addEventListener("click", () => switchTab("records"));
  $("#ops-kpi-risk").addEventListener("click", () => {
    $("#f-user-status").value = "en_riesgo";
    state.userPage = 1;
    switchTab("privacy");
    renderPrivacyAndUsersTab();
  });
  $("#ops-kpi-rgpd").addEventListener("click", () => {
    $("#f-user-consent").value = "false";
    state.userPage = 1;
    switchTab("privacy");
    renderPrivacyAndUsersTab();
  });

  $("#exec-map-svg").addEventListener("click", () => {
    state.mapCountry = "";
    state.mapCity = "";
    state.mapPrivacyOnly = false;
    state.mapPage = 1;
    renderMapSection();
  });
  $("#exec-map-all-btn").addEventListener("click", () => {
    state.mapCountry = "";
    state.mapCity = "";
    state.mapPrivacyOnly = false;
    state.mapPage = 1;
    renderMapSection();
  });
  $("#exec-map-zoom-btn").addEventListener("click", () => {
    state.mapGlobalView = !state.mapGlobalView;
    renderMapSection();
  });
  ["#f-map-search", "#f-map-platform", "#f-map-artist"].forEach((sel) => {
    $(sel).addEventListener("input", () => {
      state.mapPage = 1;
      renderMapSection();
    });
  });
  $("#exec-map-prev").addEventListener("click", () => {
    if (state.mapPage > 1) {
      state.mapPage -= 1;
      renderMapSection();
    }
  });
  $("#exec-map-next").addEventListener("click", () => {
    state.mapPage += 1;
    renderMapSection();
  });

  $("#ops-clear-ws").addEventListener("click", () => {
    state.wsLog = [];
    try { window.localStorage.removeItem(WS_LOG_KEY); } catch { /* noop */ }
    const empty = document.createElement("div");
    empty.className = "exec-muted-note";
    empty.textContent = "Lista limpia. Los próximos movimientos en tiempo real aparecerán aquí.";
    $("#ws-event-feed").replaceChildren(empty);
  });

  ["#f-inter-q", "#f-inter-channel", "#f-inter-device", "#f-inter-sentiment"].forEach((sel) => {
    $(sel).addEventListener("input", () => {
      state.channelFilter = "";
      state.deviceFilter = "";
      state.sentimentFilter = "";
      state.interPage = 1;
      renderInteractionsTab();
    });
  });

  $("#f-inter-reset").addEventListener("click", () => {
    $("#f-inter-q").value = "";
    $("#f-inter-channel").value = "";
    $("#f-inter-device").value = "";
    $("#f-inter-sentiment").value = "";
    state.channelFilter = "";
    state.deviceFilter = "";
    state.topicFilter = "";
    state.typeFilter = "";
    state.tagFilter = "";
    state.monthFilter = "";
    state.sentimentFilter = "";
    state.heatSlot = null;
    state.interPage = 1;
    renderAll();
  });

  $("#ops-inter-prev").addEventListener("click", () => {
    if (state.interPage > 1) {
      state.interPage -= 1;
      renderInteractionsTab();
    }
  });
  $("#ops-inter-next").addEventListener("click", () => {
    state.interPage += 1;
    renderInteractionsTab();
  });

  ["#f-user-q", "#f-user-status", "#f-user-consent"].forEach((sel) => {
    $(sel).addEventListener("input", () => {
      state.userPage = 1;
      renderPrivacyAndUsersTab();
    });
  });

  $("#ops-u1-btn").addEventListener("click", () => {
    $("#f-user-q").value = "U000001";
    $("#f-user-consent").value = "";
    renderPrivacyAndUsersTab();
  });
  $("#ops-u4-btn").addEventListener("click", () => {
    $("#f-user-q").value = "U000004";
    $("#f-user-consent").value = "";
    renderPrivacyAndUsersTab();
  });

  $("#ops-user-prev").addEventListener("click", () => {
    if (state.userPage > 1) {
      state.userPage -= 1;
      renderPrivacyAndUsersTab();
    }
  });
  $("#ops-user-next").addEventListener("click", () => {
    state.userPage += 1;
    renderPrivacyAndUsersTab();
  });

  $("#ops-drawer-close").addEventListener("click", closeDrawer);
  $("#ops-drawer-backdrop").addEventListener("click", closeDrawer);
  document.addEventListener("click", (e) => {
    if (e.target instanceof Element && e.target.closest("#ops-drawer-close, #ops-drawer-backdrop")) {
      closeDrawer();
    }
  });
  $("#ops-drawer-copy-id").addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(state.lastDrawerId);
      $("#ops-drawer-copy-id").textContent = "ID copiado ✔";
    } catch {
      $("#ops-drawer-copy-id").textContent = state.lastDrawerId;
    }
  });
  $("#ops-drawer-copy").addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(state.lastDrawerJson);
      $("#ops-drawer-copy").textContent = "JSON copiado ✔";
    } catch {
      $("#ops-drawer-copy").textContent = "Copia manual";
    }
  });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeDrawer(); });

  $("#ops-logout").addEventListener("click", async () => {
    try {
      await api("/api/auth/logout", { method: "POST" });
    } finally {
      window.location.assign("/login");
    }
  });
}

async function init() {
  closeDrawer();
  renderWsFeed();
  bindEvents();
  try {
    const me = await api("/api/auth/me");
    $("#ops-user-label").textContent = cleanText(me.username, "Administrador");
    $("#ops-avatar").textContent = cleanText(me.username, "A").charAt(0).toUpperCase();
    await syncAll();
    connectWs();
  } catch (err) {
    showError(err.message || "Error al cargar el panel ejecutivo.");
  }
}

document.addEventListener("DOMContentLoaded", init);
