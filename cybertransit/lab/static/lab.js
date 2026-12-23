/* CyberTransit lab console. Polls /lab/api/state once a second and redraws. */
"use strict";

const $ = (s, r = document) => r.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
}[c]));
const fmtTime = (t) => new Date(t * 1000).toLocaleTimeString("zh-TW", { hour12: false });
const fmtEta = (m) => (m === null || m === undefined ? "--" : m < 0.5 ? "進站中" : `${m.toFixed(1)} 分`);

let LANES = ["open", "defended"]; // the server adds "pico" when a board is attached
const LANE = {
  open: { label: "防禦關閉", color: "var(--series-2)" },
  defended: { label: "防禦開啟", color: "var(--series-1)" },
  pico: { label: "Pico 實體板", color: "var(--series-3)" },
};
const C = {
  critical: "#dc3c3d", warning: "#fbb315", serious: "#f18a59", good: "#0aac23",
  neutral: "#383838", legit: "#d0d0d0", route: "#5d6470", surface: "#121212",
  open: "#e76624", defended: "#338ced", pico: "#00a888", axis: "#474747", text2: "#9c9c9c",
};

let META = null;
let STATE = null;
let cursor = 0;
let events = [];
const history = [];       // [{t, <lane>: mean ETA error}]
let selected = null;      // selected event
let target = "both";
let shownLane = "open";    // the one lane whose map and numbers are on screen
const prevLayers = { open: {}, defended: {}, pico: {} };
const LAYER_NAME = {};
const ATTACK_NAME = { legit: "合法回放", external: "外部腳本" };

/* --------------------------------------------------------------- tooltip */
const tip = $("#tip");
document.addEventListener("mouseover", (e) => {
  const el = e.target.closest("[data-tip]");
  if (!el) return;
  tip.textContent = el.getAttribute("data-tip");
  tip.hidden = false;
});
document.addEventListener("mousemove", (e) => {
  if (tip.hidden) return;
  const pad = 14;
  let x = e.clientX + pad, y = e.clientY + pad;
  const r = tip.getBoundingClientRect();
  if (x + r.width > innerWidth - 8) x = e.clientX - r.width - pad;
  if (y + r.height > innerHeight - 8) y = e.clientY - r.height - pad;
  tip.style.left = `${x}px`;
  tip.style.top = `${y}px`;
});
document.addEventListener("mouseout", (e) => {
  const el = e.target.closest("[data-tip]");
  if (el && !el.contains(e.relatedTarget)) tip.hidden = true;
});

/* ------------------------------------------------------------ projection */
const MAP_W = 640, MAP_H = 380;
let PROJ = null;

function makeProjection(poly) {
  const lat0 = poly.reduce((s, p) => s + p[0], 0) / poly.length;
  const kx = Math.cos((lat0 * Math.PI) / 180);
  const xs = poly.map((p) => p[1] * kx), ys = poly.map((p) => -p[0]);
  let [x0, x1, y0, y1] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
  const mx = (x1 - x0) * 0.08, my = (y1 - y0) * 0.1;
  x0 -= mx; x1 += mx; y0 -= my; y1 += my;
  const pad = 14;
  const s = Math.min((MAP_W - 2 * pad) / (x1 - x0), (MAP_H - 2 * pad) / (y1 - y0));
  const ox = (MAP_W - (x1 - x0) * s) / 2, oy = (MAP_H - (y1 - y0) * s) / 2;
  const center = [lat0, poly.reduce((a, p) => a + p[1], 0) / poly.length];
  return {
    x: (lat, lon) => ox + (lon * kx - x0) * s,
    y: (lat, lon) => oy + (-lat - y0) * s,
    pxPerM: s / 111320,
    center,
  };
}

function haversineKm(a, b) {
  const R = 6371, r = Math.PI / 180;
  const dLat = (b[0] - a[0]) * r, dLon = (b[1] - a[1]) * r;
  const h = Math.sin(dLat / 2) ** 2 + Math.cos(a[0] * r) * Math.cos(b[0] * r) * Math.sin(dLon / 2) ** 2;
  return 2 * R * Math.asin(Math.sqrt(h));
}

/* What the maps show: the whole route, or a window around one bus. All lanes share it. */
const FULL = { k: 1, cx: MAP_W / 2, cy: MAP_H / 2, id: null };
const FOLLOW_ZOOM = 8;
const ZOOM_ATTACKS = ["replay", "drift", "poison"]; // too small to see on the whole route
let VIEW = FULL;
let viewChoice = "auto"; // "auto", "full", or a bus id

const viewX = (lat, lon) => (PROJ.x(lat, lon) - VIEW.cx) * VIEW.k + MAP_W / 2;
const viewY = (lat, lon) => (PROJ.y(lat, lon) - VIEW.cy) * VIEW.k + MAP_H / 2;
const onRouteMap = (lat, lon) => {
  const x = PROJ.x(lat, lon), y = PROJ.y(lat, lon);
  return x >= 0 && x <= MAP_W && y >= 0 && y <= MAP_H;
};

/** Screen position; points off the map are pinned to its edge. */
function place(lat, lon) {
  const x = viewX(lat, lon), y = viewY(lat, lon);
  const m = 6;
  if (x >= m && x <= MAP_W - m && y >= m && y <= MAP_H - m) return { x, y, off: false };
  const cx = MAP_W / 2, cy = MAP_H / 2;
  const dx = x - cx, dy = y - cy;
  const t = Math.min((cx - m) / Math.abs(dx || 1e-9), (cy - m) / Math.abs(dy || 1e-9));
  return { x: cx + dx * t, y: cy + dy * t, off: true, angle: Math.atan2(dy, dx) };
}

function followedBus() {
  if (viewChoice === "full") return null;
  if (viewChoice !== "auto") return viewChoice;
  const run = STATE.runs.find((r) => ZOOM_ATTACKS.includes(r.kind) && r.target &&
    (r.state === "running" || (r.finished_at && STATE.now - r.finished_at < 8)));
  return run ? run.target : null;
}

/** Follow the bus's true position, or where a lane shows it if it does not exist. */
function busPosition(id) {
  const real = STATE.truth.buses.find((b) => b.id === id);
  if (real) return real;
  for (const n of LANES) {
    const b = STATE.lanes[n].buses.find((x) => x.id === id);
    if (b && onRouteMap(b.lat, b.lon)) return b;
  }
  return null;
}

function updateView() {
  const id = followedBus();
  const at = id && busPosition(id);
  if (!at) {
    if (VIEW === FULL) return;
    VIEW = FULL;
  } else {
    // Move the window only when the bus nears its edge, so motion stays visible.
    if (VIEW.id === id && Math.abs(viewX(at.lat, at.lon) - MAP_W / 2) < MAP_W * 0.35 &&
        Math.abs(viewY(at.lat, at.lon) - MAP_H / 2) < MAP_H * 0.35) return;
    VIEW = { k: FOLLOW_ZOOM, cx: PROJ.x(at.lat, at.lon), cy: PROJ.y(at.lat, at.lon), id };
  }
  LANES.forEach((n) => ($(`#lane-${n} [data-role="base"]`).innerHTML = mapBase()));
}

