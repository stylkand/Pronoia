// Pronoia dashboard. Plain ES module, no build step.

const RISKS = [
  { id: "high", label: "High", color: "#c8102e", text: "#b00d27" },
  { id: "medium", label: "Medium", color: "#e2700f", text: "#a94f00" },
  { id: "low", label: "Low", color: "#d9a400", text: "#7d6000" },
  { id: "nearby", label: "Within 100 m", color: "#6b7b8c", text: "#4f6475" },
  { id: "none", label: "Clear", color: "#c2cbd1", text: "#4f6475" },
];
const RISK = Object.fromEntries(RISKS.map((r) => [r.id, r]));

const KINDS = {
  school: ["School", "Schools"],
  kindergarten: ["Kindergarten", "Kindergartens"],
  higher_education: ["University or college", "Universities and colleges"],
  hospital: ["Hospital", "Hospitals"],
  clinic: ["Clinic", "Clinics"],
  care_home: ["Care home", "Care homes"],
  fire_station: ["Fire station", "Fire stations"],
};

const SCENARIOS = [
  { id: 50, label: "50-year flood", color: "#1b4f80", opacity: 0.45 },
  { id: 100, label: "100-year flood", color: "#4b8fc4", opacity: 0.35 },
  { id: 1000, label: "1000-year flood", color: "#a9cfe6", opacity: 0.4 },
];

const EXPLAIN = {
  high: "Inside the 50-year flood zone: about a 2% chance of flooding in any year.",
  medium: "Inside the 100-year flood zone: about a 1% chance of flooding in any year.",
  low: "Inside the 1000-year flood zone: exposed in extreme events.",
};

const state = {
  region_id: "",
  municipality_id: "",
  kinds: new Set(Object.keys(KINDS)),
  risks: new Set(RISKS.map((r) => r.id)),
  scenarios: new Set(SCENARIOS.map((s) => s.id)),
  municipalities: [],
  regions: [],
};

const $ = (sel) => document.querySelector(sel);
const fmt = new Intl.NumberFormat("en-GB");

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class") node.className = v;
    else if (k === "style") node.style.cssText = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) {
    if (c === null || c === undefined || c === false) continue;
    node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return node;
}

class ApiError extends Error {
  constructor(status, message) { super(message); this.status = status; }
}

async function api(path) {
  const res = await fetch(path);
  if (!res.ok) {
    let msg = res.statusText;
    try { msg = (await res.json()).error || msg; } catch { /* not JSON */ }
    throw new ApiError(res.status, msg);
  }
  return res.json();
}

function filterQuery({ withRisk = true } = {}) {
  const p = new URLSearchParams();
  if (state.region_id) p.set("region_id", state.region_id);
  if (state.municipality_id) p.set("municipality_id", state.municipality_id);
  if (state.kinds.size && state.kinds.size < Object.keys(KINDS).length) p.set("kind", [...state.kinds].join(","));
  if (withRisk && state.risks.size < RISKS.length) p.set("risk", [...state.risks].join(","));
  return p;
}

function kindLabel(kind, plural = false) {
  return (KINDS[kind] || [kind, kind])[plural ? 1 : 0];
}

// "Δήμος Αλίμου" -> "Αλίμου" for compact lists; sorting ignores the prefix too.
function shortName(name) {
  return (name || "").replace(/^(δήμος|δημος|ΔΗΜΟΣ|Δήμος|Δημος)\s+/u, "").trim() || name;
}

function cleanName(v) {
  return v && v !== "null" ? v : null;
}

function placeName() {
  if (state.municipality_id) {
    return (state.municipalities.find((m) => String(m.id) === state.municipality_id) || {}).name;
  }
  if (state.region_id) {
    return (state.regions.find((r) => String(r.id) === state.region_id) || {}).name;
  }
  return null;
}

// ---------------------------------------------------------------- map

let map = null;
const emptyFC = { type: "FeatureCollection", features: [] };

