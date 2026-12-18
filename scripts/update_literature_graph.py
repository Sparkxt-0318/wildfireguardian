#!/usr/bin/env python3
"""
Builds dashboard/literature_graph.html from dashboard/literature_graph.json.
Embeds the JSON directly into a self-contained, offline-capable HTML app so
double-clicking Open_WFG_Literature_Brain.command works in any browser with zero
local server or CORS issues.
"""

from __future__ import annotations

import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_PATH = REPO_ROOT / "dashboard" / "literature_graph.json"
HTML_PATH = REPO_ROOT / "dashboard" / "literature_graph.html"

HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>WildfireGuardian Frontier Literature Brain</title>
<style>
  :root {
    --bg: #0b1120;
    --panel: #111827;
    --border: #1f2937;
    --text: #e5e7eb;
    --muted: #9ca3af;
    --accent: #38bdf8;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Inter, Roboto, sans-serif;
    background: var(--bg);
    color: var(--text);
    display: flex;
    height: 100vh;
    overflow: hidden;
  }
  #sidebar {
    width: 370px;
    min-width: 320px;
    background: var(--panel);
    border-right: 1px solid var(--border);
    display: flex;
    flex-direction: column;
    padding: 18px;
    gap: 14px;
    overflow-y: auto;
  }
  h1 {
    font-size: 17px;
    margin: 0;
    letter-spacing: -0.01em;
    color: #f8fafc;
  }
  .subtitle {
    font-size: 12px;
    color: var(--muted);
    margin-top: 4px;
  }
  #search {
    width: 100%;
    padding: 9px 12px;
    border-radius: 8px;
    border: 1px solid var(--border);
    background: #0f172a;
    color: var(--text);
    font-size: 13px;
    outline: none;
  }
  #search:focus { border-color: var(--accent); }
  .filters {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
  }
  .pill {
    font-size: 11px;
    padding: 5px 9px;
    border-radius: 999px;
    border: 1px solid var(--border);
    background: #0f172a;
    color: var(--text);
    cursor: pointer;
    display: inline-flex;
    align-items: center;
    gap: 5px;
    user-select: none;
  }
  .pill.active {
    border-color: var(--accent);
    background: rgba(56, 189, 248, 0.14);
  }
  .dot {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    display: inline-block;
  }
  .card {
    background: #0f172a;
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 14px;
    font-size: 13px;
    line-height: 1.5;
  }
  .card h2 {
    margin: 0 0 6px 0;
    font-size: 15px;
    color: #f8fafc;
  }
  .meta-line {
    font-size: 11.5px;
    color: var(--muted);
    margin-bottom: 10px;
  }
  .section-label {
    font-size: 10.5px;
    text-transform: uppercase;
    letter-spacing: 0.06em;
    color: var(--accent);
    margin: 10px 0 4px 0;
    font-weight: 600;
  }
  .link-btn {
    display: inline-block;
    margin-top: 10px;
    padding: 6px 10px;
    border-radius: 6px;
    background: rgba(56, 189, 248, 0.15);
    color: var(--accent);
    text-decoration: none;
    font-size: 12px;
    font-weight: 500;
  }
  .link-btn:hover { background: rgba(56, 189, 248, 0.25); }
  .neighbors {
    display: flex;
    flex-wrap: wrap;
    gap: 5px;
    margin-top: 6px;
  }
  .neighbor-chip {
    font-size: 11px;
    padding: 3px 8px;
    border-radius: 6px;
    background: #1e293b;
    color: #cbd5e1;
    cursor: pointer;
  }
  .neighbor-chip:hover { background: #334155; }
  #canvas-wrap {
    flex: 1;
    position: relative;
    overflow: hidden;
  }
  canvas {
    width: 100%;
    height: 100%;
    display: block;
    cursor: grab;
  }
  canvas:active { cursor: grabbing; }
  .hud {
    position: absolute;
    bottom: 14px;
    right: 16px;
    background: rgba(15, 23, 42, 0.85);
    border: 1px solid var(--border);
    padding: 7px 11px;
    border-radius: 8px;
    font-size: 11.5px;
    color: var(--muted);
    display: flex;
    gap: 12px;
    align-items: center;
  }
  .hud button {
    background: #1e293b;
    color: var(--text);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 4px 8px;
    font-size: 11px;
    cursor: pointer;
  }
  .hud button:hover { border-color: var(--accent); }