function renderViewPicker() {
  const ids = STATE.truth.buses.map((b) => b.id).sort();
  if (!["auto", "full", ...ids].includes(viewChoice)) viewChoice = "auto"; // it left the route
  const key = ids.join();
  document.querySelectorAll(".pick-view").forEach((sel) => {
    if (sel.dataset.ids !== key) {
      sel.dataset.ids = key;
      sel.innerHTML = `<option value="auto">自動視角</option><option value="full">整條路線</option>` +
        ids.map((id) => `<option value="${esc(id)}">跟隨 ${esc(id)}</option>`).join("");
    }
    sel.value = viewChoice;
  });
}

function chooseView(value) {
  viewChoice = value;
  if (STATE) renderMaps();
}

/* ---------------------------------------------------------- moving buses */
/* Each lane draws a bus where its last accepted report put it. Between two reports the
   marker glides, taking as long as the reports are apart; a jump is played quickly. */
const JUMP_M = 150;
const calm = matchMedia("(prefers-reduced-motion: reduce)");
const markers = {};      // lane -> Map(bus id -> marker)
const trueMotion = new Map(); // bus id -> motion of the real bus

function moveTo(m, lat, lon, now) {
  if (m.to && m.to[0] === lat && m.to[1] === lon) return;
  if (!m.to) {
    m.from = m.to = [lat, lon];
    m.start = m.changed = now;
    m.ms = 0;
    return;
  }
  const from = positionOf(m, now);
  const jump = haversineKm(from, [lat, lon]) * 1000 > JUMP_M;
  m.ms = calm.matches ? 0 : jump ? 700 : Math.min(3500, Math.max(900, now - m.changed));
  m.from = from;
  m.to = [lat, lon];
  m.start = m.changed = now;
}

function positionOf(m, now) {
  const t = m.ms ? Math.min(1, (now - m.start) / m.ms) : 1;
  return [m.from[0] + (m.to[0] - m.from[0]) * t, m.from[1] + (m.to[1] - m.from[1]) * t];
}

/** Far-away reports are shown at the map's edge, so the marker can be seen leaving. */
function edgeOfMap(lat, lon) {
  if (onRouteMap(lat, lon)) return { at: [lat, lon], km: null };
  const c = PROJ.center;
  let lo = 0, hi = 1;
  for (let i = 0; i < 24; i++) {
    const t = (lo + hi) / 2;
    if (onRouteMap(c[0] + (lat - c[0]) * t, c[1] + (lon - c[1]) * t)) lo = t; else hi = t;
  }
  return { at: [c[0] + (lat - c[0]) * lo, c[1] + (lon - c[1]) * lo], km: haversineKm(c, [lat, lon]) };
}

const SVG = "http://www.w3.org/2000/svg";

function busShape(b, km, label) {
  const susp = b.status === "service_suspended" || b.status === "out_of_service";
  const tipText = `${b.id} · ${kindLabel(b.kind)}\n收到的位置 ${b.lat.toFixed(5)}, ${b.lon.toFixed(5)}\n速度 ${b.speed} km/h · 狀態 ${b.status}\n離路線 ${b.offroute_m} m` +
    (b.dev_m !== null && b.kind !== "legit" ? `\n與真實位置相差 ${b.dev_m} m` : "") + "\n點一下放大跟隨";
  const ring = `stroke="${C.surface}" stroke-width="1.5"`;
  const shape = {
    legit: `<circle r="4.5" fill="${C.legit}" ${ring}/>`,
    stale: `<circle r="4.5" fill="${C.surface}" stroke="${C.legit}" stroke-width="1.5" stroke-dasharray="2 2"/>`,
    phantom: `<rect x="-4" y="-4" width="8" height="8" transform="rotate(45)" fill="${C.critical}" ${ring}/>`,
    tampered: `<circle r="6" fill="${C.critical}" ${ring}/>`,
  }[b.kind];
  const text = `${b.id}${susp ? " · 停駛" : ""}${km === null ? "" : ` · 地圖外 ${km.toFixed(0)} km`}`;
  return [`<circle r="11" fill="transparent"/>${shape}` +
    (susp ? `<circle r="10" fill="none" stroke="${C.warning}" stroke-width="2"/>` : "") +
    (label ? `<text data-role="name" y="4" fill="${b.kind === "legit" ? C.text2 : "#ffb3b3"}" font-size="11">${esc(text)}</text>` : ""), tipText];
}

/** Take over the buses of the latest state; drawBuses() then moves the markers. */
function syncBuses(name, now) {
  const layer = $(`#lane-${name} [data-role="buses"]`);
  const known = (markers[name] ??= new Map());
  const buses = STATE.lanes[name].buses;
  const crowded = buses.filter((b) => b.kind === "phantom").length > 8;
  const seen = new Set();
  for (const b of buses) {
    seen.add(b.id);
    let m = known.get(b.id);
    if (!m) {
      m = { link: document.createElementNS(SVG, "g"), el: document.createElementNS(SVG, "g") };
      m.link.innerHTML = `<line stroke-width="1.2" stroke-dasharray="3 3"/><circle r="4.5" fill="none" stroke="${C.legit}" stroke-width="1.2"/>`;
      m.el.style.cursor = "pointer";
      m.el.dataset.bus = b.id;
      layer.prepend(m.link);
      layer.append(m.el);
      known.set(b.id, m);
    }
    m.kind = b.kind;
    m.linked = !!b.true && b.kind !== "legit";
    m.pinned = b.kind === "tampered" || (b.kind === "phantom" && !crowded);
    const edge = edgeOfMap(b.lat, b.lon);
    moveTo(m, edge.at[0], edge.at[1], now);
    const [html, tipText] = busShape(b, edge.km, m.pinned || b.id === VIEW.id);
    if (m.html !== html) m.el.innerHTML = m.html = html;
    m.el.setAttribute("data-tip", tipText);
    m.link.firstChild.setAttribute("stroke", b.kind === "stale" ? C.text2 : C.critical);
    if (b.kind === "tampered") layer.append(m.el); // on top
  }
  for (const [id, m] of known) {
    if (seen.has(id)) continue;
    m.el.remove();
    m.link.remove();
    known.delete(id);
  }
}

function drawBuses(name, now) {
  for (const [id, m] of markers[name] || []) {
    const pos = positionOf(m, now), p = place(pos[0], pos[1]);
    // In a zoomed view, buses elsewhere on the route are simply out of sight.
    const show = !p.off || VIEW.k === 1 || (m.pinned && id === VIEW.id);
    m.el.setAttribute("display", show ? "inline" : "none");
    m.el.setAttribute("transform", `translate(${p.x.toFixed(2)} ${p.y.toFixed(2)})`);
    const label = m.el.querySelector('[data-role="name"]');
    if (label) {
      const right = p.x < MAP_W * 0.6;
      label.setAttribute("x", right ? 10 : -10);
      label.setAttribute("text-anchor", right ? "start" : "end");
    }
    const real = m.linked && trueMotion.get(id);
    m.link.setAttribute("display", real && show ? "inline" : "none");
    if (!real || !show) continue;
    const at = positionOf(real, now), x = viewX(at[0], at[1]), y = viewY(at[0], at[1]);
    const [line, ghost] = m.link.children;
    line.setAttribute("x1", x); line.setAttribute("y1", y);
    line.setAttribute("x2", p.x); line.setAttribute("y2", p.y);
    ghost.setAttribute("cx", x); ghost.setAttribute("cy", y);
  }
}

