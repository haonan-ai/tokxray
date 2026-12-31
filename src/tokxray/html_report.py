"""Zero-CDN strict-CSP offline HTML X-Ray report renderer for tokxray."""

from __future__ import annotations

import html

from tokxray import __version__
from tokxray.analyzer import SessionReport


def _fmt_tok(n: int) -> str:
    if n >= 1_000_000:
        return f"{n / 1_000_000:.2f}M"
    if n >= 1_000:
        return f"{n / 1_000:.1f}k"
    return str(n)


def _render_turns_svg(rep: SessionReport) -> str:
    turns = rep.turns
    if not turns:
        return "<p>No turns parsed.</p>"
    w, h = 760, 210
    pad_l, pad_r, pad_t, pad_b = 58, 16, 16, 28
    pw, ph = w - pad_l - pad_r, h - pad_t - pad_b

    # Bucket turns > 160 so 10,000-turn logs stay ~15 KB with zero sub-pixel aliasing
    max_bars = 160
    buckets: list[tuple[str, float, bool, bool, str]] = []
    if len(turns) <= max_bars:
        for t in turns:
            tip = (
                f"T{t.turn} ({t.event}): ${t.cost_usd:.4f} | "
                f"ctx={_fmt_tok(t.input_total)} | hit={t.cache_hit_rate * 100:.0f}%"
            )
            buckets.append((f"T{t.turn}", t.cost_usd, t.is_cache_break, t.delta_input >= 6000, tip))
    else:
        stride = (len(turns) + max_bars - 1) // max_bars
        for start in range(0, len(turns), stride):
            chunk = turns[start : start + stride]
            sum_cost = sum(x.cost_usd for x in chunk)
            has_brk = any(x.is_cache_break for x in chunk)
            has_heavy = any(x.delta_input >= 6000 for x in chunk)
            lbl = f"T{chunk[0].turn}"
            tip = (
                f"T{chunk[0].turn}–T{chunk[-1].turn} ({len(chunk)} turns): "
                f"${sum_cost:.4f} | max_ctx={_fmt_tok(max(x.input_total for x in chunk))}"
            )
            buckets.append((lbl, sum_cost, has_brk, has_heavy, tip))

    max_c = max(0.002, max(b[1] for b in buckets)) * 1.15
    n = len(buckets)
    bw = max(3.0, (pw / max(1, n)) * 0.72)

    parts: list[str] = []
    for i in range(4):
        val = max_c * i / 3.0
        y = pad_t + ph - (val / max_c) * ph
        parts.append(f'<line x1="{pad_l}" y1="{y:.1f}" x2="{w - pad_r}" y2="{y:.1f}" stroke="var(--grid)" stroke-width="1"/>')
        parts.append(
            f'<text x="{pad_l - 8}" y="{y + 4:.1f}" text-anchor="end" fill="var(--muted)" font-size="10" font-family="ui-monospace,monospace">${val:.3f}</text>'
        )

    step = max(1, round(n / 8))
    for i, (lbl, cost, is_brk, is_heavy, tip_raw) in enumerate(buckets):
        cx = pad_l + ((i + 0.5) / n) * pw
        bh = max(2.0, (cost / max_c) * ph)
        y = pad_t + ph - bh
        color = "var(--bad)" if is_brk else ("var(--warn)" if is_heavy else "var(--accent)")
        tip = html.escape(tip_raw)
        parts.append(
            f'<rect x="{cx - bw / 2:.1f}" y="{y:.1f}" width="{bw:.1f}" height="{bh:.1f}" rx="2" fill="{color}"><title>{tip}</title></rect>'
        )
        if i == 0 or i == n - 1 or (i + 1) % step == 0:
            parts.append(
                f'<text x="{cx:.1f}" y="{h - 8}" text-anchor="middle" fill="var(--muted)" font-size="10" font-family="ui-monospace,monospace">{html.escape(lbl)}</text>'
            )

    return f'<svg viewBox="0 0 {w} {h}" role="img" aria-label="Per-turn cost chart">{"".join(parts)}</svg>'


