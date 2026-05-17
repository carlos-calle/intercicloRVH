"""Dashboard web — visualiza runtime/sumo_metrics.json en tiempo real.

Uso:
    python3 src/dashboard.py
    Abrir http://localhost:5002 en el navegador.

Corre en paralelo al middleware (puerto 5002, sin conflicto con PC1:5000 ni mock:5001).
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from flask import Flask, jsonify, render_template_string

# ── Colores canónicos (idénticos a TYPE_COLORS en traci_middleware.py) ─────────
TYPE_COLORS: dict[str, str] = {
    "car":        "rgb(0,255,0)",
    "bus":        "rgb(0,0,255)",
    "truck":      "rgb(0,255,255)",
    "motorcycle": "rgb(255,0,255)",
    "bicycle":    "rgb(255,165,0)",
}

METRICS_FILE = Path(__file__).parent.parent / "runtime" / "sumo_metrics.json"

# ── Fases del semáforo 766908551 ────────────────────────────────────────────────
# phase 0 → EW verde / NS rojo
# phase 1 → EW amarillo / NS rojo
# phase 2 → NS verde / EW rojo
# phase 3 → NS amarillo / EW rojo
TLS_PHASE_LABEL = {0: "E-W verde", 1: "E-W amarillo", 2: "N-S verde", 3: "N-S amarillo"}
TLS_EW_COLOR   = {0: "#00cc44", 1: "#ffcc00", 2: "#cc0000", 3: "#cc0000"}
TLS_NS_COLOR   = {0: "#cc0000", 1: "#cc0000", 2: "#00cc44", 3: "#ffcc00"}

CONGESTION_COLOR = {
    "LOW":      "#00cc44",
    "MEDIUM":   "#ffcc00",
    "HIGH":     "#ff6600",
    "CRITICAL": "#cc0000",
    "UNKNOWN":  "#888888",
}

PROGRAM_LABEL = {
    "tl_green_wave": "Ola verde (LOW)",
    "tl_normal":     "Normal (MEDIUM)",
    "tl_adaptive":   "Adaptivo (HIGH)",
    "tl_emergency":  "Emergencia (CRITICAL)",
    "tl_unavailable":"No disponible",
}

# ─────────────────────────────────────────────────────────────────────────────
HTML = """<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>SUMO Dashboard — Intersección RVH</title>
<style>
  :root {
    --bg: #f4f7f6;
    --panel: #ffffff;
    --panel-soft: #edf3f2;
    --border: #d6dfdc;
    --text: #17211f;
    --muted: #63716d;
    --accent: #24745c;
    --cyan: #147c91;
    --orange: #c35c14;
    --red: #b4232c;
    --yellow: #b38600;
    --road: #34413d;
  }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body {
    min-height: 100vh;
    background: var(--bg);
    color: var(--text);
    font-family: Inter, "Segoe UI", system-ui, sans-serif;
    padding: 16px;
  }
  .shell { max-width: 1480px; margin: 0 auto; }
  header {
    display: flex;
    justify-content: space-between;
    align-items: flex-end;
    gap: 16px;
    margin-bottom: 14px;
  }
  h1 { font-size: 1.35rem; font-weight: 700; letter-spacing: 0; }
  .subtitle { font-size: .82rem; color: var(--muted); margin-top: 3px; }
  .chips { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: 8px; }
  .chip {
    border: 1px solid var(--border);
    background: var(--panel);
    color: var(--muted);
    border-radius: 999px;
    padding: 5px 10px;
    font-size: .76rem;
    white-space: nowrap;
  }
  .kpi-grid { display: grid; grid-template-columns: repeat(6, minmax(0, 1fr)); gap: 10px; margin-bottom: 10px; }
  .main-grid { display: grid; grid-template-columns: minmax(420px, 1.45fr) minmax(360px, .95fr); gap: 10px; margin-bottom: 10px; }
  .side-grid { display: grid; grid-template-columns: 1fr; gap: 10px; }
  .bottom-grid { display: grid; grid-template-columns: minmax(400px, .9fr) minmax(520px, 1.1fr); gap: 10px; }
  .panel {
    background: var(--panel);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 12px;
    box-shadow: 0 1px 2px rgba(20, 38, 34, .05);
  }
  .kpi-label { font-size: .68rem; color: var(--muted); text-transform: uppercase; letter-spacing: .04em; }
  .kpi-value { font-size: clamp(1.2rem, 2.3vw, 1.9rem); font-weight: 750; line-height: 1.15; margin-top: 4px; }
  .kpi-unit { font-size: .72rem; color: var(--muted); margin-left: 4px; font-weight: 500; }
  .panel-title {
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 12px;
    color: var(--muted);
    font-size: .74rem;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: .04em;
    margin-bottom: 9px;
  }
  .badge {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    min-width: 76px;
    border-radius: 999px;
    padding: 4px 9px;
    font-size: .74rem;
    font-weight: 700;
  }
  .density-track { height: 8px; background: var(--panel-soft); border-radius: 999px; overflow: hidden; margin-top: 9px; }
  .density-fill { height: 100%; width: 0%; background: var(--accent); border-radius: inherit; transition: width .35s ease; }
  canvas { display: block; width: 100%; }
  #map-canvas { height: 370px; background: #dfe8e5; border: 1px solid var(--border); border-radius: 8px; }
  .chart { height: 142px; background: #fbfcfc; border: 1px solid var(--border); border-radius: 8px; }
  .tls-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; margin-bottom: 10px; }
  .tls-dir {
    display: flex;
    align-items: center;
    gap: 8px;
    background: var(--panel-soft);
    border-radius: 8px;
    padding: 8px;
    font-size: .86rem;
  }
  .tls-dot { width: 18px; height: 18px; border-radius: 50%; flex-shrink: 0; border: 1px solid rgba(0,0,0,.18); }
  .tls-phase-label, .tls-program { font-size: .82rem; color: var(--muted); }
  .type-row { display: grid; grid-template-columns: 12px 88px 1fr 32px; align-items: center; gap: 8px; margin-bottom: 8px; }
  .type-swatch { width: 12px; height: 12px; border-radius: 3px; }
  .type-name { font-size: .82rem; }
  .bar-track { background: var(--panel-soft); border-radius: 999px; height: 9px; overflow: hidden; }
  .bar-fill { height: 100%; border-radius: inherit; transition: width .35s ease; }
  .type-count { color: var(--muted); text-align: right; font-size: .82rem; }
  table { width: 100%; border-collapse: collapse; font-size: .8rem; }
  th {
    color: var(--muted);
    font-weight: 700;
    text-align: left;
    padding: 7px 8px;
    border-bottom: 1px solid var(--border);
    text-transform: uppercase;
    font-size: .66rem;
    letter-spacing: .03em;
  }
  td { padding: 7px 8px; border-bottom: 1px solid var(--border); }
  tr:last-child td { border-bottom: none; }
  .dot   { display: inline-block; width: 9px; height: 9px; border-radius: 50%; margin-right: 5px; }
  #status { font-size: .74rem; color: var(--muted); text-align: right; margin-top: 8px; }
  .ok { color: var(--accent); }
  .err { color: var(--red); }
  @media (max-width: 1120px) {
    .kpi-grid { grid-template-columns: repeat(3, minmax(0, 1fr)); }
    .main-grid, .bottom-grid { grid-template-columns: 1fr; }
  }
  @media (max-width: 700px) {
    body { padding: 10px; }
    header { align-items: flex-start; flex-direction: column; }
    .chips { justify-content: flex-start; }
    .kpi-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
    .main-grid { grid-template-columns: minmax(0, 1fr); }
    #map-canvas { height: 280px; }
    table { font-size: .72rem; }
    th:nth-child(4), td:nth-child(4), th:nth-child(6), td:nth-child(6) { display: none; }
  }