function initMap(bounds) {
  if (!window.maplibregl) {
    $("#map").append(el("p", { class: "map-error", style: "padding:24px" }, "The map library could not load. Check your internet connection."));
    return;
  }
  map = new maplibregl.Map({
    container: "map",
    style: "https://tiles.openfreemap.org/styles/positron",
    bounds: bounds ? [[bounds.west, bounds.south], [bounds.east, bounds.north]] : [[19.3, 34.7], [29.7, 41.8]],
    fitBoundsOptions: { padding: 30 },
    attributionControl: { compact: true },
  });
  map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "bottom-right");

  map.on("load", () => {
    map.addSource("zones", {
      type: "vector",
      tiles: [`${location.origin}/tiles/zones/{z}/{x}/{y}.pbf`],
      minzoom: 5,
      maxzoom: 16,
    });
    // Widest zone first so the deeper ones sit on top.
    for (const s of [...SCENARIOS].reverse()) {
      map.addLayer({
        id: `zone-${s.id}`,
        type: "fill",
        source: "zones",
        "source-layer": "zones",
        filter: ["==", ["get", "scenario"], s.id],
        paint: { "fill-color": s.color, "fill-opacity": s.opacity },
      });
    }

    map.addSource("historical", { type: "geojson", data: emptyFC });
    map.addLayer({
      id: "historical",
      type: "circle",
      source: "historical",
      paint: {
        "circle-radius": ["interpolate", ["linear"], ["zoom"], 8, 2, 14, 5],
        "circle-color": "#ffffff",
        "circle-stroke-color": "#1b4f80",
        "circle-stroke-width": 1.5,
      },
    });

    map.addSource("buildings", { type: "geojson", data: emptyFC });
    map.addLayer({
      id: "buildings",
      type: "circle",
      source: "buildings",
      layout: { "circle-sort-key": ["get", "risk_rank"] },
      paint: {
        "circle-color": ["match", ["get", "risk"], ...RISKS.flatMap((r) => [r.id, r.color]), "#999"],
        "circle-radius": [
          "interpolate", ["linear"], ["zoom"],
          8, ["match", ["get", "risk"], "none", 1.5, 3],
          14, ["match", ["get", "risk"], "none", 4, 7],
        ],
        "circle-stroke-color": "#ffffff",
        "circle-stroke-width": ["interpolate", ["linear"], ["zoom"], 8, 0.5, 14, 1.5],
      },
    });

    map.on("click", "buildings", (e) => openCard(e.features[0].properties.id));
    map.on("mouseenter", "buildings", () => { map.getCanvas().style.cursor = "pointer"; });
    map.on("mouseleave", "buildings", () => { map.getCanvas().style.cursor = ""; });

    const popup = new maplibregl.Popup({ closeButton: false, closeOnClick: false, offset: 8 });
    map.on("mousemove", "buildings", (e) => {
      const p = e.features[0].properties;
      popup.setLngLat(e.lngLat).setDOMContent(
        el("div", {}, el("strong", {}, p.name || `Unnamed ${kindLabel(p.kind).toLowerCase()}`), el("br"), ["high", "medium", "low"].includes(p.risk) ? `${RISK[p.risk].label} risk` : RISK[p.risk].label)
      ).addTo(map);
    });
    map.on("mouseleave", "buildings", () => popup.remove());

    api("/api/historical").then((fc) => map.getSource("historical").setData(fc)).catch(() => {});
    refresh();
  });
}

function setBuildings(fc) {
  const src = map && map.getSource && map.getSource("buildings");
  if (src) src.setData(fc);
}

function applyScenarioVisibility() {
  if (!map || !map.getLayer) return;
  for (const s of SCENARIOS) {
    if (map.getLayer(`zone-${s.id}`)) {
      map.setLayoutProperty(`zone-${s.id}`, "visibility", state.scenarios.has(s.id) ? "visible" : "none");
    }
  }
}

// ---------------------------------------------------------------- panel

function renderFilters() {
  const regionSel = $("#region");
  for (const r of state.regions) regionSel.append(el("option", { value: r.id }, r.name));
  regionSel.addEventListener("change", () => {
    state.region_id = regionSel.value;
    state.municipality_id = "";
    fillMunicipalities();
    refresh({ zoom: true });
  });

  const sel = $("#municipality");
  fillMunicipalities();
  sel.addEventListener("change", () => { state.municipality_id = sel.value; refresh({ zoom: true }); });

  const kinds = $("#kinds");
  for (const [id, [, plural]] of Object.entries(KINDS)) {
    const input = el("input", { type: "checkbox", value: id, checked: true });
    input.addEventListener("change", () => {
      input.checked ? state.kinds.add(id) : state.kinds.delete(id);
      if (state.kinds.size === 0) { state.kinds.add(id); input.checked = true; return; }
      refresh();
    });
    kinds.append(el("label", { class: "chip" }, input, el("span", {}, plural)));
  }

  const sc = $("#scenarios");
  for (const s of SCENARIOS) {
    const input = el("input", { type: "checkbox", checked: true });
    input.addEventListener("change", () => {
      input.checked ? state.scenarios.add(s.id) : state.scenarios.delete(s.id);
      applyScenarioVisibility();
    });
    sc.append(el("label", {}, input, el("span", { class: `swatch s${s.id}` }), s.label));
  }
}

