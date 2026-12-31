"""Unit, adversarial, privacy, and E2E CLI tests for tokxray."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tokxray.analyzer import analyze_session, simulate_economics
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


if __name__ == "__main__":
    unittest.main()