</style>
</head>
<body>
<div class="shell">
  <header>
    <div>
      <h1>Dashboard — Intersección RVH</h1>
      <p class="subtitle">SUMO + TraCI · Control adaptativo · Datos de /detections</p>
    </div>
    <div class="chips">
      <span class="chip" id="chip-stream">stream: —</span>
      <span class="chip" id="chip-homography">homografia: —</span>
      <span class="chip" id="chip-simtime">sim: —</span>
    </div>
  </header>

  <section class="kpi-grid">
    <div class="panel"><div class="kpi-label">Detectados</div><div class="kpi-value" id="k-total">—<span class="kpi-unit">veh</span></div></div>
    <div class="panel"><div class="kpi-label">Densidad</div><div class="kpi-value" id="k-density">—<span class="kpi-unit">%</span></div><div class="density-track"><div class="density-fill" id="density-fill"></div></div></div>
    <div class="panel"><div class="kpi-label">Congestión</div><div class="kpi-value" id="k-congestion">—</div></div>
    <div class="panel"><div class="kpi-label">Vel. detector</div><div class="kpi-value" id="k-speed-px">—<span class="kpi-unit">px/s</span></div></div>
    <div class="panel"><div class="kpi-label">SUMO activos</div><div class="kpi-value" id="k-active">—<span class="kpi-unit">veh</span></div></div>
    <div class="panel"><div class="kpi-label">Espera media</div><div class="kpi-value" id="k-wait">—<span class="kpi-unit">s</span></div></div>
  </section>

  <section class="main-grid">
    <div class="panel">
      <div class="panel-title"><span>Modelo 2D de la intersección</span><span id="map-count">—</span></div>
      <canvas id="map-canvas"></canvas>
    </div>

    <div class="side-grid">
      <div class="panel">
        <div class="panel-title"><span>Semáforo 766908551</span><span id="tls-program">—</span></div>
        <div class="tls-grid">
          <div class="tls-dir"><div class="tls-dot" id="tls-ew-dot"></div><span>E-W</span></div>
          <div class="tls-dir"><div class="tls-dot" id="tls-ns-dot"></div><span>N-S</span></div>
        </div>
        <div class="tls-phase-label" id="tls-phase-label">—</div>
      </div>

      <div class="panel">
        <div class="panel-title"><span>Conteo por tipo</span><span class="badge" id="cong-badge">—</span></div>
        <div id="type-bars"></div>
      </div>
    </div>
  </section>

  <section class="bottom-grid">
    <div class="panel">
      <div class="panel-title"><span>Historial de flujo</span><span>detector vs SUMO</span></div>
      <canvas class="chart" id="chart-flow"></canvas>
    </div>

    <div class="panel">
      <div class="panel-title"><span>Historial operacional</span><span>densidad, velocidad, espera</span></div>
      <canvas class="chart" id="chart-ops"></canvas>
    </div>
  </section>

  <section class="panel">
    <div class="panel-title"><span>Vehículos detectados</span><span id="table-count">—</span></div>
    <table>
      <thead><tr>
        <th>ID</th><th>Tipo</th><th>Vel. px/s</th><th>Vel. m/s</th><th>Ruta inferida</th><th>Conf.</th><th>Obs.</th>
      </tr></thead>
      <tbody id="veh-tbody"><tr><td colspan="7" style="color:var(--muted)">—</td></tr></tbody>
    </table>
  </section>

  <div id="status">Cargando...</div>