function fillMunicipalities() {
  const sel = $("#municipality");
  const list = state.municipalities
    .filter((m) => !state.region_id || String(m.region_id) === state.region_id)
    .sort((a, b) => shortName(a.name).localeCompare(shortName(b.name), "el"));
  sel.replaceChildren(
    el("option", { value: "" }, state.region_id ? "All municipalities in the region" : "All municipalities"),
    ...list.map((m) => el("option", { value: m.id }, shortName(m.name)))
  );
  sel.value = state.municipality_id;
}

function renderSummary(sum) {
  const where = placeName();
  const n = state.kinds.size;
  const kindsText = n === Object.keys(KINDS).length ? "public facilities"
    : n <= 2 ? [...state.kinds].map((k) => kindLabel(k, true).toLowerCase()).join(" and ")
    : "facilities of the selected types";
  const head = $("#headline-text");
  head.replaceChildren(
    el("strong", {}, fmt.format(sum.in_zone)),
    `of ${fmt.format(sum.total)} ${kindsText}${where ? ` in ${where}` : ""} sit inside a mapped flood zone.`
  );

  const total = sum.total || 1;
  $("#gauge").replaceChildren(
    ...RISKS.map((r) => el("span", {
      class: r.id, title: `${r.label}: ${sum.by_risk[r.id] || 0}`,
      style: `width:${(100 * (sum.by_risk[r.id] || 0)) / total}%`,
    }))
  );

  $("#risk-legend").replaceChildren(
    ...RISKS.map((r) => {
      const input = el("input", { type: "checkbox", checked: state.risks.has(r.id) });
      input.addEventListener("change", () => {
        input.checked ? state.risks.add(r.id) : state.risks.delete(r.id);
        loadBuildings();
        renderSummary(sum);
      });
      return el("li", {},
        el("label", { class: state.risks.has(r.id) ? "" : "off" },
          input, el("span", { class: `dot ${r.id}` }), ["high", "medium", "low"].includes(r.id) ? `${r.label} risk` : r.label,
          el("span", { class: "count" }, fmt.format(sum.by_risk[r.id] || 0))));
    })
  );
}

function renderRanking(rows) {
  const list = $("#ranking-list");
  if (!rows.length) {
    list.replaceChildren(el("li", { class: "empty-row" }, "No facilities in flood zones for this selection."));
    return;
  }
  list.replaceChildren(
    ...rows.slice(0, 12).map((r) => el("li", {},
      el("button", {
        type: "button",
        "aria-current": String(r.id) === state.municipality_id ? "true" : null,
        onclick: () => {
          state.municipality_id = String(r.id) === state.municipality_id ? "" : String(r.id);
          const m = state.municipalities.find((x) => String(x.id) === String(r.id));
          if (state.municipality_id && m && m.region_id && !state.region_id) {
            state.region_id = String(m.region_id);
            $("#region").value = state.region_id;
            fillMunicipalities();
          }
          $("#municipality").value = state.municipality_id;
          refresh({ zoom: true });
        },
      },
      el("span", {}, shortName(r.name) || "Outside any municipality"),
      el("span", { class: "n" }, fmt.format(r.in_zone)),
      el("span", { class: "pct" },
        `${r.pct_in_zone}% of ${fmt.format(r.total)} facilities${!state.region_id && r.region ? `, ${r.region}` : ""}`)
      )))
  );
}

async function loadBuildings({ zoom = false } = {}) {
  const fc = await api(`/api/buildings?${filterQuery()}`);
  setBuildings(fc);
  if (zoom && map && fc.features.length) {
    const b = new maplibregl.LngLatBounds();
    fc.features.forEach((f) => b.extend(f.geometry.coordinates));
    map.fitBounds(b, { padding: 60, maxZoom: 14 });
  }
}

async function refresh({ zoom = false } = {}) {
  const q = filterQuery({ withRisk: false });
  $("#export").href = `/api/export.csv?${filterQuery()}`;
  const [sum, ranking] = await Promise.all([
    api(`/api/summary?${q}`),
    api(`/api/municipalities?${q}`),
  ]);
  renderSummary(sum);
  renderRanking(ranking);
  await loadBuildings({ zoom });
}

// ---------------------------------------------------------------- building card

function osmUrl(ref) {
  const type = { n: "node", w: "way", r: "relation" }[ref[0]];
  return type ? `https://www.openstreetmap.org/${type}/${ref.slice(1)}` : null;
}

