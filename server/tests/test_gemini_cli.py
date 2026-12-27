import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from server.warroom_server.ai import billing, llm_client
from server.warroom_server.transport import ClientSession, RoomManager


class _FakeProcess:
    def __init__(self, returncode: int, stdout: bytes, stderr: bytes = b"") -> None:
        self.returncode = returncode
        self._stdout = stdout
        self._stderr = stderr
        self.killed = False
        self.stdin_received = b""

    async def communicate(self, input_bytes: bytes | None = None):
        self.stdin_received = input_bytes or b""
        return self._stdout, self._stderr

    def kill(self) -> None:
        self.killed = True

    async def wait(self) -> int:
        return self.returncode


class GeminiCliAndRateLimitTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = TemporaryDirectory()
        self._orig_cfg = llm_client.CONFIG_PATH
        llm_client.CONFIG_PATH = Path(self._tmp.name) / "deepseek.ini"
        billing.DAILY_BUDGET.reset()
        for lim in billing.RATE_LIMITERS.values():
            lim.reset()

    def tearDown(self) -> None:
        llm_client.CONFIG_PATH = self._orig_cfg
        billing.DAILY_BUDGET.reset()
        for lim in billing.RATE_LIMITERS.values():
            lim.reset()
        self._tmp.cleanup()

    def _write_ini(
        self,
        *,
        enabled: bool = True,
        command: str = "agy",
        model: str = "gemini-4-neon",
        light_model: str = "gemini-helium",
        rpm: int = 10,
        daily: int = 300,
        per_match: int = 40,
        interval: float = 0.0,
    ) -> None:
        llm_client.CONFIG_PATH.write_text(
            f"""[deepseek]
api_key = sk-test-key
endpoint = https://api.deepseek.com/chat/completions
balance_path = /user/balance
model = deepseek-flash
thinking = enabled
timeout_seconds = 30
budget_yuan = 1.00

[gemini_cli]
enabled = {"true" if enabled else "false"}
command = {command}
model = {model}
light_model = {light_model}
reasoning_effort = high
light_reasoning_effort = low
combat_large_units = 8
timeout_seconds = 30
max_concurrent_ai = 2
max_requests_per_minute = {rpm}
daily_max_requests = {daily}
max_requests_per_match = {per_match}
min_interval_seconds = {interval}
invalid_reply_retries = 1
log_ai_io = true
auto_experience_summary = false
""",
            encoding="utf-8",
        )

    def test_settings_disabled_and_neon_helium_phase_routing(self) -> None:
        self._write_ini(enabled=False)
        with self.assertRaises(llm_client.ModelError) as ctx:
            llm_client.load_settings("gemini_cli")
        self.assertEqual(str(ctx.exception), "disabled")

        self._write_ini(enabled=True, command="agy")
        cfg = llm_client.load_settings("gemini_cli")
        self.assertEqual(cfg.provider, "gemini_cli")
        self.assertEqual(cfg.cli_type, "agy")

        # Flagship Neon for planning & large battles (>= 8 units)
        plan_cfg = cfg.for_phase("PLANNING")
        self.assertEqual(plan_cfg.model, "gemini-4-neon")
        self.assertEqual(plan_cfg.reasoning_effort, "high")

        big_battle_cfg = cfg.for_phase("COMBAT", battle_units=10, my_units=5)
        self.assertEqual(big_battle_cfg.model, "gemini-4-neon")
        self.assertEqual(big_battle_cfg.reasoning_effort, "high")

        # Small own force (< 4 units) even against huge enemy stack routes to fast Helium.
        token_force_cfg = cfg.for_phase("COMBAT", battle_units=15, my_units=1)
        self.assertEqual(token_force_cfg.model, "gemini-helium")
        self.assertEqual(token_force_cfg.reasoning_effort, "low")

        # Fast Helium for small skirmishes (< 8 units), production, and post-match review
        small_battle_cfg = cfg.for_phase("COMBAT", battle_units=4, my_units=2)
        self.assertEqual(small_battle_cfg.model, "gemini-helium")
        self.assertEqual(small_battle_cfg.reasoning_effort, "low")

        prod_cfg = cfg.for_phase("PRODUCTION")
        self.assertEqual(prod_cfg.model, "gemini-helium")
        self.assertEqual(prod_cfg.reasoning_effort, "low")

        review_cfg = cfg.for_phase("REVIEW")
        self.assertEqual(review_cfg.model, "gemini-helium")
        self.assertEqual(review_cfg.reasoning_effort, "low")

    def test_rate_limiter_rpm_daily_and_min_interval(self) -> None:
        lim = billing.RateLimiter()
        ok1, w1 = lim.reserve(rpm_limit=2, daily_limit=3, min_interval=0.5)
        self.assertTrue(ok1)
        self.assertEqual(w1, 0.0)

        ok2, w2 = lim.reserve(rpm_limit=2, daily_limit=3, min_interval=0.5)
        self.assertTrue(ok2)
        self.assertGreater(w2, 0.0)

        # 3rd request within 60s hits RPM cap=2.
        ok3, _ = lim.reserve(rpm_limit=2, daily_limit=3, min_interval=0.0)
        self.assertFalse(ok3)

        # Separate daily cap check.
        lim2 = billing.RateLimiter()
        self.assertTrue(lim2.within_daily(1))
        self.assertTrue(lim2.reserve(rpm_limit=10, daily_limit=1)[0])
        self.assertFalse(lim2.within_daily(1))
        self.assertFalse(lim2.reserve(rpm_limit=10, daily_limit=1)[0])

    async def test_agy_cli_sandbox_gemini_md_and_usage_metadata(self) -> None:
        self._write_ini(enabled=True, command="agy", rpm=5, daily=10, interval=0.0)
        cfg = llm_client.load_settings("gemini_cli").for_phase("PLANNING")

        envelope = {
            "response": '```json\n{"oil_bid": 1, "orders": [], "plan_note": "稳守"}\n```',
            "status": "success",
            "usage_metadata": {
                "prompt_token_count": 2000,
                "cached_content_token_count": 1200,
                "candidates_token_count": 260,
                "thoughts_token_count": 140,
            },
        }
        fake_proc = _FakeProcess(0, json.dumps(envelope).encode("utf-8"))
        captured = {}

        async def fake_exec(*args, **kwargs):
            captured["args"] = args
            captured["cwd"] = kwargs.get("cwd")
            captured["env"] = kwargs.get("env")
            return fake_proc

        with patch("shutil.which", return_value="/home/warroom/.local/bin/agy"), \
             patch("asyncio.create_subprocess_exec", side_effect=fake_exec):
            details = {}
            answer, usage = await llm_client.choose(
                [{"role": "system", "content": "WARROOM_SYS_RULES"}, {"role": "user", "content": '{"round":1}'}],
                cfg,
                details=details,
            )

        self.assertEqual(answer, {"oil_bid": 1, "orders": [], "plan_note": "稳守"})
        self.assertEqual(usage["prompt_tokens"], 2000)
        self.assertEqual(usage["prompt_cache_hit_tokens"], 1200)
        self.assertEqual(usage["prompt_cache_miss_tokens"], 800)
        self.assertEqual(usage["completion_tokens"], 260)
        self.assertEqual(usage["completion_tokens_details"]["reasoning_tokens"], 140)
        self.assertIn("--output-format", captured["args"])
        self.assertIn("json", captured["args"])
        self.assertIn("--model", captured["args"])
        self.assertIn("gemini-4-neon", captured["args"])
        self.assertIn("--effort", captured["args"])
        self.assertIn("high", captured["args"])
        self.assertIn("--print-timeout", captured["args"])
        self.assertIn("30s", captured["args"])
        self.assertIn("-p", captured["args"])
        self.assertNotIn("--dangerously-skip-permissions", captured["args"])

        # Static system prompt must live in content-addressed GEMINI.md inside tool-free sandbox.
        cwd = Path(captured["cwd"])
        self.assertTrue((cwd / "GEMINI.md").exists())
        self.assertEqual((cwd / "GEMINI.md").read_text(encoding="utf-8"), "WARROOM_SYS_RULES")
        sandbox_settings = cwd / ".gemini" / "settings.json"
        self.assertTrue(sandbox_settings.exists())
        parsed_sb = json.loads(sandbox_settings.read_text(encoding="utf-8"))
        self.assertEqual(parsed_sb["coreTools"], [])
        self.assertIn("run_shell_command", parsed_sb["excludeTools"])

        # 429 stderr maps cleanly to rate_limit.
        proc_429 = _FakeProcess(1, b"", b"Error: 429 RESOURCE_EXHAUSTED quota exceeded")
        async def fake_exec_429(*args, **kwargs):
            return proc_429
        with patch("shutil.which", return_value="/home/warroom/.local/bin/agy"), \
             patch("asyncio.create_subprocess_exec", side_effect=fake_exec_429):
            with self.assertRaises(llm_client.ModelError) as exc:
                await llm_client.choose([{"role": "user", "content": "x"}], cfg)
            self.assertEqual(str(exc.exception), "rate_limit")

    async def test_open_source_gemini_cli_uses_system_md_and_stdin(self) -> None:
        self._write_ini(
            enabled=True,
            command="gemini",
            model="gemini-2.5-pro",
            light_model="gemini-2.5-flash",
            rpm=5,
            daily=10,
            interval=0.0,
        )
        cfg = llm_client.load_settings("gemini_cli").for_phase("PRODUCTION")
        self.assertEqual(cfg.cli_type, "gemini")
        self.assertEqual(cfg.model, "gemini-2.5-flash")

        envelope = {
            "response": '{"allocations": {}, "relief_payment": {}, "reserve_reason": "保留"}',
            "stats": {
                "models": {
                    "gemini-2.5-flash": {
                        "tokens": {"prompt": 1200, "cached": 400, "candidates": 150, "thoughts": 80}
                    }
                }
            },
        }
        fake_proc = _FakeProcess(0, json.dumps(envelope).encode("utf-8"))
        captured = {}

        async def fake_exec(*args, **kwargs):
            captured["args"] = args
            captured["cwd"] = kwargs.get("cwd")
            captured["env"] = kwargs.get("env")
            return fake_proc

        with patch("shutil.which", return_value="/usr/bin/gemini"), \
             patch("asyncio.create_subprocess_exec", side_effect=fake_exec):
            answer, usage = await llm_client.choose(
                [{"role": "system", "content": "PROD_RULES"}, {"role": "user", "content": '{"phase":"prod"}'}],
                cfg,
            )

        self.assertEqual(answer["reserve_reason"], "保留")
        self.assertEqual(usage["prompt_tokens"], 1200)
        self.assertEqual(usage["prompt_cache_hit_tokens"], 400)
        self.assertEqual(usage["completion_tokens"], 150)
        self.assertEqual(fake_proc.stdin_received.decode("utf-8"), '{"phase":"prod"}')
        sys_md = Path(captured["env"]["GEMINI_SYSTEM_MD"])
        self.assertTrue(sys_md.exists())
        self.assertEqual(sys_md.read_text(encoding="utf-8"), "PROD_RULES")

    async def test_session_gemini_cli_e2e_hall_and_rate_limit_fallback(self) -> None:
        self._write_ini(enabled=True, command="agy", rpm=1, daily=10, per_match=5, interval=0.0)
        rooms = RoomManager()
        sessions: set[ClientSession] = set()
        sess = ClientSession(player_id="p_gem", room_manager=rooms, session_registry=sessions)
        sess.allow_deepseek = True
        sessions.add(sess)

        envelope = {
            "response": '{"oil_bid": 0, "orders": [], "plan_note": "Neon首轮观察"}',
            "usage_metadata": {
                "prompt_token_count": 500,
                "cached_content_token_count": 100,
                "candidates_token_count": 40,
                "thoughts_token_count": 10,
            },
        }

        async def fake_exec(*args, **kwargs):
            return _FakeProcess(0, json.dumps(envelope).encode("utf-8"))

        with patch("shutil.which", return_value="/home/warroom/.local/bin/agy"), \
             patch("asyncio.create_subprocess_exec", side_effect=fake_exec):
            snap = sess.handle_message({
                "type": "start_solo",
                "country_id": "GER",
                "scenario_id": "eastern_front",
                "solo_ai": True,
                "deepseek": True,
                "ai_provider": "gemini_cli",
                "player_name": "测试员",
            })
            self.assertEqual(snap["state"]["ai_provider"], "gemini_cli")
            self.assertEqual(snap["state"]["deepseek_status"], "thinking")
            self.assertIsNotNone(sess._ai_task)

            # Online hall should show this match as solo_gemini / Gemini AI.
            hall = sess.handle_message({"type": "get_hall_state"})
            self.assertEqual(hall["active_matches"][0]["mode"], "solo_gemini")
            self.assertEqual(hall["online_players"][0]["activity"], "solo_gemini")

            await sess._ai_task
            after = sess.handle_message({"type": "get_state"})["state"]
            self.assertEqual(after["deepseek_status"], "applied")
            self.assertEqual(after["ai_provider"], "gemini_cli")
            self.assertEqual(after["deepseek_usage"]["requests"], 1)
            self.assertEqual(after["deepseek_usage"]["max_requests"], 5)

            # Finish match via surrender -> match_history records solo_gemini!
            end_snap = sess.handle_message({
                "type": "vote_surrender",
                "country_id": "GER",
                "vote_id": "",
                "approve": True,
            })["state"]
            self.assertEqual(end_snap["final_report"]["mode"], "solo_gemini")
            self.assertEqual(end_snap["final_report"]["nations"]["SOV"]["player_name"], "Gemini AI")

    async def test_effort_optional_retry_usage_and_runtime_bin_fallback(self) -> None:
        # 1. Blank/none reasoning_effort must omit --effort for all phases (including combat_large).
        llm_client.CONFIG_PATH.write_text(
            """[gemini_cli]
enabled = true
command = agy
model = gemini-4-neon
light_model = gemini-helium
reasoning_effort =
light_reasoning_effort = none
combat_large_units = 8
timeout_seconds = 30
max_requests_per_minute = 10
daily_max_requests = 100
min_interval_seconds = 0
""",
            encoding="utf-8",
        )
        cfg = llm_client.load_settings("gemini_cli")
        for phase, units in (("PLANNING", 0), ("COMBAT", 12), ("COMBAT", 4), ("PRODUCTION", 0), ("REVIEW", 0)):
            self.assertIsNone(cfg.for_phase(phase, battle_units=units).reasoning_effort)

        # 2. runtime/bin/agy fallback when shutil.which returns None.
        runtime_agy = llm_client.CONFIG_PATH.parent / "bin" / "agy"
        runtime_agy.parent.mkdir(parents=True, exist_ok=True)
        runtime_agy.write_text("#!/bin/sh\n", encoding="utf-8")

        # 3. When --effort is configured and agy rejects it, auto-retry once without --effort
        #    and parse agy's real usage keys (input_tokens, output_tokens, thinking_tokens, cache_read_tokens).
        self._write_ini(enabled=True, command="agy", rpm=10, daily=20, interval=0.0)
        plan_cfg = llm_client.load_settings("gemini_cli").for_phase("PLANNING")
        calls = []

        err_json = {
            "status": "ERROR",
            "response": "",
            "error": 'invalid model selection (--model "gemini-4-neon" --effort "high"): --effort is not supported for model "gemini-4-neon"',
        }
        ok_json = {
            "status": "SUCCESS",
            "response": '{"oil_bid": 2, "orders": [], "plan_note": "稳住防线"}',
            "usage": {
                "input_tokens": 1500,
                "output_tokens": 300,
                "thinking_tokens": 120,
                "cache_read_tokens": 900,
                "total_tokens": 1800,
            },
        }

        async def fake_exec(*args, **kwargs):
            calls.append(args)
            if "--effort" in args:
                return _FakeProcess(
                    1,
                    json.dumps(err_json).encode("utf-8"),
                    b'error: invalid model selection (--model "gemini-4-neon" --effort "high"): --effort is not supported for model "gemini-4-neon"',
                )
            return _FakeProcess(0, json.dumps(ok_json).encode("utf-8"))

        with patch("shutil.which", return_value=None), \
             patch("asyncio.create_subprocess_exec", side_effect=fake_exec):
            answer, usage = await llm_client.choose(
                [{"role": "system", "content": "SYS"}, {"role": "user", "content": "{}"}],
                plan_cfg,
            )

        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0][0], str(runtime_agy))
        self.assertIn("--effort", calls[0])
        self.assertNotIn("--effort", calls[1])
        self.assertEqual(answer, {"oil_bid": 2, "orders": [], "plan_note": "稳住防线"})
        self.assertEqual(usage["prompt_tokens"], 1500)
        self.assertEqual(usage["prompt_cache_hit_tokens"], 900)
        self.assertEqual(usage["prompt_cache_miss_tokens"], 600)
        self.assertEqual(usage["completion_tokens"], 300)
        self.assertEqual(usage["completion_tokens_details"]["reasoning_tokens"], 120)


if __name__ == "__main__":
    unittest.main()