</style>
</head>
<body>
  <aside id="sidebar">
    <div>
      <h1 id="graph-title">WildfireGuardian Frontier Brain</h1>
      <div class="subtitle" id="graph-stats"></div>
    </div>
    <input id="search" type="text" placeholder="Search papers, methods, authors..." />
    <div class="filters" id="filters"></div>
    <div class="card" id="inspector">
      <h2>Click any node to inspect</h2>
      <div class="meta-line">Private local knowledge graph (nothing published)</div>
      <div>Drag nodes to rearrange, scroll to zoom, drag background to pan, or click any paper/module to see its summary, source link, and connections to WildfireGuardian.</div>
    </div>
  </aside>
  <main id="canvas-wrap">
    <canvas id="graph"></canvas>
    <div class="hud">
      <span>Scroll: zoom | Drag node: pin | Drag canvas: pan</span>
      <button id="toggle-edges">Edge labels: ON</button>
      <button id="reset-view">Reset view</button>
    </div>
  </main>

<script>
const GRAPH_DATA = __GRAPH_DATA_JSON__;

const canvas = document.getElementById("graph");
const ctx = canvas.getContext("2d");
const filtersEl = document.getElementById("filters");
const searchEl = document.getElementById("search");
const inspectorEl = document.getElementById("inspector");
const statsEl = document.getElementById("graph-stats");
const toggleEdgesBtn = document.getElementById("toggle-edges");
const resetViewBtn = document.getElementById("reset-view");

let width = 0, height = 0;
let dpr = window.devicePixelRatio || 1;
let activePillar = "all";
let searchTerm = "";
let showEdgeLabels = true;
let selectedId = null;
let hoverId = null;

let camX = 0, camY = 0, camScale = 1;
let draggingNode = null;
let panning = false;
let panStartX = 0, panStartY = 0;

const nodes = GRAPH_DATA.nodes.map((n, i) => {
  const angle = (i / GRAPH_DATA.nodes.length) * Math.PI * 2;
  const r = n.pillar === "core" ? 95 : 240 + (i % 3) * 45;
  return {
    ...n,
    x: Math.cos(angle) * r,
    y: Math.sin(angle) * r,
    vx: 0,
    vy: 0,
    radius: n.pillar === "core" ? 16 : 11
  };
});

const nodeById = Object.fromEntries(nodes.map(n => [n.id, n]));
const edges = GRAPH_DATA.edges
  .map(e => ({ ...e, a: nodeById[e.source], b: nodeById[e.target] }))
  .filter(e => e.a && e.b);

document.getElementById("graph-title").textContent = GRAPH_DATA.meta.title;
statsEl.textContent = `${nodes.length} nodes · ${edges.length} links · Updated ${GRAPH_DATA.meta.updated_at}`;

function buildFilters() {
  filtersEl.innerHTML = "";
  const allPill = document.createElement("div");
  allPill.className = "pill" + (activePillar === "all" ? " active" : "");
  allPill.textContent = "All";
  allPill.onclick = () => { activePillar = "all"; buildFilters(); };
  filtersEl.appendChild(allPill);

  for (const [key, info] of Object.entries(GRAPH_DATA.pillars)) {
    const pill = document.createElement("div");
    pill.className = "pill" + (activePillar === key ? " active" : "");
    pill.innerHTML = `<span class="dot" style="background:${info.color}"></span>${info.label}`;
    pill.onclick = () => { activePillar = key; buildFilters(); };
    filtersEl.appendChild(pill);
  }
}
buildFilters();

function isNodeVisible(n) {
  if (activePillar !== "all" && n.pillar !== activePillar) return false;
  if (!searchTerm) return true;
  const q = searchTerm.toLowerCase();
  return (
    n.label.toLowerCase().includes(q) ||
    (n.summary || "").toLowerCase().includes(q) ||
    (n.venue || "").toLowerCase().includes(q) ||
    (n.relation_to_wfg || "").toLowerCase().includes(q)
  );
}

