"""Command-line interface for tokxray."""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import sys
from pathlib import Path

from tokxray import __version__
from tokxray.analyzer import SessionReport, analyze_session, compare_sessions, simulate_economics, whatif_matrix
from tokxray.demo import generate_demo_sessions
from tokxray.html_report import render_html_report
from tokxray.mcp_audit import McpAuditReport, audit_mcp_targets, audit_mcp_tools, build_demo_mcp_tools
from tokxray.parser import discover_jsonl_files, parse_jsonl_file, parse_jsonl_lines
from tokxray.pricing import RATE_CATALOG, resolve_rate
from tokxray.webui import serve_ui


def _print_reports_text(reports: list[SessionReport]) -> None:
    tot_cost = sum(r.total_cost_usd for r in reports)
    tot_save = sum(r.estimated_savings_usd for r in reports)
    tot_brk = sum(r.cache_break_count for r in reports)
    print(f"=== tokxray v{__version__} · {len(reports)} session(s) · total=${tot_cost:.3f} · breaks={tot_brk} · est_save=${tot_save:.3f} ===")
    for r in reports:
        status = "PASS" if r.gate_passed else "FAIL"
        print(
            f"\n[{status}] {r.session_id}  model={r.model} ({r.rate_name})  turns={r.turn_count}  "
            f"cost=${r.total_cost_usd:.3f}  amp={r.amplification_ratio:.1f}x  "
            f"cache_hit={r.avg_cache_hit_rate * 100:.1f}%  breaks={r.cache_break_count}"
        )
        print(
            f"  breakdown: cache_read=${r.cost_cache_read_usd:.3f}  uncached=${r.cost_uncached_input_usd:.3f}  "
            f"visible_out=${r.cost_visible_output_usd:.3f}  reasoning=${r.cost_reasoning_usd:.3f}"
        )
        if r.top_amplifiers:
            top = r.top_amplifiers[0]
            print(
                f"  #1 amplifier: T{top.turn} ({top.event}) +{top.delta_input:,} tok x "
                f"{top.remaining_turns + 1} turns = {top.amplified_tokens:,} tok"
            )
        for rec in r.recommendations:
            print(f"  -> {rec}")
        for gf in r.gate_failures:
            print(f"  !! GATE: {gf}")


def _print_reports_markdown(reports: list[SessionReport]) -> None:
    print("| Session | Model | Turns | O(N²) Amp | Cache Hit | Breaks | Cost | Est. Savings |")
    print("| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: |")
    for r in reports:
        print(
            f"| `{r.session_id}` | `{r.model}` | {r.turn_count} | {r.amplification_ratio:.1f}× | "
            f"{r.avg_cache_hit_rate * 100:.1f}% | {r.cache_break_count} | ${r.total_cost_usd:.3f} | ${r.estimated_savings_usd:.3f} |"
        )