def render_html_report(reports: list[SessionReport], title: str = "tokxray — Coding Agent Token Economics X-Ray") -> str:
    """Render one or more analyzed sessions into a standalone strict-CSP offline HTML file."""
    e = html.escape
    total_cost = sum(r.total_cost_usd for r in reports)
    total_save = sum(r.estimated_savings_usd for r in reports)
    total_breaks = sum(r.cache_break_count for r in reports)
    total_in = sum(r.total_billed_input for r in reports)
    total_cr = sum(r.total_cache_read for r in reports)
    avg_hit = (total_cr / total_in * 100.0) if total_in > 0 else 0.0

    summary_rows: list[str] = []
    session_blocks: list[str] = []
    for r in reports:
        badge_cls = "good" if r.cache_break_count == 0 and r.avg_cache_hit_rate >= 0.8 else ("bad" if r.cache_break_count > 0 else "warn")
        summary_rows.append(
            "<tr>"
            f"<td><a href='#s-{e(r.session_id)}'><code>{e(r.session_id)}</code></a></td>"
            f"<td>{e(r.model)}</td>"
            f"<td class='num'>{r.turn_count}</td>"
            f"<td class='num'>{r.amplification_ratio:.1f}×</td>"
            f"<td class='num'>{r.avg_cache_hit_rate * 100:.1f}%</td>"
            f"<td class='num'><span class='tag {badge_cls}'>{r.cache_break_count}</span></td>"
            f"<td class='num'><b>${r.total_cost_usd:.3f}</b></td>"
            f"<td class='num'>${r.estimated_savings_usd:.3f}</td>"
            "</tr>"
        )

        amp_rows: list[str] = []
        for f in r.top_amplifiers:
            tcls = "bad" if f.is_cache_break else ("warn" if f.delta_input >= 6000 else "good")
            tlabel = "Cache Break" if f.is_cache_break else ("Heavy Dump" if f.delta_input >= 6000 else "Normal")
            amp_rows.append(
                "<tr>"
                f"<td class='num'>T{f.turn}</td>"
                f"<td><code>{e(f.event)}</code> <span class='tag {tcls}'>{tlabel}</span></td>"
                f"<td class='num'>+{_fmt_tok(f.delta_input)}</td>"
                f"<td class='num'>{f.remaining_turns}</td>"
                f"<td class='num'><b>{_fmt_tok(f.amplified_tokens)}</b></td>"
                f"<td class='num'>${f.cost_usd:.4f}</td>"
                "</tr>"
            )
        rec_items = "".join(f"<li>{e(rec)}</li>" for rec in r.recommendations)
        session_blocks.append(
            f"<section class='card' id='s-{e(r.session_id)}'>"
            f"<h2><span>{e(r.session_id)} · <small style='color:var(--muted)'>{e(r.model)} ({e(r.rate_name)})</small></span>"
            f"<span class='num'>${r.total_cost_usd:.3f}</span></h2>"
            f"<p class='meta'>Turns: <b>{r.turn_count}</b> · Billed Input: <b>{_fmt_tok(r.total_billed_input)}</b> · "
            f"O(N²) Amplification: <b>{r.amplification_ratio:.1f}×</b> · Cache Hit: <b>{r.avg_cache_hit_rate * 100:.1f}%</b> · "
            f"Cache Breaks: <b>{r.cache_break_count}</b> · Reasoning Cost: <b>${r.cost_reasoning_usd:.3f}</b></p>"
            f"<div class='svg-box'>{_render_turns_svg(r)}</div>"
            "<h3>Top Cost-Amplifying Turns</h3>"
            "<table><thead><tr><th>Turn</th><th>Event</th><th>Delta</th><th>Re-sent</th><th>Amplified</th><th>Turn Cost</th></tr></thead>"
            f"<tbody>{''.join(amp_rows) or '<tr><td colspan=6>Single-turn session</td></tr>'}</tbody></table>"
            f"<h3>Diagnostics</h3><ul>{rec_items}</ul>"
            "</section>"
        )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:; connect-src 'none';">