let lastDraw = 0;
function animate(now) {
  requestAnimationFrame(animate);
  if (!STATE || now - lastDraw < 40) return; // 25 per second is smooth enough
  lastDraw = now;
  drawBuses(shownLane, now);
}

function renderMaps() {
  const now = performance.now();
  renderViewPicker();
  updateView();
  const real = new Set();
  for (const b of STATE.truth.buses) {
    real.add(b.id);
    if (!trueMotion.has(b.id)) trueMotion.set(b.id, {});
    moveTo(trueMotion.get(b.id), b.lat, b.lon, now);
  }
  for (const id of trueMotion.keys()) if (!real.has(id)) trueMotion.delete(id);
  LANES.forEach((n) => {
    renderMap(n);
    syncBuses(n, now);
    drawBuses(n, now);
  });
}

/* --------------------------------------------------------------- startup */
async function init() {
  META = await (await fetch("/lab/api/meta")).json();
  LANES = META.lanes;
  PROJ = makeProjection(META.polyline);
  META.layers.forEach((l) => (LAYER_NAME[l.id] = l.name));
  LAYER_NAME.schema = "格式檢查";
  LAYER_NAME.link = "Pico 連線";
  LAYER_NAME.other = "其他";
  META.attacks.forEach((a) => (ATTACK_NAME[a.kind] = a.name));
  $("#route-name").textContent = META.route_name;
  $("#attribution").textContent = META.attribution + (META.synthetic ? "（站牌位置為真實資料，公車為模擬資料）" : "");
  $("#feed-kind").textContent = META.synthetic ? "模擬車流" : "真實錄影";
  buildLaneSlots();
  buildAttackCards();
  LANES.forEach(buildLane);
  $("#eta-legend").innerHTML = LANES.map(
    (n) => `<span class="lg"><i class="sw" style="background:${C[n]}"></i>${LANE[n].label}</span>`
  ).join("");
  $("#target").addEventListener("change", (e) => (target = e.target.value));
  $("#reset").addEventListener("click", resetLab);
  $("#f-lane").addEventListener("change", renderLog);
  $("#f-kind").addEventListener("change", renderLog);
  $("#log-rows").addEventListener("click", (e) => {
    const tr = e.target.closest("tr[data-id]");
    if (!tr) return;
    selected = events.find((ev) => ev.id === Number(tr.dataset.id)) || null;
    renderDetail();
    renderLog();
    LANES.forEach((n) => renderMap(n));
  });
  $("#lanes").addEventListener("change", (e) => {
    if (e.target.matches(".pick-lane")) showLane(e.target.value);
    if (e.target.matches(".pick-view")) chooseView(e.target.value);
  });
  showLane(shownLane);
  $("#lanes").addEventListener("click", (e) => {
    const bus = e.target.closest("[data-bus]");
    if (bus) chooseView(VIEW.id === bus.dataset.bus ? "full" : bus.dataset.bus);
  });
  requestAnimationFrame(animate);
  poll();
}

/** Everything on the page that lists the lanes. */
function buildLaneSlots() {
  $("#lanes").innerHTML = LANES.map((n) =>
    `<article class="panel lane" id="lane-${n}" data-lane="${n}"></article>`).join("");
  $("#target").innerHTML = `<option value="both">攻擊全部伺服器</option>` +
    LANES.map((n) => `<option value="${n}">只攻擊${LANE[n].label}</option>`).join("");
  $("#f-lane").innerHTML = `<option value="all">全部伺服器</option>` +
    LANES.map((n) => `<option value="${n}">${LANE[n].label}</option>`).join("");
  $("#runs-head").innerHTML = `<th>#</th><th>攻擊</th><th>目標車輛</th><th>狀態</th>` +
    LANES.map((n) => `<th>${LANE[n].label}：通過 / 送出</th>`).join("") + `<th>攔截的防禦層</th><th>觀察</th>`;
}

function showLane(name) {
  shownLane = name;
  LANES.forEach((n) => {
    $(`#lane-${n}`).hidden = n !== name;
    $(`#lane-${n} .pick-lane`).value = name;
  });
  if (STATE) renderMaps();
}

function buildAttackCards() {
  $("#attack-cards").innerHTML = META.attacks.map((a) => `
    <div class="card" id="card-${a.kind}" data-tip="${esc(a.actor)}\n${esc(a.what)}\n\n沒防禦：${esc(a.open_effect)}\n有防禦：${esc(a.defense)}">
      <div class="card-top">
        <span class="card-title">${esc(a.name)}</span>
        <span class="tier ${a.tier === "進階" ? "adv" : ""}">${esc(a.tier)}</span>
      </div>
      <button class="btn fire" data-kind="${a.kind}">發動攻擊</button>
      <div class="progress"><i></i></div>
      <div class="live"></div>
    </div>`).join("");
  $("#attack-cards").addEventListener("click", async (e) => {
    const btn = e.target.closest("button[data-kind]");
    if (!btn) return;
    btn.disabled = true;
    const r = await fetch("/lab/api/attacks", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ kind: btn.dataset.kind, target }),
    });
    if (!r.ok) {
      const body = await r.json().catch(() => ({}));
      toast(body.detail || "無法發動攻擊");
      btn.disabled = false;
    }
  });
}

function buildLane(name) {
  const el = $(`#lane-${name}`);
  const layers = META.layers.map((l, i) => `
      <div class="layer ${name === "open" ? "off" : ""}" data-layer="${l.id}"
           data-tip="L${i + 1} ${esc(l.name)} (${esc(l.en)})\n${esc(l.detail)}">
        <div class="ln">L${i + 1}</div><div class="lt">${esc(l.name)}</div>
        <div class="lc">${name === "open" ? "未啟用" : "0 <small>擋</small>"}</div>
      </div>${i < META.layers.length - 1 ? '<span class="arrow">›</span>' : ""}`).join("");
  el.innerHTML = `
    <div class="map-wrap">
      <div class="map-bar">
        <span class="lane-swatch" style="background:${LANE[name].color}"></span>
        <select class="pick-lane" aria-label="顯示哪一台伺服器">${LANES.map((n) => `<option value="${n}">${LANE[n].label}</option>`).join("")}</select>
        <select class="pick-view" aria-label="地圖視角"></select>
        <div class="integrity" data-role="integrity"></div>
      </div>
      <div class="map-box">
        <span class="map-badge" data-role="map-badge" hidden></span>
        <svg class="map" viewBox="0 0 ${MAP_W} ${MAP_H}" role="img" aria-label="${LANE[name].label} 的公車地圖">
          <g data-role="base">${mapBase()}</g>
          <g data-role="dyn"></g>
          <g data-role="buses"></g>
        </svg>
      </div>
      <div class="map-legend">${mapLegend()}</div>
    </div>
    ${name === "pico" ? '<div class="device" data-role="device"></div>' : ""}
    <div class="kpis" data-role="kpis"></div>
    <div class="pipeline">${layers}<span class="arrow">›</span>
      <div class="layer sink" data-role="sink" data-tip="通過所有檢查的封包會改變看板">
        <div class="ln">寫入</div><div class="lt">站牌看板</div><div class="lc" data-role="sink-n">0</div>
      </div>
    </div>
    <div class="strip-head">
      <h3>${META.stops.length} 個站牌的 ETA</h3>
      <div class="strip-legend">
        <span class="lg"><i class="sw" style="background:${C.neutral}"></i>一致</span>
        <span class="lg"><i class="sw" style="background:${C.serious}"></i>誤差 1–5 分</span>
        <span class="lg"><i class="sw" style="background:${C.critical}"></i>誤差 &gt;5 分 / 假車接管</span>
        <span class="lg"><i class="sw" style="background:${C.warning}"></i>停 = 顯示停駛</span>
        <span class="lg"><i class="sw" style="background:#5b5b5b"></i>誤擋而延遲</span>
      </div>
    </div>
    <div class="strip" data-role="strip"></div>
    <div class="strip-axis"><span>起點 ${esc(META.stops[0].name_zh)}</span><span>終點 ${esc(META.stops[META.stops.length - 1].name_zh)}</span></div>
    <table class="worst"><thead><tr><th>受影響最嚴重的站牌</th><th class="num">看板顯示</th><th class="num">真實</th><th>原因</th></tr></thead>
      <tbody data-role="worst"></tbody></table>`;
}

