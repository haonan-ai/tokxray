"""Editable reference LLM API pricing catalog (USD per 1M tokens).

Rates are public reference defaults and can always be overridden via CLI flags
(`--in-price`, `--cache-price`, `--cache-write-price`, `--out-price`).
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ModelRate:
    name: str
    input_per_m: float
    cache_read_per_m: float
    cache_write_per_m: float
    output_per_m: float
    note: str = ""


RATE_CATALOG: dict[str, ModelRate] = {
    "sonnet": ModelRate(
        name="sonnet",
        input_per_m=3.00,
        cache_read_per_m=0.30,
        cache_write_per_m=3.75,
        output_per_m=15.00,
        note="Mid-tier coding reference (Claude Sonnet class)",
    ),
    "opus": ModelRate(
        name="opus",
        input_per_m=15.00,
        cache_read_per_m=1.50,
        cache_write_per_m=18.75,
        output_per_m=75.00,
        note="Flagship reasoning reference (Claude Opus class)",
    ),
    "haiku": ModelRate(
        name="haiku",
        input_per_m=0.80,
        cache_read_per_m=0.08,
        cache_write_per_m=1.00,
        output_per_m=4.00,
        note="Fast/lightweight reference (Claude Haiku class)",
    ),
    "gpt-mid": ModelRate(
        name="gpt-mid",
        input_per_m=2.00,
        cache_read_per_m=0.50,
        cache_write_per_m=2.00,
        output_per_m=8.00,
        note="Mid-tier OpenAI coding reference (GPT-4.1 / Codex class)",
    ),
    "gpt-mini": ModelRate(
        name="gpt-mini",
        input_per_m=0.40,
        cache_read_per_m=0.10,
        cache_write_per_m=0.40,
        output_per_m=1.60,
        note="Budget OpenAI reference (Mini class)",
    ),
    "gemini-pro": ModelRate(
        name="gemini-pro",
        input_per_m=1.25,
        cache_read_per_m=0.31,
        cache_write_per_m=1.25,
        output_per_m=10.00,
        note="Long-context Gemini Pro reference",
    ),
    "gemini-flash": ModelRate(
        name="gemini-flash",
        input_per_m=0.30,
        cache_read_per_m=0.075,
        cache_write_per_m=0.30,
        output_per_m=2.50,
        note="High-speed Gemini Flash reference",
    ),
    "deepseek": ModelRate(
        name="deepseek",
        input_per_m=0.28,
        cache_read_per_m=0.028,
        cache_write_per_m=0.28,
        output_per_m=0.42,
        note="High-cache-discount reference (DeepSeek class)",
    ),
}

DEFAULT_RATE = RATE_CATALOG["sonnet"]


def resolve_rate(
    model_name: str | None = None,
    *,
    preset: str | None = None,
    in_price: float | None = None,
    cache_price: float | None = None,
    cache_write_price: float | None = None,
    out_price: float | None = None,
) -> ModelRate:
    """Resolve a pricing profile by explicit preset, model name heuristic, or custom overrides."""
    base = DEFAULT_RATE
    if preset and preset.lower() in RATE_CATALOG:
        base = RATE_CATALOG[preset.lower()]
    elif model_name:
        m = model_name.lower()
        if "opus" in m:
            base = RATE_CATALOG["opus"]
        elif "haiku" in m:
            base = RATE_CATALOG["haiku"]
        elif "sonnet" in m or "claude" in m:
            base = RATE_CATALOG["sonnet"]
        elif "deepseek" in m:
            base = RATE_CATALOG["deepseek"]
        elif "gemini" in m and "flash" in m:
            base = RATE_CATALOG["gemini-flash"]
        elif "gemini" in m:
            base = RATE_CATALOG["gemini-pro"]
        elif "mini" in m or "nano" in m:
            base = RATE_CATALOG["gpt-mini"]
        elif "gpt" in m or "o3" in m or "o4" in m or "codex" in m:
            base = RATE_CATALOG["gpt-mid"]

    return ModelRate(
        name=preset or model_name or base.name,
        input_per_m=base.input_per_m if in_price is None else max(0.0, in_price),
        cache_read_per_m=base.cache_read_per_m if cache_price is None else max(0.0, cache_price),
        cache_write_per_m=base.cache_write_per_m if cache_write_price is None else max(0.0, cache_write_price),
        output_per_m=base.output_per_m if out_price is None else max(0.0, out_price),
        note=base.note,
    )