function showInspector(n) {
  selectedId = n.id;
  const p = GRAPH_DATA.pillars[n.pillar] || { label: n.pillar, color: "#94a3b8" };
  const connected = edges
    .filter(e => e.source === n.id || e.target === n.id)
    .map(e => ({
      other: e.source === n.id ? e.b : e.a,
      rel: e.label
    }));

  inspectorEl.innerHTML = `
    <h2>${n.label}</h2>
    <div class="meta-line">
      <span class="dot" style="background:${p.color};margin-right:5px;"></span>${p.label} · ${n.venue || ""} (${n.year || ""})
    </div>
    <div class="section-label">Summary</div>
    <div>${n.summary || ""}</div>
    <div class="section-label">Connection to WildfireGuardian</div>
    <div>${n.relation_to_wfg || ""}</div>
    ${n.url ? `<a class="link-btn" href="${n.url}" target="_blank" rel="noopener">Open Source / PDF ↗</a>` : ""}
    <div class="section-label">Connected Nodes (${connected.length})</div>
    <div class="neighbors">
      ${connected.map(c => `<span class="neighbor-chip" data-id="${c.other.id}">${c.other.label} (${c.rel})</span>`).join("")}
    </div>
  `;
  inspectorEl.querySelectorAll(".neighbor-chip").forEach(el => {
    el.onclick = () => {
      const target = nodeById[el.dataset.id];
      if (target) showInspector(target);
    };
  });
}

function resize() {
  const rect = canvas.parentElement.getBoundingClientRect();
  width = rect.width;
  height = rect.height;
  canvas.width = width * dpr;
  canvas.height = height * dpr;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
}
window.addEventListener("resize", resize);
resize();

function screenToWorld(sx, sy) {
  return {
    x: (sx - width / 2 - camX) / camScale,
    y: (sy - height / 2 - camY) / camScale
  };
}

function stepPhysics() {
  const repulsion = 5200;
  const springLen = 135;
  const springK = 0.015;
  const centerPull = 0.004;
  const damping = 0.85;

  for (let i = 0; i < nodes.length; i++) {
    const a = nodes[i];
    for (let j = i + 1; j < nodes.length; j++) {
      const b = nodes[j];
      let dx = a.x - b.x;
      let dy = a.y - b.y;
      let distSq = dx * dx + dy * dy + 1;
      let force = repulsion / distSq;
      let dist = Math.sqrt(distSq);
      let fx = (dx / dist) * force;
      let fy = (dy / dist) * force;
      a.vx += fx; a.vy += fy;
      b.vx -= fx; b.vy -= fy;
    }
    a.vx += -a.x * centerPull;
    a.vy += -a.y * centerPull;
  }

  for (const e of edges) {
    let dx = e.b.x - e.a.x;
    let dy = e.b.y - e.a.y;
    let dist = Math.sqrt(dx * dx + dy * dy) || 1;
    let diff = dist - springLen;
    let fx = (dx / dist) * diff * springK;
    let fy = (dy / dist) * diff * springK;
    e.a.vx += fx; e.a.vy += fy;
    e.b.vx -= fx; e.b.vy -= fy;
  }

  for (const n of nodes) {
    if (n === draggingNode) {
      n.vx = 0; n.vy = 0;
      continue;
    }
    n.vx *= damping;
    n.vy *= damping;
    n.x += n.vx;
    n.y += n.vy;
  }
}