function mapBase() {
  const pts = META.polyline.map((p) => `${viewX(p[0], p[1]).toFixed(1)},${viewY(p[0], p[1]).toFixed(1)}`).join(" ");
  const corridor = Math.max(2, META.max_offroute_m * 2 * PROJ.pxPerM * VIEW.k);
  const stops = META.stops.map((s) => `
    <circle cx="${viewX(s.lat, s.lon).toFixed(1)}" cy="${viewY(s.lat, s.lon).toFixed(1)}" r="2.6"
      fill="#8a8f98" data-tip="#${s.seq} ${esc(s.name_zh)}\n${esc(s.name_en)}"/>${VIEW.k > 1 ? `
    <text x="${(viewX(s.lat, s.lon) + 7).toFixed(1)}" y="${(viewY(s.lat, s.lon) - 7).toFixed(1)}" fill="${C.text2}" font-size="11">${esc(s.name_zh)}</text>` : ""}`).join("");
  const first = META.stops[0], last = META.stops[META.stops.length - 1];
  return `
    <polyline points="${pts}" fill="none" stroke="#2a3340" stroke-opacity=".55" stroke-width="${corridor.toFixed(1)}"
      stroke-linejoin="round" stroke-linecap="round"
      data-tip="路線走廊：距離路線 ${META.max_offroute_m} m 以內 (路線比對防禦的容許範圍)"/>
    <polyline points="${pts}" fill="none" stroke="${C.route}" stroke-width="2" stroke-linejoin="round"/>
    ${stops}
    ${VIEW.k > 1 ? "" : `<text x="${viewX(first.lat, first.lon) + 6}" y="${viewY(first.lat, first.lon) + 14}" fill="${C.text2}" font-size="11">起 ${esc(first.name_zh)}</text>
    <text x="${viewX(last.lat, last.lon) - 6}" y="${viewY(last.lat, last.lon) - 8}" fill="${C.text2}" font-size="11" text-anchor="end">終 ${esc(last.name_zh)}</text>`}`;
}

function mapLegend() {
  const s = (inner) => `<svg width="14" height="14" viewBox="-7 -7 14 14">${inner}</svg>`;
  return [
    [s(`<circle r="4.5" fill="${C.legit}" stroke="${C.surface}" stroke-width="1.5"/>`), "正常公車"],
    [s(`<circle r="5" fill="${C.critical}" stroke="${C.surface}" stroke-width="1.5"/>`), "被竄改 (虛線連到真實位置)"],
    [s(`<rect x="-4" y="-4" width="8" height="8" transform="rotate(45)" fill="${C.critical}"/>`), "幽靈公車 (不存在)"],
    [s(`<circle r="4.5" fill="none" stroke="${C.legit}" stroke-dasharray="2 2" stroke-width="1.5"/>`), "誤擋而延遲"],
    [s(`<circle r="2.6" fill="${C.critical}"/>`), "攻擊封包：通過"],
    [s(`<path d="M-4,-4L4,4M4,-4L-4,4" stroke="${C.warning}" stroke-width="2"/>`), "攻擊封包：被擋"],
  ].map(([icon, label]) => `<span>${icon}${label}</span>`).join("");
}

/* ------------------------------------------------------------------ poll */
async function poll() {
  try {
    const r = await fetch(`/lab/api/state?since=${cursor}`, { cache: "no-store" });
    const s = await r.json();
    STATE = s;
    cursor = s.cursor;
    if (s.events.length) {
      events.push(...s.events);
      if (events.length > 6000) events = events.slice(-6000);
    }
    history.push({ t: s.now, ...Object.fromEntries(LANES.map((n) => [n, s.lanes[n].metrics.eta_err_mean])) });
    while (history.length && history[0].t < s.now - 180) history.shift();
    render();
  } catch (err) {
    console.warn("poll failed", err);
  }
  setTimeout(poll, 1000);
}

async function resetLab() {
  $("#reset").disabled = true;
  await fetch("/lab/api/reset", { method: "POST" });
  cursor = 0;
  events = [];
  history.length = 0;
  selected = null;
  renderDetail();
  $("#reset").disabled = false;
}

let toastTimer = null;
function toast(msg) {
  const t = $("#toast");
  t.textContent = msg;
  t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (t.hidden = true), 4000);
}

/* ---------------------------------------------------------------- render */
function render() {
  const f = STATE.feed;
  $("#feed-frame").textContent = `${f.frame}/${f.frames} 畫面`;
  $("#feed-trip").textContent = f.trip;
  $("#feed-next").textContent = f.next_frame_in === null ? "–" : `${Math.ceil(f.next_frame_in)} 秒`;
  $("#truth-buses").textContent = STATE.truth.buses.length;
  renderCards();
  LANES.forEach((n) => {
    renderLaneStats(n);
    renderStrip(n);
  });
  renderMaps();
  renderEtaChart();
  renderTrafficChart();
  renderLog();
  renderRuns();
}

function latestRun(kind) {
  return STATE.runs.find((r) => r.kind === kind);
}

/** One lane's result: "✕ 防禦關閉 8/8 通過". */
function laneSummary(run, name) {
  const st = run.stats[name];
  if (!st) return "";
  const [cls, icon] = st.accepted ? ["crit", "✕"] : ["good", "✓"];
  return `<div><span>${LANE[name].label}</span><span class="tag ${cls}">${icon} 通過 ${st.accepted}/${st.sent}</span></div>`;
}