</div>

<script>
const TYPE_COLORS = {
  car:        "rgb(0,255,0)",
  bus:        "rgb(0,0,255)",
  truck:      "rgb(0,255,255)",
  motorcycle: "rgb(255,0,255)",
  bicycle:    "rgb(255,165,0)",
};
const TLS_EW = {0:"#00cc44", 1:"#ffcc00", 2:"#cc0000", 3:"#cc0000"};
const TLS_NS = {0:"#cc0000", 1:"#cc0000", 2:"#00cc44", 3:"#ffcc00"};
const TLS_LABEL = {0:"Fase 0 - E-W verde", 1:"Fase 1 - E-W amarillo", 2:"Fase 2 - N-S verde", 3:"Fase 3 - N-S amarillo"};
const PROG_LABEL = {
  tl_green_wave:"Ola verde (LOW)",
  tl_normal:"Normal (MEDIUM)",
  tl_adaptive:"Adaptivo (HIGH)",
  tl_emergency:"Emergencia (CRITICAL)",
  tl_unavailable:"No disponible",
};
const CONG_COLOR = {LOW:"#24745c", MEDIUM:"#e2b400", HIGH:"#c35c14", CRITICAL:"#b4232c", UNKNOWN:"#6d7774"};
const ALL_TYPES = ["car","bus","truck","motorcycle","bicycle"];
const HISTORY_LIMIT = 90;
let history = [];

