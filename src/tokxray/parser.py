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
    for candidate in (
        obj.get("model"),
        (obj.get("message") or {}).get("model") if isinstance(obj.get("message"), dict) else None,
        (obj.get("response") or {}).get("model") if isinstance(obj.get("response"), dict) else None,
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
                or usage.get("cached_tokens")
                or usage.get("cachedContentTokenCount")
                or prompt_details.get("cached_tokens")
            )
            cache_write = _safe_int(usage.get("cache_creation_input_tokens"))
            is_openai_style = ("prompt_tokens" in usage or "promptTokenCount" in usage) and (
                "cache_read_input_tokens" not in usage
            )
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


def parse_jsonl_file(path: Path, *, show_paths: bool = False, max_bytes: int = 25 * 1024 * 1024) -> ParsedSession:
    """Safely read and parse a local JSONL file with a size cap against runaway dumps."""
    sid, src = anonymize_session_id(path, show_paths=show_paths)
    size = path.stat().st_size
    if size > max_bytes:
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            chunk = fh.read(max_bytes)
        lines = chunk.splitlines()
    else:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    return parse_jsonl_lines(lines, session_id=sid, source_label=src)


def discover_jsonl_files(targets: list[Path], *, limit: int = 50, since_days: float | None = None) -> list[Path]:
    """Expand files/directories or auto-discover standard local coding-agent log folders."""
    import time as _time

    found: list[Path] = []
    if targets:
        for t in targets:
            if t.is_file() and t.suffix.lower() in (".jsonl", ".json", ".log"):
                found.append(t)
            elif t.is_dir():
                for p in t.rglob("*.jsonl"):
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

    if since_days is not None and since_days > 0:
        cutoff = _time.time() - (since_days * 86400.0)
        found = [p for p in found if p.stat().st_mtime >= cutoff]

    # Sort newest first and cap to avoid huge disk scans
    found.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return found[:limit]