function renderCards() {
  META.attacks.forEach((a) => {
    const card = $(`#card-${a.kind}`);
    const run = latestRun(a.kind);
    const running = run && run.state === "running";
    card.classList.toggle("running", !!running);
    card.querySelector("button").disabled = !!running;
    card.querySelector("button").textContent = running ? "攻擊中…" : "發動攻擊";
    const pct = run ? Math.min(100, (run.step / Math.max(1, run.steps)) * 100) : 0;
    card.querySelector(".progress > i").style.width = `${running ? pct : run ? 100 : 0}%`;
    const live = card.querySelector(".live");
    if (!run) { live.textContent = ""; return; }
    if (run.state === "failed") { live.textContent = run.notes[run.notes.length - 1] || "失敗"; return; }
    live.innerHTML = run.lanes.map((n) => laneSummary(run, n)).join("");
  });
}

function kpi(label, value, unit, hot, cool, tipText, flag = "") {
  return `<div class="kpi ${hot ? "hot" : cool ? "cool" : ""}" data-tip="${esc(tipText)}">
    <div class="k">${label}</div>
    <div class="v">${value}<small>${unit}</small>${flag ? `<span class="flag">${flag}</span>` : ""}</div></div>`;
}

function renderDevice(el, d) {
  const text = !d.connected ? ["bad", "✕", "Pico 未連線：封包一律拒絕，插回後會自動重連"]
    : d.outdated ? ["warn", "!", "板子上的程式或設定較舊，請重跑 scripts/pico_deploy.py"]
      : d.defended ? ["ok", "✓", "防禦開啟"] : ["bad", "✕", "防禦已用按鈕關閉：封包全部放行"];
  el.innerHTML = `<span class="integrity ${text[0]}"><span class="ic">${text[1]}</span>${esc(d.port || "Pico")} · ${text[2]}</span>
    ${d.queued ? `<span class="muted">等待檢查 <b>${d.queued}</b> 筆</span>` : ""}`;
}

function renderLaneStats(name) {
  const lane = STATE.lanes[name];
  const el = $(`#lane-${name}`);
  if (lane.device) renderDevice(el.querySelector('[data-role="device"]'), lane.device);
  const m = lane.metrics, c = lane.counts;
  const forged = m.phantom + m.tampered;
  const bad = forged > 0 || m.suspended_stops > 0 || m.hijacked_stops > 0;
  const integ = el.querySelector('[data-role="integrity"]');
  if (bad) {
    integ.className = "integrity bad";
    integ.innerHTML = `<span class="ic">✕</span>看板已被汙染：${m.affected_stops} 站資訊錯誤`;
  } else if (m.affected_stops > 0 || m.stale > 0 || m.missing > 0) {
    integ.className = "integrity warn";
    const lag = [m.stale ? `${m.stale} 台延遲` : "", m.missing ? `${m.missing} 台缺漏` : ""].filter(Boolean).join("、");
    integ.innerHTML = `<span class="ic">!</span>無偽造資料${lag ? `；誤擋造成 ${lag}` : ""}`;
  } else {
    integ.className = "integrity ok";
    integ.innerHTML = `<span class="ic">✓</span>看板與真實一致`;
  }
  const atkTotal = c.attack_accepted + c.attack_blocked;
  el.querySelector('[data-role="kpis"]').innerHTML = [
    kpi("幽靈公車", m.phantom, " 台", m.phantom > 0, false,
      "看板上出現、但真實世界不存在的公車 (洪水、被入侵車機造出來的)", m.phantom > 0 ? "✕" : ""),
    kpi("被竄改公車", m.tampered, " 台", m.tampered > 0, false,
      "真實存在、但位置 / 狀態 / 速度被攻擊改掉的公車", m.tampered > 0 ? "✕" : ""),
    kpi("受影響站牌", m.affected_stops, ` / ${lane.stops.length}`, m.affected_stops > 0 && bad, false,
      "ETA 與真實值差 1 分以上、顯示停駛、或由假車 / 被竄改車服務的站牌"),
    kpi("ETA 平均誤差", m.eta_err_mean.toFixed(1), " 分", m.eta_err_mean >= 1 && bad, false,
      `所有站牌 ETA 與真實值的平均絕對誤差；最大 ${m.eta_err_max} 分`),
    kpi("攻擊封包通過", c.attack_accepted, ` / ${atkTotal}`, c.attack_accepted > 0, c.attack_accepted === 0 && c.attack_blocked > 0,
      `攻擊封包：通過 ${c.attack_accepted}、被擋 ${c.attack_blocked}`, c.attack_accepted > 0 ? "✕" : atkTotal ? "✓" : ""),
    kpi("合法回報被誤擋", c.legit_blocked, ` / ${c.legit_accepted + c.legit_blocked}`, false, false,
      name === "open"
        ? "沒有防禦，所以不會誤擋，但也什麼都擋不住"
        : "防禦的代價：真實公車的回報被誤判為異常 (多半是路線折線太粗、真實車偏離超過 120 m)"),
  ].join("");

  // pipeline
  const prev = prevLayers[name];
  el.querySelectorAll(".layer[data-layer]").forEach((box) => {
    if (name === "open") return;
    const id = box.dataset.layer;
    const n = lane.layers[id] || 0;
    const on = lane.active_layers.includes(id);
    box.classList.toggle("off", !on);
    if (!on && !n) {
      box.querySelector(".lc").textContent = "已關閉";
      prev[id] = n;
      return;
    }
    box.querySelector(".lc").innerHTML = `${n} <small>擋</small>`;
    box.classList.toggle("has", n > 0);
    if (n > (prev[id] || 0)) {
      box.classList.add("flash");
      clearTimeout(box._t);
      box._t = setTimeout(() => box.classList.remove("flash"), 1300);
    }
    prev[id] = n;
  });
  const sink = el.querySelector('[data-role="sink"]');
  el.querySelector('[data-role="sink-n"]').innerHTML =
    `${c.legit_accepted + c.attack_accepted}${c.attack_accepted ? ` <small style="color:#ffb3b3">含攻擊 ${c.attack_accepted}</small>` : ""}`;
  sink.classList.toggle("leak", c.attack_accepted > 0);

  // worst stops
  const rows = lane.stops
    .map((s, i) => ({ ...s, meta: META.stops[i], sev: severity(s) }))
    .filter((s) => s.affected)
    .sort((a, b) => b.sev - a.sev)
    .slice(0, 5);
  el.querySelector('[data-role="worst"]').innerHTML = rows.length
    ? rows.map((s) => `<tr><td>#${s.seq} ${esc(s.meta.name_zh)}</td>
        <td class="num">${s.serving_status === "service_suspended" ? "停駛" : fmtEta(s.eta)}</td>
        <td class="num">${fmtEta(s.truth)}</td><td>${reasonTag(s)}</td></tr>`).join("")
    : `<tr><td colspan="4" class="muted">所有站牌都與真實值一致</td></tr>`;
}

function severity(s) {
  if (s.serving_status === "service_suspended") return 500;
  if (s.serving_kind === "phantom" || s.serving_kind === "tampered") return 300 + Math.abs(s.diff || 0);
  if ((s.eta === null) !== (s.truth === null)) return 200;
  return Math.abs(s.diff || 0);
}

