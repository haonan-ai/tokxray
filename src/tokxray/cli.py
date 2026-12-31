"""Command-line interface for tokxray."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from tokxray import __version__
from tokxray.analyzer import SessionReport, analyze_session, simulate_economics
from tokxray.demo import generate_demo_sessions
from tokxray.html_report import render_html_report
from tokxray.parser import discover_jsonl_files, parse_jsonl_file
from tokxray.pricing import RATE_CATALOG, resolve_rate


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


def _add_pricing_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--preset", choices=sorted(RATE_CATALOG.keys()), help="Pricing tier preset override.")
    parser.add_argument("--in-price", type=float, default=None, help="Override input USD per 1M tokens.")
    parser.add_argument("--cache-price", type=float, default=None, help="Override cache-read USD per 1M tokens.")
    parser.add_argument("--cache-write-price", type=float, default=None, help="Override cache-write USD per 1M tokens.")
    parser.add_argument("--out-price", type=float, default=None, help="Override output/reasoning USD per 1M tokens.")


def _run_analysis(files: list[Path], args: argparse.Namespace) -> int:
    if not files:
        print("No .jsonl session logs found. Pass a file/dir or run `tokxray demo`.", file=sys.stderr)
        return 1
    reports: list[SessionReport] = []
    for f in files:
        sess = parse_jsonl_file(f, show_paths=getattr(args, "show_paths", False))
        if not sess.turns:
            continue
        reports.append(
            analyze_session(
                sess,
                preset=args.preset,
                in_price=args.in_price,
                cache_price=args.cache_price,
                cache_write_price=args.cache_write_price,
                out_price=args.out_price,
                budget_usd=getattr(args, "budget", None),
                min_cache_hit=getattr(args, "min_cache_hit", None),
            )
        )
    if not reports:
        print("Parsed 0 valid turns from target log(s).", file=sys.stderr)
        return 1

    html_out = getattr(args, "html", None)
    if html_out:
        out_path = Path(html_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(render_html_report(reports), encoding="utf-8")

    if getattr(args, "json", False):
        print(json.dumps({"version": __version__, "sessions": [r.to_dict() for r in reports]}, ensure_ascii=False, indent=2))
    elif getattr(args, "markdown", False):
        _print_reports_markdown(reports)
    else:
        _print_reports_text(reports)
        if html_out:
            print(f"\nWrote offline HTML X-Ray report: {html_out}")

    return 0 if all(r.gate_passed for r in reports) else 2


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
    p_xray.add_argument("--budget", type=float, default=None, help="Fail with exit 2 if any session exceeds USD budget.")
    p_xray.add_argument("--min-cache-hit", type=float, default=None, help="Fail with exit 2 if cache hit %% is below threshold.")
    p_xray.add_argument("--html", type=str, default=None, help="Write standalone strict-CSP offline HTML X-Ray report.")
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
        targets = [Path(p).expanduser() for p in args.paths]
        files = discover_jsonl_files(targets, limit=args.limit)
        return _run_analysis(files, args)

    parser.print_help()
    return 0