function fmt(v, d=2) {
  const n = Number(v);
  return Number.isFinite(n) ? n.toFixed(d) : "—";
}

function n(v, fallback=0) {
  const value = Number(v);
  return Number.isFinite(value) ? value : fallback;
}

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, ch => ({
    "&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;"
  }[ch]));
}

function mean(values) {
  const clean = values.map(Number).filter(Number.isFinite);
  return clean.length ? clean.reduce((a, b) => a + b, 0) / clean.length : 0;
}

function vehicleSpeedPx(vehicle, metrics) {
  const direct = Number(vehicle.speed_px);
  if (Number.isFinite(direct)) return direct;
  const ppm = n(metrics.calibration?.pixels_per_meter, 40);
  return n(vehicle.speed_ms) * ppm;
}

function sourceMeanSpeedPx(metrics) {
  return mean((metrics.calibrated_vehicles || []).map(v => vehicleSpeedPx(v, metrics)));
}

function resizeCanvas(canvas) {
  const rect = canvas.getBoundingClientRect();
  const scale = window.devicePixelRatio || 1;
  const width = Math.max(1, Math.floor(rect.width * scale));
  const height = Math.max(1, Math.floor(rect.height * scale));
  if (canvas.width !== width || canvas.height !== height) {
    canvas.width = width;
    canvas.height = height;
  }
  const ctx = canvas.getContext("2d");
  ctx.setTransform(scale, 0, 0, scale, 0, 0);
  return {ctx, w: rect.width, h: rect.height};
}

function hashCode(value) {
  let hash = 0;
  const text = String(value ?? "");
  for (let i = 0; i < text.length; i++) hash = ((hash << 5) - hash + text.charCodeAt(i)) | 0;
  return Math.abs(hash);
}

function drawMap(metrics) {
  const canvas = document.getElementById("map-canvas");
  const {ctx, w, h} = resizeCanvas(canvas);
  ctx.clearRect(0, 0, w, h);

  const cx = w / 2;
  const cy = h / 2;
  const roadW = Math.max(54, Math.min(w, h) * .18);
  ctx.fillStyle = "#34413d";
  ctx.fillRect(18, cy - roadW / 2, w - 36, roadW);
  ctx.fillRect(cx - roadW / 2, 18, roadW, h - 36);

  ctx.strokeStyle = "rgba(255,255,255,.55)";
  ctx.setLineDash([18, 14]);
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.moveTo(28, cy);
  ctx.lineTo(w - 28, cy);
  ctx.moveTo(cx, 28);
  ctx.lineTo(cx, h - 28);
  ctx.stroke();
  ctx.setLineDash([]);

  ctx.fillStyle = "#edf3f2";
  ctx.fillRect(cx - roadW * .58, cy - roadW * .58, roadW * 1.16, roadW * 1.16);
  ctx.strokeStyle = "#9aa8a4";
  ctx.strokeRect(cx - roadW * .58, cy - roadW * .58, roadW * 1.16, roadW * 1.16);

  const phase = n(metrics.sumo?.tls_phase, 0);
  const ewColor = TLS_EW[phase] || "#6d7774";
  const nsColor = TLS_NS[phase] || "#6d7774";
  drawSignal(ctx, cx - roadW * .82, cy - roadW * .82, ewColor);
  drawSignal(ctx, cx + roadW * .72, cy + roadW * .72, ewColor);
  drawSignal(ctx, cx + roadW * .72, cy - roadW * .82, nsColor);
  drawSignal(ctx, cx - roadW * .82, cy + roadW * .72, nsColor);

  const vehicles = (metrics.calibrated_vehicles || []).slice(0, 32);
  vehicles.forEach((vehicle, idx) => drawVehicle(ctx, vehicle, metrics, idx, vehicles.length, w, h, roadW));

  ctx.fillStyle = "#17211f";
  ctx.font = "12px Segoe UI, sans-serif";
  ctx.fillText("O", 26, cy - roadW / 2 - 10);
  ctx.fillText("E", w - 34, cy - roadW / 2 - 10);
  ctx.fillText("N", cx + roadW / 2 + 10, 32);
  ctx.fillText("S", cx + roadW / 2 + 10, h - 24);
}

