# Changelog

All notable changes to `tokxray` will be documented in this file.

## [0.8.0] - 2027-01-02

### Added
- **Per-turn CSV export (`tokxray xray --csv <file.csv | ->`)**: Exports strictly numeric per-turn token, cache-hit, cache-break, amplification, and cost telemetry directly to CSV files or stdout for DuckDB/Pandas/spreadsheet analysis.
- **GitHub Actions Step Summary output (`--github-summary [PATH]`)**: Available on both `tokxray xray` and `tokxray mcp`; automatically appends formatted Markdown tables & budget/MCP gate status to `$GITHUB_STEP_SUMMARY` in CI (or writes to a file / stdout locally).

## [0.7.0] - 2027-01-02

### Added
- **Local MCP Server Token Overrides (`~/.config/tokxray/mcp-profiles.json`)** (contributed by `@ggtom1` in PR #4, closes #1): Allows defining custom tool & token estimates per internal MCP server name (longest case-insensitive substring match against server name only, strict validation against booleans/overflows/malformed JSON, marked as `user_override` without overriding exact `tools.json` measurements).
- **`tokxray ui` override badge**: Highlights `user_override` entries inside the `MCP Context Tax` tab.

## [0.6.1] - 2027-01-01

### Added
- **Interactive `MCP Context Tax` tab in `tokxray ui`**: Displays live MCP schema/config audit KPIs, tier-synchronized monthly cost & lazy/CLI savings, and per-tool/server rankings inside the loopback-only strict-CSP dashboard (with inline SVG favicon and `/favicon.ico -> 204`).

## [0.6.0] - 2027-01-01

### Added
- **Offline MCP Context-Tax Auditor (`tokxray mcp`)**: Zero-dependency, read-only audit for both exact `tools.json` schemas (MCP `tools/list`, OpenAI/Anthropic function arrays, and stdin `tokxray mcp -`) and auto-discovered local client MCP configs (`~/.claude.json`, `~/.claude/settings.json`, `~/.cursor/mcp.json`, `~/.codex/config.toml`, `~/.config/Code/User/mcp.json`, `.mcp.json`, etc.).
- **Strict Secret Redaction**: Never reads, stores, or outputs `env` values, `headers`, API tokens, or private URLs from MCP client configs.
- **CI Budget Gate (`--max-tokens`) & `--demo` Mode**: Quantifies idle context-window percentage, per-session & monthly repeated billing across pricing tiers, lazy/CLI savings, and exits `2` when schema bloat exceeds `--max-tokens` (16/16 tests pass).

## [0.5.1] - 2026-12-31

### Fixed
- **Codex CLI compact/empty `total_token_usage` deduplication edge case**: Include `total_tokens` in the heartbeat dedup signature and skip dedup when all signature fields are zero, preventing silent turn drops on compact (`{"total_tokens": N}`) or empty (`{}`) `total_token_usage` snapshots.
- Added adversarial regression test `test_codex_compact_and_empty_total_token_usage` (13/13 tests pass).

## [0.5.0] - 2026-12-31

### Added
- **Native OpenAI Codex CLI (`rollout-*.jsonl`) parser**: Parses `turn_context.payload.model` and `event_msg` (`token_count` -> `info.last_token_usage` with `cached_input_tokens` & `reasoning_output_tokens`), while deduplicating repeated identical `total_token_usage` heartbeat snapshots.
- **Native Cline / Roo Code (`ui_messages.json`) & Gemini CLI (`session-*.json`) parsers + auto-discovery**: Extracts strictly numeric token telemetry (`tokensIn`/`tokensOut`/`cacheWrites`/`cacheReads` and `messages[].tokens.{input,output,cached,thoughts}`) without ever retaining prompt/code text; auto-discovers VS Code/Cursor Cline & Roo Code task histories and `~/.gemini/tmp/*/chats/session-*.json`.
- **Stdin piping (`tokxray xray -`)**: Pipe filtered JSONL logs directly via stdin (`tail -n 200 session.jsonl | tokxray xray -`).

## [0.4.0] - 2026-12-31

### Added
- `tokxray xray --since <days>` time-window filter, `--sort cost|breaks|amp|recent` ranking, and `--daily` ASCII spend & cache-hit rollup table.
- Single-file zero-install `tokxray.pyz` Python zipapp artifact attached to every GitHub Release (`python3 tokxray.pyz demo`).

## [0.3.1] - 2026-12-31

### Improved
- **Adaptive SVG bucketing (`<= 160` bars)** in `tokxray.html_report`: keeps 10,000-turn offline HTML reports compact (~25 KB vs 1.47 MB unbucketed) while preserving red cache-break highlights and exact turn-range tooltips.
- Added verified 15,000-line / 10,000-turn local stress benchmark (`58.1 ms` parse + dedup, `14.2 ms` analyze, `46.7 MB` peak RSS) to `README.md`.

## [0.3.0] - 2026-12-31

### Added
- **`tokxray ui`** (`tokxray.webui`): 100% loopback-only (`127.0.0.1`), strict-CSP interactive local web dashboard (`tokxray ui --demo` or `tokxray ui ./logs`) featuring live pricing-tier re-calculation, USD/CNY toggle, per-turn SVG cache-break charts, Top-5 $O(N^2)$ amplifier table, and interactive What-If Multi-Provider Matrix.

## [0.2.0] - 2026-12-31

### Added
- **Streaming `message.id` deduplication** in `tokxray.parser`: prevents double/triple counting when Claude Code / Anthropic JSONL logs emit incremental streaming usage chunks for the same message ID.
- **`tokxray whatif <file.jsonl>`**: replays a recorded session across all built-in pricing tiers (`deepseek`, `gpt-mini`, `haiku`, `gemini-flash`, `gpt-mid`, `gemini-pro`, `sonnet`, `opus`) alongside its cache-fixed counterfactual cost and monthly run-rate (`--json` / `--markdown`).
- **`tokxray compare <baseline.jsonl> <candidate.jsonl>`**: side-by-side A/B diff of cost, cache-hit percentage points, $O(N^2)$ amplification ratio, and cache breaks (`--json` / `--markdown`).

## [0.1.0] - 2026-12-31

### Added
- Multi-format privacy-first JSONL parser (`tokxray.parser`) supporting Anthropic/Claude Code, OpenAI/Codex, Gemini `usageMetadata`, and plain `role/content` fallback with zero prompt retention and default path redaction.
- Forensic $O(N^2)$ token amplification engine (`tokxray.analyzer`) detecting mid-session prompt-cache breaks, ranking Top-5 cost-amplifying turns (`delta × remaining_turns`), isolating hidden reasoning-token spend, and enforcing `--budget` / `--min-cache-hit` CI exit-code gates (`exit 2`).
- Analytical `tokxray sim` simulator, `tokxray demo` synthetic 3-session generator, and `tokxray prices` editable reference rate catalog.
- Zero-CDN, strict-CSP (`connect-src 'none'`) standalone offline HTML X-Ray report renderer with inline SVG per-turn cost charts.
