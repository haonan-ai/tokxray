"""Loopback-only, strict-CSP interactive local Web UI for `tokxray ui`."""

from __future__ import annotations

import json
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from tokxray import __version__
from tokxray.analyzer import SessionReport, whatif_matrix
from tokxray.mcp_audit import McpAuditReport
from tokxray.parser import ParsedSession
from tokxray.pricing import RATE_CATALOG

_CSP = (
    "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
    "img-src data:; connect-src 'self';"
)

_UI_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect width='32' height='32' rx='8' fill='%232563eb'/%3E%3Ctext x='16' y='22' text-anchor='middle' font-size='15' font-weight='bold' fill='white' font-family='monospace'%3ETX%3C/text%3E%3C/svg%3E">
<title>tokxray ui — Local Coding Agent Token X-Ray</title>
<style>
  :root {
    --bg: #f8fafc; --fg: #0f172a; --muted: #475569; --card: #ffffff; --border: #e2e8f0;
    --accent: #2563eb; --accent-soft: rgba(37,99,235,.10);
    --good: #16a34a; --good-soft: rgba(22,163,74,.12);
    --warn: #d97706; --warn-soft: rgba(217,119,6,.13);
    --bad: #dc2626; --bad-soft: rgba(220,38,38,.12);
    --grid: #e2e8f0;
  }
  @media (prefers-color-scheme: dark) {
    :root {
      --bg: #0b1120; --fg: #e2e8f0; --muted: #94a3b8; --card: #111a2e; --border: #1e293b;
      --accent: #60a5fa; --accent-soft: rgba(96,165,250,.14);
      --good: #4ade80; --good-soft: rgba(74,222,128,.14);
      --warn: #fbbf24; --warn-soft: rgba(251,191,36,.15);
      --bad: #f87171; --bad-soft: rgba(248,113,113,.16);
      --grid: #1e293b;
    }
  }
  * { box-sizing: border-box; }
  body { margin: 0; font-family: system-ui, -apple-system, sans-serif; background: var(--bg); color: var(--fg); line-height: 1.55; }
  .wrap { max-width: 1100px; margin: 0 auto; padding: 22px 18px 56px; }
  header { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 12px; margin-bottom: 18px; }
  header h1 { margin: 0; font-size: 1.45rem; }
  header p { margin: 3px 0 0; color: var(--muted); font-size: 0.88rem; }
  .controls { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; margin-bottom: 16px; }
  select, button { padding: 7px 12px; border-radius: 8px; border: 1px solid var(--border); background: var(--card); color: var(--fg); font-size: 0.86rem; cursor: pointer; font-weight: 600; }
  .tab-btn.active { background: var(--accent-soft); color: var(--accent); border-color: var(--accent); }
  .kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 12px; margin-bottom: 16px; }
  .kpi { background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 14px 16px; }
  .kpi .lbl { font-size: 0.8rem; color: var(--muted); }
  .kpi .val { font-size: 1.5rem; font-weight: 800; font-variant-numeric: tabular-nums; }
  .card { background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 16px 18px; margin-bottom: 16px; }
  .card h2 { margin: 0 0 10px; font-size: 1.05rem; }
  table { width: 100%; border-collapse: collapse; font-size: 0.85rem; }
  th, td { text-align: left; padding: 7px 9px; border-bottom: 1px solid var(--border); }
  th { font-size: 0.76rem; color: var(--muted); text-transform: uppercase; }
  .num { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-variant-numeric: tabular-nums; }
  .tag { display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 0.74rem; font-weight: 700; }
  .tag.good { background: var(--good-soft); color: var(--good); }
  .tag.warn { background: var(--warn-soft); color: var(--warn); }
  .tag.bad { background: var(--bad-soft); color: var(--bad); }
  svg { display: block; width: 100%; height: auto; }
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <h1>tokxray ui · Local Coding Agent Token X-Ray</h1>
      <p>127.0.0.1 loopback-only · Strict CSP · Zero prompt content stored · Zero telemetry</p>
    </div>
    <div style="display:flex;gap:8px;">
      <button id="btn-curr" type="button">USD ($)</button>
      <button class="tab-btn active" data-tab="xray" type="button">Session X-Ray</button>
      <button class="tab-btn" data-tab="whatif" type="button">What-If Tiers</button>
      <button class="tab-btn" data-tab="mcp" type="button">MCP Context Tax</button>
    </div>
  </header>

  <div class="controls">
    <label for="sel-session">Session:</label>
    <select id="sel-session"></select>
    <label for="sel-tier">Re-price with tier:</label>
    <select id="sel-tier"></select>
  </div>

  <section class="kpis" id="kpis"></section>
  <section id="view-xray">
    <div class="card">
      <h2>Per-Turn Cost &amp; Cache-Break Timeline (Red = Cache Break, Amber = Heavy Dump &ge;6k)</h2>
      <div id="chart"></div>
    </div>
    <div class="card">
      <h2>Top Cost-Amplifying Turns (Quadratic O(N²) Impact)</h2>
      <table><thead><tr><th>Turn</th><th>Event</th><th>Delta</th><th>Re-sent</th><th>Amplified</th><th>Turn Cost</th></tr></thead><tbody id="amp-body"></tbody></table>
    </div>
    <div class="card">
      <h2>Diagnostics</h2>
      <ul id="recs"></ul>
    </div>
  </section>

  <section id="view-whatif" style="display:none;">
    <div class="card">
      <h2>What-If Multi-Provider Cost Matrix (Same Real Token Trace Re-Priced)</h2>
      <table><thead><tr><th>Pricing Tier</th><th>Actual Cost</th><th>If Cache Fixed</th><th>Cache-Break Penalty</th><th>Reasoning Cost</th><th>Monthly (220×)</th></tr></thead><tbody id="wi-body"></tbody></table>
    </div>
  </section>

  <section id="view-mcp" style="display:none;">
    <div class="card">
      <h2>MCP Tool-Schema Idle Context Tax (Zero Secrets Read · Re-Priced by Selected Tier)</h2>
      <div class="kpis" id="mcp-kpis"></div>
      <table><thead><tr id="mcp-thead"><th>Item</th><th>Est. Tokens</th><th>Details</th><th>Status</th></tr></thead><tbody id="mcp-body"></tbody></table>
      <ul id="mcp-recs" style="margin-top:12px;"></ul>
    </div>
  </section>
