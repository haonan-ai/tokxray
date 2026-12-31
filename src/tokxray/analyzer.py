"""Core O(N^2) token economics analysis, cache-break detection, and savings diagnostics."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from tokxray.parser import ParsedSession
from tokxray.pricing import RATE_CATALOG, ModelRate, resolve_rate


@dataclass(frozen=True)
class TurnFinding:
    turn: int
    event: str
    input_total: int
    cache_read: int
    cache_write: int
    uncached_input: int
    output_tokens: int
    reasoning_tokens: int
    delta_input: int
    cache_hit_rate: float
    is_cache_break: bool
    remaining_turns: int
    amplified_tokens: int
    cost_usd: float


@dataclass(frozen=True)
class SessionReport:
    session_id: str
    source_label: str
    model: str
    rate_name: str
    turn_count: int
    total_billed_input: int
    unique_input_est: int
    amplification_ratio: float
    total_cache_read: int
    total_cache_write: int
    total_uncached_input: int
    total_output_tokens: int
    total_reasoning_tokens: int
    avg_cache_hit_rate: float
    cache_break_count: int
    cache_break_turns: list[int]
    cost_cache_read_usd: float
    cost_cache_write_usd: float
    cost_uncached_input_usd: float
    cost_visible_output_usd: float
    cost_reasoning_usd: float
    total_cost_usd: float
    cache_break_penalty_usd: float
    estimated_savings_usd: float
    top_amplifiers: list[TurnFinding]
    turns: list[TurnFinding]
    recommendations: list[str]
    gate_passed: bool
    gate_failures: list[str]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def analyze_session(
    session: ParsedSession,
    *,
    rate: ModelRate | None = None,
    preset: str | None = None,
    in_price: float | None = None,
    cache_price: float | None = None,
    cache_write_price: float | None = None,
    out_price: float | None = None,
    budget_usd: float | None = None,
    min_cache_hit: float | None = None,
) -> SessionReport:
    """Run full forensic O(N^2) + cache-break + reasoning analysis on one session."""
    eff_rate = rate or resolve_rate(
        session.model,
        preset=preset,
        in_price=in_price,
        cache_price=cache_price,
        cache_write_price=cache_write_price,
        out_price=out_price,
    )
    n = len(session.turns)
    findings: list[TurnFinding] = []

    cost_cache_read = 0.0
    cost_cache_write = 0.0
    cost_uncached = 0.0
    cost_vis_out = 0.0
    cost_reason = 0.0
    break_penalty = 0.0
    break_turns: list[int] = []

    tot_in = 0
    tot_cr = 0
    tot_cw = 0
    tot_un = 0
    tot_out = 0
    tot_reas = 0

    for idx, t in enumerate(session.turns):
        hit = (t.cache_read / t.input_total) if t.input_total > 0 else 0.0
        # Detect mid-session prefix cache invalidation (turn > 1 with >4k context and <35% hit)
        is_break = (idx > 0) and (t.input_total >= 4000) and (hit < 0.35)
        if is_break:
            break_turns.append(t.turn)
            avoidable_tokens = t.input_total * 0.85
            break_penalty += (avoidable_tokens / 1e6) * max(0.0, eff_rate.input_per_m - eff_rate.cache_read_per_m)

        c_cr = (t.cache_read / 1e6) * eff_rate.cache_read_per_m
        c_cw = (t.cache_write / 1e6) * eff_rate.cache_write_per_m
        c_un = (t.uncached_input / 1e6) * eff_rate.input_per_m
        c_vo = (t.output_tokens / 1e6) * eff_rate.output_per_m
        c_re = (t.reasoning_tokens / 1e6) * eff_rate.output_per_m
        t_cost = c_cr + c_cw + c_un + c_vo + c_re

        cost_cache_read += c_cr
        cost_cache_write += c_cw
        cost_uncached += c_un
        cost_vis_out += c_vo
        cost_reason += c_re

        tot_in += t.input_total
        tot_cr += t.cache_read
        tot_cw += t.cache_write
        tot_un += t.uncached_input
        tot_out += t.output_tokens
        tot_reas += t.reasoning_tokens

        rem = max(0, n - t.turn)
        amp_tok = t.delta_input * (rem + 1)
        findings.append(
            TurnFinding(
                turn=t.turn,
                event=t.event,
                input_total=t.input_total,
                cache_read=t.cache_read,
                cache_write=t.cache_write,
                uncached_input=t.uncached_input,
                output_tokens=t.output_tokens,
                reasoning_tokens=t.reasoning_tokens,
                delta_input=t.delta_input,
                cache_hit_rate=round(hit, 4),
                is_cache_break=is_break,
                remaining_turns=rem,
                amplified_tokens=amp_tok,
                cost_usd=round(t_cost, 6),
            )
        )

    total_cost = cost_cache_read + cost_cache_write + cost_uncached + cost_vis_out + cost_reason
    unique_est = findings[-1].input_total if findings else 0
    amp_ratio = (tot_in / unique_est) if unique_est > 0 else 0.0
    avg_hit = (tot_cr / tot_in) if tot_in > 0 else 0.0

    # Rank mid-session turns (turn > 1) by quadratic amplified token footprint
    top_amp = sorted([f for f in findings if f.turn > 1], key=lambda f: f.amplified_tokens, reverse=True)[:5]
    top2_trim_save = sum(((f.amplified_tokens * 0.75) / 1e6) * eff_rate.cache_read_per_m for f in top_amp[:2])
    est_savings = min(total_cost * 0.85, break_penalty + top2_trim_save)

    recs: list[str] = []
    if break_turns:
        t_list = ", ".join(f"T{x}" for x in break_turns[:6])
        recs.append(
            f"Eliminate {len(break_turns)} prompt-cache break(s) ({t_list}) to save ~${break_penalty:.3f} "
            "(avoid dynamic timestamps in system prompts, keep MCP tool schemas static, stay inside 5m TTL)."
        )
    if top_amp and top_amp[0].delta_input >= 6000:
        b = top_amp[0]
        recs.append(
            f"Truncate/summarize huge tool dump at T{b.turn} ({b.event}): +{b.delta_input:,} tokens got re-billed "
            f"{b.remaining_turns} more turns ({b.amplified_tokens:,} amplified tokens)."
        )
    if total_cost > 0 and (cost_reason / total_cost) >= 0.35:
        recs.append(
            f"Hidden reasoning tokens consumed ${cost_reason:.3f} ({cost_reason / total_cost * 100:.0f}% of total bill); "
            "cap thinking effort on routine edits/lookups."
        )
    if not recs:
        recs.append(
            f"Healthy session: {avg_hit * 100:.1f}% cache hit rate with 0 mid-session prefix breaks."
        )

    gate_failures: list[str] = []
    if budget_usd is not None and total_cost > budget_usd:
        gate_failures.append(f"total_cost ${total_cost:.3f} exceeds --budget ${budget_usd:.3f}")
    if min_cache_hit is not None and n >= 2 and (avg_hit * 100.0) < min_cache_hit:
        gate_failures.append(f"avg_cache_hit {avg_hit * 100:.1f}% below --min-cache-hit {min_cache_hit:.1f}%")

    return SessionReport(
        session_id=session.session_id,
        source_label=session.source_label,
        model=session.model,
        rate_name=eff_rate.name,
        turn_count=n,
        total_billed_input=tot_in,
        unique_input_est=unique_est,
        amplification_ratio=round(amp_ratio, 2),
        total_cache_read=tot_cr,
        total_cache_write=tot_cw,
        total_uncached_input=tot_un,
        total_output_tokens=tot_out,
        total_reasoning_tokens=tot_reas,
        avg_cache_hit_rate=round(avg_hit, 4),
        cache_break_count=len(break_turns),
        cache_break_turns=break_turns,
        cost_cache_read_usd=round(cost_cache_read, 5),
        cost_cache_write_usd=round(cost_cache_write, 5),
        cost_uncached_input_usd=round(cost_uncached, 5),
        cost_visible_output_usd=round(cost_vis_out, 5),
        cost_reasoning_usd=round(cost_reason, 5),
        total_cost_usd=round(total_cost, 5),
        cache_break_penalty_usd=round(break_penalty, 5),
        estimated_savings_usd=round(est_savings, 5),
        top_amplifiers=top_amp,
        turns=findings,
        recommendations=recs,
        gate_passed=not gate_failures,
        gate_failures=gate_failures,
    )


def simulate_economics(
    *,
    turns: int = 30,
    system_tokens: int = 12000,
    delta_tokens: int = 3500,
    cache_hit_pct: float = 88.0,
    cache_breaks: int = 2,
    visible_output: int = 650,
    reasoning_mult: float = 2.5,
    compress_pct: float = 70.0,
    rate: ModelRate | None = None,
) -> dict[str, Any]:
    """Analytical O(N^2) agent economics simulation comparing baseline vs optimized run."""
    r = rate or resolve_rate(preset="sonnet")
    n = max(1, turns)
    hit = max(0.0, min(1.0, cache_hit_pct / 100.0))
    comp = max(0.0, min(0.95, compress_pct / 100.0))

    def _run(delta: float, brks: int, h: float) -> dict[str, Any]:
        bset: set[int] = set()
        if brks > 0 and n > 2:
            for k in range(1, brks + 1):
                bset.add(max(2, min(n, round(k * n / (brks + 1)))))
        ctx = float(system_tokens)
        tot_in = 0.0
        c_cr = c_un = c_vis = c_reas = 0.0
        for t in range(1, n + 1):
            is_brk = (t == 1) or (t in bset)
            if is_brk:
                cached = 0.0
                uncached = ctx
            else:
                prev = max(0.0, ctx - (delta + visible_output))
                cached = prev * h
                uncached = max(0.0, ctx - cached)
            c_cr += (cached / 1e6) * r.cache_read_per_m
            c_un += (uncached / 1e6) * r.input_per_m
            c_vis += (visible_output / 1e6) * r.output_per_m
            c_reas += ((visible_output * reasoning_mult) / 1e6) * r.output_per_m
            tot_in += ctx
            ctx += delta + visible_output
        uniq = system_tokens + (n - 1) * (delta + visible_output)
        total = c_cr + c_un + c_vis + c_reas
        return {
            "total_cost_usd": round(total, 4),
            "cost_cache_read_usd": round(c_cr, 4),
            "cost_uncached_usd": round(c_un, 4),
            "cost_visible_output_usd": round(c_vis, 4),
            "cost_reasoning_usd": round(c_reas, 4),
            "total_billed_input": round(tot_in),
            "unique_tokens": round(uniq),
            "amplification_ratio": round(tot_in / max(1.0, uniq), 2),
            "break_turns": sorted(bset),
        }

    cur = _run(float(delta_tokens), max(0, cache_breaks), hit)
    opt = _run(float(delta_tokens) * (1.0 - comp), 0, max(hit, 0.94))
    save_usd = max(0.0, cur["total_cost_usd"] - opt["total_cost_usd"])
    save_pct = (save_usd / cur["total_cost_usd"] * 100.0) if cur["total_cost_usd"] > 0 else 0.0
    return {
        "rate": asdict(r),
        "params": {
            "turns": n,
            "system_tokens": system_tokens,
            "delta_tokens": delta_tokens,
            "cache_hit_pct": cache_hit_pct,
            "cache_breaks": cache_breaks,
            "visible_output": visible_output,
            "reasoning_mult": reasoning_mult,
            "compress_pct": compress_pct,
        },
        "current": cur,
        "optimized": opt,
        "savings_usd": round(save_usd, 4),
        "savings_pct": round(save_pct, 1),
        "monthly_current_usd": round(cur["total_cost_usd"] * 220, 2),
        "monthly_optimized_usd": round(opt["total_cost_usd"] * 220, 2),
    }


def whatif_matrix(session: ParsedSession) -> list[dict[str, Any]]:
    """Replay a recorded session across every pricing tier preset + cache-fixed counterfactual."""
    rows: list[dict[str, Any]] = []
    for key, rate in RATE_CATALOG.items():
        rep = analyze_session(session, rate=rate)
        fixed_cost = max(0.0, rep.total_cost_usd - rep.cache_break_penalty_usd)
        rows.append(
            {
                "preset": key,
                "note": rate.note,
                "total_cost_usd": round(rep.total_cost_usd, 4),
                "cache_fixed_cost_usd": round(fixed_cost, 4),
                "cache_break_penalty_usd": round(rep.cache_break_penalty_usd, 4),
                "reasoning_cost_usd": round(rep.cost_reasoning_usd, 4),
                "monthly_220x_usd": round(rep.total_cost_usd * 220, 2),
            }
        )
    rows.sort(key=lambda x: x["total_cost_usd"])
    return rows


def compare_sessions(rep_a: SessionReport, rep_b: SessionReport) -> dict[str, Any]:
    """Compute structured A/B delta between two analyzed coding-agent sessions."""
    cost_delta = rep_b.total_cost_usd - rep_a.total_cost_usd
    cost_pct = (cost_delta / rep_a.total_cost_usd * 100.0) if rep_a.total_cost_usd > 0 else 0.0
    hit_delta_pp = (rep_b.avg_cache_hit_rate - rep_a.avg_cache_hit_rate) * 100.0
    amp_delta = rep_b.amplification_ratio - rep_a.amplification_ratio
    break_delta = rep_b.cache_break_count - rep_a.cache_break_count
    verdict = "CHEAPER" if cost_delta < -0.001 else ("MORE_EXPENSIVE" if cost_delta > 0.001 else "UNCHANGED")
    return {
        "baseline": {
            "session_id": rep_a.session_id,
            "model": rep_a.model,
            "turns": rep_a.turn_count,
            "cost_usd": round(rep_a.total_cost_usd, 4),
            "cache_hit_pct": round(rep_a.avg_cache_hit_rate * 100.0, 1),
            "amplification_ratio": rep_a.amplification_ratio,
            "cache_breaks": rep_a.cache_break_count,
        },
        "candidate": {
            "session_id": rep_b.session_id,
            "model": rep_b.model,
            "turns": rep_b.turn_count,
            "cost_usd": round(rep_b.total_cost_usd, 4),
            "cache_hit_pct": round(rep_b.avg_cache_hit_rate * 100.0, 1),
            "amplification_ratio": rep_b.amplification_ratio,
            "cache_breaks": rep_b.cache_break_count,
        },
        "delta": {
            "cost_usd": round(cost_delta, 4),
            "cost_pct": round(cost_pct, 1),
            "cache_hit_pp": round(hit_delta_pp, 1),
            "amplification_ratio": round(amp_delta, 2),
            "cache_breaks": break_delta,
            "verdict": verdict,
        },
    }