async function openCard(id) {
  const card = $("#card");
  let b;
  try { b = await api(`/api/buildings/${id}`); } catch { return; }
  const risk = RISK[b.risk];
  let explain = EXPLAIN[b.risk];
  if (!explain) {
    explain = b.dist_m == null
      ? "No mapped flood zone in this area."
      : `Outside the mapped flood zones, ${fmt.format(Math.round(b.dist_m))} m from the nearest one.`;
  }
  const zone = (scen, hit) => el("div", { class: `zone${hit ? " hit" : ""}` },
    el("b", {}, `${scen}-yr`), hit ? "inside" : "outside");
  const url = osmUrl(b.osm_ref);

  card.style.setProperty("--risk-color", risk.color);
  card.style.setProperty("--risk-text", risk.text);
  card.replaceChildren(
    el("button", { class: "close", type: "button", "aria-label": "Close", onclick: () => { card.hidden = true; } }, "×"),
    el("h2", {}, b.name || `Unnamed ${kindLabel(b.kind).toLowerCase()}`),
    el("p", { class: "meta" }, kindLabel(b.kind)),
    el("p", { class: "meta" }, [cleanName(b.municipality), cleanName(b.region)].filter(Boolean).join(", ") || "Municipality unknown"),
    el("p", { class: "risk-name" }, b.risk === "none" ? "Clear of mapped zones" : b.risk === "nearby" ? "Within 100 m of a flood zone" : `${risk.label} risk`),
    el("p", { class: "explain" }, explain),
    el("div", { class: "zones" }, zone(50, b.in_50), zone(100, b.in_100), zone(1000, b.in_1000)),
    el("ul", { class: "facts" },
      el("li", {}, b.hist_500m === 1 ? "1 recorded past flood within 500 m" : `${b.hist_500m} recorded past floods within 500 m`),
      b.dist_m != null && b.risk_rank < 2 ? el("li", {}, `${fmt.format(Math.round(b.dist_m))} m to the nearest flood zone`) : null),
    url ? el("a", { href: url, target: "_blank", rel: "noopener" }, "View on OpenStreetMap") : null,
  );
  card.hidden = false;
  if (map) map.easeTo({ center: [b.lon, b.lat], zoom: Math.max(map.getZoom(), 14) });
}

// ---------------------------------------------------------------- search

function initSearch() {
  const input = $("#search");
  const list = $("#search-results");
  let timer = null;
  let active = -1;
  let items = [];

  const close = () => { list.hidden = true; active = -1; };
  const choose = (r) => { close(); input.value = r.name || ""; openCard(r.id); };
  const highlight = () => [...list.children].forEach((li, i) => li.setAttribute("aria-selected", String(i === active)));

  input.addEventListener("input", () => {
    clearTimeout(timer);
    const q = input.value.trim();
    if (q.length < 2) { close(); return; }
    timer = setTimeout(async () => {
      try { items = await api(`/api/search?q=${encodeURIComponent(q)}`); } catch { items = []; }
      list.replaceChildren(...(items.length
        ? items.map((r) => el("li", { role: "option", onmousedown: (e) => { e.preventDefault(); choose(r); } },
            el("span", { class: `dot ${r.risk}` }),
            el("span", {}, r.name),
            el("span", { class: "sub" }, [kindLabel(r.kind), cleanName(r.municipality)].filter(Boolean).join(", "))))
        : [el("li", { class: "none-found" }, "No matches")]));
      active = -1;
      list.hidden = false;
    }, 200);
  });
  input.addEventListener("keydown", (e) => {
    if (list.hidden || !items.length) return;
    if (e.key === "ArrowDown") { active = Math.min(active + 1, items.length - 1); highlight(); e.preventDefault(); }
    else if (e.key === "ArrowUp") { active = Math.max(active - 1, 0); highlight(); e.preventDefault(); }
    else if (e.key === "Enter" && active >= 0) { choose(items[active]); e.preventDefault(); }
    else if (e.key === "Escape") close();
  });
  input.addEventListener("blur", () => setTimeout(close, 100));
}

// ---------------------------------------------------------------- start

async function start() {
  $("#method-link").addEventListener("click", (e) => { e.preventDefault(); $("#method").showModal(); });
  initSearch();

  let meta;
  try {
    meta = await api("/api/meta");
  } catch (err) {
    if (err.status === 503) {
      $("#empty").hidden = false;
      $("#headline-text").textContent = "No data loaded yet.";
    } else {
      $("#headline-text").textContent = `Could not reach the API (${err.message}).`;
    }
    initMap(null);
    return;
  }

  state.municipalities = meta.municipalities;
  state.regions = meta.regions || [];
  if (meta.last_run) {
    const rbds = meta.last_run.rbds;
    $("#scope").textContent = rbds.length >= 14
      ? "Flood exposure of schools, hospitals and care homes across Greece"
      : `Flood exposure of schools, hospitals and care homes, river basin district ${rbds.join(", ")}`;
    $("#last-run").textContent = `Data loaded ${meta.last_run.finished_at.slice(0, 16)}`;
  }
  renderFilters();
  initMap(meta.bounds);
  if (!map) refresh();  // map library missing: still fill the panel
}

start();