function drawSignal(ctx, x, y, color) {
  ctx.fillStyle = "#1b2421";
  ctx.fillRect(x, y, 18, 18);
  ctx.beginPath();
  ctx.arc(x + 9, y + 9, 5.5, 0, Math.PI * 2);
  ctx.fillStyle = color;
  ctx.fill();
}

function routeOf(vehicle) {
  return vehicle.route_guess_motion || vehicle.route_guess_bbox || "unknown";
}

function drawVehicle(ctx, vehicle, metrics, idx, total, w, h, roadW) {
  const route = routeOf(vehicle);
  const seed = hashCode(`${vehicle.type}:${vehicle.id}:${idx}`);
  const t = .10 + .80 * ((seed % 97) / 96);
  const lane = ((idx % 3) - 1) * Math.max(9, roadW * .17);
  const cx = w / 2;
  const cy = h / 2;
  let x = cx;
  let y = cy;
  let angle = 0;

  if (route === "west_east") {
    x = 28 + (w - 56) * t;
    y = cy - roadW * .23 + lane * .25;
    angle = 0;
  } else if (route === "east_west") {
    x = w - 28 - (w - 56) * t;
    y = cy + roadW * .23 + lane * .25;
    angle = Math.PI;
  } else if (route === "north_south") {
    x = cx + roadW * .23 + lane * .25;
    y = 28 + (h - 56) * t;
    angle = Math.PI / 2;
  } else if (route === "south_north") {
    x = cx - roadW * .23 + lane * .25;
    y = h - 28 - (h - 56) * t;
    angle = -Math.PI / 2;
  }

  const type = vehicle.type || "car";
  const length = type === "bus" ? 24 : type === "truck" ? 20 : type === "motorcycle" ? 12 : 16;
  const width = type === "motorcycle" || type === "bicycle" ? 7 : 10;
  ctx.save();
  ctx.translate(x, y);
  ctx.rotate(angle);
  ctx.fillStyle = TYPE_COLORS[type] || "#555";
  ctx.strokeStyle = "rgba(0,0,0,.35)";
  ctx.lineWidth = 1;
  ctx.beginPath();
  if (ctx.roundRect) ctx.roundRect(-length / 2, -width / 2, length, width, 3);
  else ctx.rect(-length / 2, -width / 2, length, width);
  ctx.fill();
  ctx.stroke();
  ctx.restore();
}