function reasonTag(s) {
  if (s.serving_status === "service_suspended") return `<span class="tag warn">假停駛 (${esc(s.serving)})</span>`;
  if (s.serving_kind === "phantom") return `<span class="tag crit">幽靈車 ${esc(s.serving)} 接管</span>`;
  if (s.serving_kind === "tampered") return `<span class="tag crit">${esc(s.serving)} 被竄改</span>`;
  if (s.serving_kind === "stale") return `<span class="tag dim">誤擋延遲 ${esc(s.serving)}</span>`;
  if (s.eta === null && s.truth !== null) return `<span class="tag crit">看板沒有車</span>`;
  if (s.diff !== null) return `<span class="tag ${Math.abs(s.diff) >= 5 ? "crit" : "warn"}">${s.diff > 0 ? "+" : ""}${s.diff} 分</span>`;
  return `<span class="tag dim">服務車輛不同</span>`;
}

function renderStrip(name) {
  const lane = STATE.lanes[name];
  $(`#lane-${name} [data-role="strip"]`).innerHTML = lane.stops.map((s, i) => {
    const st = META.stops[i];
    let cls = "", txt = "";
    if (s.serving_status === "service_suspended") { cls = "susp"; txt = "停"; }
    else if (s.serving_kind === "phantom" || s.serving_kind === "tampered") cls = "major";
    else if ((s.eta === null) !== (s.truth === null)) cls = "major";
    else if (s.diff !== null && Math.abs(s.diff) >= 5) cls = "major";
    else if (s.diff !== null && Math.abs(s.diff) >= 1) cls = s.serving_kind === "stale" ? "stale" : "minor";
    else if (s.eta === null && s.truth === null) cls = "none";
    const shown = s.serving_status === "service_suspended" ? "停駛" : fmtEta(s.eta);
    const diff = s.diff === null ? "" : `\n差距：${s.diff > 0 ? "+" : ""}${s.diff} 分`;
    const who = s.serving ? ` (由 ${s.serving} 服務${s.serving_kind && s.serving_kind !== "legit" ? "，" + kindLabel(s.serving_kind) : ""})` : "";
    return `<div class="cell ${cls}" data-tip="#${s.seq} ${esc(st.name_zh)}\n看板顯示：${esc(shown)}${esc(who)}\n真實值：${fmtEta(s.truth)}${diff}">${txt}</div>`;
  }).join("");
}

function kindLabel(k) {
  return { phantom: "幽靈車", tampered: "被竄改", stale: "誤擋延遲", legit: "正常" }[k] || k;
}

/* ------------------------------------------------------------------- map */
function renderMap(name) {
  if (!STATE) return;
  const lane = STATE.lanes[name];
  const now = STATE.now;
  const out = [];
  const edge = new Map(); // dedupe off-map arrows

  const offMark = (p, lat, lon, color, label) => {
    if (VIEW.k > 1 && onRouteMap(lat, lon)) return; // just outside the zoomed view
    const key = `${Math.round(p.x / 30)},${Math.round(p.y / 30)},${color}`;
    if (edge.has(key)) { edge.get(key).n++; return; }
    const km = haversineKm(PROJ.center, [lat, lon]);
    edge.set(key, { p, color, label, km, n: 1 });
  };

  // attack traffic of the last 60 s
  const recent = events.filter((e) => e.lane === name && e.source !== "legit" && e.lat !== null && now - e.t < 60);
  const byRun = new Map();
  for (const e of recent) {
    const k = e.run_id ?? `ext-${e.source}`;
    if (!byRun.has(k)) byRun.set(k, []);
    byRun.get(k).push(e);
  }
  for (const evs of byRun.values()) {
    const isFlood = evs[0].source === "flood";
    // path through the accepted points (shows a drift walking off the road)
    if (!isFlood) {
      const ok = evs.filter((e) => e.accepted).map((e) => place(e.lat, e.lon)).filter((p) => !p.off);
      if (ok.length > 1) {
        out.push(`<polyline points="${ok.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ")}"
          fill="none" stroke="${C.critical}" stroke-width="1.5" stroke-opacity=".75"/>`);
      }
    }
    const shown = isFlood ? evs.filter((e) => !e.accepted).slice(-160) : evs;
    for (const e of shown) {
      const p = place(e.lat, e.lon);
      const age = Math.min(1, (now - e.t) / 60);
      const op = (1 - age * 0.75).toFixed(2);
      const tipText = `${ATTACK_NAME[e.source] || e.source} · ${fmtTime(e.t)}\n${e.bus_id} @ ${e.lat}, ${e.lon}\n速度 ${e.speed_kmh} km/h · ${e.status}\n` +
        (e.accepted ? "✕ 通過：已寫入看板" : `✓ 被擋 (HTTP ${e.http})：${LAYER_NAME[e.layer] || e.layer}\n${e.explain}`);
      if (p.off) { offMark(p, e.lat, e.lon, e.accepted ? C.critical : C.warning, ATTACK_NAME[e.source] || e.source); continue; }
      if (e.accepted) {
        if (isFlood) continue;
        out.push(`<circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="2.6" fill="${C.critical}" opacity="${op}" data-tip="${esc(tipText)}"/>`);
      } else {
        const r = isFlood ? 2.5 : 4;
        out.push(`<path d="M${p.x - r},${p.y - r}L${p.x + r},${p.y + r}M${p.x + r},${p.y - r}L${p.x - r},${p.y + r}"
          stroke="${C.warning}" stroke-width="${isFlood ? 1.2 : 2}" opacity="${op}"/>
          <circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="6" fill="transparent" data-tip="${esc(tipText)}"/>`);
      }
    }
  }

  // off-map arrows
  for (const { p, color, label, km, n } of edge.values()) {
    const a = p.angle || 0;
    const tx = p.x - Math.cos(a) * 16, ty = p.y - Math.sin(a) * 16;
    const pts = [[8, 0], [-6, -6], [-6, 6]].map(([x, y]) =>
      `${(p.x - Math.cos(a) * 4 + x * Math.cos(a) - y * Math.sin(a)).toFixed(1)},${(p.y - Math.sin(a) * 4 + x * Math.sin(a) + y * Math.cos(a)).toFixed(1)}`).join(" ");
    const anchor = Math.cos(a) > 0.3 ? "end" : Math.cos(a) < -0.3 ? "start" : "middle";
    out.push(`<polygon points="${pts}" fill="${color}" data-tip="${esc(label)}：在地圖外 ${km.toFixed(0)} km 處${n > 1 ? ` (${n} 筆)` : ""}"/>
      <text x="${tx.toFixed(1)}" y="${(ty + 4).toFixed(1)}" text-anchor="${anchor}" fill="${color === C.warning ? "#ffe1a1" : "#ffb3b3"}" font-size="11">${esc(label)} · 地圖外 ${km.toFixed(0)} km</text>`);
  }

  // selected event
  if (selected && selected.lane === name && selected.lat !== null) {
    const p = place(selected.lat, selected.lon);
    out.push(`<circle class="pulse" cx="${p.x}" cy="${p.y}" r="10" fill="none" stroke="#fff" stroke-width="2"/>`);
  }

  const el = $(`#lane-${name}`);
  el.querySelector('[data-role="dyn"]').innerHTML = out.join("");
  const badge = el.querySelector('[data-role="map-badge"]');
  badge.hidden = !VIEW.id;
  badge.textContent = `跟隨 ${VIEW.id}`;
}

