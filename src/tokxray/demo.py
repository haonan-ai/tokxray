"""Deterministic synthetic JSONL session generator for `tokxray demo`."""

from __future__ import annotations

import json
from pathlib import Path


def _write_jsonl(path: Path, rows: list[dict[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")


def generate_demo_sessions(out_dir: Path) -> list[Path]:
    """Create 3 realistic synthetic coding-agent JSONL logs showcasing common cost traps."""
    out_dir.mkdir(parents=True, exist_ok=True)
    files: list[Path] = []

    # 1. Runaway debug session: huge pytest dump on T4 + 2 cache TTL breaks (T12, T21)
    runaway: list[dict[str, object]] = []
    ctx = 12000
    for t in range(1, 31):
        delta = 2300
        ev = "tool:read_file"
        if t == 4:
            delta = 14800
            ev = "tool:pytest_raw_dump"
        elif t == 9:
            delta = 9400
            ev = "tool:webpack_error_log"
        if t > 1:
            ctx += delta + 600
        is_break = t in (1, 12, 21)
        cr = 0 if is_break else round((ctx - delta) * 0.90)
        runaway.append(
            {
                "model": "claude-sonnet-4",
                "event": "cache_ttl_expired" if (is_break and t > 1) else ev,
                "usage": {
                    "input_tokens": max(0, ctx - cr),
                    "cache_read_input_tokens": cr,
                    "output_tokens": 620,
                    "reasoning_tokens": 1650,
                },
            }
        )
    p1 = out_dir / "session-runaway-debug.jsonl"
    _write_jsonl(p1, runaway)
    files.append(p1)

    # 2. Cache thrash session (OpenAI schema): dynamic prompt breaks cache every 5 turns
    thrash: list[dict[str, object]] = []
    ctx = 10000
    for t in range(1, 21):
        delta = 1900
        if t > 1:
            ctx += delta + 500
        is_break = (t == 1) or (t % 5 == 0)
        cached = 0 if is_break else round((ctx - delta) * 0.88)
        thrash.append(
            {
                "model": "gpt-4.1-codex",
                "event": "dynamic_sys_prompt" if (is_break and t > 1) else "tool:edit_file",
                "usage": {
                    "prompt_tokens": ctx,
                    "prompt_tokens_details": {"cached_tokens": cached},
                    "completion_tokens": 1400,
                    "completion_tokens_details": {"reasoning_tokens": 900},
                },
            }
        )
    p2 = out_dir / "session-cache-thrash.jsonl"
    _write_jsonl(p2, thrash)
    files.append(p2)

    # 3. Healthy clean feature session: 95% cache hit, compact outputs
    clean: list[dict[str, object]] = []
    ctx = 9000
    for t in range(1, 19):
        delta = 1100
        if t > 1:
            ctx += delta + 450
        cr = 0 if t == 1 else round((ctx - delta) * 0.95)
        clean.append(
            {
                "model": "deepseek-reasoner",
                "event": "tool:targeted_grep" if t % 2 else "tool:edit_file",
                "usage": {
                    "input_tokens": max(0, ctx - cr),
                    "cache_read_input_tokens": cr,
                    "output_tokens": 460,
                    "reasoning_tokens": 420,
                },
            }
        )
    p3 = out_dir / "session-clean-feature.jsonl"
    _write_jsonl(p3, clean)
    files.append(p3)
    return files
