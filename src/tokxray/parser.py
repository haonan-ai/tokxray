"""Privacy-first multi-format JSONL session log parser for Coding Agents.

Extracts ONLY numeric token telemetry, model identifiers, timestamps, and
short structural event labels (never prompt contents, code snippets, or secrets).
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_SAFE_LABEL_RE = re.compile(r"[^a-zA-Z0-9_.:/-]+")


@dataclass(frozen=True)
class TurnUsage:
    turn: int
    event: str
    model: str
    input_total: int
    cache_read: int
    cache_write: int
    uncached_input: int
    output_tokens: int
    reasoning_tokens: int
    delta_input: int
    estimated: bool = False


@dataclass(frozen=True)
class ParsedSession:
    session_id: str
    source_label: str
    model: str
    turns: list[TurnUsage]
    skipped_lines: int
    deduped_chunks: int = 0


def sanitize_label(raw: str, max_len: int = 36) -> str:
    """Keep only safe short structural tags so no user prompt text leaks into reports."""
    cleaned = _SAFE_LABEL_RE.sub("_", (raw or "").strip()).strip("_")
    return (cleaned[:max_len] or "turn")


def anonymize_session_id(path: Path, show_paths: bool = False) -> tuple[str, str]:
    """Return (session_id, source_label); hides full filesystem paths unless opted in."""
    digest = hashlib.sha256(str(path.resolve()).encode("utf-8", errors="replace")).hexdigest()[:10]
    stem = sanitize_label(path.stem, max_len=24)
    if show_paths:
        return f"{stem}-{digest[:6]}", str(path)
    return f"{stem}-{digest[:6]}", f"<redacted>/{path.name}"


def estimate_text_tokens(text: str) -> int:
    """CJK-aware lightweight token estimator for plain role/content logs lacking `usage`."""
    if not text:
        return 0
    cjk = sum(1 for ch in text if ord(ch) > 0x2E80)
    latin = len(text) - cjk
    return max(1, round(cjk / 1.45 + latin / 3.8))


def _extract_event_label(obj: dict[str, Any]) -> str:
    for key in ("event", "tool", "tool_name", "type"):
        val = obj.get(key)
        if isinstance(val, str) and val.strip():
            return sanitize_label(val)
    msg = obj.get("message")
    if isinstance(msg, dict):
        content = msg.get("content")
        if isinstance(content, list):
            for block in content:
                if isinstance(block, dict) and block.get("type") == "tool_use" and isinstance(block.get("name"), str):
                    return sanitize_label(f"tool:{block['name']}")
        role = msg.get("role")
        if isinstance(role, str) and role.strip():
            return sanitize_label(role)
    role = obj.get("role")
    if isinstance(role, str) and role.strip():
        return sanitize_label(role)
    return "turn"


def _extract_model(obj: dict[str, Any]) -> str:
    payload = obj.get("payload")
    for candidate in (
        obj.get("model"),
        (obj.get("message") or {}).get("model") if isinstance(obj.get("message"), dict) else None,
        (obj.get("response") or {}).get("model") if isinstance(obj.get("response"), dict) else None,
        payload.get("model") if isinstance(payload, dict) else None,
    ):
        if isinstance(candidate, str) and candidate.strip():
            return sanitize_label(candidate, max_len=48)
    return ""


def _safe_int(val: Any) -> int:
    try:
        v = int(val)
        return v if v > 0 else 0
    except (TypeError, ValueError):
        return 0


def parse_jsonl_lines(
    lines: list[str],
    *,
    session_id: str = "stdin",
    source_label: str = "stdin",
) -> ParsedSession:
    """Parse Anthropic/Claude Code, OpenAI/Codex, or plain message JSONL lines."""
    turns: list[TurnUsage] = []
    skipped = 0
    running_ctx = 0
    detected_model = ""
    turn_idx = 0
    seen_msg_idx: dict[str, int] = {}
    deduped_chunks = 0
    last_codex_total: tuple[int, int, int, int, int] | None = None

    for raw_line in lines:
        line = raw_line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            skipped += 1
            continue
        if not isinstance(obj, dict):
            skipped += 1
            continue

        m = _extract_model(obj)
        if m:
            detected_model = m

        # OpenAI Codex CLI rollout-*.jsonl: {"type":"event_msg","payload":{"type":"token_count","info":{"last_token_usage":{...}}}}
        payload = obj.get("payload")
        if (
            obj.get("type") == "event_msg"
            and isinstance(payload, dict)
            and payload.get("type") == "token_count"
        ):
            info = payload.get("info")
            if isinstance(info, dict):
                tot = info.get("total_token_usage")
                if isinstance(tot, dict):
                    tot_sig = (
                        _safe_int(tot.get("total_tokens")),
                        _safe_int(tot.get("input_tokens")),
                        _safe_int(tot.get("cached_input_tokens")),
                        _safe_int(tot.get("output_tokens")),
                        _safe_int(tot.get("reasoning_output_tokens")),
                    )
                    if any(tot_sig):
                        if last_codex_total == tot_sig:
                            deduped_chunks += 1
                            continue
                        last_codex_total = tot_sig
                last_u = info.get("last_token_usage")
                if isinstance(last_u, dict):
                    c_in = _safe_int(last_u.get("input_tokens"))
                    c_cache = _safe_int(last_u.get("cached_input_tokens"))
                    c_out = _safe_int(last_u.get("output_tokens"))
                    c_reason = _safe_int(last_u.get("reasoning_output_tokens"))
                    if c_in > 0 or c_out > 0 or c_reason > 0:
                        if c_reason > 0 and c_out >= c_reason:
                            c_out = c_out - c_reason
                        turn_idx += 1
                        delta = c_in if turn_idx == 1 else max(0, c_in - running_ctx)
                        running_ctx = c_in
                        turns.append(
                            TurnUsage(
                                turn=turn_idx,
                                event="codex:token_count",
                                model=m or detected_model or "codex",
                                input_total=c_in,
                                cache_read=min(c_cache, c_in),
                                cache_write=0,
                                uncached_input=max(0, c_in - min(c_cache, c_in)),
                                output_tokens=c_out,
                                reasoning_tokens=c_reason,
                                delta_input=delta,
                                estimated=False,
                            )
                        )
                        continue
            skipped += 1
            continue

        # Locate usage dictionary in common schemas (Claude Code, Anthropic API, OpenAI/Codex, Gemini)
        usage: dict[str, Any] | None = None
        for cand in (
            obj.get("usage"),
            (obj.get("message") or {}).get("usage") if isinstance(obj.get("message"), dict) else None,
            (obj.get("response") or {}).get("usage") if isinstance(obj.get("response"), dict) else None,
            obj.get("usageMetadata"),
        ):
            if isinstance(cand, dict) and cand:
                usage = cand
                break

        if usage is not None:
            prompt_details = usage.get("prompt_tokens_details")
            if not isinstance(prompt_details, dict):
                prompt_details = {}
            comp_details = usage.get("completion_tokens_details")
            if not isinstance(comp_details, dict):
                comp_details = {}

            cache_read = _safe_int(
                usage.get("cache_read_input_tokens")
                or usage.get("cached_input_tokens")
                or usage.get("cached_tokens")
                or usage.get("cachedContentTokenCount")
                or prompt_details.get("cached_tokens")
            )
            cache_write = _safe_int(usage.get("cache_creation_input_tokens"))
            is_openai_style = (
                "prompt_tokens" in usage
                or "promptTokenCount" in usage
                or "cached_input_tokens" in usage
            ) and ("cache_read_input_tokens" not in usage)
            raw_in = _safe_int(
                usage.get("input_tokens")
                or usage.get("prompt_tokens")
                or usage.get("promptTokenCount")
            )
            input_total = raw_in if is_openai_style else (raw_in + cache_read + cache_write)
            uncached_input = max(0, input_total - cache_read - cache_write)

            out_tok = _safe_int(
                usage.get("output_tokens")
                or usage.get("completion_tokens")
                or usage.get("candidatesTokenCount")
            )
            reason_tok = _safe_int(
                usage.get("reasoning_tokens")
                or usage.get("reasoning_output_tokens")
                or usage.get("thoughtsTokenCount")
                or comp_details.get("reasoning_tokens")
            )
            # OpenAI includes reasoning_tokens inside completion_tokens; separate them cleanly
            if is_openai_style and reason_tok > 0 and out_tok >= reason_tok:
                out_tok = out_tok - reason_tok

            if input_total == 0 and out_tok == 0 and reason_tok == 0:
                skipped += 1
                continue

            # Deduplicate streaming chunks sharing the same message.id (common in Claude Code JSONL)
            msg_id = ""
            msg_obj = obj.get("message")
            if isinstance(msg_obj, dict) and isinstance(msg_obj.get("id"), str) and msg_obj["id"].strip():
                msg_id = msg_obj["id"].strip()
            elif isinstance(obj.get("message_id"), str) and obj["message_id"].strip():
                msg_id = obj["message_id"].strip()

            if msg_id and msg_id in seen_msg_idx:
                prev_pos = seen_msg_idx[msg_id]
                prev_turn = turns[prev_pos]
                prev_ctx = turns[prev_pos - 1].input_total if prev_pos > 0 else 0
                delta = input_total if prev_pos == 0 else max(0, input_total - prev_ctx)
                turns[prev_pos] = TurnUsage(
                    turn=prev_turn.turn,
                    event=_extract_event_label(obj) if prev_turn.event == "turn" else prev_turn.event,
                    model=m or prev_turn.model,
                    input_total=max(prev_turn.input_total, input_total),
                    cache_read=max(prev_turn.cache_read, cache_read),
                    cache_write=max(prev_turn.cache_write, cache_write),
                    uncached_input=max(0, max(prev_turn.input_total, input_total) - max(prev_turn.cache_read, cache_read) - max(prev_turn.cache_write, cache_write)),
                    output_tokens=max(prev_turn.output_tokens, out_tok),
                    reasoning_tokens=max(prev_turn.reasoning_tokens, reason_tok),
                    delta_input=delta,
                    estimated=False,
                )
                running_ctx = turns[-1].input_total
                deduped_chunks += 1
                continue

            turn_idx += 1
            delta = input_total if turn_idx == 1 else max(0, input_total - running_ctx)
            running_ctx = input_total
            if msg_id:
                seen_msg_idx[msg_id] = len(turns)
            turns.append(
                TurnUsage(
                    turn=turn_idx,
                    event=_extract_event_label(obj),
                    model=m or detected_model or "default",
                    input_total=input_total,
                    cache_read=cache_read,
                    cache_write=cache_write,
                    uncached_input=uncached_input,
                    output_tokens=out_tok,
                    reasoning_tokens=reason_tok,
                    delta_input=delta,
                    estimated=False,
                )
            )
            continue

        # Fallback: plain message log {"role": "...", "content": "..."}
        if "role" in obj and "content" in obj:
            content = obj["content"]
            txt = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
            tok = estimate_text_tokens(txt)
            running_ctx += tok
            if obj.get("role") == "assistant":
                turn_idx += 1
                est_cache = 0 if turn_idx == 1 else round(max(0, running_ctx - tok) * 0.85)
                turns.append(
                    TurnUsage(
                        turn=turn_idx,
                        event=_extract_event_label(obj),
                        model=m or detected_model or "default",
                        input_total=running_ctx,
                        cache_read=est_cache,
                        cache_write=0,
                        uncached_input=max(0, running_ctx - est_cache),
                        output_tokens=tok,
                        reasoning_tokens=0,
                        delta_input=tok,
                        estimated=True,
                    )
                )
        else:
            skipped += 1

    return ParsedSession(
        session_id=session_id,
        source_label=source_label,
        model=detected_model or "default",
        turns=turns,
        skipped_lines=skipped,
        deduped_chunks=deduped_chunks,
    )


def parse_json_document(
    doc: Any,
    *,
    session_id: str = "json",
    source_label: str = "json",
) -> ParsedSession | None:
    """Parse structured JSON session files from Cline / Roo Code (`ui_messages.json`) or Gemini CLI (`session-*.json`)."""
    turns: list[TurnUsage] = []
    running_ctx = 0
    detected_model = ""
    skipped = 0

    # Format A: Cline / Roo Code `ui_messages.json` (JSON array with `say == "api_req_started"`)
    if isinstance(doc, list):
        turn_idx = 0
        for item in doc:
            if not isinstance(item, dict):
                skipped += 1
                continue
            if item.get("say") != "api_req_started":
                continue
            raw_txt = item.get("text")
            if not isinstance(raw_txt, str):
                skipped += 1
                continue
            try:
                meta = json.loads(raw_txt)
            except ValueError:
                skipped += 1
                continue
            if not isinstance(meta, dict):
                skipped += 1
                continue
            tok_in = _safe_int(meta.get("tokensIn"))
            tok_out = _safe_int(meta.get("tokensOut"))
            c_write = _safe_int(meta.get("cacheWrites"))
            c_read = _safe_int(meta.get("cacheReads"))
            input_total = tok_in + c_write + c_read
            if input_total == 0 and tok_out == 0:
                skipped += 1
                continue
            m = sanitize_label(str(meta.get("model") or ""), max_len=48) if meta.get("model") else ""
            if m and m != "turn":
                detected_model = m
            turn_idx += 1
            delta = input_total if turn_idx == 1 else max(0, input_total - running_ctx)
            running_ctx = input_total
            turns.append(
                TurnUsage(
                    turn=turn_idx,
                    event="cline:api_req",
                    model=detected_model or "cline",
                    input_total=input_total,
                    cache_read=c_read,
                    cache_write=c_write,
                    uncached_input=tok_in,
                    output_tokens=tok_out,
                    reasoning_tokens=0,
                    delta_input=delta,
                    estimated=False,
                )
            )
        if turns:
            return ParsedSession(
                session_id=session_id,
                source_label=source_label,
                model=detected_model or "cline",
                turns=turns,
                skipped_lines=skipped,
            )
        return None

    # Format B: Gemini CLI `session-*.json` (`{"messages": [{"type": "gemini", "model": "...", "tokens": {...}}]}`)
    if isinstance(doc, dict) and isinstance(doc.get("messages"), list):
        turn_idx = 0
        for msg in doc["messages"]:
            if not isinstance(msg, dict):
                skipped += 1
                continue
            toks = msg.get("tokens")
            if not isinstance(toks, dict):
                continue
            g_in = _safe_int(toks.get("input"))
            g_out = _safe_int(toks.get("output"))
            g_cache = _safe_int(toks.get("cached"))
            g_thoughts = _safe_int(toks.get("thoughts"))
            if g_in == 0 and g_out == 0 and g_thoughts == 0:
                skipped += 1
                continue
            m = sanitize_label(str(msg.get("model") or ""), max_len=48) if msg.get("model") else ""
            if m and m != "turn":
                detected_model = m
            turn_idx += 1
            delta = g_in if turn_idx == 1 else max(0, g_in - running_ctx)
            running_ctx = g_in
            turns.append(
                TurnUsage(
                    turn=turn_idx,
                    event="gemini:turn",
                    model=detected_model or "gemini-2.5-pro",
                    input_total=g_in,
                    cache_read=min(g_cache, g_in),
                    cache_write=0,
                    uncached_input=max(0, g_in - min(g_cache, g_in)),
                    output_tokens=g_out,
                    reasoning_tokens=g_thoughts,
                    delta_input=delta,
                    estimated=False,
                )
            )
        if turns:
            return ParsedSession(
                session_id=session_id,
                source_label=source_label,
                model=detected_model or "gemini-2.5-pro",
                turns=turns,
                skipped_lines=skipped,
            )
    return None


def parse_jsonl_file(path: Path, *, show_paths: bool = False, max_bytes: int = 25 * 1024 * 1024) -> ParsedSession:
    """Safely read and parse a local JSONL or structured JSON agent session log with a size cap."""
    sid, src = anonymize_session_id(path, show_paths=show_paths)
    size = path.stat().st_size
    if size > max_bytes:
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            raw_text = fh.read(max_bytes)
    else:
        raw_text = path.read_text(encoding="utf-8", errors="replace")
    if path.suffix.lower() == ".json":
        try:
            doc = json.loads(raw_text)
        except ValueError:
            doc = None
        if doc is not None:
            parsed = parse_json_document(doc, session_id=sid, source_label=src)
            if parsed is not None:
                return parsed
    return parse_jsonl_lines(raw_text.splitlines(), session_id=sid, source_label=src)


def discover_jsonl_files(targets: list[Path], *, limit: int = 50, since_days: float | None = None) -> list[Path]:
    """Expand files/directories or auto-discover standard local coding-agent log folders."""
    import time as _time

    found: list[Path] = []
    if targets:
        for t in targets:
            if t.is_file() and t.suffix.lower() in (".jsonl", ".json", ".log"):
                found.append(t)
            elif t.is_dir():
                for pat in ("*.jsonl", "ui_messages.json", "session-*.json"):
                    for p in t.rglob(pat):
                        if p.is_file():
                            found.append(p)
    else:
        home = Path.home()
        for root in (
            home / ".claude" / "projects",
            home / ".codex" / "sessions",
            home / ".config" / "codex" / "sessions",
        ):
            if root.is_dir():
                for p in root.rglob("*.jsonl"):
                    if p.is_file():
                        found.append(p)
        # Auto-discover Cline / Roo Code & Gemini CLI local telemetry logs
        for ext_base in (
            home / ".config" / "Code" / "User" / "globalStorage",
            home / ".config" / "Cursor" / "User" / "globalStorage",
            home / "Library" / "Application Support" / "Code" / "User" / "globalStorage",
            home / "Library" / "Application Support" / "Cursor" / "User" / "globalStorage",
        ):
            for ext_id in ("saoudrizwan.claude-dev", "rooveterinaryinc.roo-cline"):
                tasks_dir = ext_base / ext_id / "tasks"
                if tasks_dir.is_dir():
                    for p in tasks_dir.rglob("ui_messages.json"):
                        if p.is_file():
                            found.append(p)
        gemini_tmp = home / ".gemini" / "tmp"
        if gemini_tmp.is_dir():
            for p in gemini_tmp.rglob("session-*.json"):
                if p.is_file():
                    found.append(p)

    # Deduplicate resolved paths
    deduped: list[Path] = []
    seen_paths: set[Path] = set()
    for p in found:
        rp = p.resolve()
        if rp not in seen_paths:
            seen_paths.add(rp)
            deduped.append(p)
    found = deduped

    if since_days is not None and since_days > 0:
        cutoff = _time.time() - (since_days * 86400.0)
        found = [p for p in found if p.stat().st_mtime >= cutoff]

    # Sort newest first and cap to avoid huge disk scans
    found.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return found[:limit]