/* ---------------------------------------------------------------- charts */
function niceMax(v) {
  if (v <= 1) return 1;
  const p = 10 ** Math.floor(Math.log10(v));
  for (const m of [1, 2, 2.5, 5, 10]) if (m * p >= v) return m * p;
  return 10 * p;
}

/** A round tick step and an axis top that is a whole number of steps. */
function niceTicks(v, n = 4) {
  const raw = Math.max(v, 1) / n;
  const p = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 5, 10].map((m) => m * p).find((x) => x >= raw);
  const top = Math.ceil(Math.max(v, 1) / step) * step;
  return { step, top };
}

function renderEtaChart() {
  const W = 640, H = 220, ml = 48, mr = 118, mt = 12, mb = 24;
  const pw = W - ml - mr, ph = H - mt - mb;
  const now = STATE.now, t0 = now - 180;
  const { step, top: ymax } = niceTicks(Math.max(1, ...history.flatMap((h) => LANES.map((n) => h[n]))) * 1.05);
  const x = (t) => ml + ((t - t0) / 180) * pw;
  const y = (v) => mt + ph - (v / ymax) * ph;
  const parts = [];
  for (let v = 0; v <= ymax + 1e-9; v += step) {
    parts.push(`<line class="grid-line" x1="${ml}" x2="${ml + pw}" y1="${y(v)}" y2="${y(v)}"/>
      <text x="${ml - 6}" y="${y(v) + 4}" text-anchor="end">${+v.toFixed(2)}${v >= ymax - 1e-9 ? " 分" : ""}</text>`);
  }
  parts.push(`<line class="axis-line" x1="${ml}" x2="${ml + pw}" y1="${y(0)}" y2="${y(0)}"/>`);
  for (const s of [180, 120, 60, 0]) {
    parts.push(`<text x="${x(now - s)}" y="${H - 6}" text-anchor="middle">${s === 0 ? "現在" : `-${s} 秒`}</text>`);
  }
  const ends = [];
  for (const n of LANES) {
    const pts = history.filter((h) => h.t >= t0).map((h) => `${x(h.t).toFixed(1)},${y(h[n]).toFixed(1)}`);
    if (pts.length > 1) parts.push(`<polyline points="${pts.join(" ")}" fill="none" stroke="${C[n]}" stroke-width="2" stroke-linejoin="round"${n === "pico" ? ' stroke-dasharray="6 5"' : ""}/>`); // dashed: it often lies exactly on the defended line
    const last = history[history.length - 1];
    if (last) ends.push({ n, v: last[n], y: y(last[n]) });
  }
  // keep end labels apart
  ends.sort((a, b) => a.y - b.y);
  ends.forEach((e, i) => (e.ly = i ? Math.max(e.y, ends[i - 1].ly + 14) : e.y));
  const over = ends.length ? ends[ends.length - 1].ly - (mt + ph) : 0;
  if (over > 0) {
    // pushed below the axis: move the crowded ones back up
    for (let i = ends.length - 1, limit = mt + ph; i >= 0; i--, limit -= 14) ends[i].ly = Math.min(ends[i].ly, limit);
  }
  for (const e of ends) {
    parts.push(`<circle cx="${ml + pw}" cy="${e.y}" r="4" fill="${C[e.n]}" stroke="#191919" stroke-width="2"/>
      <text class="end-label" x="${ml + pw + 8}" y="${e.ly + 4}">${LANE[e.n].label} ${e.v.toFixed(1)} 分</text>`);
  }
  parts.push(`<line class="crosshair" data-role="xh" x1="0" x2="0" y1="${mt}" y2="${mt + ph}" visibility="hidden"/>
    <rect data-role="hit" x="${ml}" y="${mt}" width="${pw}" height="${ph}" fill="transparent"/>`);
  const el = $("#eta-chart");
  el.innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="ETA 平均誤差走勢">${parts.join("")}</svg>`;
  const svg = el.querySelector("svg"), hit = el.querySelector('[data-role="hit"]'), xh = el.querySelector('[data-role="xh"]');
  hit.addEventListener("mousemove", (ev) => {
    const r = svg.getBoundingClientRect();
    const sx = ((ev.clientX - r.left) / r.width) * W;
    const t = t0 + ((sx - ml) / pw) * 180;
    let best = null;
    for (const h of history) if (!best || Math.abs(h.t - t) < Math.abs(best.t - t)) best = h;
    if (!best) return;
    xh.setAttribute("x1", x(best.t)); xh.setAttribute("x2", x(best.t)); xh.setAttribute("visibility", "visible");
    tip.textContent = `${fmtTime(best.t)}\n${LANES.map((n) => `${LANE[n].label}：${best[n].toFixed(2)} 分`).join("\n")}`;
    tip.hidden = false;
  });
  hit.addEventListener("mouseleave", () => { xh.setAttribute("visibility", "hidden"); tip.hidden = true; });
}

function renderTrafficChart() {
  const W = 640, facetH = 104, gapH = 18, ml = 40, mr = 8, mt = 18, mb = 22;
  const bucket = 3, span = 120, nb = span / bucket;
  const now = STATE.now, t0 = Math.floor((now - span) / bucket) * bucket;
  const counts = {};
  for (const n of LANES) counts[n] = Array.from({ length: nb + 1 }, () => ({ ok: 0, block: 0 }));
  for (const e of events) {
    if (e.source === "legit" || e.t < t0) continue;
    const i = Math.floor((e.t - t0) / bucket);
    if (i < 0 || i > nb) continue;
    counts[e.lane][i][e.accepted ? "ok" : "block"]++;
  }
  const ymax = niceMax(Math.max(1, ...LANES.flatMap((n) => counts[n].map((c) => c.ok + c.block))));
  const H = mt + LANES.length * (facetH + gapH) + mb - gapH;
  const pw = W - ml - mr, bw = pw / (nb + 1);
  const parts = [];
  LANES.forEach((n, fi) => {
    const top = mt + fi * (facetH + gapH);
    const y = (v) => top + facetH - (v / ymax) * facetH;
    parts.push(`<text class="facet-title" x="${ml}" y="${top - 5}">${LANE[n].label}</text>`);
    for (const v of [ymax / 2, ymax]) {
      parts.push(`<line class="grid-line" x1="${ml}" x2="${ml + pw}" y1="${y(v)}" y2="${y(v)}"/>
        <text x="${ml - 6}" y="${y(v) + 4}" text-anchor="end">${+v.toFixed(0)}</text>`);
    }
    parts.push(`<line class="axis-line" x1="${ml}" x2="${ml + pw}" y1="${y(0)}" y2="${y(0)}"/>`);
    counts[n].forEach((c, i) => {
      const x0 = ml + i * bw + 1, w = Math.max(1, bw - 2);
      const tot = c.ok + c.block;
      const t = t0 + i * bucket;
      if (tot) {
        // accepted sits on the baseline, blocked stacks above it, 2px gap between
        const hOk = (c.ok / ymax) * facetH, hBl = (c.block / ymax) * facetH;
        if (c.ok) parts.push(`<rect x="${x0}" y="${y(0) - hOk}" width="${w}" height="${Math.max(1, hOk)}" fill="${C.critical}" rx="1"/>`);
        if (c.block) parts.push(`<rect x="${x0}" y="${y(0) - hOk - hBl - (c.ok ? 2 : 0)}" width="${w}" height="${Math.max(1, hBl)}" fill="${C.good}" rx="1"/>`);
      }
      parts.push(`<rect x="${ml + i * bw}" y="${top}" width="${bw}" height="${facetH}" fill="transparent"
        data-tip="${LANE[n].label} · ${fmtTime(t)}–${fmtTime(t + bucket)}\n✕ 攻擊通過：${c.ok}\n✓ 被擋下：${c.block}"/>`);
    });
  });
  const bottom = mt + LANES.length * (facetH + gapH) - gapH;
  for (const s of [120, 90, 60, 30, 0]) {
    const xx = ml + ((now - s - t0) / bucket) * bw;
    parts.push(`<text x="${xx}" y="${bottom + 16}" text-anchor="middle">${s === 0 ? "現在" : `-${s} 秒`}</text>`);
  }
  $("#traffic-chart").innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="攻擊封包通過與被擋數量">${parts.join("")}</svg>`;
}