def _render_reports_csv(reports: list[SessionReport]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(
        [
            "session_id",
            "model",
            "turn",
            "event",
            "input_total",
            "cache_read",
            "cache_write",
            "uncached_input",
            "output_tokens",
            "reasoning_tokens",
            "delta_input",
            "cache_hit_pct",
            "is_cache_break",
            "amplified_tokens",
            "cost_usd",
        ]
    )
    for rep in reports:
        for t in rep.turns:
            writer.writerow(
                [
                    rep.session_id,
                    rep.model,
                    t.turn,
                    t.event,
                    t.input_total,
                    t.cache_read,
                    t.cache_write,
                    t.uncached_input,
                    t.output_tokens,
                    t.reasoning_tokens,
                    t.delta_input,
                    f"{t.cache_hit_rate * 100:.2f}",
                    "1" if t.is_cache_break else "0",
                    t.amplified_tokens,
                    f"{t.cost_usd:.6f}",
                ]
            )
    return buf.getvalue()


def _render_reports_github_summary(reports: list[SessionReport]) -> str:
    passed = all(r.gate_passed for r in reports)
    tot_cost = sum(r.total_cost_usd for r in reports)
    tot_save = sum(r.estimated_savings_usd for r in reports)
    tot_brk = sum(r.cache_break_count for r in reports)
    badge = "PASS" if passed else "FAIL"
    lines = [
        f"## tokxray v{__version__} Token Economics Report — **{badge}**",
        "",
        f"- **Sessions**: `{len(reports)}` · **Total Cost**: `${tot_cost:.3f}` · **Cache Breaks**: `{tot_brk}` · **Est. Savings**: `${tot_save:.3f}`",
        "",
        "| Session | Model | Turns | O(N²) Amp | Cache Hit | Breaks | Cost | Gate |",
        "| :--- | :--- | ---: | ---: | ---: | ---: | ---: | :---: |",
    ]
    for r in reports:
        g = "PASS" if r.gate_passed else "FAIL"
        lines.append(
            f"| `{r.session_id}` | `{r.model}` | {r.turn_count} | {r.amplification_ratio:.1f}× | "
            f"{r.avg_cache_hit_rate * 100:.1f}% | {r.cache_break_count} | `${r.total_cost_usd:.3f}` | `{g}` |"
        )
    failures = [f"- `{r.session_id}`: {gf}" for r in reports for gf in r.gate_failures]
    if failures:
        lines.extend(["", "### Budget / Cache Gate Failures", *failures])
    return "\n".join(lines) + "\n"


def _render_mcp_github_summary(rep: McpAuditReport) -> str:
    badge = "PASS" if rep.gate_passed else "FAIL"
    lines = [
        f"## tokxray mcp v{__version__} Context Tax Audit — **{badge}**",
        "",
        (
            f"- **Idle Tax**: `{rep.total_tokens:,}` tok (`{rep.window_pct:.1f}%` of `{rep.context_window // 1000}k`) · "
            f"**Tools**: `{rep.total_tools}` · **Est. Monthly**: `${rep.monthly_cost_usd:.2f}` · "
            f"**Lazy/CLI Savings**: `~${rep.monthly_savings_usd:.2f}/mo`"
        ),
        "",
    ]
    if rep.mode == "schema" and rep.tools:
        lines.extend(["| # | Tool | Est. Tokens | Share | Params | Status |", "| ---: | :--- | ---: | ---: | ---: | :--- |"])
        for idx, t in enumerate(rep.tools[:10], 1):
            lines.append(f"| {idx} | `{t.name}` | {t.tokens:,} | {t.share_pct:.1f}% | {t.param_count} | `{t.severity}` |")
    elif rep.servers:
        lines.extend(["| Server | Profile | Est. Tools | Est. Tokens | Basis | Source |", "| :--- | :--- | ---: | ---: | :--- | :--- |"])
        for s in rep.servers[:12]:
            lines.append(f"| `{s.name}` | {s.profile} | {s.tool_count} | {s.tokens:,} | `{s.basis}` | `{s.source}` |")
    if rep.gate_failures:
        lines.extend(["", "### MCP Gate Failures", *(f"- {gf}" for gf in rep.gate_failures)])
    return "\n".join(lines) + "\n"


def _emit_github_summary(md: str, target: str) -> None:
    if target == "AUTO":
        env_path = os.environ.get("GITHUB_STEP_SUMMARY", "").strip()
        if env_path:
            out = Path(env_path)
            out.parent.mkdir(parents=True, exist_ok=True)
            with out.open("a", encoding="utf-8") as fh:
                fh.write("\n" + md)
            return
        print(md, end="")
        return
    out = Path(target)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(md, encoding="utf-8")


def _add_pricing_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--preset", choices=sorted(RATE_CATALOG.keys()), help="Pricing tier preset override.")
    parser.add_argument("--in-price", type=float, default=None, help="Override input USD per 1M tokens.")
    parser.add_argument("--cache-price", type=float, default=None, help="Override cache-read USD per 1M tokens.")
    parser.add_argument("--cache-write-price", type=float, default=None, help="Override cache-write USD per 1M tokens.")
    parser.add_argument("--out-price", type=float, default=None, help="Override output/reasoning USD per 1M tokens.")


def _print_daily_rollup(reports_with_day: list[tuple[str, SessionReport]]) -> None:
    by_day: dict[str, list[SessionReport]] = {}
    for day, rep in reports_with_day:
        by_day.setdefault(day, []).append(rep)
    print(f"=== tokxray v{__version__} · Daily Rollup ({len(by_day)} day(s)) ===")
    max_cost = max((sum(r.total_cost_usd for r in rs) for rs in by_day.values()), default=0.01) or 0.01
    for day in sorted(by_day.keys(), reverse=True):
        rs = by_day[day]
        cost = sum(r.total_cost_usd for r in rs)
        brks = sum(r.cache_break_count for r in rs)
        tin = sum(r.total_billed_input for r in rs)
        tcr = sum(r.total_cache_read for r in rs)
        hit = (tcr / tin * 100.0) if tin > 0 else 0.0
        bar = "#" * max(1, round((cost / max_cost) * 20))
        print(f"  {day}  sessions={len(rs):2d}  cost=${cost:7.3f}  hit={hit:5.1f}%  breaks={brks:2d}  |{bar}")


def _run_analysis(files: list[Path], args: argparse.Namespace) -> int:
    from datetime import datetime, timezone

    if not files:
        print("No .jsonl session logs found. Pass a file/dir or run `tokxray demo`.", file=sys.stderr)
        return 1
    reports: list[SessionReport] = []
    reports_with_day: list[tuple[str, SessionReport]] = []
    for f in files:
        sess = parse_jsonl_file(f, show_paths=getattr(args, "show_paths", False))
        if not sess.turns:
            continue
        rep = analyze_session(
            sess,
            preset=args.preset,
            in_price=args.in_price,
            cache_price=args.cache_price,
            cache_write_price=args.cache_write_price,
            out_price=args.out_price,
            budget_usd=getattr(args, "budget", None),
            min_cache_hit=getattr(args, "min_cache_hit", None),
        )
        reports.append(rep)
        day = datetime.fromtimestamp(f.stat().st_mtime, tz=timezone.utc).strftime("%Y-%m-%d")
        reports_with_day.append((day, rep))
    if not reports:
        print("Parsed 0 valid turns from target log(s).", file=sys.stderr)
        return 1

    sort_by = getattr(args, "sort", "recent") or "recent"
    if sort_by == "cost":
        reports.sort(key=lambda r: r.total_cost_usd, reverse=True)
    elif sort_by == "breaks":
        reports.sort(key=lambda r: (r.cache_break_count, r.cache_break_penalty_usd), reverse=True)
    elif sort_by == "amp":
        reports.sort(key=lambda r: r.amplification_ratio, reverse=True)

    html_out = getattr(args, "html", None)
    if html_out:
        out_path = Path(html_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(render_html_report(reports), encoding="utf-8")

    csv_out = getattr(args, "csv", None)
    if csv_out and csv_out != "-":
        cpath = Path(csv_out)
        cpath.parent.mkdir(parents=True, exist_ok=True)
        cpath.write_text(_render_reports_csv(reports), encoding="utf-8")

    gh_sum = getattr(args, "github_summary", None)
    if gh_sum is not None:
        _emit_github_summary(_render_reports_github_summary(reports), gh_sum)

    if csv_out == "-":
        print(_render_reports_csv(reports), end="")
    elif getattr(args, "json", False):
        print(json.dumps({"version": __version__, "sessions": [r.to_dict() for r in reports]}, ensure_ascii=False, indent=2))
    elif getattr(args, "markdown", False):
        _print_reports_markdown(reports)
    elif getattr(args, "daily", False):
        _print_daily_rollup(reports_with_day)
    elif gh_sum is None or gh_sum != "AUTO" or os.environ.get("GITHUB_STEP_SUMMARY", "").strip():
        _print_reports_text(reports)
        if html_out:
            print(f"\nWrote offline HTML X-Ray report: {html_out}")
        if csv_out:
            print(f"Wrote per-turn CSV telemetry: {csv_out}")

    return 0 if all(r.gate_passed for r in reports) else 2


def _print_mcp_report_text(rep: McpAuditReport) -> None:
    status = "PASS" if rep.gate_passed else "FAIL"
    print(
        f"=== tokxray mcp v{__version__} [{status}] ({rep.mode}) · rate={rep.rate_name} · "
        f"servers={rep.total_servers} · tools={rep.total_tools} · idle_tax={rep.total_tokens:,} tok "
        f"({rep.window_pct:.1f}% of {rep.context_window // 1000}k) ==="
    )
    print(
        f"  economics: {rep.turns} turns ({rep.cache_breaks} breaks) -> {rep.session_tokens_billed:,} billed tok "
        f"(${rep.session_cost_usd:.3f}/session | ${rep.monthly_cost_usd:.2f}/mo @ {rep.monthly_sessions}x | "
        f"lazy/CLI saves ~${rep.monthly_savings_usd:.2f}/mo)"
    )
    if rep.mode == "schema" and rep.tools:
        print("\n  Top tool schemas:")
        for idx, t in enumerate(rep.tools[:12], 1):
            print(
                f"    {idx:2d}. {t.name:<46s} {t.tokens:6,d} tok ({t.share_pct:5.1f}%)  "
                f"params={t.param_count:2d}  [{t.severity}]"
            )
    elif rep.servers:
        print("\n  Discovered MCP servers (secrets/env redacted):")
        for s in rep.servers:
            print(
                f"    - {s.name:<24s} ~{s.tokens:6,d} tok ({s.tool_count:2d} tools, {s.basis:<11s})  "
                f"[{s.profile}]  src={s.source}"
            )
    for rec in rep.recommendations:
        print(f"  -> {rec}")
    for gf in rep.gate_failures:
        print(f"  !! GATE: {gf}")


def _print_mcp_report_markdown(rep: McpAuditReport) -> None:
    if rep.mode == "schema":
        print("| # | Tool | Est. Tokens | Share | Params | Status |")
        print("| ---: | :--- | ---: | ---: | ---: | :--- |")
        for idx, t in enumerate(rep.tools[:15], 1):
            print(f"| {idx} | `{t.name}` | {t.tokens:,} | {t.share_pct:.1f}% | {t.param_count} | `{t.severity}` |")
    else:
        print("| Server | Profile | Est. Tools | Est. Tokens | Basis | Source |")
        print("| :--- | :--- | ---: | ---: | :--- | :--- |")
        for s in rep.servers:
            print(f"| `{s.name}` | {s.profile} | {s.tool_count} | {s.tokens:,} | `{s.basis}` | `{s.source}` |")
    print(
        f"\n**Summary**: `{rep.total_tokens:,}` idle tokens ({rep.window_pct:.1f}% of {rep.context_window // 1000}k) · "
        f"`${rep.session_cost_usd:.3f}`/session · `${rep.monthly_cost_usd:.2f}`/mo · "
        f"lazy/CLI saves `~${rep.monthly_savings_usd:.2f}`/mo."
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tokxray",
        description="Zero-dependency Coding Agent Token Economics & JSONL Forensic X-Ray.",
    )
    parser.add_argument("--version", action="version", version=f"tokxray {__version__}")
    sub = parser.add_subparsers(dest="cmd")

    p_xray = sub.add_parser("xray", help="Analyze one or more JSONL session files or directories.")
    p_xray.add_argument("paths", nargs="*", help="JSONL files or directories (auto-discovers local logs if omitted).")
    p_xray.add_argument("--limit", type=int, default=30, help="Max sessions to analyze (default: 30).")
    p_xray.add_argument("--since", type=float, default=None, help="Only include logs modified within the last N days.")
    p_xray.add_argument("--sort", choices=("recent", "cost", "breaks", "amp"), default="recent", help="Sort order for session results.")
    p_xray.add_argument("--daily", action="store_true", help="Print a daily spend & cache-hit ASCII rollup table.")
    p_xray.add_argument("--budget", type=float, default=None, help="Fail with exit 2 if any session exceeds USD budget.")
    p_xray.add_argument("--min-cache-hit", type=float, default=None, help="Fail with exit 2 if cache hit %% is below threshold.")
    p_xray.add_argument("--html", type=str, default=None, help="Write standalone strict-CSP offline HTML X-Ray report.")
    p_xray.add_argument("--csv", type=str, default=None, help="Export per-turn numeric telemetry to CSV file (or '-' for stdout).")
    p_xray.add_argument("--github-summary", nargs="?", const="AUTO", default=None, help="Write GitHub Actions Step Summary Markdown (appends to $GITHUB_STEP_SUMMARY if set, or prints/writes path).")
    p_xray.add_argument("--json", action="store_true", help="Emit structured JSON.")
    p_xray.add_argument("--markdown", action="store_true", help="Emit Markdown summary table.")
    p_xray.add_argument("--show-paths", action="store_true", help="Include raw local file paths (redacted by default).")
    _add_pricing_args(p_xray)

    p_demo = sub.add_parser("demo", help="Generate realistic synthetic sessions and run an instant X-Ray.")
    p_demo.add_argument("--out-dir", type=str, default="./tokxray-demo", help="Directory for synthetic JSONL logs.")
    p_demo.add_argument("--html", type=str, default=None, help="Write standalone offline HTML X-Ray report.")
    p_demo.add_argument("--json", action="store_true", help="Emit structured JSON.")
    p_demo.add_argument("--markdown", action="store_true", help="Emit Markdown summary table.")
    _add_pricing_args(p_demo)

    p_sim = sub.add_parser("sim", help="Simulate multi-turn O(N^2) context growth, cache breaks & reasoning inflation.")
    p_sim.add_argument("--turns", type=int, default=30, help="Total conversation turns N (default: 30).")
    p_sim.add_argument("--sys-tokens", type=int, default=12000, help="Base system prompt + tool schema tokens C0.")
    p_sim.add_argument("--delta", type=int, default=3500, help="Average new tool/file tokens added per turn.")
    p_sim.add_argument("--cache-hit", type=float, default=88.0, help="Steady-state prompt cache hit %% (default: 88).")
    p_sim.add_argument("--cache-breaks", type=int, default=2, help="Number of mid-session cache invalidations (default: 2).")
    p_sim.add_argument("--visible-out", type=int, default=650, help="Visible assistant output tokens per turn.")
    p_sim.add_argument("--reasoning-mult", type=float, default=2.5, help="Hidden reasoning tokens multiplier vs visible output.")
    p_sim.add_argument("--compress", type=float, default=70.0, help="Tool-output compression %% for optimized baseline.")
    p_sim.add_argument("--json", action="store_true", help="Emit structured JSON.")
    _add_pricing_args(p_sim)

    sub.add_parser("prices", help="List built-in reference pricing presets.")

    p_whatif = sub.add_parser("whatif", help="Replay one session across all provider pricing tiers + cache-fixed counterfactual.")
    p_whatif.add_argument("path", help="Path to a .jsonl session file.")
    p_whatif.add_argument("--json", action="store_true", help="Emit structured JSON.")
    p_whatif.add_argument("--markdown", action="store_true", help="Emit Markdown table.")

    p_cmp = sub.add_parser("compare", help="Compare two JSONL sessions side-by-side (A/B cost, cache hit & O(N^2) delta).")
    p_cmp.add_argument("baseline", help="Baseline session .jsonl path (A).")
    p_cmp.add_argument("candidate", help="Candidate session .jsonl path (B).")
    p_cmp.add_argument("--json", action="store_true", help="Emit structured JSON.")
    p_cmp.add_argument("--markdown", action="store_true", help="Emit Markdown diff table.")
    _add_pricing_args(p_cmp)

    p_ui = sub.add_parser("ui", help="Launch loopback-only (127.0.0.1) strict-CSP interactive local dashboard.")
    p_ui.add_argument("paths", nargs="*", help="JSONL files or directories (or use --demo).")
    p_ui.add_argument("--demo", action="store_true", help="Load built-in synthetic demo sessions into a temp folder.")
    p_ui.add_argument("--port", type=int, default=8765, help="Loopback port on 127.0.0.1 (default: 8765).")
    p_ui.add_argument("--limit", type=int, default=20, help="Max sessions to load (default: 20).")
    p_ui.add_argument("--no-open", action="store_true", help="Do not auto-open browser tab.")
    _add_pricing_args(p_ui)

    p_mcp = sub.add_parser("mcp", help="Audit MCP tool-schema context tax (tools.json or local MCP client configs).")
    p_mcp.add_argument("paths", nargs="*", help="Path(s) to tools.json, MCP config JSON/TOML, or '-' for stdin (auto-discovers local configs if omitted).")
    p_mcp.add_argument("--demo", action="store_true", help="Audit a built-in realistic bloated tools.json demo.")
    p_mcp.add_argument("--window", type=int, default=200_000, help="Context window tokens (default: 200000).")
    p_mcp.add_argument("--turns", type=int, default=30, help="Average turns per session N (default: 30).")
    p_mcp.add_argument("--cache-breaks", type=int, default=2, help="Prompt-cache invalidations per session (default: 2).")
    p_mcp.add_argument("--sessions", type=int, default=220, help="Monthly sessions for bill projection (default: 220).")
    p_mcp.add_argument("--max-tokens", type=int, default=None, help="CI gate: exit 2 if idle MCP schema tokens exceed limit.")
    p_mcp.add_argument("--json", action="store_true", help="Emit structured JSON.")
    p_mcp.add_argument("--markdown", action="store_true", help="Emit Markdown table.")
    p_mcp.add_argument("--github-summary", nargs="?", const="AUTO", default=None, help="Write GitHub Actions Step Summary Markdown (appends to $GITHUB_STEP_SUMMARY if set, or prints/writes path).")
    p_mcp.add_argument("--show-paths", action="store_true", help="Include raw local config paths.")
    _add_pricing_args(p_mcp)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.cmd == "prices":
        print(f"{'Preset':14s} {'Input $/M':>10s} {'Cache $/M':>10s} {'Write $/M':>10s} {'Output $/M':>10s}  Note")
        for r in RATE_CATALOG.values():
            print(
                f"{r.name:14s} {r.input_per_m:10.3f} {r.cache_read_per_m:10.3f} "
                f"{r.cache_write_per_m:10.3f} {r.output_per_m:10.3f}  {r.note}"
            )
        return 0

    if args.cmd == "sim":
        rate = resolve_rate(
            preset=args.preset or "sonnet",
            in_price=args.in_price,
            cache_price=args.cache_price,
            cache_write_price=args.cache_write_price,
            out_price=args.out_price,
        )
        res = simulate_economics(
            turns=args.turns,
            system_tokens=args.sys_tokens,
            delta_tokens=args.delta,
            cache_hit_pct=args.cache_hit,
            cache_breaks=args.cache_breaks,
            visible_output=args.visible_out,
            reasoning_mult=args.reasoning_mult,
            compress_pct=args.compress,
            rate=rate,
        )
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            c, o = res["current"], res["optimized"]
            print(f"=== tokxray sim ({rate.name}: ${rate.input_per_m}/M in, ${rate.cache_read_per_m}/M cache, ${rate.output_per_m}/M out) ===")
            print(
                f"Current   : ${c['total_cost_usd']:.3f}/session  |  O(N^2) amp={c['amplification_ratio']:.1f}x  |  "
                f"monthly(220x)=${res['monthly_current_usd']:.0f}"
            )
            print(
                f"Optimized : ${o['total_cost_usd']:.3f}/session  |  O(N^2) amp={o['amplification_ratio']:.1f}x  |  "
                f"monthly(220x)=${res['monthly_optimized_usd']:.0f}"
            )
            print(f"Savings   : ${res['savings_usd']:.3f}/session (-{res['savings_pct']:.1f}%)")
        return 0

    if args.cmd == "demo":
        files = generate_demo_sessions(Path(args.out_dir))
        return _run_analysis(files, args)

    if args.cmd == "xray":
        if args.paths == ["-"]:
            from datetime import datetime, timezone

            sess = parse_jsonl_lines(sys.stdin.read().splitlines(), session_id="stdin", source_label="stdin")
            if not sess.turns:
                print("Parsed 0 valid turns from stdin.", file=sys.stderr)
                return 1
            rep = analyze_session(
                sess,
                preset=args.preset,
                in_price=args.in_price,
                cache_price=args.cache_price,
                cache_write_price=args.cache_write_price,
                out_price=args.out_price,
                budget_usd=getattr(args, "budget", None),
                min_cache_hit=getattr(args, "min_cache_hit", None),
            )
            html_out = getattr(args, "html", None)
            if html_out:
                out_path = Path(html_out)
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_text(render_html_report([rep]), encoding="utf-8")
            csv_out = getattr(args, "csv", None)
            if csv_out and csv_out != "-":
                cpath = Path(csv_out)
                cpath.parent.mkdir(parents=True, exist_ok=True)
                cpath.write_text(_render_reports_csv([rep]), encoding="utf-8")
            gh_sum = getattr(args, "github_summary", None)
            if gh_sum is not None:
                _emit_github_summary(_render_reports_github_summary([rep]), gh_sum)
            if csv_out == "-":
                print(_render_reports_csv([rep]), end="")
            elif getattr(args, "json", False):
                print(json.dumps({"version": __version__, "sessions": [rep.to_dict()]}, ensure_ascii=False, indent=2))
            elif getattr(args, "markdown", False):
                _print_reports_markdown([rep])
            elif getattr(args, "daily", False):
                today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
                _print_daily_rollup([(today, rep)])
            elif gh_sum is None or gh_sum != "AUTO" or os.environ.get("GITHUB_STEP_SUMMARY", "").strip():
                _print_reports_text([rep])
            return 0 if rep.gate_passed else 2
        targets = [Path(p).expanduser() for p in args.paths]
        files = discover_jsonl_files(targets, limit=args.limit, since_days=args.since)
        return _run_analysis(files, args)

    if args.cmd == "whatif":
        sess = parse_jsonl_file(Path(args.path).expanduser())
        if not sess.turns:
            print("Parsed 0 valid turns from file.", file=sys.stderr)
            return 1
        rows = whatif_matrix(sess)
        if args.json:
            print(json.dumps({"session_id": sess.session_id, "turns": len(sess.turns), "deduped_chunks": sess.deduped_chunks, "matrix": rows}, ensure_ascii=False, indent=2))
        elif args.markdown:
            print("| Pricing Tier | Actual Session Cost | If Cache Fixed | Cache-Break Penalty | Reasoning Cost | Est. Monthly (220×) |")
            print("| :--- | ---: | ---: | ---: | ---: | ---: |")
            for r in rows:
                print(
                    f"| `{r['preset']}` | ${r['total_cost_usd']:.3f} | ${r['cache_fixed_cost_usd']:.3f} | "
                    f"${r['cache_break_penalty_usd']:.3f} | ${r['reasoning_cost_usd']:.3f} | ${r['monthly_220x_usd']:.0f} |"
                )
        else:
            print(f"=== tokxray whatif · {sess.session_id} ({len(sess.turns)} turns, deduped={sess.deduped_chunks}) ===")
            print(f"{'Tier':14s} {'Actual':>10s} {'CacheFixed':>11s} {'BreakPen':>10s} {'Reasoning':>10s} {'Monthly(220x)':>14s}")
            for r in rows:
                print(
                    f"{r['preset']:14s} ${r['total_cost_usd']:9.3f} ${r['cache_fixed_cost_usd']:10.3f} "
                    f"${r['cache_break_penalty_usd']:9.3f} ${r['reasoning_cost_usd']:9.3f} ${r['monthly_220x_usd']:13.0f}"
                )
        return 0

    if args.cmd == "compare":
        sa = parse_jsonl_file(Path(args.baseline).expanduser())
        sb = parse_jsonl_file(Path(args.candidate).expanduser())
        if not sa.turns or not sb.turns:
            print("Both sessions must contain at least 1 valid turn.", file=sys.stderr)
            return 1
        ra = analyze_session(sa, preset=args.preset, in_price=args.in_price, cache_price=args.cache_price, cache_write_price=args.cache_write_price, out_price=args.out_price)
        rb = analyze_session(sb, preset=args.preset, in_price=args.in_price, cache_price=args.cache_price, cache_write_price=args.cache_write_price, out_price=args.out_price)
        diff = compare_sessions(ra, rb)
        if args.json:
            print(json.dumps(diff, ensure_ascii=False, indent=2))
        elif args.markdown:
            b, c, d = diff["baseline"], diff["candidate"], diff["delta"]
            print("| Metric | Baseline (A) | Candidate (B) | Delta |")
            print("| :--- | ---: | ---: | ---: |")
            print(f"| Session Cost | ${b['cost_usd']:.3f} | ${c['cost_usd']:.3f} | {d['cost_usd']:+.3f} ({d['cost_pct']:+.1f}%) |")
            print(f"| Avg Cache Hit | {b['cache_hit_pct']:.1f}% | {c['cache_hit_pct']:.1f}% | {d['cache_hit_pp']:+.1f} pp |")
            print(f"| O(N²) Amplification | {b['amplification_ratio']:.1f}× | {c['amplification_ratio']:.1f}× | {d['amplification_ratio']:+.2f}× |")
            print(f"| Cache Breaks | {b['cache_breaks']} | {c['cache_breaks']} | {d['cache_breaks']:+d} |")
        else:
            b, c, d = diff["baseline"], diff["candidate"], diff["delta"]
            print(f"=== tokxray compare [{d['verdict']}] ===")
            print(f"  Baseline  (A): {b['session_id']}  turns={b['turns']}  cost=${b['cost_usd']:.3f}  hit={b['cache_hit_pct']:.1f}%  breaks={b['cache_breaks']}")
            print(f"  Candidate (B): {c['session_id']}  turns={c['turns']}  cost=${c['cost_usd']:.3f}  hit={c['cache_hit_pct']:.1f}%  breaks={c['cache_breaks']}")
            print(f"  Delta (B - A): {d['cost_usd']:+.3f} ({d['cost_pct']:+.1f}%) | cache_hit {d['cache_hit_pp']:+.1f} pp | breaks {d['cache_breaks']:+d}")
        return 0

    if args.cmd == "ui":
        import tempfile

        if args.demo:
            tmp_ctx = tempfile.TemporaryDirectory(prefix="tokxray-ui-demo-")
            files = generate_demo_sessions(Path(tmp_ctx.name))
        else:
            tmp_ctx = None
            targets = [Path(p).expanduser() for p in args.paths]
            files = discover_jsonl_files(targets, limit=args.limit)
        try:
            pairs = []
            for f in files:
                sess = parse_jsonl_file(f)
                if not sess.turns:
                    continue
                rep = analyze_session(
                    sess,
                    preset=args.preset,
                    in_price=args.in_price,
                    cache_price=args.cache_price,
                    cache_write_price=args.cache_write_price,
                    out_price=args.out_price,
                )
                pairs.append((sess, rep))
            if not pairs:
                print("No valid JSONL sessions found. Try `tokxray ui --demo`.", file=sys.stderr)
                return 1
            mcp_rep = (
                audit_mcp_tools(build_demo_mcp_tools(), preset=args.preset)
                if args.demo
                else audit_mcp_targets([], preset=args.preset)
            )
            serve_ui(pairs, mcp_report=mcp_rep, port=args.port, open_browser=not args.no_open)
            return 0
        finally:
            if tmp_ctx is not None:
                tmp_ctx.cleanup()

    if args.cmd == "mcp":
        if args.demo:
            rep = audit_mcp_tools(
                build_demo_mcp_tools(),
                preset=args.preset,
                in_price=args.in_price,
                cache_price=args.cache_price,
                cache_write_price=args.cache_write_price,
                out_price=args.out_price,
                context_window=args.window,
                turns=args.turns,
                cache_breaks=args.cache_breaks,
                monthly_sessions=args.sessions,
                max_tokens=args.max_tokens,
            )
        elif args.paths == ["-"]:
            try:
                raw_payload = json.loads(sys.stdin.read())
            except Exception as exc:
                print(f"Failed to parse JSON from stdin: {exc}", file=sys.stderr)
                return 1
            from tokxray.mcp_audit import _extract_tools_list

            tlist = _extract_tools_list(raw_payload)
            if not tlist:
                print("Stdin JSON did not contain a valid MCP/OpenAI/Anthropic tools list.", file=sys.stderr)
                return 1
            rep = audit_mcp_tools(
                tlist,
                preset=args.preset,
                in_price=args.in_price,
                cache_price=args.cache_price,
                cache_write_price=args.cache_write_price,
                out_price=args.out_price,
                context_window=args.window,
                turns=args.turns,
                cache_breaks=args.cache_breaks,
                monthly_sessions=args.sessions,
                max_tokens=args.max_tokens,
            )
        else:
            targets = [Path(p).expanduser() for p in args.paths]
            rep = audit_mcp_targets(
                targets,
                show_paths=getattr(args, "show_paths", False),
                preset=args.preset,
                in_price=args.in_price,
                cache_price=args.cache_price,
                cache_write_price=args.cache_write_price,
                out_price=args.out_price,
                context_window=args.window,
                turns=args.turns,
                cache_breaks=args.cache_breaks,
                monthly_sessions=args.sessions,
                max_tokens=args.max_tokens,
            )
        gh_sum = getattr(args, "github_summary", None)
        if gh_sum is not None:
            _emit_github_summary(_render_mcp_github_summary(rep), gh_sum)
        if args.json:
            print(json.dumps({"version": __version__, "mcp": rep.to_dict()}, ensure_ascii=False, indent=2))
        elif args.markdown:
            _print_mcp_report_markdown(rep)
        elif gh_sum is None or gh_sum != "AUTO" or os.environ.get("GITHUB_STEP_SUMMARY", "").strip():
            _print_mcp_report_text(rep)
        return 0 if rep.gate_passed else 2

    parser.print_help()
    return 0