function draw() {
  stepPhysics();
  ctx.clearRect(0, 0, width, height);
  ctx.save();
  ctx.translate(width / 2 + camX, height / 2 + camY);
  ctx.scale(camScale, camScale);

  const visibleSet = new Set(nodes.filter(isNodeVisible).map(n => n.id));
  const focusId = selectedId || hoverId;
  const neighborSet = new Set();
  if (focusId) {
    neighborSet.add(focusId);
    edges.forEach(e => {
      if (e.source === focusId) neighborSet.add(e.target);
      if (e.target === focusId) neighborSet.add(e.source);
    });
  }

  for (const e of edges) {
    const bothVis = visibleSet.has(e.source) && visibleSet.has(e.target);
    if (!bothVis) continue;
    const isHighlighted = !focusId || (e.source === focusId || e.target === focusId);
    ctx.beginPath();
    ctx.moveTo(e.a.x, e.a.y);
    ctx.lineTo(e.b.x, e.b.y);
    ctx.strokeStyle = isHighlighted ? "rgba(148, 163, 184, 0.55)" : "rgba(148, 163, 184, 0.12)";
    ctx.lineWidth = isHighlighted ? 1.5 : 1;
    ctx.stroke();

    if (showEdgeLabels && isHighlighted && camScale > 0.72) {
      const mx = (e.a.x + e.b.x) / 2;
      const my = (e.a.y + e.b.y) / 2;
      ctx.font = "10px -apple-system, BlinkMacSystemFont, sans-serif";
      ctx.fillStyle = "rgba(148, 163, 184, 0.8)";
      ctx.textAlign = "center";
      ctx.fillText(e.label, mx, my - 3);
    }
  }

  for (const n of nodes) {
    if (!visibleSet.has(n.id)) continue;
    const color = (GRAPH_DATA.pillars[n.pillar] || {}).color || "#94a3b8";
    const dimmed = focusId && !neighborSet.has(n.id);

    ctx.beginPath();
    ctx.arc(n.x, n.y, n.radius, 0, Math.PI * 2);
    ctx.fillStyle = dimmed ? "rgba(71, 85, 105, 0.35)" : color;
    ctx.fill();
    if (n.id === selectedId || n.id === hoverId) {
      ctx.lineWidth = 3;
      ctx.strokeStyle = "#f8fafc";
      ctx.stroke();
    }

    ctx.font = (n.pillar === "core" ? "600 12px" : "500 11px") + " -apple-system, BlinkMacSystemFont, sans-serif";
    ctx.fillStyle = dimmed ? "rgba(148, 163, 184, 0.35)" : "#f1f5f9";
    ctx.textAlign = "center";
    ctx.fillText(n.label, n.x, n.y + n.radius + 14);
  }

  ctx.restore();
  requestAnimationFrame(draw);
}
requestAnimationFrame(draw);

function findNodeAt(wx, wy) {
  for (let i = nodes.length - 1; i >= 0; i--) {
    const n = nodes[i];
    if (!isNodeVisible(n)) continue;
    const dx = wx - n.x, dy = wy - n.y;
    if (dx * dx + dy * dy <= (n.radius + 6) * (n.radius + 6)) return n;
  }
  return null;
}

canvas.addEventListener("mousedown", e => {
  const rect = canvas.getBoundingClientRect();
  const w = screenToWorld(e.clientX - rect.left, e.clientY - rect.top);
  const hit = findNodeAt(w.x, w.y);
  if (hit) {
    draggingNode = hit;
    showInspector(hit);
  } else {
    panning = true;
    panStartX = e.clientX - camX;
    panStartY = e.clientY - camY;
  }
});

window.addEventListener("mousemove", e => {
  const rect = canvas.getBoundingClientRect();
  if (draggingNode) {
    const w = screenToWorld(e.clientX - rect.left, e.clientY - rect.top);
    draggingNode.x = w.x;
    draggingNode.y = w.y;
  } else if (panning) {
    camX = e.clientX - panStartX;
    camY = e.clientY - panStartY;
  } else {
    const w = screenToWorld(e.clientX - rect.left, e.clientY - rect.top);
    const hit = findNodeAt(w.x, w.y);
    hoverId = hit ? hit.id : null;
  }
});

window.addEventListener("mouseup", () => {
  draggingNode = null;
  panning = false;
});

canvas.addEventListener("wheel", e => {
  e.preventDefault();
  const factor = e.deltaY < 0 ? 1.08 : 0.92;
  camScale = Math.max(0.35, Math.min(2.8, camScale * factor));
}, { passive: false });

searchEl.addEventListener("input", e => { searchTerm = e.target.value.trim(); });
toggleEdgesBtn.addEventListener("click", () => {
  showEdgeLabels = !showEdgeLabels;
  toggleEdgesBtn.textContent = "Edge labels: " + (showEdgeLabels ? "ON" : "OFF");
});
resetViewBtn.addEventListener("click", () => {
  camX = 0; camY = 0; camScale = 1; selectedId = null;
});
</script>
</body>
</html>
"""


def main() -> None:
    data = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    html = HTML_TEMPLATE.replace("__GRAPH_DATA_JSON__", json.dumps(data, ensure_ascii=False))
    HTML_PATH.write_text(html, encoding="utf-8")
    print(f"[literature_graph] Built {HTML_PATH} ({len(data['nodes'])} nodes, {len(data['edges'])} edges)")


if __name__ == "__main__":
    main()
