"""Offline MCP tool-schema & local client config context-tax auditor.

Zero dependencies, zero network calls, strict secret redaction:
- Never retains or prints `env` values, `headers`, API tokens, or raw URLs.
- Supports both exact `tools.json` schema weighing (MCP / OpenAI / Anthropic)
  and read-only discovery of local MCP client configurations.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tokxray.pricing import ModelRate, resolve_rate

# Empirical reference tool counts & schema token footprints for popular MCP servers.
# Clearly labeled as "catalog_ref" when auditing config files (vs "exact_schema" for tools.json).
KNOWN_MCP_PROFILES: list[tuple[tuple[str, ...], str, int, int]] = [
    (("github", "gh-mcp"), "GitHub MCP", 42, 18500),
    (("chrome-devtools", "devtools", "cdp"), "Chrome DevTools MCP", 26, 12800),
    (("playwright",), "Playwright MCP", 24, 11200),
    (("supabase",), "Supabase MCP", 22, 10400),
    (("notion",), "Notion MCP", 19, 9600),
    (("linear",), "Linear MCP", 20, 8900),
    (("figma",), "Figma MCP", 15, 8200),
    (("cloudflare",), "Cloudflare MCP", 18, 8400),
    (("vercel",), "Vercel MCP", 16, 7600),
    (("slack",), "Slack MCP", 16, 7400),
    (("stripe",), "Stripe MCP", 16, 7100),
    (("sentry",), "Sentry MCP", 14, 6200),
    (("docker", "kubernetes", "k8s"), "Container/K8s MCP", 14, 5800),
    (("puppeteer", "browser"), "Browser Automation MCP", 12, 5200),
    (("filesystem", "fs-mcp", "file-system"), "Filesystem MCP", 11, 4600),
    (("postgres", "postgresql", "mysql", "sqlite", "sql"), "SQL / DB MCP", 6, 3200),
    (("memory", "knowledge-graph", "kg"), "Memory / Graph MCP", 9, 2900),
    (("brave", "tavily", "exa", "firecrawl", "search"), "Web Search / Crawl MCP", 5, 2400),
    (("fetch", "http"), "HTTP Fetch MCP", 3, 1500),
    (("context7", "docs"), "Context7 / Docs MCP", 2, 1800),
]

DEFAULT_UNKNOWN_SERVER_TOOLS = 8
DEFAULT_UNKNOWN_SERVER_TOKENS = 3500
HEAVY_TOOL_THRESHOLD = 450
LAZY_OVERHEAD_TOKENS = 1200  # Minimal tool-search / CLI dispatcher stub

_SAFE_NAME_RE = re.compile(r"[^a-zA-Z0-9_.:/@-]")
_CODEX_MCP_HEADER_RE = re.compile(r"^\s*\[mcp_servers\.([A-Za-z0-9_.\"-]+)\]\s*$")


def _sanitize_name(raw: str, fallback: str = "unnamed") -> str:
    cleaned = _SAFE_NAME_RE.sub("_", str(raw or "").strip())[:64]
    return cleaned or fallback


def estimate_json_tokens(obj: Any) -> int:
    """Estimate LLM token footprint of a JSON schema object (CJK-aware)."""
    text = obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    if not text:
        return 0
    cjk = sum(1 for ch in text if ord(ch) > 0x2E80)
    return max(1, round(cjk / 1.45 + (len(text) - cjk) / 3.6))


def _count_schema_params(schema: Any) -> int:
    if not isinstance(schema, dict):
        return 0
    props = schema.get("properties")
    if isinstance(props, dict):
        return len(props)
    return 0


_ProfileOverrides = Sequence[tuple[str, int, int]]


def _load_profile_overrides(home: Path) -> _ProfileOverrides:
    """Read optional local estimates once per audit, most specific match first."""
    path = home / ".config" / "tokxray" / "mcp-profiles.json"
    try:
        if not path.is_file():
            return []
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, RecursionError):
        return []
    if not isinstance(data, dict):
        return []

    overrides = []
    for key, entry in data.items():
        name = key.strip().casefold()
        if not name or not isinstance(entry, dict):
            continue
        tools, tokens = entry.get("tools"), entry.get("tokens")
        # Reject booleans and counts that could overflow cost calculations.
        if type(tools) is int and type(tokens) is int and 0 < tools < 2**63 and 0 < tokens < 2**63:
            overrides.append((name, tools, tokens))
    return sorted(overrides, key=lambda item: len(item[0]), reverse=True)


def _match_server_profile(
    server_name: str, hint_tokens: str, overrides: _ProfileOverrides = ()
) -> tuple[str, int, int, str]:
    name = server_name.casefold()
    for substring, tools, tokens in overrides:
        if substring in name:
            return "Local MCP profile", tools, tokens, "user_override"

    hay = f"{_sanitize_name(server_name)} {hint_tokens}".lower()
    for keys, label, tools, toks in KNOWN_MCP_PROFILES:
        if any(k in hay for k in keys):
            return label, tools, toks, "catalog_ref"
    return f"Custom MCP ({_sanitize_name(server_name)})", DEFAULT_UNKNOWN_SERVER_TOOLS, DEFAULT_UNKNOWN_SERVER_TOKENS, "estimated"


@dataclass
class ToolWeight:
    name: str
    tokens: int
    param_count: int
    share_pct: float
    severity: str  # "heavy" | "moderate" | "lean"

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "tokens": self.tokens,
            "param_count": self.param_count,
            "share_pct": round(self.share_pct, 2),
            "severity": self.severity,
        }


@dataclass
class ServerTax:
    name: str
    profile: str
    source: str
    tool_count: int
    tokens: int
    basis: str  # "user_override" | "catalog_ref" | "estimated"

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "profile": self.profile,
            "source": self.source,
            "tool_count": self.tool_count,
            "tokens": self.tokens,
            "basis": self.basis,
        }


@dataclass
class McpAuditReport:
    mode: str  # "schema" | "config"
    rate_name: str
    context_window: int
    turns: int
    cache_breaks: int
    monthly_sessions: int
    total_servers: int
    total_tools: int
    total_tokens: int
    window_pct: float
    session_tokens_billed: int
    session_cost_usd: float
    monthly_cost_usd: float
    lazy_monthly_cost_usd: float
    monthly_savings_usd: float
    heavy_tool_count: int
    gate_passed: bool
    gate_failures: list[str]
    recommendations: list[str]
    servers: list[ServerTax]
    tools: list[ToolWeight]

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "rate_name": self.rate_name,
            "context_window": self.context_window,
            "turns": self.turns,
            "cache_breaks": self.cache_breaks,
            "monthly_sessions": self.monthly_sessions,
            "total_servers": self.total_servers,
            "total_tools": self.total_tools,
            "total_tokens": self.total_tokens,
            "window_pct": round(self.window_pct, 2),
            "session_tokens_billed": self.session_tokens_billed,
            "session_cost_usd": round(self.session_cost_usd, 4),
            "monthly_cost_usd": round(self.monthly_cost_usd, 2),
            "lazy_monthly_cost_usd": round(self.lazy_monthly_cost_usd, 2),
            "monthly_savings_usd": round(self.monthly_savings_usd, 2),
            "heavy_tool_count": self.heavy_tool_count,
            "gate_passed": self.gate_passed,
            "gate_failures": self.gate_failures,
            "recommendations": self.recommendations,
            "servers": [s.to_dict() for s in self.servers],
            "tools": [t.to_dict() for t in self.tools],
        }


def _compute_tax_economics(
    total_tokens: int,
    *,
    rate: ModelRate,
    turns: int,
    cache_breaks: int,
    monthly_sessions: int,
) -> tuple[int, float, float, float, float]:
    n = max(1, turns)
    uncached_turns = min(n, 1 + max(0, cache_breaks))
    cached_turns = max(0, n - uncached_turns)
    session_tokens_billed = total_tokens * n
    # Turn 1 + each cache break pays full input/write rate; steady-state turns pay cache_read rate.
    session_cost = (
        (total_tokens * uncached_turns) / 1_000_000.0 * rate.input_per_m
        + (total_tokens * cached_turns) / 1_000_000.0 * rate.cache_read_per_m
    )
    monthly_cost = session_cost * max(1, monthly_sessions)

    lazy_toks = min(total_tokens, LAZY_OVERHEAD_TOKENS)
    lazy_session_cost = (
        (lazy_toks * uncached_turns) / 1_000_000.0 * rate.input_per_m
        + (lazy_toks * cached_turns) / 1_000_000.0 * rate.cache_read_per_m
    )
    lazy_monthly = lazy_session_cost * max(1, monthly_sessions)
    return session_tokens_billed, session_cost, monthly_cost, lazy_monthly, max(0.0, monthly_cost - lazy_monthly)


def _extract_tools_list(payload: Any) -> list[dict[str, Any]] | None:
    """Detect and normalize a tools.json payload (MCP / OpenAI / Anthropic)."""
    raw_list: Any = None
    if isinstance(payload, list):
        raw_list = payload
    elif isinstance(payload, dict):
        if isinstance(payload.get("tools"), list):
            raw_list = payload["tools"]
        elif isinstance(payload.get("result"), dict) and isinstance(payload["result"].get("tools"), list):
            raw_list = payload["result"]["tools"]
    if not isinstance(raw_list, list) or not raw_list:
        return None

    normalized: list[dict[str, Any]] = []
    for item in raw_list:
        if not isinstance(item, dict):
            continue
        if item.get("type") == "function" and isinstance(item.get("function"), dict):
            fn = item["function"]
            if "name" in fn:
                normalized.append(fn)
        elif "name" in item and any(k in item for k in ("inputSchema", "input_schema", "parameters", "description")):
            normalized.append(item)
    return normalized if normalized else None


def _extract_config_servers(
    payload: Any, source_label: str, overrides: _ProfileOverrides = ()
) -> list[ServerTax]:
    """Extract sanitized MCP server entries from a JSON client config without reading secrets."""
    if not isinstance(payload, dict):
        return []
    buckets: list[dict[str, Any]] = []
    for key in ("mcpServers", "servers"):
        if isinstance(payload.get(key), dict):
            buckets.append(payload[key])
    # ~/.claude.json also nests per-project mcpServers under projects.<path>.mcpServers
    if isinstance(payload.get("projects"), dict):
        for proj_val in payload["projects"].values():
            if isinstance(proj_val, dict) and isinstance(proj_val.get("mcpServers"), dict):
                buckets.append(proj_val["mcpServers"])

    seen: set[str] = set()
    servers: list[ServerTax] = []
    for bucket in buckets:
        for raw_name, cfg in bucket.items():
            if not isinstance(cfg, dict):
                continue
            if cfg.get("disabled") is True:
                continue
            sname = _sanitize_name(str(raw_name))
            if sname.lower() in seen:
                continue
            seen.add(sname.lower())
            # Strictly inspect ONLY command + non-flag package names in args (never env/headers/urls).
            hint_parts = [sname]
            cmd = cfg.get("command")
            if isinstance(cmd, str):
                hint_parts.append(Path(cmd).name)
            args = cfg.get("args")
            if isinstance(args, list):
                for a in args[:6]:
                    if isinstance(a, str) and not a.startswith("-") and "://" not in a and "=" not in a:
                        hint_parts.append(a[:64])
            profile, tools_n, toks, basis = _match_server_profile(raw_name, " ".join(hint_parts), overrides)
            servers.append(
                ServerTax(
                    name=sname,
                    profile=profile,
                    source=source_label,
                    tool_count=tools_n,
                    tokens=toks,
                    basis=basis,
                )
            )
    return servers


def _extract_codex_toml_servers(
    text: str, source_label: str, overrides: _ProfileOverrides = ()
) -> list[ServerTax]:
    """Extract [mcp_servers.<name>] headers from ~/.codex/config.toml without reading secrets."""
    servers: list[ServerTax] = []
    seen: set[str] = set()
    for line in text.splitlines():
        m = _CODEX_MCP_HEADER_RE.match(line)
        if not m:
            continue
        raw_name = m.group(1).strip('"').strip("'")
        # Skip nested tables like [mcp_servers.foo.env]
        if "." in raw_name:
            raw_name = raw_name.split(".", 1)[0]
        sname = _sanitize_name(raw_name)
        if sname.lower() in seen:
            continue
        seen.add(sname.lower())
        profile, tools_n, toks, basis = _match_server_profile(raw_name, sname, overrides)
        servers.append(
            ServerTax(
                name=sname,
                profile=profile,
                source=source_label,
                tool_count=tools_n,
                tokens=toks,
                basis=basis,
            )
        )
    return servers


def discover_mcp_config_files(cwd: Path | None = None, home: Path | None = None) -> list[tuple[Path, str]]:
    """Return existing local MCP client config files (read-only, safe against missing dirs)."""
    base_home = home or Path.home()
    base_cwd = cwd or Path.cwd()
    candidates: list[tuple[Path, str]] = [
        (base_cwd / ".mcp.json", "./.mcp.json"),
        (base_cwd / ".vscode" / "mcp.json", "./.vscode/mcp.json"),
        (base_home / ".claude.json", "~/.claude.json"),
        (base_home / ".claude" / "settings.json", "~/.claude/settings.json"),
        (base_home / ".cursor" / "mcp.json", "~/.cursor/mcp.json"),
        (base_home / ".codeium" / "windsurf" / "mcp_config.json", "~/.codeium/windsurf/mcp_config.json"),
        (base_home / ".config" / "Code" / "User" / "mcp.json", "~/.config/Code/User/mcp.json"),
        (base_home / ".config" / "Claude" / "claude_desktop_config.json", "~/.config/Claude/claude_desktop_config.json"),
        (base_home / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json", "~/Library/.../claude_desktop_config.json"),
        (base_home / ".gemini" / "settings.json", "~/.gemini/settings.json"),
        (base_home / ".gemini" / "antigravity" / "mcp_config.json", "~/.gemini/antigravity/mcp_config.json"),
        (base_home / ".codex" / "config.toml", "~/.codex/config.toml"),
    ]
    found: list[tuple[Path, str]] = []
    for path, label in candidates:
        try:
            if path.is_file() and os.access(path, os.R_OK):
                found.append((path, label))
        except OSError:
            continue
    return found


def build_demo_mcp_tools() -> list[dict[str, Any]]:
    """Return a realistic synthetic bloated tools.json payload for `tokxray mcp --demo`."""
    return [
        {
            "name": "github_create_or_update_pull_request_review",
            "description": (
                "Create, update, or dismiss a comprehensive multi-file GitHub pull request review with inline line-level "
                "code suggestions, commit SHA pinning, draft state management, reviewer team assignments, and automated "
                "check-run annotations across monorepos. Always provide exact diff hunk positions and line offsets."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    f"field_{i}": {
                        "type": "string",
                        "description": f"Detailed schema description for pull request parameter {i} including format constraints and fallback rules.",
                    }
                    for i in range(18)
                },
                "required": ["field_0", "field_1", "field_2"],
            },
        },
        {
            "name": "playwright_browser_evaluate_with_accessibility_snapshot",
            "description": (
                "Execute arbitrary DOM inspection in a managed Chromium tab, serialize the full ARIA accessibility tree, "
                "capture console errors, network waterfall timings, and optionally persist trace artifacts to disk."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    f"opt_{i}": {
                        "type": "string",
                        "description": f"Playwright execution option {i} controlling wait conditions, shadow DOM traversal, and viewport clipping.",
                    }
                    for i in range(14)
                },
            },
        },
        {
            "name": "supabase_execute_migration_and_inspect_rls",
            "description": "Apply SQL migrations, validate Row-Level Security policies, and return table DDL metadata.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    f"sql_opt_{i}": {"type": "string", "description": f"Migration option {i} for schema validation."}
                    for i in range(10)
                },
            },
        },
        {
            "name": "notion_query_database_rich_blocks",
            "description": "Query Notion database rows with compound filters, sorts, and nested rich-text block hydration.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "database_id": {"type": "string"},
                    "filter": {"type": "object"},
                    "sorts": {"type": "array"},
                    "page_size": {"type": "integer"},
                },
            },
        },
        {
            "name": "filesystem_read_text_file",
            "description": "Read UTF-8 text from an allowed workspace path.",
            "inputSchema": {"type": "object", "properties": {"path": {"type": "string"}}},
        },
    ]


def audit_mcp_tools(
    tools_payload: list[dict[str, Any]],
    *,
    preset: str | None = None,
    in_price: float | None = None,
    cache_price: float | None = None,
    cache_write_price: float | None = None,
    out_price: float | None = None,
    context_window: int = 200_000,
    turns: int = 30,
    cache_breaks: int = 2,
    monthly_sessions: int = 220,
    max_tokens: int | None = None,
) -> McpAuditReport:
    rate = resolve_rate(
        preset=preset or "sonnet",
        in_price=in_price,
        cache_price=cache_price,
        cache_write_price=cache_write_price,
        out_price=out_price,
    )
    raw_weights: list[tuple[str, int, int]] = []
    for item in tools_payload:
        name = _sanitize_name(str(item.get("name", "unnamed")))
        toks = estimate_json_tokens(item)
        schema = item.get("inputSchema") or item.get("input_schema") or item.get("parameters")
        pcount = _count_schema_params(schema)
        raw_weights.append((name, toks, pcount))

    total_tokens = sum(t for _, t, _ in raw_weights)
    raw_weights.sort(key=lambda x: x[1], reverse=True)
    tools: list[ToolWeight] = []
    for name, toks, pcount in raw_weights:
        share = (toks / total_tokens * 100.0) if total_tokens > 0 else 0.0
        sev = "heavy" if toks >= HEAVY_TOOL_THRESHOLD else ("moderate" if toks >= 220 else "lean")
        tools.append(ToolWeight(name=name, tokens=toks, param_count=pcount, share_pct=share, severity=sev))

    heavy_n = sum(1 for t in tools if t.severity == "heavy")
    win_pct = (total_tokens / max(1, context_window)) * 100.0
    sess_toks, sess_cost, mon_cost, lazy_mon, mon_save = _compute_tax_economics(
        total_tokens, rate=rate, turns=turns, cache_breaks=cache_breaks, monthly_sessions=monthly_sessions
    )
    gate_failures: list[str] = []
    if max_tokens is not None and total_tokens > max_tokens:
        gate_failures.append(f"MCP schema tokens {total_tokens:,} exceed --max-tokens {max_tokens:,}")

    recs: list[str] = []
    if heavy_n > 0:
        top3 = ", ".join(f"{t.name} ({t.tokens:,} tok)" for t in tools[:3])
        recs.append(f"Found {heavy_n} heavy tool schema(s) (>={HEAVY_TOOL_THRESHOLD} tok); top offenders: {top3}.")
    if win_pct >= 15.0:
        recs.append(f"Idle tool schemas consume {win_pct:.1f}% of a {context_window // 1000}k window before Turn 1 — defer rare servers behind CLI or lazy tool-search.")
    if mon_save >= 5.0:
        recs.append(f"Switching rarely-used MCP servers to on-demand CLI/lazy loading saves ~${mon_save:.2f}/mo ({monthly_sessions} sessions x {turns} turns).")
    if not recs:
        recs.append("Tool schema footprint is lean relative to context window.")

    return McpAuditReport(
        mode="schema",
        rate_name=rate.name,
        context_window=context_window,
        turns=turns,
        cache_breaks=cache_breaks,
        monthly_sessions=monthly_sessions,
        total_servers=1,
        total_tools=len(tools),
        total_tokens=total_tokens,
        window_pct=win_pct,
        session_tokens_billed=sess_toks,
        session_cost_usd=sess_cost,
        monthly_cost_usd=mon_cost,
        lazy_monthly_cost_usd=lazy_mon,
        monthly_savings_usd=mon_save,
        heavy_tool_count=heavy_n,
        gate_passed=len(gate_failures) == 0,
        gate_failures=gate_failures,
        recommendations=recs,
        servers=[],
        tools=tools,
    )


def audit_mcp_targets(
    paths: list[Path],
    *,
    show_paths: bool = False,
    preset: str | None = None,
    in_price: float | None = None,
    cache_price: float | None = None,
    cache_write_price: float | None = None,
    out_price: float | None = None,
    context_window: int = 200_000,
    turns: int = 30,
    cache_breaks: int = 2,
    monthly_sessions: int = 220,
    max_tokens: int | None = None,
    cwd: Path | None = None,
    home: Path | None = None,
) -> McpAuditReport:
    """Audit explicit tools.json / MCP config paths, or auto-discover local client MCP configs."""
    targets: list[tuple[Path, str]] = []
    if paths:
        for p in paths:
            lbl = str(p) if show_paths else f"<redacted>/{p.name}"
            targets.append((p, lbl))
    else:
        for p, lbl in discover_mcp_config_files(cwd=cwd, home=home):
            targets.append((p, str(p) if show_paths else lbl))

    # If a single explicit JSON file is a tools.json array/object, run exact schema weighing.
    if len(targets) == 1 and targets[0][0].suffix.lower() == ".json":
        try:
            payload = json.loads(targets[0][0].read_text(encoding="utf-8", errors="replace"))
        except Exception:
            payload = None
        tools_list = _extract_tools_list(payload)
        if tools_list is not None:
            return audit_mcp_tools(
                tools_list,
                preset=preset,
                in_price=in_price,
                cache_price=cache_price,
                cache_write_price=cache_write_price,
                out_price=out_price,
                context_window=context_window,
                turns=turns,
                cache_breaks=cache_breaks,
                monthly_sessions=monthly_sessions,
                max_tokens=max_tokens,
            )

    rate = resolve_rate(
        preset=preset or "sonnet",
        in_price=in_price,
        cache_price=cache_price,
        cache_write_price=cache_write_price,
        out_price=out_price,
    )
    servers: list[ServerTax] = []
    overrides = _load_profile_overrides(home or Path.home())
    seen_pairs: set[tuple[str, str]] = set()
    for path, label in targets:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if path.suffix.lower() == ".toml":
            found = _extract_codex_toml_servers(text, label, overrides)
        else:
            try:
                payload = json.loads(text)
            except Exception:
                continue
            found = _extract_config_servers(payload, label, overrides)
        for s in found:
            key = (s.source, s.name.lower())
            if key not in seen_pairs:
                seen_pairs.add(key)
                servers.append(s)

    servers.sort(key=lambda s: s.tokens, reverse=True)
    total_tools = sum(s.tool_count for s in servers)
    total_tokens = sum(s.tokens for s in servers)
    win_pct = (total_tokens / max(1, context_window)) * 100.0
    sess_toks, sess_cost, mon_cost, lazy_mon, mon_save = _compute_tax_economics(
        total_tokens, rate=rate, turns=turns, cache_breaks=cache_breaks, monthly_sessions=monthly_sessions
    )
    gate_failures: list[str] = []
    if max_tokens is not None and total_tokens > max_tokens:
        gate_failures.append(f"Configured MCP tax {total_tokens:,} tokens exceed --max-tokens {max_tokens:,}")

    recs: list[str] = []
    if not servers:
        recs.append("No active MCP servers found in local client configs (or pass a `tools.json` file / `--demo`).")
    else:
        heavy_servers = [s for s in servers if s.tokens >= 8000]
        if heavy_servers:
            names = ", ".join(f"{s.name} (~{s.tokens:,} tok)" for s in heavy_servers[:3])
            recs.append(f"Heavy always-on MCP server(s) detected: {names}. Replace occasional operations with CLI (`gh`, `psql`, etc.) or on-demand loading.")
        if win_pct >= 15.0:
            recs.append(f"Configured MCP servers occupy ~{win_pct:.1f}% of a {context_window // 1000}k window before the first prompt.")
        if mon_save >= 10.0:
            recs.append(f"Moving low-frequency servers to CLI/lazy loading saves ~${mon_save:.2f}/mo at {rate.name} rates ({monthly_sessions} sessions x {turns} turns).")

    return McpAuditReport(
        mode="config",
        rate_name=rate.name,
        context_window=context_window,
        turns=turns,
        cache_breaks=cache_breaks,
        monthly_sessions=monthly_sessions,
        total_servers=len(servers),
        total_tools=total_tools,
        total_tokens=total_tokens,
        window_pct=win_pct,
        session_tokens_billed=sess_toks,
        session_cost_usd=sess_cost,
        monthly_cost_usd=mon_cost,
        lazy_monthly_cost_usd=lazy_mon,
        monthly_savings_usd=mon_save,
        heavy_tool_count=sum(1 for s in servers if s.tokens >= 8000),
        gate_passed=len(gate_failures) == 0,
        gate_failures=gate_failures,
        recommendations=recs,
        servers=servers,
        tools=[],
    )