/* ------------------------------------------------------------------- log */
function renderLog() {
  const fl = $("#f-lane").value, fk = $("#f-kind").value;
  const rows = [];
  for (let i = events.length - 1; i >= 0 && rows.length < 250; i--) {
    const e = events[i];
    if (fl !== "all" && e.lane !== fl) continue;
    if (fk === "attack" && e.source === "legit") continue;
    if (fk === "blocked" && e.accepted) continue;
    rows.push(e);
  }
  $("#log-rows").innerHTML = rows.length ? rows.map((e) => {
    const legit = e.source === "legit";
    const cls = [e.accepted ? (legit ? "" : "leak") : "blocked", selected && selected.id === e.id ? "sel" : ""].join(" ");
    const content = e.bus_id === null ? `<span class="muted">(無法解析)</span>`
      : `<span class="mono">${e.lat?.toFixed?.(5) ?? e.lat}, ${e.lon?.toFixed?.(5) ?? e.lon}</span> · ${e.speed_kmh} km/h · ${esc(e.status)}`;
    const result = e.accepted
      ? `<span class="res-ok ${legit ? "legit" : ""}">${legit ? "✓ 接受" : "✕ 通過"} 200</span>`
      : `<span class="res-block">✓ 擋下 ${e.http}</span>`;
    const why = e.accepted ? (legit ? "" : `<span class="muted">${e.layers_on ? `通過全部 ${e.layers_on} 層檢查` : "無防禦，直接寫入"}</span>`)
      : `<b>${esc(LAYER_NAME[e.layer] || e.layer)}</b> <span class="muted">${esc(e.explain)}</span>`;
    return `<tr class="${cls}" data-id="${e.id}"><td>${fmtTime(e.t)}</td>
      <td><span class="lane-pill ${e.lane}">${LANE[e.lane].label}</span></td>
      <td>${esc(ATTACK_NAME[e.source] || e.source)}</td><td class="mono">${esc(e.bus_id)}</td>
      <td>${content}</td><td>${result}</td><td>${why}</td></tr>`;
  }).join("") : `<tr><td colspan="7" class="muted">還沒有符合條件的紀錄。發動一個攻擊看看。</td></tr>`;
}

function renderDetail() {
  const el = $("#detail");
  const e = selected;
  if (!e) {
    el.innerHTML = `<p class="muted">點選一筆紀錄</p>`;
    return;
  }
  const defended = e.layers_on > 0;
  const verdict = e.accepted
    ? `<div class="verdict pass">✕ 通過：這筆內容已寫入${LANE[e.lane].label}的看板</div>`
    : `<div class="verdict block">✓ 被擋下 (HTTP ${e.http})：看板沒有被改變</div>`;
  let ladder = "";
  if (defended) {
    const idx = META.layers.findIndex((l) => l.id === e.layer);
    ladder = `<div class="layers-mini">${META.layers.slice(0, e.layers_on).map((l, i) => {
      const cls = e.accepted || (idx >= 0 && i < idx) ? "passed" : i === idx ? "stop" : "";
      return `<span class="${cls}">L${i + 1} ${esc(l.name)}</span>`;
    }).join("")}</div>`;
  } else {
    ladder = `<div class="layers-mini"><span>防禦關閉：沒有任何檢查</span></div>`;
  }
  const payload = e.bus_id === null ? "(無法解析的封包)" : JSON.stringify({
    bus_id: e.bus_id, lat: e.lat, lon: e.lon, speed_kmh: e.speed_kmh, status: e.status,
  }, null, 2);
  el.innerHTML = `${verdict}${ladder}
    ${e.accepted ? "" : `<div class="explain"><b>${esc(LAYER_NAME[e.layer] || e.layer)}</b>：${esc(e.explain)}<div class="muted mono" style="margin-top:4px">${esc(e.reason)}</div></div>`}
    <dl>
      <dt>時間</dt><dd>${fmtTime(e.t)}</dd>
      <dt>伺服器</dt><dd><span class="lane-pill ${e.lane}">${LANE[e.lane].label}</span></dd>
      <dt>來源</dt><dd>${esc(ATTACK_NAME[e.source] || e.source)}${e.run_id ? ` (攻擊 #${e.run_id})` : ""}</dd>
      <dt>來源 IP</dt><dd class="mono">${esc(e.ip)}</dd>
    </dl>
    <h3>封包內容</h3>
    <pre>${esc(payload)}</pre>`;
}

function renderRuns() {
  if (!STATE.runs.length) {
    $("#run-rows").innerHTML = `<tr><td colspan="${6 + LANES.length}" class="muted">尚未發動攻擊</td></tr>`;
    return;
  }
  const stateLabel = { running: "執行中", done: "完成", failed: "失敗", cancelled: "已取消" };
  $("#run-rows").innerHTML = STATE.runs.map((r) => {
    const cell = (n) => {
      const st = r.stats[n];
      if (!st) return `<span class="muted">未攻擊</span>`;
      const cls = st.accepted === 0 && st.sent ? "good" : st.accepted ? "crit" : "dim";
      return `<span class="tag ${cls}">${st.accepted === 0 && st.sent ? "✓" : st.accepted ? "✕" : ""} ${st.accepted} / ${st.sent}</span>`;
    };
    const layers = LANES.filter((n) => r.stats[n] && Object.keys(r.stats[n].layers).length).map((n) =>
      `<div><span class="muted">${LANE[n].label}</span> ${Object.entries(r.stats[n].layers).map(([k, v]) => `${esc(LAYER_NAME[k] || k)} ×${v}`).join("、")}</div>`).join("");
    return `<tr><td>${r.id}</td><td><b>${esc(r.name)}</b> <span class="muted">${esc(r.tier)}</span></td>
      <td class="mono">${esc(r.target || "")}</td><td>${stateLabel[r.state] || r.state}${r.state === "running" ? ` ${r.step}/${r.steps}` : ""}</td>
      ${LANES.map((n) => `<td>${cell(n)}</td>`).join("")}<td>${layers || '<span class="muted">—</span>'}</td>
      <td class="notes">${r.notes.map((n) => `<div>${esc(n)}</div>`).join("")}</td></tr>`;
  }).join("");
}

init();