</div>
<script>
let DATA = null;
let curTab = "xray";
let currency = "USD";
const FX = 7.25;

function fmtM(v) {
  const x = currency === "CNY" ? v * FX : v;
  const s = currency === "CNY" ? "¥" : "$";
  return s + (x >= 100 ? x.toFixed(0) : x.toFixed(3));
}
function fmtT(n) {
  if (n >= 1e6) return (n/1e6).toFixed(2) + "M";
  if (n >= 1e3) return (n/1e3).toFixed(1) + "k";
  return String(n);
}

function repriceTurn(t, rate) {
  return (t.cache_read / 1e6) * rate.cache_read_per_m
       + (t.cache_write / 1e6) * rate.cache_write_per_m
       + (t.uncached_input / 1e6) * rate.input_per_m
       + ((t.output_tokens + t.reasoning_tokens) / 1e6) * rate.output_per_m;
}

function render() {
  if (!DATA || !DATA.sessions.length) return;
  const idx = parseInt(document.getElementById("sel-session").value, 10) || 0;
  const tierKey = document.getElementById("sel-tier").value;
  const s = DATA.sessions[idx];
  const rate = DATA.rates[tierKey] || DATA.rates.sonnet;

  const turns = s.report.turns.map(t => ({ ...t, cost: repriceTurn(t, rate) }));
  const totalCost = turns.reduce((a, t) => a + t.cost, 0);
  const breakPenalty = turns.filter(t => t.is_cache_break)
    .reduce((a, t) => a + (t.input_total * 0.85 / 1e6) * Math.max(0, rate.input_per_m - rate.cache_read_per_m), 0);

  document.getElementById("kpis").innerHTML = [
    ["Session Cost (" + tierKey + ")", fmtM(totalCost)],
    ["O(N²) Amplification", s.report.amplification_ratio.toFixed(1) + "×"],
    ["Avg Cache Hit", (s.report.avg_cache_hit_rate * 100).toFixed(1) + "%"],
    ["Cache Breaks / Penalty", s.report.cache_break_count + " / " + fmtM(breakPenalty)],
  ].map(([l, v]) => `<div class="kpi"><div class="lbl">${l}</div><div class="val">${v}</div></div>`).join("");

  // SVG bar chart
  const W = 760, H = 200, pL = 56, pR = 16, pT = 16, pB = 28;
  const pw = W - pL - pR, ph = H - pT - pB;
  const maxC = Math.max(0.002, ...turns.map(t => t.cost)) * 1.15;
  const bw = Math.max(5, (pw / Math.max(1, turns.length)) * 0.72);
  let svg = "";
  for (let i = 0; i <= 3; i++) {
    const v = maxC * i / 3;
    const y = (pT + ph - (v / maxC) * ph).toFixed(1);
    svg += `<line x1="${pL}" y1="${y}" x2="${W - pR}" y2="${y}" stroke="var(--grid)" stroke-width="1"/>`;
    svg += `<text x="${pL - 6}" y="${(parseFloat(y) + 4).toFixed(1)}" text-anchor="end" fill="var(--muted)" font-size="10" font-family="ui-monospace,monospace">${fmtM(v)}</text>`;
  }
  turns.forEach((t, i) => {
    const cx = pL + ((i + 0.5) / turns.length) * pw;
    const h = Math.max(2, (t.cost / maxC) * ph);
    const y = pT + ph - h;
    const fill = t.is_cache_break ? "var(--bad)" : (t.delta_input >= 6000 ? "var(--warn)" : "var(--accent)");
    svg += `<rect x="${(cx - bw/2).toFixed(1)}" y="${y.toFixed(1)}" width="${bw.toFixed(1)}" height="${h.toFixed(1)}" rx="2" fill="${fill}"><title>T${t.turn} (${t.event}): ${fmtM(t.cost)}</title></rect>`;
    if (i === 0 || i === turns.length - 1 || (i + 1) % Math.max(1, Math.round(turns.length / 8)) === 0) {
      svg += `<text x="${cx.toFixed(1)}" y="${H - 8}" text-anchor="middle" fill="var(--muted)" font-size="10" font-family="ui-monospace,monospace">T${t.turn}</text>`;
    }
  });
  document.getElementById("chart").innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img">${svg}</svg>`;

  const ampBody = document.getElementById("amp-body");
  ampBody.innerHTML = s.report.top_amplifiers.map(f => {
    const cls = f.is_cache_break ? "bad" : (f.delta_input >= 6000 ? "warn" : "good");
    const lbl = f.is_cache_break ? "Cache Break" : (f.delta_input >= 6000 ? "Heavy Dump" : "Normal");
    return `<tr><td class="num">T${f.turn}</td><td><code>${f.event}</code> <span class="tag ${cls}">${lbl}</span></td><td class="num">+${fmtT(f.delta_input)}</td><td class="num">${f.remaining_turns}</td><td class="num"><b>${fmtT(f.amplified_tokens)}</b></td><td class="num">${fmtM(repriceTurn(f, rate))}</td></tr>`;
  }).join("");

  document.getElementById("recs").innerHTML = s.report.recommendations.map(r => `<li>${r}</li>`).join("");

  document.getElementById("wi-body").innerHTML = s.whatif.map(r =>
    `<tr><td><code>${r.preset}</code></td><td class="num"><b>${fmtM(r.total_cost_usd)}</b></td><td class="num">${fmtM(r.cache_fixed_cost_usd)}</td><td class="num">${fmtM(r.cache_break_penalty_usd)}</td><td class="num">${fmtM(r.reasoning_cost_usd)}</td><td class="num">${fmtM(r.monthly_220x_usd)}</td></tr>`
  ).join("");

  if (DATA.mcp) {
    const m = DATA.mcp;
    const uncached = Math.min(m.turns, 1 + m.cache_breaks);
    const cached = Math.max(0, m.turns - uncached);
    const sessCost = (m.total_tokens * uncached / 1e6) * rate.input_per_m + (m.total_tokens * cached / 1e6) * rate.cache_read_per_m;
    const monCost = sessCost * m.monthly_sessions;
    const lazyTok = Math.min(m.total_tokens, 1200);
    const lazyMon = ((lazyTok * uncached / 1e6) * rate.input_per_m + (lazyTok * cached / 1e6) * rate.cache_read_per_m) * m.monthly_sessions;
    const monSave = Math.max(0, monCost - lazyMon);
    document.getElementById("mcp-kpis").innerHTML = [
      ["Idle MCP Schema Tax", fmtT(m.total_tokens) + " tok (" + m.window_pct.toFixed(1) + "%)"],
      ["MCP Session Cost (" + tierKey + ")", fmtM(sessCost)],
      ["Monthly MCP Bill (" + m.monthly_sessions + "×)", fmtM(monCost)],
      ["Lazy/CLI Monthly Savings", fmtM(monSave)],
    ].map(([l, v]) => `<div class="kpi"><div class="lbl">${l}</div><div class="val">${v}</div></div>`).join("");

    if (m.mode === "schema" && m.tools && m.tools.length) {
      document.getElementById("mcp-thead").innerHTML = "<th>Tool</th><th>Est. Tokens</th><th>Share / Params</th><th>Severity</th>";
      document.getElementById("mcp-body").innerHTML = m.tools.slice(0, 15).map(t => {
        const cls = t.severity === "heavy" ? "bad" : (t.severity === "moderate" ? "warn" : "good");
        return `<tr><td><code>${t.name}</code></td><td class="num"><b>${fmtT(t.tokens)}</b></td><td class="num">${t.share_pct.toFixed(1)}% · ${t.param_count} params</td><td><span class="tag ${cls}">${t.severity}</span></td></tr>`;
      }).join("");
    } else if (m.servers && m.servers.length) {
      document.getElementById("mcp-thead").innerHTML = "<th>Server</th><th>Est. Tokens</th><th>Profile / Tools</th><th>Source</th>";
      document.getElementById("mcp-body").innerHTML = m.servers.map(sv => {
        const cls = sv.tokens >= 8000 ? "bad" : (sv.tokens >= 4000 ? "warn" : "good");
        const basisTag = sv.basis === "user_override" ? ' <span class="tag good">override</span>' : "";
        return `<tr><td><code>${sv.name}</code></td><td class="num"><b>${fmtT(sv.tokens)}</b></td><td>${sv.profile} (${sv.tool_count} tools)${basisTag}</td><td><span class="tag ${cls}">${sv.source}</span></td></tr>`;
      }).join("");
    } else {
      document.getElementById("mcp-body").innerHTML = '<tr><td colspan="4">No active MCP servers detected in local configs (try <code>tokxray mcp ./tools.json</code> or <code>--demo</code>).</td></tr>';
    }
    document.getElementById("mcp-recs").innerHTML = (m.recommendations || []).map(r => `<li>${r}</li>`).join("");
  }
}

