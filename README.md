# tokxray

Zero-dependency, local-first **Coding Agent Token Economics & JSONL Forensic X-Ray**.

Why does the same 30-turn coding task cost **$0.35** in one session and **$3.00+** in another?
In multi-turn coding agents (Claude Code, Codex, OpenAI/Anthropic APIs, Gemini CLI), every turn re-sends conversation history:

$$\text{Total Input} \approx N \cdot C_0 + \frac{N(N-1)}{2} \cdot \Delta$$

- **Quadratic $O(N^2)$ Tool-Dump Amplification**: One uncompacted 14k-token `pytest` or build dump on Turn 4 gets re-billed 26 more times (~398k amplified tokens).
- **10× Prompt-Cache Break Cliffs**: A single dynamic timestamp in a system prompt, a changed MCP tool list, or a 5-minute TTL pause forces full uncached re-billing of the entire prefix.
- **Hidden Reasoning Inflation**: Internal thinking tokens bill at expensive output rates (4×–6× input).

`tokxray` scans your local `.jsonl` session logs (or runs an analytical simulation) with **zero dependencies, zero network telemetry, and zero prompt leakage** — pinpointing the exact turns that blew up your bill.

> Prefer zero-install in the browser? Try the interactive strict-CSP companion (**0 bytes uploaded**):  
> **https://haonan-ai.github.io/spare-tokens/agent-econ.html**

## QuickStart

```bash
# 1. Try instant synthetic demo + strict-CSP offline HTML X-Ray report
uvx tokxray demo --out-dir ./tokxray-demo --html xray.html

# 2. X-Ray your own local Claude Code / Codex CLI / Cline / Roo Code / Gemini CLI logs (or pipe via stdin)
uvx tokxray xray                                           # auto-discovers Claude Code, Codex, Cline/Roo Code & Gemini CLI
uvx tokxray xray ./session.jsonl --html xray.html
uvx tokxray xray ~/.claude/projects --since 7 --sort cost --limit 20 --markdown
uvx tokxray xray ~/.claude/projects --since 14 --daily
tail -n 200 ./session.jsonl | uvx tokxray xray -

# 3. Analytical O(N^2) economics simulation
uvx tokxray sim --turns 30 --delta 3500 --cache-breaks 2 --reasoning-mult 2.5

# 4. Replay ONE real session across all provider tiers + cache-fixed counterfactual
uvx tokxray whatif ./session.jsonl --markdown

# 5. Side-by-side A/B comparison of two sessions (before vs after optimization)
uvx tokxray compare ./before.jsonl ./after.jsonl --markdown

# 6. Launch loopback-only (127.0.0.1) strict-CSP local Web UI
uvx tokxray ui --demo
uvx tokxray ui ./logs

# 7. CI / cost regression gate (exits 2 if budget exceeded or cache hit drops)
uvx tokxray xray ./logs --budget 2.00 --min-cache-hit 80
```

## Local Stress Benchmark

Measured on a standard Ubuntu 24.04 x86_64 workstation (Python 3.12, pure stdlib, zero external dependencies) against a **15,000-line / 2.84 MB** streaming JSONL trace (**10,000 unique turns + 5,000 duplicate streaming chunks**, 40 cache breaks):

| Stage | Time | Output / Memory |
| :--- | ---: | :--- |
| Parse + `message.id` stream dedup | **58.1 ms** | 10,000 turns (5,000 chunks deduped) |
| $O(N^2)$ + Cache-Break Analysis | **14.2 ms** | 40 breaks + Top-5 amplifiers |
| 8-Tier `whatif` Matrix | **118.8 ms** | 8 provider presets + cache-fixed counterfactual |
| Strict-CSP Offline HTML Report | **~5 ms** | Compact ~25 KB (auto-bucketed `<= 160` SVG bars), **46.7 MB** peak RSS |

Or install cleanly with `pip`:

```bash
pip install tokxray
```

## Privacy & Security Guarantee

- **Zero prompt content stored or printed**: `tokxray` extracts only numeric token counters (`input_tokens`, `cache_read_input_tokens`, `cache_creation_input_tokens`, `output_tokens`, `reasoning_tokens`), model names, and short sanitized event tags (`[a-zA-Z0-9_.:/-]`).
- **Paths redacted by default**: Output reports anonymize local directory paths (`<redacted>/file.jsonl`) unless `--show-paths` is explicitly set.
- **Strict-CSP offline HTML**: Generated HTML reports ship with `Content-Security-Policy: default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:; connect-src 'none';` — zero external CDNs, zero telemetry.

## Supported Log Schemas

1. **Anthropic / Claude Code JSONL** (`usage` or `message.usage`: `input_tokens`, `cache_read_input_tokens`, `cache_creation_input_tokens`, `output_tokens`, `reasoning_tokens`).
2. **OpenAI / Codex JSONL** (`prompt_tokens`, `prompt_tokens_details.cached_tokens`, `completion_tokens`, `completion_tokens_details.reasoning_tokens`).
3. **Gemini JSONL** (`usageMetadata`: `promptTokenCount`, `cachedContentTokenCount`, `candidatesTokenCount`, `thoughtsTokenCount`).
4. **Plain conversation JSONL fallback** (`{"role": "...", "content": "..."}`) with CJK-aware lightweight token estimation.

## Pricing Presets & Custom Overrides

Run `tokxray prices` to list built-in reference rate tiers (`sonnet`, `opus`, `haiku`, `gpt-mid`, `gpt-mini`, `gemini-pro`, `gemini-flash`, `deepseek`), or pass exact contract rates with `--in-price`, `--cache-price`, `--cache-write-price`, and `--out-price`.

## License

MIT © `haonan-ai`
