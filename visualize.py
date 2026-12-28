"""Генератор интерактивной HTML-карты Санкт-Петербурга (Leaflet + OpenStreetMap).

Создаёт самодостаточный файл ``map.html`` с вшитыми данными смены, пробок и
маршрутов всех машин — открывается двойным кликом в браузере без локального сервера.

Примеры:
    python visualize.py --orders data/cases/02_standard.json --planner baseline_solver:LegacyNaivePlanner --output map.html
    python visualize.py --orders data/cases/02_standard.json --plan output/plan.json --output map.html
"""
import argparse
import json
from pathlib import Path
from typing import Any

from city import CITY, load_case
from run_benchmark import load_planner
from simulator import simulate_plan
from solver_interface import Plan, run_planner


HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>Невский Экспресс — СПб</title>
<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css" />
<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body {
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Inter, Roboto, sans-serif;
    background: #f8fafc; color: #0f172a; height: 100vh; display: flex; overflow: hidden;
    -webkit-font-smoothing: antialiased;
  }
  .sidebar {
    width: 320px; background: #ffffff; border-right: 1px solid #e2e8f0;
    display: flex; flex-direction: column; overflow: hidden; z-index: 500;
  }
  .header { padding: 16px 16px 12px; border-bottom: 1px solid #f1f5f9; }
  .header h1 { font-size: 15px; font-weight: 600; color: #0f172a; letter-spacing: -0.01em; }
  .header .sub { font-size: 12px; color: #64748b; margin-top: 3px; }

  .kpi-row {
    display: grid; grid-template-columns: repeat(3, 1fr); gap: 6px;
    padding: 12px 16px; border-bottom: 1px solid #f1f5f9;
  }
  .kpi { padding: 6px 8px; border-radius: 8px; background: #f8fafc; }
  .kpi .val { font-size: 15px; font-weight: 600; font-variant-numeric: tabular-nums; }
  .kpi .lbl { font-size: 11px; color: #64748b; margin-top: 1px; }
  .kpi.ok .val { color: #16a34a; }
  .kpi.late .val { color: #dc2626; }
  .kpi.unassigned .val { color: #64748b; }

  .metrics-grid {
    display: grid; grid-template-columns: repeat(2, 1fr); gap: 6px;
    padding: 10px 16px; border-bottom: 1px solid #f1f5f9;
  }
  .metric-box {
    padding: 7px 9px; border-radius: 8px; background: #f8fafc;
  }
  .metric-box .m-lbl { font-size: 10.5px; color: #64748b; }
  .metric-box .m-val { font-size: 13.5px; font-weight: 600; color: #0f172a; margin-top: 2px; font-variant-numeric: tabular-nums; }
  .metric-box .m-sub { font-size: 10.5px; color: #64748b; margin-top: 1px; }
  .metric-box.warn .m-val { color: #d97706; }
  .metric-box.bad .m-val { color: #dc2626; }
  .metric-box.good .m-val { color: #16a34a; }

  .chips {
    padding: 10px 16px; border-bottom: 1px solid #f1f5f9;
    display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 6px;
  }
  .chip-group { display: flex; gap: 6px; }
  .dot-legend { display: flex; gap: 10px; font-size: 11px; color: #64748b; align-items: center; }
  .dot-legend i {
    display: inline-block; width: 7px; height: 7px; border-radius: 50%; margin-right: 4px; vertical-align: middle;
  }
  .chip {
    border: 1px solid #e2e8f0; background: #ffffff; color: #475569;
    border-radius: 999px; padding: 4px 10px; font-size: 11.5px; cursor: pointer;
    user-select: none; transition: all .15s;
  }
  .chip.on { background: #0f172a; color: #ffffff; border-color: #0f172a; }

  .scroll-area { flex: 1; overflow-y: auto; padding: 10px 12px; }
  .section-head {
    font-size: 11px; color: #94a3b8; text-transform: uppercase; letter-spacing: 0.05em;
    padding: 2px 4px 8px; display: flex; justify-content: space-between; align-items: center;
  }
  .reset-link {
    font-size: 11px; color: #2563eb; cursor: pointer; text-transform: none; letter-spacing: 0;
    background: none; border: none; padding: 0;
  }
  .reset-link:hover { text-decoration: underline; }

  .vehicle-row {
    padding: 8px 10px; border-radius: 8px; margin-bottom: 4px; cursor: pointer;
    border: 1px solid transparent; transition: background .12s, border-color .12s;
  }
  .vehicle-row:hover { background: #f8fafc; }
  .vehicle-row.active { background: #f1f5f9; border-color: #cbd5e1; }
  .v-top { display: flex; justify-content: space-between; align-items: center; }
  .v-id { font-size: 13px; font-weight: 600; color: #0f172a; display: flex; align-items: center; gap: 7px; }
  .swatch { width: 8px; height: 8px; border-radius: 50%; flex-shrink: 0; }
  .v-count { font-size: 11.5px; color: #64748b; font-variant-numeric: tabular-nums; }
  .v-sub { font-size: 11px; color: #64748b; margin-top: 2px; padding-left: 15px; display: flex; gap: 10px; }

  .stops-list { margin-top: 8px; padding-top: 6px; border-top: 1px solid #e2e8f0; font-size: 11px; }
  .stop-item {
    display: flex; justify-content: space-between; gap: 6px; padding: 3px 0; color: #334155;
  }
  .stop-item .late-tag { color: #dc2626; font-weight: 600; }
  .stop-item .ok-tag { color: #16a34a; }

  .map-wrap { flex: 1; position: relative; }
  #map { width: 100%; height: 100%; background: #e2e8f0; }

  .timeline-pill {
    position: absolute; bottom: 20px; left: 50%; transform: translateX(-50%); z-index: 600;
    background: rgba(255, 255, 255, 0.94); backdrop-filter: blur(8px);
    border: 1px solid #e2e8f0; border-radius: 999px;
    box-shadow: 0 8px 24px rgba(15, 23, 42, 0.12);
    padding: 8px 14px; display: flex; align-items: center; gap: 12px;
    width: min(560px, calc(100% - 32px));
  }
  .play-btn {
    background: #0f172a; color: #ffffff; border: none; border-radius: 999px;
    width: 32px; height: 32px; font-size: 12px; cursor: pointer;
    display: flex; align-items: center; justify-content: center; flex-shrink: 0;
  }
  .play-btn:hover { background: #1e293b; }
  .time-display {
    font-size: 13.5px; font-weight: 600; font-variant-numeric: tabular-nums;
    color: #0f172a; min-width: 68px; white-space: nowrap;
  }
  #timeSlider { flex: 1; accent-color: #0f172a; cursor: pointer; }
  .speed-btn {
    background: #f1f5f9; color: #334155; border: none; border-radius: 999px;
    padding: 4px 9px; font-size: 11.5px; font-weight: 600; cursor: pointer; flex-shrink: 0;
  }
  .speed-btn:hover { background: #e2e8f0; }

  .veh-marker {
    border-radius: 6px; padding: 2px 5px; font-size: 10.5px; font-weight: 700; color: #ffffff;
    border: 1.5px solid #ffffff; box-shadow: 0 2px 6px rgba(15, 23, 42, 0.35);
    white-space: nowrap; text-align: center;
  }
  .leaflet-control-layers {
    border: 1px solid #e2e8f0 !important; border-radius: 10px !important;
    box-shadow: 0 4px 12px rgba(15, 23, 42, 0.08) !important;
  }
</style>
</head>
<body>
<aside class="sidebar">
  <div class="header">
    <h1>Невский Экспресс · СПб</h1>
  </div>
  <div class="kpi-row" id="kpiGrid"></div>
  <div class="metrics-grid" id="metricsGrid"></div>
  <div class="chips">
    <div class="chip-group">
      <button class="chip on" id="chipRoutes">Треки</button>
      <button class="chip on" id="chipOrders">Заказы</button>
    </div>
    <div class="dot-legend">
      <span><i style="background:#16a34a"></i>актуальные</span>
      <span><i style="background:#dc2626"></i>с опозданием</span>
    </div>
  </div>
  <div class="scroll-area">
    <div class="section-head">
      <span>Автопарк</span>
      <button class="reset-link" id="btnShowAll" style="display:none">Сбросить фильтр</button>
    </div>
    <div id="vehicleList"></div>
  </div>
</aside>

<div class="map-wrap">
  <div id="map"></div>
  <div class="timeline-pill">
    <button class="play-btn" id="btnPlay" title="Старт / Пауза">▶</button>
    <div class="time-display" id="timeDisplay">08:00</div>
    <input type="range" id="timeSlider" min="360" max="1380" value="480" step="1" />
    <button class="speed-btn" id="btnSpeed" title="Скорость воспроизведения">3×</button>
  </div>
</div>

<script>
const DATA = __PAYLOAD_JSON__;

const VEHICLE_COLORS = [
  "#0284c7", "#16a34a", "#ca8a04", "#ea580c", "#db2777", "#7c3aed",
  "#0d9488", "#65a30d", "#e11d48", "#2563eb", "#d97706", "#9333ea"
];

function fmtTime(m) {
  const h = Math.floor(m / 60);
  const mm = Math.floor(m % 60);
  return String(h).padStart(2, "0") + ":" + String(mm).padStart(2, "0");
}

function parseTime(t) {
  if (typeof t === "number") return t;
  const s = String(t);
  const timePart = s.includes("T") ? s.split("T")[1] : s;
  const [h, m] = timePart.split(":").map(Number);
  return h * 60 + m;
}

function trafficFactor(roadType, minute) {
  const sched = DATA.city.traffic[roadType] || [["24:00", 1.0]];
  for (const [end, factor] of sched) {
    if (minute < parseTime(end)) return factor;
  }
  return sched[sched.length - 1][1];
}

function trafficColor(factor) {
  if (factor >= 0.75) return "#22c55e";
  if (factor >= 0.50) return "#f59e0b";
  return "#ef4444";
}

const placesById = {};
DATA.city.places.forEach(p => { placesById[p.id] = p; });

// Карта геометрии реальных дорог по направленной паре узлов "A|B" -> [[lat, lon], ...]
const edgeGeom = {};
DATA.city.roads.forEach(r => {
  const [u, v] = r.ends;
  const pts = (r.geometry && r.geometry.length >= 2)
    ? r.geometry
    : [[placesById[u].lat, placesById[u].lon], [placesById[v].lat, placesById[v].lon]];
  edgeGeom[u + "|" + v] = pts;
  edgeGeom[v + "|" + u] = [...pts].reverse();
});

function buildPathCoords(nodePath) {
  if (!nodePath || nodePath.length === 0) return [];
  if (nodePath.length === 1) {
    const p = placesById[nodePath[0]];
    return [[p.lat, p.lon]];
  }
  const coords = [];
  for (let i = 0; i < nodePath.length - 1; i++) {
    const seg = edgeGeom[nodePath[i] + "|" + nodePath[i + 1]] || [
      [placesById[nodePath[i]].lat, placesById[nodePath[i]].lon],
      [placesById[nodePath[i + 1]].lat, placesById[nodePath[i + 1]].lon]
    ];
    for (let j = (i === 0 ? 0 : 1); j < seg.length; j++) {
      coords.push(seg[j]);
    }
  }
  return coords;
}

// Инициализация карты Санкт-Петербурга без атрибуции/флага Leaflet
const map = L.map("map", { zoomControl: true, attributionControl: false }).setView([59.93, 30.35], 11);

const base2gis = L.tileLayer("https://tile{s}.maps.2gis.com/tiles?x={x}&y={y}&z={z}&v=1", {
  subdomains: "0123",
  maxZoom: 18
});

const baseCartoLight = L.tileLayer("https://{s}.basemaps.cartocdn.com/rastertiles/voyager/{z}/{x}/{y}{r}.png", {
  subdomains: "abcd",
  maxZoom: 19
});

const baseCartoDark = L.tileLayer("https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png", {
  subdomains: "abcd",
  maxZoom: 19
});

const offlineWater = L.layerGroup([
  L.polygon([
    [59.84, 29.95], [59.89, 30.16], [59.935, 30.215], [59.97, 30.21],
    [60.02, 30.14], [60.05, 29.95]
  ], { color: "#93c5fd", weight: 1, fillColor: "#dbeafe", fillOpacity: 0.9 }),
  L.polyline([
    [59.81, 30.56], [59.835, 30.51], [59.865, 30.48], [59.895, 30.44],
    [59.924, 30.398], [59.946, 30.388], [59.951, 30.345], [59.943, 30.305], [59.935, 30.25]
  ], { color: "#93c5fd", weight: 10, opacity: 0.85 }),
  L.polyline([
    [59.943, 30.305], [59.952, 30.285], [59.958, 30.245]
  ], { color: "#93c5fd", weight: 6, opacity: 0.8 }),
  L.polyline([
    [59.951, 30.345], [59.975, 30.33], [59.982, 30.26], [59.982, 30.21]
  ], { color: "#93c5fd", weight: 5, opacity: 0.75 })
]);

base2gis.addTo(map);
L.control.layers(
  {
    "2ГИС (СПб)": base2gis,
    "Светлая": baseCartoLight,
    "Тёмная": baseCartoDark,
    "Офлайн": offlineWater
  },
  {},
  { position: "topright" }
).addTo(map);

const nodeLayer = L.layerGroup().addTo(map);
const routeLayer = L.layerGroup().addTo(map);
const orderLayer = L.layerGroup();
const vehicleLayer = L.layerGroup().addTo(map);

// Узлы СПб
DATA.city.places.forEach(p => {
  const isDepot = p.id === DATA.city.depot;
  const isHub = (DATA.city.hubs || []).includes(p.id);
  const color = isDepot ? "#2563eb" : (isHub ? "#0891b2" : "#64748b");
  const radius = isDepot ? 7 : (isHub ? 5.5 : 3.5);
  L.circleMarker([p.lat, p.lon], {
    radius, color: "#ffffff", weight: 1.5, fillColor: color, fillOpacity: 0.9
  }).bindPopup(`<b>${p.name}</b><br/>${p.district} · ${p.site}`).addTo(nodeLayer);
});

// Шапка и KPI
const S = DATA.report.summary;
const numDays = S.num_days || 1;

document.getElementById("kpiGrid").innerHTML = `
  <div class="kpi ok"><div class="val">${S.successful_orders}/${S.total_orders}</div><div class="lbl">В срок (${S.success_rate_pct}%)</div></div>
  <div class="kpi late"><div class="val">${S.late_orders + S.postponed_orders}</div><div class="lbl">${S.postponed_orders > 0 ? "Опозд. / Пер. (" + S.postponed_orders + ")" : "С опозданием"}</div></div>
  <div class="kpi unassigned"><div class="val">${S.unassigned_orders}</div><div class="lbl">Не выполнено</div></div>
`;

const netProfit = Math.round(S.net_profit_rub);
const idleHours = (S.total_driver_idle_min / 60).toFixed(1);
const profitClass = netProfit >= 0 ? "good" : "bad";
const satClass = S.customer_satisfaction_pct >= 70 ? "good" : (S.customer_satisfaction_pct >= 50 ? "warn" : "bad");
const overtimeClass = S.total_overtime_min > 0 ? "bad" : "good";
const idleClass = S.driver_idle_ratio_pct >= 25 ? "warn" : "";
const delayClass = (S.late_orders + S.postponed_orders) > 0 ? "bad" : "good";

document.getElementById("metricsGrid").innerHTML = `
  <div class="metric-box ${profitClass}">
    <div class="m-lbl">Чистая прибыль</div>
    <div class="m-val">${netProfit.toLocaleString("ru-RU")} ₽</div>
    <div class="m-sub">штрафы −${Math.round(S.total_penalty_rub).toLocaleString("ru-RU")} ₽</div>
  </div>
  <div class="metric-box ${satClass}">
    <div class="m-lbl">Довольность клиентов</div>
    <div class="m-val">${S.customer_satisfaction_pct}%</div>
    <div class="m-sub">${S.late_orders > 0 ? "сдвиг +" + Math.round(S.avg_late_minutes_on_late) + "м" : "без опозданий"}</div>
  </div>
  <div class="metric-box">
    <div class="m-lbl">Бензин (ГСМ)</div>
    <div class="m-val">${Math.round(S.total_fuel_cost_rub).toLocaleString("ru-RU")} ₽</div>
    <div class="m-sub">${Math.round(S.total_km)} км · холостой ${Math.round(S.empty_km_ratio_pct)}%</div>
  </div>
  <div class="metric-box ${idleClass}">
    <div class="m-lbl">Простои работников</div>
    <div class="m-val">${idleHours} ч</div>
    <div class="m-sub">${S.driver_idle_ratio_pct}% времени смен</div>
  </div>
  <div class="metric-box ${overtimeClass}">
    <div class="m-lbl">Переработки (×2)</div>
    <div class="m-val">${S.total_overtime_min > 0 ? S.total_overtime_min + " мин" : "Нет"}</div>
    <div class="m-sub">${S.overtime_vehicles_count > 0 ? S.overtime_vehicles_count + " смен" : "в рамках смены"}</div>
  </div>
  <div class="metric-box ${delayClass}">
    <div class="m-lbl">Переносы / Скорость</div>
    <div class="m-val">${S.postponed_orders} зак.</div>
    <div class="m-sub">расчёт ${S.compute_time_sec.toFixed(3)} с</div>
  </div>
`;

const DAY_START = 360;
const DAY_END = 1380;
const DAY_SPAN = DAY_END - DAY_START; // 1020 мин (06:00..23:00)

const state = {
  day: 0,
  routes: true,
  orders: true,
  selectedVehicleId: null
};

function decodeSlider(val) {
  const maxVal = numDays * DAY_SPAN;
  const v = Math.max(0, Math.min(maxVal, Number(val)));
  if (v === maxVal) return { day: numDays - 1, minute: DAY_END };
  return { day: Math.floor(v / DAY_SPAN), minute: DAY_START + (v % DAY_SPAN) };
}

function getDayVehicles() {
  return DATA.report.vehicles.filter(v => (v.day || 0) === state.day);
}

// Уникальные ID машин для маркеров
const uniqueVehicles = [];
const seenV = new Set();
DATA.report.vehicles.forEach(v => {
  if (!seenV.has(v.vehicle_id)) {
    seenV.add(v.vehicle_id);
    uniqueVehicles.push(v);
  }
});

function renderVehicleList() {
  const container = document.getElementById("vehicleList");
  const resetBtn = document.getElementById("btnShowAll");
  resetBtn.style.display = state.selectedVehicleId ? "inline" : "none";
  container.innerHTML = "";

  getDayVehicles().forEach((v, idx) => {
    const color = VEHICLE_COLORS[idx % VEHICLE_COLORS.length];
    const isActive = state.selectedVehicleId === v.vehicle_id;
    const row = document.createElement("div");
    row.className = "vehicle-row" + (isActive ? " active" : "");

    let detailsHtml = "";
    if (isActive) {
      const idleH = (v.idle_min / 60).toFixed(1);
      const driveH = (v.drive_min / 60).toFixed(1);
      const ot = v.overtime_min > 0 ? `<span class="late-tag">+${v.overtime_min} мин</span>` : `<span class="ok-tag">нет</span>`;
      const lateStr = v.late_stops_count > 0
        ? `<span class="late-tag">${v.late_stops_count} ост. (+${v.total_late_min}м)</span>`
        : `<span class="ok-tag">нет</span>`;
      detailsHtml = `<div class="stops-list">
        <div class="stop-item"><span>Бензин / пробег</span><span><b>${Math.round(v.fuel_cost_rub).toLocaleString("ru-RU")} ₽</b> (${Math.round(v.total_km)} км)</span></div>
        <div class="stop-item"><span>Езда / простой</span><span>${driveH} ч / <b>${idleH} ч</b></span></div>
        <div class="stop-item"><span>Переработка</span><span>${ot}</span></div>
        <div class="stop-item"><span>Опоздания</span><span>${lateStr}</span></div>
      </div>`;
    }

    row.innerHTML = `
      <div class="v-top">
        <div class="v-id"><span class="swatch" style="background:${color}"></span>${v.vehicle_id} <span style="font-weight:400;color:#64748b;font-size:12px">${v.vehicle_name.split(" (")[0]}</span></div>
        <span class="v-count">${Math.round(v.fuel_cost_rub).toLocaleString("ru-RU")} ₽</span>
      </div>
      <div class="v-sub">
        <span>простой ${(v.idle_min / 60).toFixed(1)} ч</span>
        <span>${v.overtime_min > 0 ? "перераб. +" + v.overtime_min + "м" : "без перераб."}</span>
        <span>${v.late_stops_count > 0 ? "опозд. " + v.late_stops_count : "в срок"}</span>
      </div>
      ${detailsHtml}
    `;
    row.onclick = () => {
      state.selectedVehicleId = (state.selectedVehicleId === v.vehicle_id) ? null : v.vehicle_id;
      renderVehicleList();
      renderRoutes();
      updateFrame(Number(slider.value));
    };
    container.appendChild(row);
  });
}

function renderRoutes() {
  routeLayer.clearLayers();
  if (!state.routes) return;

  getDayVehicles().forEach((v, idx) => {
    if (!v.used) return;
    if (state.selectedVehicleId && state.selectedVehicleId !== v.vehicle_id) return;
    const color = VEHICLE_COLORS[idx % VEHICLE_COLORS.length];
    v.legs.forEach(leg => {
      const coords = leg._coords || (leg._coords = buildPathCoords(leg.path));
      L.polyline(coords, {
        color,
        weight: state.selectedVehicleId ? 4 : 2.2,
        opacity: state.selectedVehicleId ? 0.9 : 0.55,
        dashArray: leg.loaded ? null : "4, 6"
      }).bindTooltip(
        `${v.vehicle_id}: ${leg.from} → ${leg.to} (${fmtTime(leg.depart_min)}–${fmtTime(leg.arrive_min)}, ${leg.km} км)`
      ).addTo(routeLayer);
    });
  });
}

const ordersById = {};
DATA.orders.forEach(o => { ordersById[o.id] = o; });
const orderRecordById = {};
DATA.report.orders.forEach(r => { orderRecordById[r.order_id] = r; });

// Смещаем маркеры заказов, падающих в одну точку, по микро-кругу, чтобы не сливались
const orderMarkers = [];
const nodeSlotCounts = {};
DATA.orders.forEach(o => {
  const rec = orderRecordById[o.id];
  const target = placesById[o.delivery];
  const slot = nodeSlotCounts[o.delivery] || 0;
  nodeSlotCounts[o.delivery] = slot + 1;
  const angle = slot * 2.39996; // золотой угол
  const dist = slot === 0 ? 0 : 0.0022 * Math.sqrt(slot);
  const lat = target.lat + Math.sin(angle) * dist * 0.6;
  const lon = target.lon + Math.cos(angle) * dist * 1.2;

  const marker = L.circleMarker([lat, lon], {
    radius: 4.5,
    color: "#ffffff",
    weight: 1.2,
    fillColor: "#16a34a",
    fillOpacity: 0.92
  }).addTo(orderLayer);

  orderMarkers.push({ order: o, rec, marker });
});

function getOrderLiveStatus(o, rec, day, minute) {
  const targetDay = rec.target_day || 0;
  const absNow = day * 1440 + minute;

  // Заказ ещё не появился в системе
  if (day < targetDay) {
    return { visible: false, overdue: false, label: "", opacity: 0 };
  }

  // После выполнения заказ пропадает с карты
  const delivered = rec.delivery_start_min !== null && (
    rec.actual_day < day || (rec.actual_day === day && minute >= rec.delivery_start_min)
  );
  if (delivered) {
    return { visible: false, overdue: false, label: "", opacity: 0 };
  }

  const absPickupEnd = targetDay * 1440 + parseTime(o.pickup_window[1]);
  const absDeliveryEnd = targetDay * 1440 + parseTime(o.delivery_window[1]);
  const pickedUp = rec.pickup_start_min !== null && (
    rec.actual_day < day || (rec.actual_day === day && minute >= rec.pickup_start_min)
  );

  if (pickedUp && rec.pickup_late_min > 0) {
    return { visible: true, overdue: true, label: `Опоздание на заборе (+${rec.pickup_late_min} мин)`, opacity: 0.95 };
  }
  if (!pickedUp && absNow > absPickupEnd) {
    const lateNow = absNow - absPickupEnd;
    const extra = rec.status === "unassigned" ? " · не взят" : (day > targetDay ? ` · перенесён с ${rec.target_date}` : "");
    return { visible: true, overdue: true, label: `Просрочен забор (+${lateNow} мин${extra})`, opacity: 0.95 };
  }
  if (absNow > absDeliveryEnd) {
    const lateNow = absNow - absDeliveryEnd;
    return { visible: true, overdue: true, label: `Просрочена доставка (+${lateNow} мин)`, opacity: 0.95 };
  }
  const leftMin = pickedUp ? (absDeliveryEnd - absNow) : (absPickupEnd - absNow);
  return { visible: true, overdue: false, label: `Актуален (запас ${leftMin} мин)`, opacity: 0.92 };
}

function renderOrders(minute) {
  if (!state.orders) {
    if (map.hasLayer(orderLayer)) map.removeLayer(orderLayer);
    return;
  }
  if (!map.hasLayer(orderLayer)) orderLayer.addTo(map);

  const m = minute !== undefined ? minute : decodeSlider(slider.value).minute;
  orderMarkers.forEach(({ order: o, rec, marker }) => {
    const st = getOrderLiveStatus(o, rec, state.day, m);
    if (!st.visible) {
      if (orderLayer.hasLayer(marker)) orderLayer.removeLayer(marker);
      return;
    }
    if (!orderLayer.hasLayer(marker)) orderLayer.addLayer(marker);
    const color = st.overdue ? "#dc2626" : "#16a34a";
    marker.setStyle({ fillColor: color, fillOpacity: st.opacity, opacity: st.opacity });
    marker.bindPopup(
      `<b>${o.id}</b> (${rec.target_date})<br/>` +
      `${o.pickup_name} → ${o.delivery_name}<br/>` +
      `Окно доставки: ${o.delivery_window[0].slice(11, 16)}–${o.delivery_window[1].slice(11, 16)}<br/>` +
      `<b style="color:${color}">${st.label}</b>`
    );
  });
}

const vehicleMarkers = {};
uniqueVehicles.forEach((v, idx) => {
  const color = VEHICLE_COLORS[idx % VEHICLE_COLORS.length];
  const depot = placesById[DATA.city.depot];
  const icon = L.divIcon({
    className: "",
    html: `<div class="veh-marker" style="background:${color}">${v.vehicle_id}</div>`,
    iconSize: [40, 20],
    iconAnchor: [20, 10]
  });
  vehicleMarkers[v.vehicle_id] = L.marker([depot.lat, depot.lon], { icon }).addTo(vehicleLayer);
});

function interpolateCoords(coords, ratio) {
  if (coords.length === 1) return coords[0];
  const clamped = Math.max(0, Math.min(1, ratio));
  let totalLen = 0;
  const cum = [0];
  for (let i = 0; i < coords.length - 1; i++) {
    const dlat = coords[i + 1][0] - coords[i][0];
    const dlon = (coords[i + 1][1] - coords[i][1]) * 0.5; // cos(60°) поправка для широты СПб
    totalLen += Math.hypot(dlat, dlon);
    cum.push(totalLen);
  }
  if (totalLen === 0) return coords[0];
  const target = clamped * totalLen;
  for (let i = 0; i < coords.length - 1; i++) {
    if (target <= cum[i + 1] || i === coords.length - 2) {
      const segLen = cum[i + 1] - cum[i];
      const frac = segLen > 0 ? (target - cum[i]) / segLen : 0;
      return [
        coords[i][0] + (coords[i + 1][0] - coords[i][0]) * frac,
        coords[i][1] + (coords[i + 1][1] - coords[i][1]) * frac
      ];
    }
  }
  return coords[coords.length - 1];
}

function getVehiclePosition(v, minute) {
  const depot = placesById[DATA.city.depot];
  if (!v.used || minute <= v.start_min || minute >= v.end_min) {
    return { pos: [depot.lat, depot.lon], status: "В депо" };
  }
  for (const leg of v.legs) {
    if (minute >= leg.depart_min && minute <= leg.arrive_min) {
      const dur = Math.max(1, leg.arrive_min - leg.depart_min);
      const coords = leg._coords || (leg._coords = buildPathCoords(leg.path));
      const pos = interpolateCoords(coords, (minute - leg.depart_min) / dur);
      const st = leg.loaded ? `С грузом (${leg.load_kg} кг)` : "Холостой перегон";
      return { pos, status: `${st}: ${leg.from} → ${leg.to}` };
    }
  }
  for (const st of v.stops) {
    if (minute >= st.arrive_min && minute <= st.service_end_min) {
      const p = placesById[st.node];
      const act = minute < st.service_start_min ? "Ожидание" : (st.action === "pickup" ? "Погрузка" : "Разгрузка");
      return { pos: [p.lat, p.lon], status: `${act} (${st.node_name})` };
    }
  }
  return { pos: [depot.lat, depot.lon], status: "В депо" };
}

function updateFrame(sliderVal) {
  const { day, minute } = decodeSlider(sliderVal);
  const dayChanged = day !== state.day;
  state.day = day;

  const dateLabel = (S.dates && S.dates[day]) ? S.dates[day] : `Д${day + 1}`;
  document.getElementById("timeDisplay").textContent =
    numDays > 1 ? `${dateLabel} ${fmtTime(minute)}` : fmtTime(minute);

  if (dayChanged) {
    renderVehicleList();
    renderRoutes();
  }

  getDayVehicles().forEach(v => {
    const marker = vehicleMarkers[v.vehicle_id];
    const visible = !state.selectedVehicleId || state.selectedVehicleId === v.vehicle_id;
    marker.setOpacity(visible ? 1 : 0.15);
    const info = getVehiclePosition(v, minute);
    marker.setLatLng(info.pos);
    marker.bindTooltip(`<b>${v.vehicle_id}</b> · ${info.status}`);
  });

  renderOrders(minute);
}

// Управление временем (дни идут подряд на одной шкале)
let playing = false;
let timerId = null;
const speeds = [1, 3, 8];
let speedIdx = 1;
const slider = document.getElementById("timeSlider");
slider.min = 0;
slider.max = numDays * DAY_SPAN;
slider.value = 60; // старт в 08:00 Дня 1
const btnPlay = document.getElementById("btnPlay");
const btnSpeed = document.getElementById("btnSpeed");

btnPlay.onclick = () => {
  playing = !playing;
  btnPlay.textContent = playing ? "⏸" : "▶";
  if (playing) {
    timerId = setInterval(() => {
      let next = Number(slider.value) + speeds[speedIdx];
      if (next > Number(slider.max)) next = Number(slider.min);
      slider.value = next;
      updateFrame(next);
    }, 120);
  } else {
    clearInterval(timerId);
  }
};

btnSpeed.onclick = () => {
  speedIdx = (speedIdx + 1) % speeds.length;
  btnSpeed.textContent = speeds[speedIdx] + "×";
};

function bindChip(id, key, onChange) {
  const el = document.getElementById(id);
  el.onclick = () => {
    state[key] = !state[key];
    el.classList.toggle("on", state[key]);
    onChange();
  };
}

bindChip("chipRoutes", "routes", renderRoutes);
bindChip("chipOrders", "orders", () => renderOrders(decodeSlider(slider.value).minute));

slider.oninput = () => updateFrame(Number(slider.value));
document.getElementById("btnShowAll").onclick = () => {
  state.selectedVehicleId = null;
  renderVehicleList();
  renderRoutes();
  updateFrame(Number(slider.value));
};

renderVehicleList();
renderRoutes();
updateFrame(Number(slider.value));
</script>
</body>
</html>
"""


def build_map_html(
    orders_path: Path | str,
    report: dict[str, Any],
    orders: list[dict[str, Any]],
    output_path: Path | str,
) -> Path:
    """Генерирует самодостаточный HTML-файл визуализации."""
    payload = {
        "orders_file": Path(orders_path).name,
        "city": CITY,
        "orders": orders,
        "report": report,
    }
    html = HTML_TEMPLATE.replace("__PAYLOAD_JSON__", json.dumps(payload, ensure_ascii=False))
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description="Генератор интерактивной карты СПб (map.html)")
    parser.add_argument("--orders", type=str, default="data/cases/02_standard.json", help="Файл кейса (3 дня)")
    parser.add_argument("--plan", type=str, default="", help="Готовый Plan JSON (если пусто — запускается --planner)")
    parser.add_argument(
        "--planner",
        type=str,
        default="baseline_solver:LegacyNaivePlanner",
        help="Планировщик в формате 'module:ClassName'",
    )
    parser.add_argument("--output", type=str, default="map.html", help="Путь к выходному HTML")
    args = parser.parse_args()

    orders, fleet = load_case(args.orders)
    if args.plan:
        plan = Plan.load(args.plan)
    else:
        planner = load_planner(args.planner)
        plan = run_planner(planner, orders, fleet, CITY)

    report = simulate_plan(plan, orders, fleet, CITY)
    out = build_map_html(args.orders, report, orders, args.output)
    s = report["summary"]
    print(
        f"Карта сохранена -> {out} "
        f"(алгоритм: {s['planner_name']}, успешных: {s['successful_orders']}/{s['total_orders']})"
    )


if __name__ == "__main__":
    main()