<title>{e(title)}</title>
<style>
  :root {{
    --bg: #f8fafc; --fg: #0f172a; --muted: #475569; --card: #ffffff; --border: #e2e8f0;
    --accent: #2563eb; --good: #16a34a; --good-soft: rgba(22,163,74,.12);
    --warn: #d97706; --warn-soft: rgba(217,119,6,.13); --bad: #dc2626; --bad-soft: rgba(220,38,38,.12);
    --grid: #e2e8f0;
  }}
  @media (prefers-color-scheme: dark) {{
    :root {{
      --bg: #0b1120; --fg: #e2e8f0; --muted: #94a3b8; --card: #111a2e; --border: #1e293b;
      --accent: #60a5fa; --good: #4ade80; --good-soft: rgba(74,222,128,.14);
      --warn: #fbbf24; --warn-soft: rgba(251,191,36,.15); --bad: #f87171; --bad-soft: rgba(248,113,113,.16);
      --grid: #1e293b;
    }}
  }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; font-family: system-ui, -apple-system, sans-serif; background: var(--bg); color: var(--fg); line-height: 1.55; }}
  a {{ color: var(--accent); text-decoration: none; }}
  .wrap {{ max-width: 1060px; margin: 0 auto; padding: 24px 18px 56px; }}
  h1 {{ margin: 0 0 6px; font-size: 1.6rem; }}
  .sub {{ margin: 0 0 18px; color: var(--muted); font-size: 0.92rem; }}
  .kpis {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 12px; margin-bottom: 18px; }}
  .kpi {{ background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 14px 16px; }}
  .kpi .lbl {{ font-size: 0.8rem; color: var(--muted); }}
  .kpi .val {{ font-size: 1.5rem; font-weight: 800; font-variant-numeric: tabular-nums; }}
  .card {{ background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 16px 18px; margin-bottom: 16px; }}
  .card h2 {{ margin: 0 0 8px; font-size: 1.1rem; display: flex; justify-content: space-between; align-items: baseline; gap: 10px; flex-wrap: wrap; }}
  .card h3 {{ margin: 14px 0 6px; font-size: 0.92rem; color: var(--muted); }}
  .meta {{ margin: 0 0 12px; font-size: 0.86rem; color: var(--muted); }}
  .svg-box {{ width: 100%; overflow-x: auto; }}
  svg {{ display: block; width: 100%; height: auto; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 0.85rem; }}
  th, td {{ text-align: left; padding: 7px 9px; border-bottom: 1px solid var(--border); }}
  th {{ font-size: 0.76rem; color: var(--muted); text-transform: uppercase; }}
  .num {{ font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-variant-numeric: tabular-nums; }}
  .tag {{ display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 0.74rem; font-weight: 700; }}
  .tag.good {{ background: var(--good-soft); color: var(--good); }}
  .tag.warn {{ background: var(--warn-soft); color: var(--warn); }}
  .tag.bad {{ background: var(--bad-soft); color: var(--bad); }}
  footer {{ margin-top: 24px; font-size: 0.8rem; color: var(--muted); }}
</style>
</head>
<body>
<div class="wrap">
  <h1>{e(title)}</h1>
  <p class="sub">Generated offline by <code>tokxray v{e(__version__)}</code> · Strict CSP (<code>connect-src 'none'</code>) · Zero prompt content stored.</p>

  <section class="kpis">
    <div class="kpi"><div class="lbl">Sessions Analyzed</div><div class="val">{len(reports)}</div></div>
    <div class="kpi"><div class="lbl">Total Estimated Spend</div><div class="val">${total_cost:.3f}</div></div>
    <div class="kpi"><div class="lbl">Avg Prompt Cache Hit</div><div class="val">{avg_hit:.1f}%</div></div>
    <div class="kpi"><div class="lbl">Cache Breaks / Est. Savings</div><div class="val">{total_breaks} / ${total_save:.3f}</div></div>
  </section>

  <section class="card">
    <h2>Portfolio Session Summary</h2>
    <div style="overflow-x:auto;">
      <table>
        <thead><tr><th>Session</th><th>Model</th><th>Turns</th><th>O(N²) Amp</th><th>Cache Hit</th><th>Breaks</th><th>Cost</th><th>Est. Save</th></tr></thead>
        <tbody>{"".join(summary_rows)}</tbody>
      </table>
    </div>
  </section>

  {"".join(session_blocks)}

  <footer>tokxray v{e(__version__)} (MIT) · 100% local · Zero external requests</footer>
</div>
</body>
</html>
"""
