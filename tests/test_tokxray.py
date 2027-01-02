"""Unit, adversarial, privacy, and E2E CLI tests for tokxray."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tokxray.analyzer import analyze_session, compare_sessions, simulate_economics, whatif_matrix
from tokxray.demo import generate_demo_sessions
from tokxray.html_report import render_html_report
from tokxray.parser import parse_jsonl_file, parse_jsonl_lines
from tokxray.pricing import resolve_rate


class TestTokxrayCore(unittest.TestCase):
    def test_anthropic_and_openai_schemas_and_cache_breaks(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            files = generate_demo_sessions(Path(td))
            self.assertEqual(len(files), 3)

            # 1. Runaway debug (Claude schema): must detect T12, T21 breaks & T4 pytest dump as #1 amplifier
            s_runaway = parse_jsonl_file(files[0])
            r_runaway = analyze_session(s_runaway)
            self.assertEqual(r_runaway.turn_count, 30)
            self.assertEqual(r_runaway.cache_break_turns, [12, 21])
            self.assertGreater(r_runaway.amplification_ratio, 10.0)
            self.assertEqual(r_runaway.top_amplifiers[0].turn, 4)
            self.assertEqual(r_runaway.top_amplifiers[0].event, "tool:pytest_raw_dump")
            self.assertGreater(r_runaway.cache_break_penalty_usd, 0.25)

            # 2. Cache thrash (OpenAI schema): reasoning separated from completion_tokens
            s_thrash = parse_jsonl_file(files[1])
            r_thrash = analyze_session(s_thrash)
            self.assertEqual(r_thrash.turn_count, 20)
            self.assertEqual(r_thrash.cache_break_turns, [5, 10, 15, 20])
            self.assertEqual(r_thrash.turns[0].output_tokens, 500)
            self.assertEqual(r_thrash.turns[0].reasoning_tokens, 900)

            # 3. Clean session: 0 breaks, high hit rate
            s_clean = parse_jsonl_file(files[2])
            r_clean = analyze_session(s_clean)
            self.assertEqual(r_clean.cache_break_count, 0)
            self.assertGreater(r_clean.avg_cache_hit_rate, 0.85)

    def test_privacy_never_leaks_prompt_content_or_secrets(self) -> None:
        secret = "sk-ant-api03-SUPERSECRET-TOKEN-999999"
        lines = [
            json.dumps(
                {
                    "role": "user",
                    "content": f"Please debug my key {secret} in /home/alice/private/.env",
                }
            ),
            json.dumps(
                {
                    "role": "assistant",
                    "content": f"Here is the fixed config referencing {secret}",
                    "usage": {"input_tokens": 5000, "cache_read_input_tokens": 0, "output_tokens": 300},
                }
            ),
            json.dumps(
                {
                    "event": "tool:bash <script>alert(1)</script> " + secret,
                    "usage": {"input_tokens": 800, "cache_read_input_tokens": 4800, "output_tokens": 250},
                }
            ),
        ]
        sess = parse_jsonl_lines(lines, session_id="priv-test", source_label="<redacted>/priv.jsonl")
        rep = analyze_session(sess)
        html_out = render_html_report([rep])
        payload_json = json.dumps(rep.to_dict(), ensure_ascii=False)
        self.assertNotIn(secret, html_out)
        self.assertNotIn(secret, payload_json)
        self.assertNotIn("<script>alert(1)</script>", html_out)
        self.assertIn("connect-src 'none'", html_out)

    def test_adversarial_malformed_jsonl_and_negative_values(self) -> None:
        bad_lines = [
            "",
            "{not valid json",
            "[]",
            "12345",
            json.dumps({"usage": {"input_tokens": -999, "output_tokens": "NaN"}}),
            json.dumps({"usage": {"input_tokens": 1000, "cache_read_input_tokens": 500, "output_tokens": 100}}),
        ]
        sess = parse_jsonl_lines(bad_lines)
        self.assertEqual(len(sess.turns), 1)
        self.assertGreaterEqual(sess.skipped_lines, 4)
        rep = analyze_session(sess)
        self.assertEqual(rep.turn_count, 1)
        self.assertGreater(rep.total_cost_usd, 0.0)

    def test_budget_and_cache_hit_gates(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            files = generate_demo_sessions(Path(td))
            sess = parse_jsonl_file(files[0])
            rep_fail = analyze_session(sess, budget_usd=0.50, min_cache_hit=95.0)
            self.assertFalse(rep_fail.gate_passed)
            self.assertEqual(len(rep_fail.gate_failures), 2)

            rep_pass = analyze_session(sess, budget_usd=100.0, min_cache_hit=50.0)
            self.assertTrue(rep_pass.gate_passed)

    def test_simulator_and_pricing_overrides(self) -> None:
        rate = resolve_rate(preset="deepseek", out_price=2.0)
        self.assertAlmostEqual(rate.output_per_m, 2.0)
        sim = simulate_economics(turns=30, cache_breaks=2, compress_pct=70.0, rate=rate)
        self.assertGreater(sim["current"]["total_cost_usd"], sim["optimized"]["total_cost_usd"])
        self.assertGreater(sim["savings_pct"], 10.0)

    def test_cli_end_to_end(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td) / "demo"
            html_file = Path(td) / "report.html"
            proc = subprocess.run(
                [sys.executable, "-m", "tokxray", "demo", "--out-dir", str(out_dir), "--html", str(html_file), "--json"],
                check=False,
                capture_output=True,
                text=True,
                timeout=20,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            data = json.loads(proc.stdout)
            self.assertEqual(len(data["sessions"]), 3)
            self.assertTrue(html_file.is_file())
            self.assertIn("connect-src 'none'", html_file.read_text(encoding="utf-8"))

            # Budget gate exit code 2
            gate = subprocess.run(
                [sys.executable, "-m", "tokxray", "xray", str(out_dir), "--budget", "0.05"],
                check=False,
                capture_output=True,
                text=True,
                timeout=20,
            )
            self.assertEqual(gate.returncode, 2)

            # What-If multi-tier matrix & A/B compare CLI
            wi = subprocess.run(
                [sys.executable, "-m", "tokxray", "whatif", str(out_dir / "session-runaway-debug.jsonl"), "--json"],
                check=False,
                capture_output=True,
                text=True,
                timeout=20,
            )
            self.assertEqual(wi.returncode, 0, msg=wi.stderr)
            wi_data = json.loads(wi.stdout)
            self.assertGreaterEqual(len(wi_data["matrix"]), 6)

            cmp_proc = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "tokxray",
                    "compare",
                    str(out_dir / "session-runaway-debug.jsonl"),
                    str(out_dir / "session-clean-feature.jsonl"),
                    "--json",
                ],
                check=False,
                capture_output=True,
                text=True,
                timeout=20,
            )
            self.assertEqual(cmp_proc.returncode, 0, msg=cmp_proc.stderr)
            cmp_data = json.loads(cmp_proc.stdout)
            self.assertEqual(cmp_data["delta"]["verdict"], "CHEAPER")

    def test_streaming_message_id_deduplication_and_whatif_compare(self) -> None:
        # Simulate Claude Code streaming chunks with identical message.id
        lines = [
            json.dumps({"message": {"id": "msg_01", "role": "assistant", "usage": {"input_tokens": 10000, "cache_read_input_tokens": 0, "output_tokens": 120}}}),
            json.dumps({"message": {"id": "msg_01", "role": "assistant", "usage": {"input_tokens": 10000, "cache_read_input_tokens": 0, "output_tokens": 640}}}),
            json.dumps({"message": {"id": "msg_02", "role": "assistant", "usage": {"input_tokens": 1200, "cache_read_input_tokens": 9800, "output_tokens": 410}}}),
        ]
        sess = parse_jsonl_lines(lines, session_id="stream-test")
        self.assertEqual(len(sess.turns), 2)
        self.assertEqual(sess.deduped_chunks, 1)
        self.assertEqual(sess.turns[0].output_tokens, 640)

        matrix = whatif_matrix(sess)
        self.assertEqual(matrix[0]["preset"], "deepseek")
        self.assertGreater(matrix[-1]["total_cost_usd"], matrix[0]["total_cost_usd"])

        ra = analyze_session(sess, preset="opus")
        rb = analyze_session(sess, preset="deepseek")
        diff = compare_sessions(ra, rb)
        self.assertEqual(diff["delta"]["verdict"], "CHEAPER")
        self.assertLess(diff["delta"]["cost_pct"], -80.0)

    def test_webui_payload_builder_is_strict_and_complete(self) -> None:
        from tokxray.webui import build_ui_payload

        with tempfile.TemporaryDirectory() as td:
            files = generate_demo_sessions(Path(td))
            pairs = []
            for f in files:
                s = parse_jsonl_file(f)
                pairs.append((s, analyze_session(s)))
            payload = build_ui_payload(pairs)
            self.assertEqual(len(payload["sessions"]), 3)
            self.assertIn("sonnet", payload["rates"])
            self.assertGreaterEqual(len(payload["sessions"][0]["whatif"]), 8)

    def test_large_session_svg_bucketing_stays_compact(self) -> None:
        lines = [
            json.dumps({"usage": {"input_tokens": 1000 + i * 50, "cache_read_input_tokens": 0 if i == 0 else i * 45, "output_tokens": 100}})
            for i in range(600)
        ]
        sess = parse_jsonl_lines(lines, session_id="large-600")
        rep = analyze_session(sess)
        html_out = render_html_report([rep])
        self.assertLess(len(html_out), 40_000)
        self.assertLessEqual(html_out.count("<rect "), 160)

    def test_sort_since_and_daily_rollup_cli(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td) / "demo"
            generate_demo_sessions(out_dir)
            p_sort = subprocess.run(
                [sys.executable, "-m", "tokxray", "xray", str(out_dir), "--since", "1", "--sort", "cost", "--json"],
                check=False,
                capture_output=True,
                text=True,
                timeout=20,
            )
            self.assertEqual(p_sort.returncode, 0, msg=p_sort.stderr)
            sessions = json.loads(p_sort.stdout)["sessions"]
            costs = [s["total_cost_usd"] for s in sessions]
            self.assertEqual(costs, sorted(costs, reverse=True))

            p_daily = subprocess.run(
                [sys.executable, "-m", "tokxray", "xray", str(out_dir), "--daily"],
                check=False,
                capture_output=True,
                text=True,
                timeout=20,
            )
            self.assertEqual(p_daily.returncode, 0, msg=p_daily.stderr)
            self.assertIn("Daily Rollup", p_daily.stdout)
            self.assertIn("sessions= 3", p_daily.stdout)

    def test_codex_cli_rollout_jsonl_and_heartbeat_dedup(self) -> None:
        lines = [
            json.dumps({"type": "turn_context", "payload": {"model": "gpt-5-codex"}}),
            json.dumps({
                "type": "event_msg",
                "payload": {
                    "type": "token_count",
                    "info": {
                        "total_token_usage": {"input_tokens": 12000, "cached_input_tokens": 8000, "output_tokens": 500, "reasoning_output_tokens": 200},
                        "last_token_usage": {"input_tokens": 12000, "cached_input_tokens": 8000, "output_tokens": 500, "reasoning_output_tokens": 200},
                    },
                },
            }),
            # Duplicate heartbeat snapshot with identical total_token_usage must be deduplicated
            json.dumps({
                "type": "event_msg",
                "payload": {
                    "type": "token_count",
                    "info": {
                        "total_token_usage": {"input_tokens": 12000, "cached_input_tokens": 8000, "output_tokens": 500, "reasoning_output_tokens": 200},
                        "last_token_usage": {"input_tokens": 12000, "cached_input_tokens": 8000, "output_tokens": 500, "reasoning_output_tokens": 200},
                    },
                },
            }),
            json.dumps({
                "type": "event_msg",
                "payload": {
                    "type": "token_count",
                    "info": {
                        "total_token_usage": {"input_tokens": 28000, "cached_input_tokens": 22000, "output_tokens": 900, "reasoning_output_tokens": 350},
                        "last_token_usage": {"input_tokens": 16000, "cached_input_tokens": 14000, "output_tokens": 400, "reasoning_output_tokens": 150},
                    },
                },
            }),
        ]
        sess = parse_jsonl_lines(lines, session_id="codex-rollout")
        self.assertEqual(sess.model, "gpt-5-codex")
        self.assertEqual(len(sess.turns), 2)
        self.assertEqual(sess.deduped_chunks, 1)
        self.assertEqual(sess.turns[0].cache_read, 8000)
        self.assertEqual(sess.turns[0].reasoning_tokens, 200)
        self.assertEqual(sess.turns[0].output_tokens, 300)
        self.assertEqual(sess.turns[1].input_total, 16000)

    def test_cline_ui_messages_and_gemini_cli_session_json_and_stdin(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cline_path = root / "ui_messages.json"
            cline_path.write_text(
                json.dumps([
                    {"ts": 1, "type": "say", "say": "text", "text": "TOP_SECRET_USER_PROMPT_MUST_NOT_LEAK"},
                    {
                        "ts": 2,
                        "type": "say",
                        "say": "api_req_started",
                        "text": json.dumps({"request": "SECRET_CODE", "tokensIn": 2000, "tokensOut": 400, "cacheWrites": 10000, "cacheReads": 0, "model": "claude-sonnet-4-5"}),
                    },
                    {
                        "ts": 3,
                        "type": "say",
                        "say": "api_req_started",
                        "text": json.dumps({"request": "SECRET_CODE_2", "tokensIn": 1500, "tokensOut": 300, "cacheWrites": 0, "cacheReads": 12000, "model": "claude-sonnet-4-5"}),
                    },
                ]),
                encoding="utf-8",
            )
            gemini_path = root / "session-2026-12-31.json"
            gemini_path.write_text(
                json.dumps({
                    "sessionId": "g-1",
                    "messages": [
                        {"type": "user", "content": "SECRET_GEMINI_PROMPT"},
                        {"type": "gemini", "model": "gemini-2.5-pro", "tokens": {"input": 15000, "output": 500, "cached": 12000, "thoughts": 900}},
                    ],
                }),
                encoding="utf-8",
            )

            csess = parse_jsonl_file(cline_path)
            self.assertEqual(len(csess.turns), 2)
            self.assertEqual(csess.turns[1].cache_read, 12000)
            crep_json = json.dumps(analyze_session(csess).to_dict())
            self.assertNotIn("TOP_SECRET_USER_PROMPT", crep_json)
            self.assertNotIn("SECRET_CODE", crep_json)

            gsess = parse_jsonl_file(gemini_path)
            self.assertEqual(len(gsess.turns), 1)
            self.assertEqual(gsess.model, "gemini-2.5-pro")
            self.assertEqual(gsess.turns[0].reasoning_tokens, 900)

            # Directory discovery finds both ui_messages.json and session-*.json
            p_dir = subprocess.run(
                [sys.executable, "-m", "tokxray", "xray", str(root), "--json"],
                check=False,
                capture_output=True,
                text=True,
                timeout=20,
            )
            self.assertEqual(p_dir.returncode, 0, msg=p_dir.stderr)
            self.assertEqual(len(json.loads(p_dir.stdout)["sessions"]), 2)

            # Stdin piping `tokxray xray -`
            stdin_payload = json.dumps({"model": "deepseek-chat", "usage": {"prompt_tokens": 10000, "prompt_tokens_details": {"cached_tokens": 8000}, "completion_tokens": 300}}) + "\n"
            p_stdin = subprocess.run(
                [sys.executable, "-m", "tokxray", "xray", "-", "--json"],
                input=stdin_payload,
                check=False,
                capture_output=True,
                text=True,
                timeout=20,
            )
            self.assertEqual(p_stdin.returncode, 0, msg=p_stdin.stderr)
            self.assertEqual(json.loads(p_stdin.stdout)["sessions"][0]["turn_count"], 1)

    def test_codex_compact_and_empty_total_token_usage(self) -> None:
        lines = [
            json.dumps({"type": "turn_context", "payload": {"model": "gpt-5.4-codex"}}),
            # Compact total_token_usage with only total_tokens
            json.dumps({"type": "event_msg", "payload": {"type": "token_count", "info": {"total_token_usage": {"total_tokens": 2500}, "last_token_usage": {"input_tokens": 2000, "cached_input_tokens": 1000, "output_tokens": 500}}}}),
            # Duplicate heartbeat with identical total_tokens must be skipped
            json.dumps({"type": "event_msg", "payload": {"type": "token_count", "info": {"total_token_usage": {"total_tokens": 2500}, "last_token_usage": {"input_tokens": 2000, "cached_input_tokens": 1000, "output_tokens": 500}}}}),
            # Next turn with incremented total_tokens must NOT be dropped
            json.dumps({"type": "event_msg", "payload": {"type": "token_count", "info": {"total_token_usage": {"total_tokens": 5200}, "last_token_usage": {"input_tokens": 2300, "cached_input_tokens": 1500, "output_tokens": 400}}}}),
            # Empty total_token_usage must never collide on all-zero tuple
            json.dumps({"type": "event_msg", "payload": {"type": "token_count", "info": {"total_token_usage": {}, "last_token_usage": {"input_tokens": 2600, "cached_input_tokens": 1800, "output_tokens": 300}}}}),
            json.dumps({"type": "event_msg", "payload": {"type": "token_count", "info": {"total_token_usage": {}, "last_token_usage": {"input_tokens": 2900, "cached_input_tokens": 2000, "output_tokens": 350}}}}),
        ]
        sess = parse_jsonl_lines(lines, session_id="codex-compact")
        self.assertEqual(len(sess.turns), 4)
        self.assertEqual(sess.deduped_chunks, 1)

    def test_mcp_schema_audit_and_ci_gate(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            tools_path = root / "tools.json"
            payload = {
                "tools": [
                    {
                        "name": "github_huge_tool",
                        "description": "A very verbose GitHub tool description " * 40,
                        "inputSchema": {
                            "type": "object",
                            "properties": {f"p{i}": {"type": "string", "description": "desc " * 15} for i in range(12)},
                        },
                    },
                    {
                        "name": "read_file",
                        "description": "Read a file.",
                        "inputSchema": {"type": "object", "properties": {"path": {"type": "string"}}},
                    },
                ]
            }
            tools_path.write_text(json.dumps(payload), encoding="utf-8")

            p_ok = subprocess.run(
                [sys.executable, "-m", "tokxray", "mcp", str(tools_path), "--json"],
                check=False,
                capture_output=True,
                text=True,
                timeout=20,
            )
            self.assertEqual(p_ok.returncode, 0, msg=p_ok.stderr)
            out = json.loads(p_ok.stdout)["mcp"]
            self.assertEqual(out["mode"], "schema")
            self.assertEqual(out["total_tools"], 2)
            self.assertGreaterEqual(out["heavy_tool_count"], 1)
            self.assertEqual(out["tools"][0]["name"], "github_huge_tool")
            self.assertEqual(out["tools"][0]["param_count"], 12)

            # CI gate exits 2 when over --max-tokens
            p_fail = subprocess.run(
                [sys.executable, "-m", "tokxray", "mcp", str(tools_path), "--max-tokens", "100"],
                check=False,
                capture_output=True,
                text=True,
                timeout=20,
            )
            self.assertEqual(p_fail.returncode, 2)
            self.assertIn("GATE:", p_fail.stdout)

    def test_mcp_config_discovery_redacts_all_secrets(self) -> None:
        from tokxray.mcp_audit import audit_mcp_targets

        with tempfile.TemporaryDirectory() as td:
            fake_home = Path(td) / "home"
            fake_cwd = Path(td) / "proj"
            (fake_home / ".codex").mkdir(parents=True)
            fake_cwd.mkdir(parents=True)

            secret_tok = "SECRET_SHOULD_NEVER_LEAK_998877"
            secret_hdr = "Bearer TOP_SECRET_HEADER_554433"
            (fake_home / ".claude.json").write_text(
                json.dumps(
                    {
                        "mcpServers": {
                            "github": {
                                "command": "npx",
                                "args": ["-y", "@modelcontextprotocol/server-github"],
                                "env": {"GITHUB_PERSONAL_ACCESS_TOKEN": secret_tok},
                            },
                            "disabled-srv": {"disabled": True, "command": "noop"},
                        },
                        "projects": {
                            "/tmp/demo": {
                                "mcpServers": {
                                    "custom-internal": {
                                        "url": "https://internal.example.invalid/mcp",
                                        "headers": {"Authorization": secret_hdr},
                                    }
                                }
                            }
                        },
                    }
                ),
                encoding="utf-8",
            )
            (fake_home / ".codex" / "config.toml").write_text(
                '[mcp_servers.playwright]\ncommand = "npx"\n[mcp_servers.playwright.env]\nAPI_KEY = "' + secret_tok + '"\n',
                encoding="utf-8",
            )
            (fake_cwd / ".mcp.json").write_text(
                json.dumps({"mcpServers": {"postgres": {"command": "uvx", "args": ["mcp-server-postgres"]}}}),
                encoding="utf-8",
            )

            rep = audit_mcp_targets([], cwd=fake_cwd, home=fake_home)
            self.assertEqual(rep.mode, "config")
            names = {s.name for s in rep.servers}
            self.assertEqual(names, {"github", "custom-internal", "playwright", "postgres"})
            self.assertNotIn("disabled-srv", names)
            serialized = json.dumps(rep.to_dict())
            self.assertNotIn(secret_tok, serialized)
            self.assertNotIn(secret_hdr, serialized)
            self.assertNotIn("internal.example.invalid", serialized)
            self.assertGreater(rep.total_tokens, 30000)

    def test_mcp_profile_overrides_for_json_and_codex(self) -> None:
        from tokxray.mcp_audit import audit_mcp_targets

        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            profiles = home / ".config" / "tokxray" / "mcp-profiles.json"
            profiles.parent.mkdir(parents=True)
            profiles.write_text(json.dumps({
                "team": {"tools": 3, "tokens": 600},
                "TEAM-GITHUB": {"tools": 5, "tokens": 910},
            }), encoding="utf-8")
            (home / ".mcp.json").write_text('{"mcpServers":{"team-github-prod":{}}}', encoding="utf-8")
            (home / ".codex").mkdir()
            (home / ".codex" / "config.toml").write_text("[mcp_servers.my-team]\n", encoding="utf-8")

            report = audit_mcp_targets([], home=home, cwd=home, max_tokens=1509)
            self.assertEqual(
                [(s.name, s.tool_count, s.tokens, s.basis) for s in report.servers],
                [("team-github-prod", 5, 910, "user_override"), ("my-team", 3, 600, "user_override")],
            )
            self.assertEqual((report.total_tools, report.total_tokens), (8, 1510))
            self.assertFalse(report.gate_passed)

    def test_mcp_profiles_ignore_bad_entries_and_match_only_server_names(self) -> None:
        from tokxray.mcp_audit import audit_mcp_targets

        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            profiles = home / ".config" / "tokxray" / "mcp-profiles.json"
            profiles.parent.mkdir(parents=True)
            profiles.write_text(json.dumps({
                " ": {"tools": 1, "tokens": 1},
                "bad-bool": {"tools": True, "tokens": 10},
                "bad-type": {"tools": 4, "tokens": "50"},
                "bad-count": {"tools": -1, "tokens": 10},
                "bad-large": {"tools": 2, "tokens": 10**400},
                "bad-empty": {},
                "bad-list": [2, 3],
                "private-marker": {"tools": 10, "tokens": 999},
                "valid": {"tools": 7, "tokens": 550},
            }), encoding="utf-8")
            config = home / "client.json"
            servers = {f"bad-{kind}": {} for kind in ("bool", "type", "count", "large", "empty", "list")}
            servers["valid"] = {}
            servers["neutral"] = {
                "command": "private-marker",
                "args": ["private-marker"],
                "env": {"KEY": "private-marker"},
                "headers": {"X-Test": "private-marker"},
            }
            config.write_text(json.dumps({"mcpServers": servers}), encoding="utf-8")
            report = audit_mcp_targets([config], home=home)
            counts = {s.name: (s.tool_count, s.tokens) for s in report.servers}
            self.assertEqual(counts.pop("valid"), (7, 550))
            self.assertEqual(counts, {name: (8, 3500) for name in servers if name != "valid"})
            self.assertNotIn("private-marker", json.dumps(report.to_dict()))

    def test_mcp_missing_or_malformed_profiles_keep_catalog_estimates(self) -> None:
        from tokxray.mcp_audit import audit_mcp_targets

        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            profiles = home / ".config" / "tokxray" / "mcp-profiles.json"
            profiles.parent.mkdir(parents=True)
            config = home / "client.json"
            config.write_text('{"servers":{"github":{}}}', encoding="utf-8")
            for content in (None, b"{", b"[]", b"null", b"\xff", b"[" * 2000 + b"]" * 2000):
                with self.subTest(size=len(content) if content else 0):
                    if content is not None:
                        profiles.write_bytes(content)
                    report = audit_mcp_targets([config], home=home)
                    self.assertEqual((report.servers[0].basis, report.total_tokens), ("catalog_ref", 18500))

    def test_mcp_demo_and_stdin_openai_tools(self) -> None:
        p_demo = subprocess.run(
            [sys.executable, "-m", "tokxray", "mcp", "--demo", "--markdown"],
            check=False,
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(p_demo.returncode, 0, msg=p_demo.stderr)
        self.assertIn("github_create_or_update_pull_request_review", p_demo.stdout)

        openai_tools = [
            {
                "type": "function",
                "function": {
                    "name": "query_sql",
                    "description": "Execute read-only SQL query.",
                    "parameters": {"type": "object", "properties": {"sql": {"type": "string"}}},
                },
            }
        ]
        p_in = subprocess.run(
            [sys.executable, "-m", "tokxray", "mcp", "-", "--json"],
            input=json.dumps(openai_tools),
            check=False,
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(p_in.returncode, 0, msg=p_in.stderr)
        self.assertEqual(json.loads(p_in.stdout)["mcp"]["tools"][0]["name"], "query_sql")

    def test_webui_payload_includes_mcp_report(self) -> None:
        from tokxray import __version__
        from tokxray.mcp_audit import audit_mcp_tools, build_demo_mcp_tools
        from tokxray.webui import build_ui_payload

        mcp_rep = audit_mcp_tools(build_demo_mcp_tools())
        payload = build_ui_payload([], mcp_report=mcp_rep)
        self.assertEqual(payload["version"], __version__)
        self.assertIsNotNone(payload["mcp"])
        self.assertEqual(payload["mcp"]["total_tools"], 5)

    def test_xray_csv_and_github_step_summary_export(self) -> None:
        import os

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            demo_dir = root / "demo"
            csv_path = root / "turns.csv"
            gh_sum = root / "step_summary.md"
            p_demo = subprocess.run(
                [sys.executable, "-m", "tokxray", "demo", "--out-dir", str(demo_dir), "--json"],
                check=False,
                capture_output=True,
                text=True,
                timeout=20,
            )
            self.assertEqual(p_demo.returncode, 0, msg=p_demo.stderr)

            env = {**os.environ, "GITHUB_STEP_SUMMARY": str(gh_sum)}
            p_xray = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "tokxray",
                    "xray",
                    str(demo_dir),
                    "--csv",
                    str(csv_path),
                    "--github-summary",
                ],
                check=False,
                env=env,
                capture_output=True,
                text=True,
                timeout=20,
            )
            self.assertEqual(p_xray.returncode, 0, msg=p_xray.stderr)
            csv_lines = csv_path.read_text(encoding="utf-8").splitlines()
            self.assertTrue(csv_lines[0].startswith("session_id,model,turn,"))
            self.assertGreater(len(csv_lines), 10)
            sum_txt = gh_sum.read_text(encoding="utf-8")
            self.assertIn("Token Economics Report", sum_txt)
            self.assertIn("PASS", sum_txt)

            # Also verify `tokxray mcp --demo --github-summary` appends cleanly and honors --max-tokens gate
            p_mcp = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "tokxray",
                    "mcp",
                    "--demo",
                    "--max-tokens",
                    "500",
                    "--github-summary",
                ],
                check=False,
                env=env,
                capture_output=True,
                text=True,
                timeout=20,
            )
            self.assertEqual(p_mcp.returncode, 2)
            sum_txt2 = gh_sum.read_text(encoding="utf-8")
            self.assertIn("Context Tax Audit", sum_txt2)
            self.assertIn("FAIL", sum_txt2)


if __name__ == "__main__":
    unittest.main()
