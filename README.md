# tokxray

Zero-dependency, local-first **Coding Agent Token Economics & JSONL Forensic X-Ray**.

Why does the same 30-turn coding task cost **$0.35** in one session and **$3.00+** in another?
In multi-turn coding agents (Claude Code, Codex, OpenAI/Anthropic APIs, Gemini CLI), every turn re-sends conversation history:

$$\text{Total Input} \approx N \cdot C_0 + \frac{N(N-1)}{2} \cdot \Delta$$

- **Quadratic $O(N^2)$ Tool-Dump Amplification**: One uncompacted 14k-token `pytest` or build dump on Turn 4 gets re-billed 26 more times (~398k amplified tokens).
- **10× Prompt-Cache Break Cliffs**: A single dynamic timestamp in a system prompt, a changed MCP tool list, or a 5-minute TTL pause forces full uncached re-billing of the entire prefix.
- **Hidden Reasoning Inflation**: Internal thinking tokens bill at expensive output rates (4×–6× input).

`tokxray` scans your local `.jsonl` session logs (or runs an analytical simulation) with **zero dependencies, zero network telemetry, and zero prompt leakage** — pinpointing the exact turns that blew up your bill.

> Prefer zero-install in the browser? Try our interactive strict-CSP companions (**0 bytes uploaded**):  
> - **Agent Bill & JSONL X-Ray**: https://haonan-ai.github.io/spare-tokens/agent-econ.html  
> - **MCP Tool-Schema Context Tax Calculator**: https://haonan-ai.github.io/spare-tokens/mcp-budget.html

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

# 6. Audit MCP tool-schema context tax (auto-discovers ~/.claude.json, ~/.cursor/mcp.json, ~/.codex/config.toml, .mcp.json or exact tools.json)
uvx tokxray mcp                                            # read-only local MCP config audit (secrets redacted)
uvx tokxray mcp --demo --markdown                          # instant bloated tools.json demo
uvx tokxray mcp ./tools.json --max-tokens 15000            # exact tools.json weighing + CI gate (exit 2 if over)

# 7. Launch loopback-only (127.0.0.1) strict-CSP local Web UI
uvx tokxray ui --demo
uvx tokxray ui ./logs

# 8. CI / cost regression gate & CSV / GitHub Step Summary export (exits 2 if budget exceeded or cache hit drops)
uvx tokxray xray ./logs --budget 2.00 --min-cache-hit 80 --github-summary
uvx tokxray xray ./logs --csv turns.csv
uvx tokxray mcp ./tools.json --max-tokens 15000 --github-summary
```

## Custom MCP estimates

If you know the size of an internal server, add its estimates to `~/.config/tokxray/mcp-profiles.json`:

```json
{
  "team": {"tools": 3, "tokens": 600},
  "team-github": {"tools": 5, "tokens": 910}
}
```

`tokxray mcp` matches these keys against server names only, ignoring case. The longest substring wins, so
`team-github-prod` uses 5 tools and 910 tokens instead of the built-in GitHub estimate. The report marks
these estimates as `user_override`. They count toward `--max-tokens` but never replace measurements from a
`tools.json` schema.

Use positive integers for both counts. Missing or malformed files and invalid entries are ignored.
Unmatched servers keep their built-in estimates or the default of 8 tools and 3,500 tokens.

## Local Stress Benchmark

Measured on a standard Ubuntu 24.04 x86_64 workstation (Python 3.12, pure stdlib, zero external dependencies) against a **15,000-line / 2.84 MB** streaming JSONL trace (**10,000 unique turns + 5,000 duplicate streaming chunks**, 40 cache breaks):

| Stage | Time | Output / Memory |
| :--- | ---: | :--- |
| Parse + `message.id` stream dedup | **58.1 ms** | 10,000 turns (5,000 chunks deduped) |
| $O(N^2)$ + Cache-Break Analysis | **14.2 ms** | 40 breaks + Top-5 amplifiers |
| 8-Tier `whatif` Matrix | **118.8 ms** | 8 provider presets + cache-fixed counterfactual |
| Strict-CSP Offline HTML Report | **~5 ms** | Compact ~25 KB (auto-bucketed `<= 160` SVG bars), **46.7 MB** peak RSS |
| 4-Format Mixed Suite (`Claude` + `Codex` + `Cline` + `Gemini`, 6,000 raw records -> 3,500 deduped turns) | **95.1 ms** | End-to-end CLI `--json` across all 4 formats (`xray -` stdin 2,500 lines: **58.0 ms**) |
| Full `v0.8.0` Export Pipeline (15,000 lines -> JSON + 10,001-row `--csv` + 31.9 KB HTML + `--github-summary`) | **157.4 ms** | Single-process CLI end-to-end (`1.06 MB` CSV + strict-CSP HTML + CI summary) |
| `tokxray mcp` with 50 Custom Overrides (`~/.config/tokxray/mcp-profiles.json`, 12 servers + `--github-summary`) | **42.1 ms** | 12/12 `user_override` matches, zero secret leakage (`env`/`headers` ignored) |

Or install cleanly with `pip`:

```bash
pip install tokxray
```

## Privacy & Security Guarantee

- **Zero prompt or secret leakage**: `tokxray xray` extracts only numeric token counters, model names, and short sanitized event tags; `tokxray mcp` never reads or prints `env` variables, `headers`, API tokens, or server URLs from local MCP configs.
- **Paths redacted by default**: Output reports anonymize local directory paths (`<redacted>/file.jsonl`) unless `--show-paths` is explicitly set.
- **Strict-CSP offline HTML**: Generated HTML reports ship with `Content-Security-Policy: default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:; connect-src 'none';` — zero external CDNs, zero telemetry.

## Supported Log Schemas

1. **Anthropic / Claude Code JSONL** (`usage` or `message.usage`: `input_tokens`, `cache_read_input_tokens`, `cache_creation_input_tokens`, `output_tokens`, `reasoning_tokens`, with streaming `message.id` dedup).
2. **OpenAI Codex CLI (`rollout-*.jsonl`) & OpenAI API JSONL** (`turn_context.payload.model`, `event_msg/token_count` -> `last_token_usage` + `total_token_usage` heartbeat dedup, as well as standard `prompt_tokens` / `completion_tokens`).
3. **Cline / Roo Code (`ui_messages.json`)** (`api_req_started` numeric `tokensIn`, `tokensOut`, `cacheWrites`, `cacheReads` — zero prompt/request text retained).
4. **Gemini CLI (`session-*.json`) & Gemini API JSONL** (`messages[].tokens.{input,output,cached,thoughts}` and `usageMetadata`).
5. **Stdin piping (`tokxray xray -`)** & **plain conversation JSONL fallback** (`{"role": "...", "content": "..."}`) with CJK-aware lightweight token estimation.

## Pricing Presets & Custom Overrides

Run `tokxray prices` to list built-in reference rate tiers (`sonnet`, `opus`, `haiku`, `gpt-mid`, `gpt-mini`, `gemini-pro`, `gemini-flash`, `deepseek`), or pass exact contract rates with `--in-price`, `--cache-price`, `--cache-write-price`, and `--out-price`.

## License

MIT © `haonan-ai`