function drawChart(canvasId, series, maxValue) {
  const canvas = document.getElementById(canvasId);
  const {ctx, w, h} = resizeCanvas(canvas);
  ctx.clearRect(0, 0, w, h);
  const padL = 34, padR = 12, padT = 14, padB = 24;
  const plotW = w - padL - padR;
  const plotH = h - padT - padB;

  ctx.strokeStyle = "#d6dfdc";
  ctx.lineWidth = 1;
  ctx.beginPath();
  for (let i = 0; i <= 3; i++) {
    const y = padT + plotH * i / 3;
    ctx.moveTo(padL, y);
    ctx.lineTo(w - padR, y);
  }
  ctx.stroke();

  ctx.fillStyle = "#63716d";
  ctx.font = "11px Segoe UI, sans-serif";
  ctx.fillText(String(Math.round(maxValue)), 4, padT + 4);
  ctx.fillText("0", 20, padT + plotH + 4);

  series.forEach(item => {
    ctx.strokeStyle = item.color;
    ctx.lineWidth = 2.2;
    ctx.beginPath();
    history.forEach((point, index) => {
      const x = padL + (history.length <= 1 ? 0 : plotW * index / (history.length - 1));
      const y = padT + plotH - (Math.min(maxValue, n(point[item.key])) / maxValue) * plotH;
      if (index === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.stroke();
  });

  let lx = padL;
  series.forEach(item => {
    ctx.fillStyle = item.color;
    ctx.fillRect(lx, h - 15, 9, 9);
    ctx.fillStyle = "#63716d";
    ctx.fillText(item.label, lx + 13, h - 7);
    lx += ctx.measureText(item.label).width + 34;
  });
}

function redrawVisuals(metrics) {
  drawMap(metrics);
  const maxFlow = Math.max(10, ...history.flatMap(p => [p.total, p.active]));
  drawChart("chart-flow", [
    {key:"total", label:"detectados", color:"#24745c"},
    {key:"active", label:"SUMO activos", color:"#147c91"}
  ], maxFlow);
  drawChart("chart-ops", [
    {key:"density_pct", label:"densidad %", color:"#c35c14"},
    {key:"speed_px_scaled", label:"vel px/s /10", color:"#24745c"},
    {key:"wait", label:"espera s", color:"#b4232c"}
  ], Math.max(100, ...history.flatMap(p => [p.density_pct, p.speed_px_scaled, p.wait])));
}

async function refresh() {
  try {
    const r = await fetch("/api/metrics");
    if (!r.ok) throw new Error(r.status);
    const d = await r.json();
    const vehicles = d.calibrated_vehicles || [];
    const total = n(d.source?.total);
    const density = Math.max(0, Math.min(1, n(d.source?.density)));
    const speedPx = sourceMeanSpeedPx(d);
    const congestion = (d.source?.congestion || "UNKNOWN").toUpperCase();
    const phase = n(d.sumo?.tls_phase, 0);

    // KPIs
    document.getElementById("k-total").innerHTML = `${total}<span class='kpi-unit'>veh</span>`;
    document.getElementById("k-density").innerHTML = `${fmt(density * 100, 0)}<span class='kpi-unit'>%</span>`;
    document.getElementById("density-fill").style.width = `${density * 100}%`;
    document.getElementById("k-congestion").textContent = congestion;
    document.getElementById("k-congestion").style.color = CONG_COLOR[congestion] || CONG_COLOR.UNKNOWN;
    document.getElementById("k-speed-px").innerHTML = `${fmt(speedPx, 0)}<span class='kpi-unit'>px/s</span>`;
    document.getElementById("k-active").innerHTML  = (d.sumo?.active_vehicles ?? "—") + "<span class='kpi-unit'>veh</span>";
    document.getElementById("k-wait").innerHTML    = fmt(d.sumo?.mean_waiting_s) + "<span class='kpi-unit'>s</span>";
    document.getElementById("chip-stream").textContent = `stream: ${d.source?.status_stream || "—"}`;
    document.getElementById("chip-homography").textContent = `homografia: ${d.calibration?.homography_active ? "activa" : "fallback px/m"}`;
    document.getElementById("chip-simtime").textContent = `sim: ${fmt(d.sim_time, 1)} s`;

    // TLS
    document.getElementById("tls-ew-dot").style.background = TLS_EW[phase] || "#888";
    document.getElementById("tls-ns-dot").style.background = TLS_NS[phase] || "#888";
    document.getElementById("tls-phase-label").textContent = TLS_LABEL[phase] || `Fase ${phase}`;
    const prog = d.sumo?.tls_program || "";
    document.getElementById("tls-program").textContent = PROG_LABEL[prog] || prog;

    // Congestion
    const badge = document.getElementById("cong-badge");
    badge.textContent = congestion;
    badge.style.background = CONG_COLOR[congestion] || "#888";
    badge.style.color = (congestion === "MEDIUM") ? "#17211f" : "#fff";

    // Barras por tipo
    const counts = d.source?.counts || {};
    const maxCount = Math.max(1, ...ALL_TYPES.map(t => counts[t] || 0));
    document.getElementById("type-bars").innerHTML = ALL_TYPES.map(t => {
      const n = counts[t] || 0;
      const pct = Math.round(n / maxCount * 100);
      return `<div class="type-row">
        <div class="type-swatch" style="background:${TYPE_COLORS[t]}"></div>
        <span class="type-name">${t}</span>
        <div class="bar-track"><div class="bar-fill" style="width:${pct}%;background:${TYPE_COLORS[t]}"></div></div>
        <span class="type-count">${n}</span>
      </div>`;
    }).join("");

    history.push({
      total,
      active: n(d.sumo?.active_vehicles),
      density_pct: density * 100,
      speed_px_scaled: speedPx / 10,
      wait: n(d.sumo?.mean_waiting_s),
    });
    if (history.length > HISTORY_LIMIT) history.shift();
    document.getElementById("map-count").textContent = `${vehicles.length} visibles`;
    redrawVisuals(d);

    // Tabla vehículos
    document.getElementById("table-count").textContent = `${vehicles.length} tracks`;
    if (vehicles.length === 0) {
      document.getElementById("veh-tbody").innerHTML = "<tr><td colspan='7' style='color:var(--muted)'>Sin vehículos detectados</td></tr>";
    } else {
      document.getElementById("veh-tbody").innerHTML = vehicles.slice(0, 12).map(v => {
        const col = TYPE_COLORS[v.type] || "#888";
        const route = routeOf(v);
        return `<tr>
          <td>${esc(v.id)}</td>
          <td><span class="dot" style="background:${col}"></span>${esc(v.type)}</td>
          <td>${fmt(vehicleSpeedPx(v, d), 0)}</td>
          <td>${fmt(v.speed_ms)}</td>
          <td>${esc(route)}</td>
          <td>${fmt(v.confidence, 2)}</td>
          <td>${v.track_observations ?? "—"}</td>
        </tr>`;
      }).join("");
    }

    const ts = new Date(n(d.timestamp, Date.now() / 1000) * 1000).toLocaleTimeString("es-MX");
    document.getElementById("status").innerHTML = `<span class="ok">●</span> Actualizado ${ts} · archivo runtime/sumo_metrics.json`;
  } catch(e) {
    document.getElementById("status").innerHTML = `<span class="err">●</span> Sin datos - ${e}`;
  }
}

refresh();
setInterval(refresh, 2000);
window.addEventListener("resize", () => {
  fetch("/api/metrics").then(r => r.ok ? r.json() : null).then(d => { if (d) redrawVisuals(d); }).catch(() => {});
});
</script>
</body>
</html>
"""

# ── Flask app ─────────────────────────────────────────────────────────────────
app = Flask(__name__)


@app.route("/")
def index() -> str:
    return render_template_string(HTML)


@app.route("/api/metrics")
def api_metrics():
    """Devuelve el último snapshot de sumo_metrics.json como JSON."""
    try:
        data = json.loads(METRICS_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return jsonify({"error": "metrics file not found", "path": str(METRICS_FILE)}), 404
    except json.JSONDecodeError as exc:
        return jsonify({"error": f"JSON decode error: {exc}"}), 500
    return jsonify(data)


if __name__ == "__main__":
    print(f"[Dashboard] Leyendo métricas desde: {METRICS_FILE}")
    print("[Dashboard] Abre http://localhost:5002 en el navegador")
    app.run(host="0.0.0.0", port=5002, debug=False)
