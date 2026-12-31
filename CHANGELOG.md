# Changelog

All notable changes to `tokxray` will be documented in this file.

## [0.1.0] - 2026-12-31

### Added
- Multi-format privacy-first JSONL parser (`tokxray.parser`) supporting Anthropic/Claude Code, OpenAI/Codex, Gemini `usageMetadata`, and plain `role/content` fallback with zero prompt retention and default path redaction.
- Forensic $O(N^2)$ token amplification engine (`tokxray.analyzer`) detecting mid-session prompt-cache breaks, ranking Top-5 cost-amplifying turns (`delta × remaining_turns`), isolating hidden reasoning-token spend, and enforcing `--budget` / `--min-cache-hit` CI exit-code gates (`exit 2`).
- Analytical `tokxray sim` simulator, `tokxray demo` synthetic 3-session generator, and `tokxray prices` editable reference rate catalog.
- Zero-CDN, strict-CSP (`connect-src 'none'`) standalone offline HTML X-Ray report renderer with inline SVG per-turn cost charts.