document.querySelectorAll(".tab-btn").forEach(btn => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".tab-btn").forEach(b => b.classList.remove("active"));
    btn.classList.add("active");
    curTab = btn.dataset.tab;
    document.getElementById("view-xray").style.display = curTab === "xray" ? "block" : "none";
    document.getElementById("view-whatif").style.display = curTab === "whatif" ? "block" : "none";
    document.getElementById("view-mcp").style.display = curTab === "mcp" ? "block" : "none";
  });
});
document.getElementById("btn-curr").addEventListener("click", () => {
  currency = currency === "USD" ? "CNY" : "USD";
  document.getElementById("btn-curr").textContent = currency === "USD" ? "USD ($)" : "CNY (¥)";
  render();
});
document.getElementById("sel-session").addEventListener("change", render);
document.getElementById("sel-tier").addEventListener("change", render);

fetch("/api/data").then(r => r.json()).then(d => {
  DATA = d;
  const sSel = document.getElementById("sel-session");
  sSel.innerHTML = d.sessions.map((s, i) => `<option value="${i}">${s.report.session_id} (${s.report.turn_count} turns · ${s.report.model})</option>`).join("");
  const tSel = document.getElementById("sel-tier");
  tSel.innerHTML = Object.keys(d.rates).map(k => `<option value="${k}" ${k === "sonnet" ? "selected" : ""}>${k} ($${d.rates[k].input_per_m}/$${d.rates[k].cache_read_per_m}/$${d.rates[k].output_per_m})</option>`).join("");
  render();
});
</script>
</body>
</html>
"""


def build_ui_payload(
    pairs: list[tuple[ParsedSession, SessionReport]],
    *,
    mcp_report: McpAuditReport | None = None,
) -> dict[str, Any]:
    """Serialize session reports + multi-tier What-If matrices + optional MCP audit for `/api/data`."""
    return {
        "version": __version__,
        "rates": {
            k: {
                "input_per_m": r.input_per_m,
                "cache_read_per_m": r.cache_read_per_m,
                "cache_write_per_m": r.cache_write_per_m,
                "output_per_m": r.output_per_m,
                "note": r.note,
            }
            for k, r in RATE_CATALOG.items()
        },
        "sessions": [
            {"report": rep.to_dict(), "whatif": whatif_matrix(sess)}
            for sess, rep in pairs
        ],
        "mcp": mcp_report.to_dict() if mcp_report is not None else None,
    }


def serve_ui(
    pairs: list[tuple[ParsedSession, SessionReport]],
    *,
    mcp_report: McpAuditReport | None = None,
    port: int = 8765,
    open_browser: bool = True,
) -> None:
    """Start loopback-only strict-CSP HTTP server serving the interactive tokxray dashboard."""
    payload_bytes = json.dumps(build_ui_payload(pairs, mcp_report=mcp_report), ensure_ascii=False).encode("utf-8")
    html_bytes = _UI_HTML.encode("utf-8")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_GET(self) -> None:
            if self.path in ("/", "/index.html"):
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Security-Policy", _CSP)
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                self.wfile.write(html_bytes)
            elif self.path == "/api/data":
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Security-Policy", _CSP)
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(payload_bytes)
            elif self.path == "/favicon.ico":
                self.send_response(204)
                self.end_headers()
            else:
                self.send_response(404)
                self.end_headers()

    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    actual_port = httpd.server_address[1]
    url = f"http://127.0.0.1:{actual_port}/"
    print(f"tokxray ui v{__version__} listening on {url} ({len(pairs)} session(s), 127.0.0.1 only; Ctrl-C to stop)")
    if open_browser:
        webbrowser.open(url)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
