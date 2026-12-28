import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from server.tests.test_engine_and_server import _encode_client_frame
from server.warroom_server.ai import llm_client
from server.warroom_server.ai.billing import DAILY_BUDGET, Meter
from server.warroom_server.ai.decision import Decision
from server.warroom_server.transport import ClientSession, read_ws_frame, start_ws_server


def answer(messages, cfg, *, details=None):
    data = json.loads(messages[1]["content"])
    if data["phase"] == "PLANNING":
        return {"orders": [], "oil_bid": 2}, None
    if data["phase"] == "COMBAT":
        b = data["battle"]
        forces = b["forces"][data["country"]]
        return {"stances": {t: {opts[0]: forces[t]} for t, opts in b["allowed"].items()}}, None
    return {"allocations": {"R1": {"arm": 2, "bmr": 1}, "R7": {"inf": 2}, "R2": {"inf": 2}},
            "relief_payment": {}, "reserve_reason": ""}, None


class DeepSeekTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.config = Path(temp.name) / "deepseek.ini"
        self.template = Path(__file__).parents[1].joinpath("deepseek.example.ini").read_text(encoding="utf-8")
        self.template = self.template.replace("timeout_seconds = 120", "timeout_seconds = 5")
        self.template = self.template.replace("api_key =", "api_key = fake-private-key")
        self.config.write_text(self.template, encoding="utf-8")
        path = patch.object(llm_client, "CONFIG_PATH", self.config)
        path.start()
        self.addCleanup(path.stop)
        balance = patch.object(llm_client, "balance", return_value=(5000000000, True))
        self.balance = balance.start()
        self.addCleanup(balance.stop)
        self.session = ClientSession()
        self.session.allow_deepseek = True
        # Block real network access even if the developer has a configured key.
        http = patch.object(llm_client.http.client, "HTTPSConnection")
        self.connection = http.start()
        self.addCleanup(http.stop)
        self.addCleanup(self.session.cancel_ai)
        DAILY_BUDGET.reset()
        self.addCleanup(DAILY_BUDGET.reset)

    async def asyncTearDown(self):
        from server.warroom_server.transport import _BACKGROUND_SUMMARY_TASKS
        task = self.session._ai_task
        self.session.cancel_ai()
        if task is not None:
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
        for bg in list(_BACKGROUND_SUMMARY_TASKS):
            bg.cancel()
            try:
                await bg
            except (asyncio.CancelledError, Exception):
                pass

    def send(self, kind, **data):
        return self.session.handle_message({"type": kind, "country_id": "GER", **data})

    def start(self):
        return self.send("start_solo", solo_ai=True, deepseek=True)["state"]

    def read_log(self):
        file = self.config.parent / "logs" / "ai" / (self.session.engine.state.match_id + ".json")
        text = file.read_text(encoding="utf-8")
        for private in ("fake-private-key", "Authorization", "total_balance"):
            self.assertNotIn(private, text)
        rows = json.loads(text)
        self.assertIsInstance(rows, list)
        return rows

    def read_report(self):
        path = self.config.parent / "logs" / "ai" / (self.session.engine.state.match_id + ".md")
        text = path.read_text(encoding="utf-8")
        for private in ("fake-private-key", "Authorization", "total_balance"):
            self.assertNotIn(private, text)
        return text

    async def open_battle(self, *, patch_combat=None):
        with patch.object(llm_client, "choose", return_value=(
                {"oil_bid": 1, "orders": [{"unit_id": "23", "to_tile_id": "G7"}]}, None)):
            self.start()
            self.send("submit_planning")
            await self.session._ai_task
        if patch_combat is not None:
            with patch_combat as provider:
                self.send("pick_turn_order_slot", slot_index=self.session.engine.state.turn_order.index(None))
                self.send("combat_open_session", tile_id="G7")
                return provider
        self.send("pick_turn_order_slot", slot_index=self.session.engine.state.turn_order.index(None))
        self.send("combat_open_session", tile_id="G7")
        return None

    async def test_combat_split_private_and_logged(self):
        choice = {"stances": {"inf": {"进攻": 3, "防御": 1}, "arm": {"进攻": 2}, "art": {"防空": 1}}}
        with patch.object(llm_client, "choose", return_value=(choice, None)) as provider:
            await self.open_battle()
            # Precomputation starts immediately on entering COMBAT, with thinking disabled.
            self.assertIsNotNone(self.session._ai_task)
            before = Decision(self.session.engine.state, "SOV", "G7").messages()
            self.send("combat_set_stance", tile_id="G7", updates=[
                dict(troop="inf", from_stance="防御", to_stance="进攻", count=2)])
            await self.session._ai_task
            provider.assert_awaited_once()
            self.assertEqual(provider.call_args.args[0], before)
            # Major battle (>=8 units) auto-enables low reasoning under default combat_thinking = auto.
            self.assertEqual(provider.call_args.args[1].thinking, "enabled")
            self.assertEqual(provider.call_args.args[1].reasoning_effort, "low")
            # Stances stay cached & hidden until GER confirms, then apply instantly with 0 extra calls.
            self.assertEqual(self.session.engine.state.combat_sessions["G7"]["stage"], "setup")
            self.assertNotIn("SOV", self.session.engine.state.combat_sessions["G7"]["confirmed_countries"])
            self.send("combat_confirm", tile_id="G7")
            self.assertIsNone(self.session._ai_task)
            provider.assert_awaited_once()
        battle = json.loads(before[1]["content"])["battle"]
        self.assertEqual(battle["forces"]["GER"]["inf"], 2)
        tokens = self.session.engine.state.combat_sessions["G7"]["tokens"]
        inf = [t for t in tokens if t["country_id"] == "SOV" and t["troop"] == "inf"]
        self.assertEqual(sum(t["stance"] == "进攻" and t["max_hp"] == 1 for t in inf), 3)
        self.assertIn("| 步兵 | 进攻 | 3 |", self.read_report())
        self.assertEqual(self.read_log()[-1]["selected"]["tile_id"], "G7")

    async def test_invalid_combat_falls_back_without_partial_changes(self):
        choice = {"stances": {"inf": {"进攻": 4}, "arm": {"进攻": 2}, "art": {"防空": 2}}}
        with patch.object(llm_client, "choose", return_value=(choice, None)) as provider:
            await self.open_battle()
            await self.session._ai_task
            self.send("combat_confirm", tile_id="G7")
            self.assertEqual(provider.await_count, 2)
        self.assertEqual(self.read_log()[-1]["fallback_reason"], "invalid_reply")
        self.assertEqual(self.read_log()[-1]["selected"]["stances"]["inf"], {"防御": 4})
        self.assertNotEqual(self.session.engine.state.combat_sessions["G7"]["stage"], "setup")

    async def test_combat_other_tile_does_not_cancel_inflight_ai(self):
        with patch.object(llm_client, "choose", return_value=(
                {"oil_bid": 1, "orders": [
                    {"unit_id": "23", "to_tile_id": "G7"},
                    {"unit_id": "29", "to_tile_id": "G8"},
                ]}, None)):
            self.start()
            self.send("submit_planning")
            await self.session._ai_task
        release = asyncio.Event()
        choices = {
            "G7": {"stances": {"inf": {"进攻": 3, "防御": 1}, "arm": {"进攻": 2}, "art": {"防空": 1}}},
            "G8": {"stances": {"inf": {"防御": 4}, "art": {"对地": 2}}},
        }

        async def paused(messages, cfg, *, details=None):
            tid = json.loads(messages[1]["content"])["battle"]["tile_id"]
            if tid == "G7":
                await release.wait()
            return choices[tid], None

        with patch.object(llm_client, "choose", side_effect=paused) as provider:
            self.send("pick_turn_order_slot", slot_index=self.session.engine.state.turn_order.index(None))
            self.send("combat_open_session", tile_id="G7")
            self.send("combat_confirm", tile_id="G7")
            task = self.session._ai_task
            self.assertIsNotNone(task)
            await asyncio.sleep(0)
            # Opening another conflict tile must not cancel or stale G7's in-flight DeepSeek task.
            self.send("combat_open_session", tile_id="G8")
            self.assertIs(self.session._ai_task, task)
            release.set()
            await task
            # Next conflict tile (G8) automatically precomputes in background.
            if self.session._ai_task is not None:
                await self.session._ai_task
            self.assertEqual(provider.await_count, 2)
        self.assertEqual(self.session.meter.rows[-1]["status"], "applied")
        self.assertEqual(self.send("get_state")["state"]["deepseek_status"], "applied")
        tokens = self.session.engine.state.combat_sessions["G7"]["tokens"]
        inf = [t for t in tokens if t["country_id"] == "SOV" and t["troop"] == "inf"]
        self.assertEqual(sum(t["stance"] == "进攻" for t in inf), 3)

    async def test_combat_restore_inflight(self):
        with patch.object(llm_client, "choose", side_effect=asyncio.Event().wait) as provider:
            await self.open_battle()
            self.send("combat_confirm", tile_id="G7")
            save = self.send("export_save")["save_data"]
            self.send("start_solo_from_save", save_data=save, deepseek=True)
            self.assertIsNone(self.session._ai_task)
            self.assertNotEqual(self.session.engine.state.combat_sessions["G7"]["stage"], "setup")
            provider.assert_not_awaited()

    async def test_thinking_response_is_local_and_separate_from_orders(self):
        response = self.connection.return_value.getresponse.return_value
        response.status = 200
        reasoning = "测试正文 fake-private-key\n```\n# test"
        response.read.return_value = json.dumps({
            "choices": [{"finish_reason": "stop", "message": {
                "reasoning_content": reasoning,
                "content": json.dumps({"orders": [{"unit_id": "23", "to_tile_id": "G7"}], "oil_bid": 1})
            }}],
            "usage": {"prompt_cache_hit_tokens": 10, "prompt_cache_miss_tokens": 20,
                      "completion_tokens": 65, "completion_tokens_details": {"reasoning_tokens": 30}}
        }).encode()
        self.start()
        self.send("submit_planning")
        await self.session._ai_task
        sent, result = self.read_log()
        self.assertEqual(sent["thinking"], "enabled")
        self.assertEqual(result["status"], "applied")
        self.assertEqual(result["reasoning_content"], reasoning.replace("fake-private-key", "[REDACTED]"))
        text = self.read_report()
        self.assertIn("````text", text)
        self.assertIn("测试正文 [REDACTED]", text)
        self.assertIn("含思考 30", text)
        self.assertIn("| R6 高加索 | SOV | 3 | SOV 5 / 0 / 0 |", text)
        self.assertIn("输出上限由 API 决定", text)
        self.assertIn("| 1 | 23 | R5 | G7 |", text)
        self.assertNotIn("测试正文", json.dumps([self.send("get_state"), self.send("export_save")],
                                              ensure_ascii=False))

    async def test_log_is_complete_json_while_waiting_for_model(self):
        self.start()

        async def inspect(messages, cfg, *, details=None):
            rows = self.read_log()
            self.assertEqual([row["event"] for row in rows], ["input"])
            self.assertIn("等待回复", self.read_report())
            return answer(messages, cfg)

        with patch.object(llm_client, "choose", side_effect=inspect):
            self.send("submit_planning")
            await self.session._ai_task
        rows = self.read_log()
        self.assertEqual([row["event"] for row in rows], ["input", "output"])
        self.assertEqual(rows[1]["status"], "applied")

    async def test_log_invalid_content_and_offline_fallback(self):
        response = self.connection.return_value.getresponse.return_value
        response.status = 200
        response.read.return_value = json.dumps({"choices": [{
            "finish_reason": "length", "message": {"content": "截断 fake-private-key",
                                                   "reasoning_content": "test-trace fake-private-key"}
        }]}).encode()
        self.start()
        self.send("submit_planning")
        await self.session._ai_task
        sent, result, fallback = self.read_log()
        payload = json.loads(self.connection.return_value.request.call_args.args[2])
        self.assertEqual(sent["messages"], payload["messages"])
        self.assertEqual(sent["decision_id"], result["decision_id"])
        self.assertEqual(result["content"], "截断 [REDACTED]")
        self.assertEqual(result["finish_reason"], "length")
        self.assertEqual(result["status"], "output_limit")
        self.assertEqual(fallback["source"], "offline")
        self.assertEqual(fallback["fallback_reason"], "output_limit")
        from server.warroom_server.ai.report import _extract_static_map
        static = _extract_static_map(sent["messages"][0]["content"])
        self.assertTrue(fallback["selected"]["orders"])
        for order in fallback["selected"]["orders"]:
            self.assertIn(order["from_tile_id"], static)
            self.assertIn(order["to_tile_id"], static)
        self.assertEqual(result["reasoning_content"], "test-trace [REDACTED]")
        report = self.read_report()
        self.assertIn("test-trace [REDACTED]", report)
        self.assertIn("output_limit", report)
        self.assertIn("离线", report)
        self.assertNotIn("test-trace", json.dumps([self.send("get_state"), self.send("export_save")]))

    async def test_long_thinking_and_optional_configuration(self):
        response = self.connection.return_value.getresponse.return_value
        response.status = 200
        response.read.return_value = json.dumps({"choices": [{
            "finish_reason": "stop", "message": {"reasoning_content": "x" * 1100000,
                                                   "content": '{"orders":[],"oil_bid":0}'}
        }]}).encode()
        cfg = llm_client.load_settings()
        details = {}
        answer, _ = await llm_client.choose([], cfg, details=details)
        self.assertEqual(answer, {"orders": [], "oil_bid": 0})
        self.assertEqual(len(details["reasoning_content"]), 1100000)
        text = self.template.replace("# reasoning_effort = high", "reasoning_effort = low")
        self.config.write_text(text, encoding="utf-8")
        await llm_client.choose([], llm_client.load_settings())
        payload = json.loads(self.connection.return_value.request.call_args.args[2])
        self.assertEqual(payload["reasoning_effort"], "low")
        self.assertNotIn("max_tokens", payload)

    async def test_all_tokens_used_for_thinking(self):
        response = self.connection.return_value.getresponse.return_value
        response.status = 200
        response.read.return_value = json.dumps({
            "choices": [{"finish_reason": "length", "message": {
                "reasoning_content": "模拟" * 6000, "content": ""}}],
            "usage": {"prompt_cache_hit_tokens": 0, "prompt_cache_miss_tokens": 4257,
                      "completion_tokens": 4096, "completion_tokens_details": {"reasoning_tokens": 4096}}
        }).encode()
        self.assertGreater(len(response.read.return_value), 65536)
        self.start()
        self.send("submit_planning")
        await self.session._ai_task
        report = self.read_report()
        self.assertIn("全部 4096 个输出 Token 都用于思考", report)
        self.assertIn("离线策略已接管", report)
        self.assertNotIn("本次尚无采纳记录", report)
        self.assertEqual(self.send("get_state")["state"]["deepseek_status"], "output_limit")
        self.assertEqual(self.session.meter.summary()["requests"], 1)
        self.assertTrue(self.session.engine.state.planning_orders["SOV"])
        self.connection.return_value.request.assert_called_once()

    async def test_log_disabled_and_remote_offline(self):
        self.session.allow_deepseek = False
        self.start()
        self.assertFalse((self.config.parent / "logs").exists())
        self.session.allow_deepseek = True
        self.config.write_text(self.template.replace("log_ai_io = true", "log_ai_io = false"),
                               encoding="utf-8")
        self.start()
        self.send("submit_planning")
        await self.session._ai_task
        self.assertFalse((self.config.parent / "logs").exists())

    async def test_unwritable_log_does_not_change_decision(self):
        (self.config.parent / "logs").touch()
        with self.assertLogs("server.warroom_server.ai.io_log"), patch.object(
                llm_client, "choose", side_effect=answer):
            self.start()
            self.send("submit_planning")
            await self.session._ai_task
            self.assertEqual(self.send("get_state")["state"]["deepseek_status"], "applied")

    def test_balance_response_and_top_up(self):
        cfg = llm_client.load_settings()
        response = self.connection.return_value.getresponse.return_value
        response.status = 200
        response.read.return_value = b'{"is_available":true,"balance_infos":[{"currency":"CNY","total_balance":"5.12345"}]}'
        self.assertEqual(llm_client._read_balance(cfg), (5123450000, True))
        self.assertEqual(self.connection.return_value.request.call_args.args[:2], ("GET", "/user/balance"))
        meter = Meter()
        for amount in (5000000000, 4999000000, 9000000000):
            meter.update_balance(amount)
        self.assertEqual(meter.summary()["cost_yuan"], 0.001)
        self.assertNotIn("balance", meter.export())

    async def test_no_balance_no_payment(self):
        self.start()
        self.balance.side_effect = llm_client.ModelError("balance_query")
        self.send("submit_planning")
        await self.session._ai_task
        self.assertEqual(self.session.meter.summary()["requests"], 0)
        self.connection.assert_not_called()

    async def test_budget_blocks_all_phases_but_not_round(self):
        self.config.write_text(self.template.replace("budget_yuan = 1.00", "budget_yuan = 0"), encoding="utf-8")
        self.start()
        state = self.send("submit_planning")["state"]
        self.assertEqual(state["deepseek_status"], "budget")
        self.assertEqual(state["deepseek_usage"]["blocked"], 1)
        self.assertEqual(state["deepseek_usage"]["requests"], 0)
        self.assertTrue(self.session.engine.state.planning_orders["SOV"])
        self.assertEqual(state["planning_orders"]["SOV"], [])
        self.send("pick_turn_order_slot", slot_index=1)
        from server.tests.test_solo_ai import SoloAITests
        game = SoloAITests()
        game.client = self.session
        battles = 0
        for tid, tile in game.state.tiles.items():
            if tile.in_conflict and not tile.conflict_flipped:
                self.send("combat_open_session", tile_id=tid)
                self.send("combat_confirm", tile_id=tid)
                battles += 1
                game.resolve_battle(tid)
        self.send("finish_combat_phase")
        for air in self.send("get_state")["state"].get("refit_pending_air", []):
            if air["country_id"] == "GER" and air["valid_tiles"]:
                self.send("land_air_unit", unit_id=air["unit_id"], to_tile_id=air["valid_tiles"][0])
        self.send("finish_refit_phase")
        self.send("resolve_morale")
        self.send("submit_production", units={})
        state = self.send("finish_production_assignment")["state"]
        self.assertEqual(state["round_number"], 2)
        self.assertEqual(state["deepseek_usage"]["blocked"], 3 + battles)
        self.connection.assert_not_called()

    async def test_charged_invalid_reply_and_reload(self):
        self.start()
        response = self.connection.return_value.getresponse.return_value
        response.status = 200
        response.read.return_value = json.dumps({
            "usage": {"prompt_cache_hit_tokens": 30, "prompt_cache_miss_tokens": 70, "completion_tokens": 10},
            "choices": [{"message": {"content": "not json"}, "finish_reason": "stop"}],
        }).encode()
        self.balance.side_effect = [(5000000000, True), (4999500000, True), (4999000000, True)]
        initial = self.send("submit_planning")["state"]["deepseek_usage"]
        self.assertFalse(initial["balance_synced"])
        await self.session._ai_task
        save = self.send("export_save")["save_data"]
        row = save["deepseek_usage"]["requests"][0]
        self.assertEqual((row["round"], row["country"], row["phase"]), (1, "SOV", "PLANNING"))
        self.assertEqual(row["status"], "invalid_reply")
        self.assertEqual(save["deepseek_usage"]["spent"], 1000000)
        state = self.send("start_solo_from_save", save_data=save, deepseek=True)["state"]
        self.assertEqual(state["deepseek_usage"]["cost_yuan"], 0.001)
        self.assertEqual(state["deepseek_usage"]["requests"], 2)
        self.assertIsNone(state["deepseek_usage"]["balance_yuan"])

    async def test_custom_model_endpoint_and_prices(self):
        text = self.template.replace("api.deepseek.com/chat", "test.invalid/v1/chat")
        text = text.replace("model = deepseek-flash", "model = deepseek-v4-pro")
        text = text.replace("thinking = enabled", "thinking = disabled").replace("# max_tokens = 131072", "max_tokens = 768")
        self.config.write_text(text, encoding="utf-8")
        cfg = llm_client.load_settings()
        self.assertEqual(cfg.model, "deepseek-v4-pro")
        self.connection.return_value.getresponse.return_value.status = 429
        with self.assertRaises(llm_client.ModelError):
            await llm_client.choose([], cfg)
        self.connection.assert_called_once_with("test.invalid", timeout=5)
        _, path, raw, _ = self.connection.return_value.request.call_args.args
        self.assertEqual(path, "/v1/chat/completions")
        self.assertEqual(json.loads(raw)["max_tokens"], 768)
        self.assertEqual(json.loads(raw)["thinking"]["type"], "disabled")
        self.assertNotIn("reasoning_effort", json.loads(raw))

    def test_per_phase_thinking_and_effort_overrides(self):
        text = self.template.replace("# reasoning_effort = high", "reasoning_effort = low")
        text += "\nplanning_reasoning_effort = high\ncombat_thinking = enabled\ncombat_reasoning_effort = low\n"
        self.config.write_text(text, encoding="utf-8")
        cfg = llm_client.load_settings()
        self.assertEqual((cfg.for_phase("PLANNING").thinking, cfg.for_phase("PLANNING").reasoning_effort),
                         ("enabled", "high"))
        self.assertEqual((cfg.for_phase("COMBAT").thinking, cfg.for_phase("COMBAT").reasoning_effort),
                         ("enabled", "low"))
        self.assertEqual((cfg.for_phase("PRODUCTION").thinking, cfg.for_phase("PRODUCTION").reasoning_effort),
                         ("enabled", "low"))
        # Default combat thinking is disabled when unspecified.
        self.config.write_text(self.template.replace("# reasoning_effort = high", "reasoning_effort = low"),
                               encoding="utf-8")
        default_cfg = llm_client.load_settings()
        self.assertEqual((default_cfg.for_phase("COMBAT").thinking, default_cfg.for_phase("COMBAT").reasoning_effort),
                         ("disabled", None))
        # Invalid phase override raises bad_config.
        self.config.write_text(self.template + "\ncombat_reasoning_effort = turbo\n", encoding="utf-8")
        with self.assertRaises(llm_client.ModelError):
            llm_client.load_settings()

    async def test_ini_key_precedence_reload_and_redaction(self):
        self.config.write_text(self.template.replace("fake-private-key", "file-only-key"), encoding="utf-8-sig")
        conn = self.connection.return_value
        conn.getresponse.return_value.status = 401
        self.assertEqual(self.start()["deepseek_status"], "thinking")
        self.send("submit_planning")
        await self.session._ai_task
        self.assertEqual(conn.request.call_args.args[3]["Authorization"], "Bearer file-only-key")
        self.assertNotIn("file-only-key", json.dumps([self.send("get_state"), self.send("export_save")]))
        for content in ("[deepseek]\napi_key =", "broken file-only-key", "[deepseek]\napi_key = a\n  b"):
            self.config.write_text(content, encoding="utf-8")
            self.assertIn(self.start()["deepseek_status"], ("missing_key", "bad_config"))
        conn.request.assert_called_once()

    async def test_socket_accepts_ping_while_model_pending(self):
        release = asyncio.Event()

        async def paused(messages, cfg, *, details=None):
            await release.wait()
            return answer(messages, cfg)

        async with await start_ws_server(port=0) as server:
            reader, writer = await asyncio.open_connection("127.0.0.1", server.sockets[0].getsockname()[1])
            try:
                writer.write(b"GET / HTTP/1.1\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                             b"Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n\r\n")
                await reader.readuntil(b"\r\n\r\n")

                async def receive(kind=None, **data):
                    if kind:
                        body = json.dumps({"type": kind, "country_id": "GER", **data})
                        writer.write(_encode_client_frame(body))
                    _, _, raw = await asyncio.wait_for(read_ws_frame(reader), 3)
                    return json.loads(raw)

                with patch.object(llm_client, "choose", side_effect=paused):
                    await receive("start_solo", solo_ai=True, deepseek=True)
                    reply = await receive("submit_planning")
                    self.assertEqual(reply["state"]["deepseek_status"], "thinking")
                    self.assertEqual(await receive("ping"), {"type": "pong"})
                    release.set()
                    result = await receive()
                    self.assertEqual(result["state"]["deepseek_status"], "applied")
            finally:
                writer.close()
                await writer.wait_closed()

    async def test_round_and_no_duplicate_requests(self):
        seen = []

        async def simulate(messages, cfg, *, details=None):
            seen.append(messages)
            await asyncio.sleep(0)
            return answer(messages, cfg)

        with patch.object(llm_client, "choose", side_effect=simulate):
            self.assertEqual(self.start()["deepseek_status"], "thinking")
            task = self.session._ai_task
            self.assertIsNotNone(task)
            reply = self.send("submit_planning", oil_bid=1)
            self.assertEqual(reply["state"]["deepseek_status"], "thinking")
            self.assertEqual(self.send("ping")["type"], "pong")
            self.send("get_state")
            self.assertIs(task, self.session._ai_task)
            await task
            state = self.send("get_state")["state"]
            self.assertEqual(state["planning_bids"]["SOV"], 2)
            self.assertEqual(state["planning_orders"]["SOV"], [])
            self.send("pick_turn_order_slot", slot_index=1)
            self.send("finish_combat_phase")
            self.send("finish_refit_phase")
            self.send("resolve_morale")
            # Entering PRODUCTION proactively starts AI thinking before GER submits.
            prod_task = self.session._ai_task
            self.assertIsNotNone(prod_task)
            self.send("submit_production", units={})
            self.assertIs(self.session._ai_task, prod_task)
            await prod_task
            state = self.send("get_state")["state"]
            self.assertEqual(state["deepseek_status"], "applied")
            self.assertEqual(sum(row.get("arm", 0) for row in state["pending_deployments"]["SOV"].values()), 2)
            state = self.send("finish_production_assignment")["state"]
            self.assertEqual(state["round_number"], 2)
            self.session.cancel_ai()
            self.assertEqual(len(seen), 2)
            rows = self.read_log()
            self.assertEqual([r["event"] for r in rows], ["input", "output"] * 2)
            report = self.read_report()
            self.assertIn("接口未返回思考内容", report)
            self.assertIn("装甲 × 2", report)
            self.assertEqual([r["messages"] for r in rows[::2]], seen)
            self.assertEqual([r["phase"] for r in rows[::2]], ["PLANNING", "PRODUCTION"])
            for request, result in zip(rows[::2], rows[1::2]):
                self.assertEqual(request["decision_id"], result["decision_id"])
                self.assertEqual(result["status"], "applied")
                if request["phase"] == "PLANNING":
                    self.assertEqual(result["selected"], {"orders": [], "oil_bid": 2})
                else:
                    self.assertNotIn("candidates", json.loads(request["messages"][1]["content"]))
                    self.assertEqual(result["selected"]["allocations"], json.loads(result["content"])["allocations"])
                    self.assertEqual(sum(result["selected"]["remaining"].values()), 0)
                    self.assertIn("| R7 | 步兵 × 2 |", report)
            for messages in seen:
                data = json.loads(messages[1]["content"])
                self.assertTrue({"planning_bids", "planning_orders", "production_orders"}.isdisjoint(data))
            self.assertNotIn("fake-private-key", json.dumps([seen, state, self.send("export_save")]))

    async def test_http_contract_and_json_checks(self):
        conn = self.connection.return_value
        response = conn.getresponse.return_value
        response.status = 200
        for body, reason in [('{"id":"a"}', "stop"), ('{"id":"a","id":"b"}', "stop"),
                             ("  ", "stop"), ('{"id":"a"}', "length")]:
            response.read.return_value = json.dumps({"choices": [
                {"finish_reason": reason, "message": {"content": body}}
            ]}).encode()
            if reason == "stop" and body == '{"id":"a"}':
                self.assertEqual(await llm_client.choose([], llm_client.load_settings()), ({"id": "a"}, None))
                self.connection.assert_called_with("api.deepseek.com", timeout=5)
                verb, path, raw, headers = conn.request.call_args.args
                self.assertEqual((verb, path), ("POST", "/chat/completions"))
                self.assertEqual(headers["Authorization"], "Bearer fake-private-key")
                payload = json.loads(raw)
                self.assertEqual(payload["model"], "deepseek-flash")
                self.assertEqual(payload["thinking"], {"type": "enabled"})
                self.assertNotIn("max_tokens", payload)
                self.assertNotIn("reasoning_effort", payload)
                self.assertEqual(payload["response_format"]["type"], "json_object")
            else:
                self.assertEqual(await llm_client.choose([], llm_client.load_settings()), (None, None))

    async def test_http_failures_fall_back_once(self):
        conn = self.connection.return_value
        for code, expected in [(401, "authentication"), (402, "balance"), (429, "rate_limit"), (503, "provider")]:
            self.start()
            conn.reset_mock()
            conn.getresponse.return_value.status = code
            self.send("submit_planning")
            await self.session._ai_task
            state = self.send("get_state")["state"]
            self.assertEqual(state["deepseek_status"], expected)
            self.assertTrue(self.session.engine.state.planning_orders["SOV"])
            self.assertEqual(state["planning_orders"]["SOV"], [])
            conn.request.assert_called_once()

    async def test_timeout_and_invalid_model_action(self):
        self.start()
        with patch.object(llm_client.asyncio, "to_thread", side_effect=asyncio.TimeoutError):
            self.send("submit_planning")
            await self.session._ai_task
        self.assertEqual(self.send("get_state")["state"]["deepseek_status"], "timeout")
        self.assertEqual(self.session.meter.summary()["unknown"], 1)
        self.assertTrue(self.session.meter.summary()["balance_synced"])
        with patch.object(llm_client, "choose", return_value=({"id": "unknown", "oil_bid": 100}, None)) as mock:
            self.start()
            fallback = Decision(self.session.engine.state, "SOV").offline()
            self.send("submit_planning")
            await self.session._ai_task
            state = self.send("get_state")["state"]
            self.assertEqual(state["deepseek_status"], "invalid_reply")
            self.assertEqual(state["planning_bids"]["SOV"], fallback["oil_bid"])
            self.assertTrue(self.session.engine.state.planning_orders["SOV"])
            self.assertEqual(mock.await_count, 2)

    async def test_invalid_reply_retry_recovers_with_error_feedback(self):
        seen_messages = []
        replies = iter([
            ({"oil_bid": 0, "orders": [{"unit_id": "23", "to_tile_id": "G1"}]}, None),
            ({"oil_bid": 1, "orders": [{"unit_id": "23", "to_tile_id": "G7"}]}, None),
        ])

        async def mock_choose(messages, cfg, *, details=None):
            seen_messages.append(messages)
            return next(replies)

        with patch.object(llm_client, "choose", side_effect=mock_choose):
            self.start()
            self.send("submit_planning")
            await self.session._ai_task
        state = self.send("get_state")["state"]
        self.assertEqual(state["deepseek_status"], "applied")
        self.assertEqual(state["planning_bids"]["SOV"], 1)
        self.assertEqual(self.session.engine.state.planning_orders["SOV"][0]["to_tile_id"], "G7")
        self.assertEqual(state["planning_orders"]["SOV"], [])
        self.assertEqual(len(seen_messages), 2)
        self.assertEqual(len(seen_messages[1]), 4)
        self.assertIn("Illegal route", seen_messages[1][-1]["content"])
        self.assertIn("校验失败重试", self.read_report())

    async def test_output_limit_downgrades_high_effort_and_retries(self):
        self.config.write_text(
            self.template.replace("# reasoning_effort = high", "reasoning_effort = high"),
            encoding="utf-8",
        )
        seen_efforts = []

        async def mock_choose(messages, cfg, *, details=None):
            seen_efforts.append(cfg.reasoning_effort)
            if len(seen_efforts) == 1:
                if details is not None:
                    details["finish_reason"] = "length"
                    details["reasoning_content"] = "overthinking..."
                    details["content"] = ""
                return None, None
            if details is not None:
                details["finish_reason"] = "stop"
                details["content"] = '{"oil_bid": 0, "orders": []}'
            return {"oil_bid": 0, "orders": []}, None

        with patch.object(llm_client, "choose", side_effect=mock_choose):
            self.start()
            self.send("submit_planning")
            await self.session._ai_task
        state = self.send("get_state")["state"]
        self.assertEqual(state["deepseek_status"], "applied")
        self.assertEqual(seen_efforts, ["high", "low"])
        self.assertEqual(state["planning_bids"]["SOV"], 0)

    async def test_germany_deepseek_ai_planning_and_combat(self):
        seen_countries = []

        async def ger_choose(messages, cfg, *, details=None):
            data = json.loads(messages[1]["content"])
            seen_countries.append((data["phase"], data["country"]))
            if data["phase"] == "PLANNING":
                return {"oil_bid": 1, "orders": [{"unit_id": "37", "to_tile_id": "R5"}]}, None
            if data["phase"] == "COMBAT":
                forces = data["battle"]["forces"]["GER"]
                allowed = data["battle"]["allowed"]
                return {"stances": {t: {opts[0]: forces[t]} for t, opts in allowed.items()}}, None
            return {"allocations": {"G1": {"inf": 1}}, "relief_payment": {}, "reserve_reason": "预留"}, None

        with patch.object(llm_client, "choose", side_effect=ger_choose):
            st = self.session.handle_message({
                "type": "start_solo", "country_id": "SOV", "solo_ai": True, "deepseek": True,
            })["state"]
            self.assertEqual(st["selected_country_id"], "SOV")
            self.assertEqual(st["ai_country_id"], "GER")
            self.assertEqual(st["deepseek_status"], "thinking")
            await self.session._ai_task
            self.assertIn("GER", self.session.engine.state.planning_bids)
            self.session.handle_message({"type": "submit_planning", "country_id": "SOV", "oil_bid": 0, "orders": []})
            self.session.handle_message({
                "type": "pick_turn_order_slot", "country_id": "SOV",
                "slot_index": self.session.engine.state.turn_order.index(None),
            })
            # Entering COMBAT proactively precomputes Germany's stance on R5.
            self.assertIsNotNone(self.session._ai_task)
            await self.session._ai_task
            self.session.handle_message({"type": "combat_open_session", "country_id": "SOV", "tile_id": "R5"})
            self.assertNotIn("GER", self.session.engine.state.combat_sessions["R5"]["confirmed_countries"])
            self.session.handle_message({"type": "combat_confirm", "country_id": "SOV", "tile_id": "R5"})
            self.assertNotEqual(self.session.engine.state.combat_sessions["R5"]["stage"], "setup")
        self.assertEqual(seen_countries, [("PLANNING", "GER"), ("COMBAT", "GER")])

    async def test_in_match_ai_memory_tracks_bids_builds_notes_and_persists(self):
        captured = []

        async def track_choose(messages, cfg, *, details=None):
            data = json.loads(messages[1]["content"])
            captured.append(data)
            if data["phase"] == "PLANNING":
                return {"oil_bid": 2, "orders": [], "plan_note": "首轮稳守攒油"}, None
            return {
                "allocations": {"R1": {"art": 1}},
                "relief_payment": {},
                "reserve_reason": "保留石油用于下轮抢先手",
            }, None

        with patch.object(llm_client, "choose", side_effect=track_choose):
            self.start()
            await self.session._ai_task
            # Round 1 planning has no prior memory yet.
            self.assertNotIn("memory", captured[0])
            self.send("submit_planning", oil_bid=1)
            self.send("pick_turn_order_slot", slot_index=1)
            self.send("finish_combat_phase")
            self.send("finish_refit_phase")
            self.send("resolve_morale")
            await self.session._ai_task
            # Round 1 production already remembers revealed R1 bids and SOV's R1 plan_note.
            prod_mem = captured[1]["memory"]
            self.assertEqual(prod_mem["bids"], [{"r": 1, "GER": 1, "SOV": 2}])
            self.assertEqual(prod_mem["last_note"], "R1: 首轮稳守攒油")
            self.assertNotIn("enemy_builds", prod_mem)
            # GER builds 1 bmr + 2 inf -> revealed in production_assigning -> enters R2 planning memory.
            self.send("submit_production", units={"bmr": 1, "inf": 2})
            self.send("assign_production_unit", tile_id="G1", troop="bmr", count=1)
            self.send("assign_production_unit", tile_id="G1", troop="inf", count=2)
            self.send("finish_production_assignment")
            await self.session._ai_task
            r2_mem = captured[2]["memory"]
            self.assertEqual(r2_mem["bids"], [{"r": 1, "GER": 1, "SOV": 2}])
            self.assertEqual(r2_mem["enemy_builds"], [{"r": 1, "units": {"bmr": 1, "inf": 2}}])
            self.assertEqual(r2_mem["last_note"], "R1: 首轮稳守攒油")
            self.assertEqual(r2_mem["last_reserve_reason"], "R1: 保留石油用于下轮抢先手")
            # Memory persists across save and reload.
            saved = self.send("export_save")["save_data"]
            self.assertEqual(saved["ai_memory"]["enemy_builds"], [{"r": 1, "units": {"bmr": 1, "inf": 2}}])
            self.send("start_solo_from_save", save_data=saved, deepseek=True)
            self.assertEqual(self.session._ai_memory["last_reserve_reason"], "R1: 保留石油用于下轮抢先手")
            self.assertIn("战略备忘", self.read_report())

    async def test_ai_access_keys_generation_gating_and_revocation(self):
        from server.warroom_server.ai import access_keys
        keys = access_keys.generate_keys(3, max_uses=1, note="公测")
        self.assertEqual(len(keys), 3)
        raw_store = access_keys.keys_path().read_text(encoding="utf-8")
        for key in keys:
            self.assertTrue(key.startswith("WR-"))
            self.assertNotIn(key, raw_store)

        # Missing or wrong key blocks entering DeepSeek AI mode without calling provider.
        self.session.allow_deepseek = False
        for bad in (None, "", "WR-BAD0-0000-0000"):
            payload = {"type": "start_solo", "country_id": "GER", "solo_ai": True, "deepseek": True}
            if bad is not None:
                payload["ai_key"] = bad
            with self.assertRaises(PermissionError):
                self.session.handle_message(payload)
        self.assertFalse(self.send("verify_ai_key", ai_key="WR-BAD0-0000-0000")["ok"])
        self.assertTrue(self.send("verify_ai_key", ai_key=keys[0].lower())["ok"])

        # Valid key unlocks DeepSeek even for remote sessions and consumes 1 use.
        with patch.object(llm_client, "choose", side_effect=answer):
            st = self.session.handle_message({
                "type": "start_solo", "country_id": "GER", "solo_ai": True,
                "deepseek": True, "ai_key": keys[0].lower(),
            })["state"]
            self.assertEqual(st["deepseek_status"], "thinking")
            await self.session._ai_task
            saved = self.send("export_save")["save_data"]
            self.assertNotIn(keys[0], json.dumps(saved))

            # max_uses=1 -> exhausted for a second new match.
            other = ClientSession("other-player")
            with self.assertRaises(PermissionError):
                other.handle_message({
                    "type": "start_solo", "country_id": "GER", "solo_ai": True,
                    "deepseek": True, "ai_key": keys[0],
                })

            # Unlimited key works for both new match and save restore without leaking key.
            unlimited = access_keys.generate_keys(1, max_uses=0)[0]
            other.handle_message({
                "type": "start_solo_from_save", "save_data": saved,
                "deepseek": True, "ai_key": unlimited,
            })
            if other._ai_task is not None:
                await other._ai_task
            self.assertTrue(other.allow_deepseek)

            # Revoking by prefix ID blocks further entry.
            self.assertEqual(access_keys.revoke_key(keys[1][:7]), 1)
            with self.assertRaises(PermissionError):
                other.handle_message({
                    "type": "start_solo", "country_id": "GER", "solo_ai": True,
                    "deepseek": True, "ai_key": keys[1],
                })
        self.assertEqual(len(access_keys.list_keys()), 4)

    async def test_daily_budget_and_max_concurrent_ai_settings(self):
        text = self.template + "\ndaily_budget_yuan = 0.0005\nmax_concurrent_ai = 2\n"
        self.config.write_text(text, encoding="utf-8")
        cfg = llm_client.load_settings()
        self.assertEqual(cfg.max_concurrent_ai, 2)
        self.assertEqual(cfg.daily_budget, 500000)
        # First match spends 0.001 yuan -> exceeds 0.0005 daily cap -> second match is immediately blocked.
        self.balance.side_effect = [(5000000000, True), (4999000000, True)]
        with patch.object(llm_client, "choose", side_effect=answer):
            self.start()
            await self.session._ai_task
        second = ClientSession("second-player")
        second.allow_deepseek = True
        st = second.handle_message({"type": "start_solo", "country_id": "GER", "solo_ai": True, "deepseek": True})["state"]
        self.assertEqual(st["deepseek_status"], "budget")
        self.assertEqual(st["deepseek_usage"]["blocked"], 1)

    async def test_match_summary_logged_on_victory_and_round3_leave(self):
        from dataclasses import replace as dc_replace
        with patch.object(llm_client, "choose", side_effect=answer):
            self.start()
            await self.session._ai_task
            # Leaving at round 2 (< 3) must NOT write a match_summary.
            st2 = dc_replace(
                self.session.engine.state,
                round_state=dc_replace(self.session.engine.state.round_state, round_number=2),
            )
            self.session.engine._state = st2
            self.assertFalse(self.session.finalize_match(reason="player_left"))
            self.assertFalse(any(r["event"] == "match_summary" for r in self.read_log()))

            # Leaving at round 3 (>= 3) IS treated as match end and writes match_summary once.
            st3 = dc_replace(st2, round_state=dc_replace(st2.round_state, round_number=3))
            self.session.engine._state = st3
            self.assertTrue(self.session.finalize_match(reason="player_left"))
            self.assertFalse(self.session.finalize_match(reason="player_left"))
            summaries = [r for r in self.read_log() if r["event"] == "match_summary"]
            self.assertEqual(len(summaries), 1)
            summary = summaries[0]
            self.assertEqual(summary["end_reason"], "player_left")
            self.assertEqual(summary["ai_outcome"], "incomplete_leave")
            self.assertEqual(summary["round"], 3)
            self.assertIn(summary["estimated_leader"], ("GER", "SOV", "even"))
            self.assertTrue(summary["rules_hash"])
            self.assertTrue(summary["unit_costs_hash"])
            self.assertNotIn("balance_yuan", summary.get("usage") or {})
            self.assertIn("对局结算摘要", self.read_report())

            # Surrender victory logs ai_outcome == "win" on a new match even on round 1.
            self.start()
            await self.session._ai_task
            self.send("vote_surrender", approve=True)
            win_summaries = [r for r in self.read_log() if r["event"] == "match_summary"]
            self.assertEqual(len(win_summaries), 1)
            self.assertEqual(win_summaries[0]["winner"], "allies")
            self.assertEqual(win_summaries[0]["ai_outcome"], "win")
            self.assertIn("AI 获胜", self.read_report())

    async def test_engine_rejects_answer_and_uses_offline_plan(self):
        with patch.object(llm_client, "choose", side_effect=answer) as mock:
            self.start()
            fallback = Decision(self.session.engine.state, "SOV").offline()
            original = self.session.engine.submit_planning

            def reject_bid(cid, bid, orders):
                if cid == "SOV" and bid == 2:
                    raise ValueError("Rejected")
                return original(cid, bid, orders)

            with patch.object(self.session.engine, "submit_planning", side_effect=reject_bid):
                self.send("submit_planning")
                await self.session._ai_task
            state = self.send("get_state")["state"]
            self.assertEqual(state["deepseek_status"], "invalid_reply")
            self.assertEqual(state["planning_bids"]["SOV"], fallback["oil_bid"])
            self.assertTrue(self.session.engine.state.planning_orders["SOV"])
            self.assertEqual(mock.await_count, 2)

    async def test_reload_and_cancel_discard_late_answer(self):
        for reload in (True, False):
            entered = asyncio.Event()

            async def late(messages, cfg, *, details=None):
                entered.set()
                try:
                    await asyncio.Event().wait()
                except asyncio.CancelledError:
                    return answer(messages, cfg)

            with patch.object(llm_client, "choose", side_effect=late) as mock:
                self.start()
                fallback = Decision(self.session.engine.state, "SOV").offline()
                self.send("submit_planning")
                task = self.session._ai_task
                await asyncio.wait_for(entered.wait(), 3)
                if reload:
                    save = self.send("export_save")["save_data"]
                    self.send("start_solo_from_save", save_data=save, deepseek=True)
                else:
                    self.session.cancel_ai()
                    self.session._ai_status = "stale"
                    self.send("get_state")
                await task
                state = self.send("get_state")["state"]
                self.assertEqual(state["planning_bids"]["SOV"], fallback["oil_bid"])
                self.assertTrue(self.session.engine.state.planning_orders["SOV"])
                self.assertEqual(state["deepseek_status"], "restored" if reload else "stale")
                self.assertEqual(state["deepseek_usage"]["unknown"], 1)
                self.assertFalse(state["deepseek_usage"]["balance_synced"])
                mock.assert_awaited_once()

    async def test_missing_key_remote_and_offline_do_not_call_provider(self):
        self.config.write_text("[deepseek]\napi_key =", encoding="utf-8")
        self.assertEqual(self.start()["deepseek_status"], "missing_key")
        self.send("submit_planning")
        self.session.allow_deepseek = False
        self.assertEqual(self.start()["deepseek_status"], "local_only")
        save = self.send("export_save")["save_data"]
        self.session.allow_deepseek = True
        state = self.send("start_solo_from_save", save_data=save)["state"]
        self.assertNotIn("deepseek_status", state)
        self.assertEqual(state["confirmed_countries"], ["SOV"])
        self.connection.assert_not_called()

    async def test_unconfirm_combat_and_cancel_planning_keep_inflight_ai(self):
        # Planning: cancelling GER planning while DeepSeek is thinking keeps SOV's in-flight task alive.
        entered = asyncio.Event()
        release = asyncio.Event()

        async def paused(messages, cfg, *, details=None):
            entered.set()
            await release.wait()
            return answer(messages, cfg)

        with patch.object(llm_client, "choose", side_effect=paused) as provider:
            self.start()
            task = self.session._ai_task
            self.assertIsNotNone(task)
            await asyncio.wait_for(entered.wait(), 3)
            self.send("submit_planning")
            state = self.send("cancel_planning")["state"]
            self.assertEqual(state["deepseek_status"], "thinking")
            self.assertIs(self.session._ai_task, task)
            release.set()
            await task
            self.assertIn("SOV", self.session.engine.state.planning_bids)
            state = self.send("submit_planning")["state"]
            self.assertEqual(state["deepseek_status"], "applied")
            self.assertIn("SOV", self.session.engine.state.planning_bids)
            provider.assert_awaited_once()

        # Combat: unconfirming GER combat while DeepSeek is thinking keeps SOV's precomputation alive
        # and caches the stances until GER re-confirms.
        entered.clear()
        release.clear()
        with patch.object(llm_client, "choose", side_effect=paused) as provider:
            await self.open_battle()
            task = self.session._ai_task
            self.assertIsNotNone(task)
            await asyncio.wait_for(entered.wait(), 3)
            self.send("combat_confirm", tile_id="G7", confirmed=True)
            reply = self.send("combat_confirm", tile_id="G7", confirmed=False)
            self.assertEqual(reply["state"]["deepseek_status"], "thinking")
            self.assertIs(self.session._ai_task, task)
            release.set()
            await task
            sess = self.session.engine.state.combat_sessions["G7"]
            self.assertEqual(sess["stage"], "setup")
            self.assertNotIn("SOV", sess["confirmed_countries"])
            self.send("combat_confirm", tile_id="G7", confirmed=True)
            self.assertNotEqual(self.session.engine.state.combat_sessions["G7"]["stage"], "setup")
            provider.assert_awaited_once()

    async def test_report_redaction_and_ws_write_serialization(self):
        from server.warroom_server.ai.io_log import DecisionLog
        from server.warroom_server.ai.report import markdown_report
        from server.warroom_server.transport import _send_ws_json

        self.assertEqual(markdown_report([]), "# 单人 AI 决策日志\n")
        bad_applied = [
            {"event": "input", "match_id": "m1", "round": 1, "phase": "PLANNING", "country": "SOV",
             "decision_id": "d1", "time": "2026-01-01T00:00:00+00:00", "model": "deepseek-flash",
             "thinking": "disabled", "messages": [{"content": "sys"}, {"content": "{}"}]},
            {"event": "output", "match_id": "m1", "round": 1, "phase": "PLANNING", "country": "SOV",
             "decision_id": "d1", "time": "2026-01-01T00:00:01+00:00", "status": "applied",
             "content": "not-json", "ms": 10},
        ]
        self.assertIn("not-json", markdown_report(bad_applied))

        self.start()
        log = DecisionLog(self.session.engine.state, "SOV", "deepseek")
        log.result("applied", {"content": '{"orders":[]}', "reasoning_content": "abc"}, None, None,
                   {"orders": [], "oil_bid": 0, "reserve_reason": "keep"}, "")
        row = self.read_log()[-1]
        self.assertEqual(row["content"], '{"orders":[]}')
        self.assertEqual(row["reasoning_content"], "abc")
        self.assertEqual(row["selected"]["reserve_reason"], "keep")

        class FakeWriter:
            def __init__(self):
                self.draining = False
                self.overlap = False
                self.frames = []

            def is_closing(self):
                return False

            def write(self, data):
                self.frames.append(data)

            async def drain(self):
                if self.draining:
                    self.overlap = True
                self.draining = True
                await asyncio.sleep(0.01)
                self.draining = False

        writer = FakeWriter()
        await asyncio.gather(_send_ws_json(writer, {"a": 1}), _send_ws_json(writer, {"b": 2}))
        self.assertFalse(writer.overlap)
        self.assertEqual(len(writer.frames), 2)

    async def test_auto_experience_summary_on_leave_and_match_end_feeds_future_matches(self):
        from dataclasses import replace as dc_replace
        from server.warroom_server.ai import experience

        seen_payloads = []
        review_calls = []

        async def mock_choose(messages, cfg, *, details=None):
            data = json.loads(messages[1]["content"])
            seen_payloads.append(data)
            if data["phase"] == "REVIEW":
                review_calls.append(data)
                if len(review_calls) == 1:
                    return {
                        "match_summary": "前期油价竞拍过高导致中期缺油，fake-private-key 不应泄露。",
                        "mistakes": ["第1轮盲目高价竞拍石油"],
                        "good_plays": ["稳守列宁格勒防线"],
                        "lessons": [
                            {"tag": "planning", "rule": "前期仅小规模调兵时竞价不超过1油，留油造装甲"},
                            {"tag": "production", "rule": "莫斯科与伏尔加优先混造装甲与炮兵维持兵种优势"},
                            {"tag": "combat", "rule": "敌无空军时战斗机必选对地，炮兵选对地"},
                        ],
                        "drop_ids": [],
                    }, {"prompt_tokens": 120, "prompt_cache_hit_tokens": 0, "prompt_cache_miss_tokens": 120,
                        "completion_tokens": 60, "completion_tokens_details": {"reasoning_tokens": 0}}
                # Second match review replaces L1 and adds an economy lesson.
                return {
                    "match_summary": "通过控油和前线工厂集中产兵赢下对局。",
                    "mistakes": [],
                    "good_plays": ["控油反击成功"],
                    "lessons": [
                        {"tag": "planning", "rule": "开局控油在0至1点，关键抢攻回合再高价竞价"},
                        {"tag": "economy", "rule": "压力接近上限且有富余民用物资时优先减压"},
                    ],
                    "drop_ids": ["L1"],
                }, None
            return answer(messages, cfg, details=details)

        with patch.object(llm_client, "choose", side_effect=mock_choose):
            # Match 1: player leaves at round 3 -> triggers automatic post-match review.
            self.start()
            await self.session._ai_task
            st3 = dc_replace(
                self.session.engine.state,
                round_state=dc_replace(self.session.engine.state.round_state, round_number=3),
            )
            self.session.engine._state = st3
            first_match_id = st3.match_id
            self.assertTrue(self.session.finalize_match(reason="player_left"))
            self.assertIsNotNone(self.session._summary_task)
            await self.session._summary_task

            self.assertEqual(len(review_calls), 1)
            self.assertEqual(review_calls[0]["ai_outcome"], "incomplete_leave")
            self.assertEqual(review_calls[0]["ai_country"], "SOV")
            self.assertTrue(review_calls[0]["ai_decisions"])

            # Verify experience store, markdown report, and secret redaction.
            exp_path = experience.experience_path()
            self.assertTrue(exp_path.exists())
            exp_text = exp_path.read_text(encoding="utf-8")
            exp_md = exp_path.with_suffix(".md").read_text(encoding="utf-8")
            self.assertNotIn("fake-private-key", exp_text)
            self.assertNotIn("fake-private-key", exp_md)
            self.assertIn("[REDACTED]", exp_text)
            self.assertIn("AI 跨局实战经验库", exp_md)

            first_report = (self.config.parent / "logs" / "ai" / f"{first_match_id}.md").read_text(encoding="utf-8")
            self.assertIn("赛后 AI 自动复盘", first_report)
            self.assertNotIn("fake-private-key", first_report)

            # Match 2 (same country SOV): receives phase-filtered experience in PLANNING & PRODUCTION!
            self.start()
            await self.session._ai_task
            m2_planning = seen_payloads[-1]
            self.assertEqual(m2_planning["phase"], "PLANNING")
            self.assertEqual(
                m2_planning["experience"],
                ["[planning] 前期仅小规模调兵时竞价不超过1油，留油造装甲"],
            )

            # Advance to production -> receives production lesson, not combat lesson.
            self.send("submit_planning", oil_bid=0)
            self.send("pick_turn_order_slot", slot_index=1)
            self.send("finish_combat_phase")
            self.send("finish_refit_phase")
            self.send("resolve_morale")
            await self.session._ai_task
            m2_prod = seen_payloads[-1]
            self.assertEqual(m2_prod["phase"], "PRODUCTION")
            self.assertEqual(
                m2_prod["experience"],
                ["[production] 莫斯科与伏尔加优先混造装甲与炮兵维持兵种优势"],
            )

            # Match 2 ends via surrender -> triggers 2nd review with existing_lessons and drop_ids=["L1"].
            self.send("vote_surrender", approve=True)
            self.assertIsNotNone(self.session._summary_task)
            await self.session._summary_task
            self.assertEqual(len(review_calls), 2)
            self.assertEqual({x["id"] for x in review_calls[1]["existing_lessons"]}, {"L1", "L2", "L3"})

            # Verify L1 was dropped and replaced by L4 + L5, and GER does not get SOV lessons.
            sov_planning = experience.load_lessons("eastern_front", "SOV", phase="PLANNING")
            self.assertEqual(sov_planning, [
                "[planning] 开局控油在0至1点，关键抢攻回合再高价竞价",
                "[economy] 压力接近上限且有富余民用物资时优先减压",
            ])
            sov_combat = experience.load_lessons("eastern_front", "SOV", phase="COMBAT")
            self.assertEqual(sov_combat, ["[combat] 敌无空军时战斗机必选对地，炮兵选对地"])
            self.assertEqual(experience.load_lessons("eastern_front", "GER", phase="PLANNING"), [])

    async def test_auto_experience_summary_can_be_disabled(self):
        self.config.write_text(
            self.template.replace("auto_experience_summary = true", "auto_experience_summary = false"),
            encoding="utf-8",
        )
        with patch.object(llm_client, "choose", side_effect=answer) as mock:
            self.start()
            await self.session._ai_task
            self.assertEqual(mock.await_count, 1)
            self.send("vote_surrender", approve=True)
            self.assertIsNone(self.session._summary_task)
            self.assertEqual(mock.await_count, 1)
            self.assertFalse((self.config.parent / "logs" / "ai" / "experience.json").exists())

    async def test_deepseek_combat_stance_and_midbattle_hit_use_incremental_update(self):
        from server.warroom_server.game import combat_session as combat
        choice = {"stances": {"inf": {"防御": 4}, "art": {"对地": 1}, "arm": {"防御": 2}}}
        with patch.object(llm_client, "choose", return_value=(choice, None)):
            await self.open_battle()
            # Adjusting human stances during setup returns lightweight combat_session_update.
            reply = self.send(
                "combat_set_stance",
                tile_id="G7",
                updates=[{"troop": "inf", "from_stance": "防御", "to_stance": "进攻", "count": 1}],
            )
            self.assertEqual(reply["type"], "combat_session_update")
            self.assertEqual(reply["tile_id"], "G7")
            self.assertIn("session", reply)

            # Confirm triggers AI and rolls first surface batch with 2 black hits so human allocates manually.
            with patch.object(
                combat, "roll_d12_batch",
                lambda n: {c: (2 if c == "black" and n > 0 else 0) for c in combat.COLORS},
            ):
                confirm_reply = self.send("combat_confirm", tile_id="G7")
                self.assertEqual(confirm_reply["type"], "state_snapshot")
                await self.session._ai_task
                sess = self.session.engine.state.combat_sessions["G7"]
                self.assertEqual(sess["stage"], "surface")
                self.assertGreaterEqual(sess["pending_hits"]["allies"].get("black", 0), 2)
                # Allocating 1 hit while battle stays in surface returns lightweight combat_session_update.
                hit_reply = self.send(
                    "combat_assign_hit",
                    country_id="SOV",
                    actor_country_id="GER",
                    tile_id="G7",
                    color="black",
                    troop="inf",
                    stance="防御",
                )
                self.assertEqual(hit_reply["type"], "combat_session_update")
                self.assertEqual(hit_reply["tile_id"], "G7")

    async def test_split_merge_and_deploy_return_incremental_units_update(self):
        from dataclasses import replace as dc_replace
        from server.warroom_server.game.phases import Phase

        with patch.object(llm_client, "choose", side_effect=answer):
            self.start()
            await self.session._ai_task
            # Split and merge during PLANNING return lightweight units_update.
            split_reply = self.send(
                "split_unit",
                source_unit_id="48",
                split_strength={"inf": 1},
            )
            self.assertEqual(split_reply["type"], "units_update")
            self.assertIn("units", split_reply)
            new_uid = self.session.engine.state.countries["GER"].unit_ids[-1]
            merge_reply = self.send(
                "merge_units",
                source_unit_id=new_uid,
                target_unit_id="48",
            )
            self.assertEqual(merge_reply["type"], "units_update")
            self.assertNotIn(f"GER:{new_uid}", merge_reply["units"])

            # Deploy create and deploy add during REFIT_DEPLOY also return units_update.
            st = self.session.engine.state
            self.session.engine._state = dc_replace(
                st,
                round_state=dc_replace(st.round_state, phase=Phase.REFIT_DEPLOY),
                pending_deployments={"GER": {"G1": {"inf": 2}}},
            )
            create_reply = self.send(
                "deploy_create_unit",
                tile_id="G1",
                deploy_strength={"inf": 1},
            )
            self.assertEqual(create_reply["type"], "units_update")
            self.assertEqual(create_reply["pending_deployments"]["GER"]["G1"]["inf"], 1)
            created_uid = self.session.engine.state.countries["GER"].unit_ids[-1]
            add_reply = self.send(
                "deploy_add_to_unit",
                tile_id="G1",
                target_unit_id=created_uid,
                deploy_strength={"inf": 1},
            )
            self.assertEqual(add_reply["type"], "units_update")
            self.assertEqual(add_reply["units"][f"GER:{created_uid}"]["strength"]["inf"], 2)

    async def test_player_profile_ip_or_id_union_and_tendency_injection(self):
        from server.warroom_server.ai import experience

        seen_payloads = []
        review_round = [0]

        async def mock_choose(messages, cfg, *, details=None):
            data = json.loads(messages[1]["content"])
            seen_payloads.append(data)
            if data["phase"] == "REVIEW":
                review_round[0] += 1
                idx = review_round[0]
                if idx == 1:
                    return {
                        "match_summary": "对手开局高油抢攻。",
                        "lessons": [],
                        "opponent_tendencies": ["习惯第1轮高价抢油，前线偏重装甲突击"],
                    }, None
                if idx == 2:
                    return {
                        "match_summary": "对手改为稳健控油。",
                        "lessons": [],
                        "opponent_tendencies": ["偏好稳健控油并集中空军轰炸莫斯科"],
                        "drop_tendency_ids": ["T1"],
                    }, None
                if idx == 3:
                    return {
                        "match_summary": "同一对手换网后继续延续轰炸思路。",
                        "lessons": [],
                        "opponent_tendencies": [],
                    }, None
                if idx == 4:
                    return {
                        "match_summary": "新玩家偏好南线步炮推进。",
                        "lessons": [],
                        "opponent_tendencies": ["南线偏好步炮推进，注意增援乌克兰"],
                    }, None
                return {
                    "match_summary": "跨IP与ID关联确认同一玩家。",
                    "lessons": [],
                    "opponent_tendencies": [],
                }, None
            return answer(messages, cfg, details=details)

        with patch.object(llm_client, "choose", side_effect=mock_choose):
            # Match 1: IP 10.0.0.1 + ID Alice -> creates P1 with T1.
            self.session._client_ip = "10.0.0.1"
            self.session.handle_message({
                "type": "start_solo", "country_id": "GER", "solo_ai": True,
                "deepseek": True, "player_name": "Alice",
            })
            await self.session._ai_task
            self.assertNotIn("opponent_tendencies", seen_payloads[-1])
            # Verify save preserves human_player_name.
            saved = self.send("export_save")["save_data"]
            self.assertEqual(saved.get("human_player_name"), "Alice")
            self.send("vote_surrender", approve=True)
            await self.session._summary_task

            exp_md = experience.experience_path().with_suffix(".md").read_text(encoding="utf-8")
            self.assertIn("人类玩家倾向画像", exp_md)
            self.assertIn("Alice", exp_md)
            self.assertIn("10.0.0.1", exp_md)

            # Match 2: Same IP (10.0.0.1), different ID (AliceAlt) -> matches P1 and injects T1!
            self.session._client_ip = "10.0.0.1"
            self.session.handle_message({
                "type": "start_solo", "country_id": "GER", "solo_ai": True,
                "deepseek": True, "player_name": "AliceAlt",
            })
            await self.session._ai_task
            self.assertEqual(
                seen_payloads[-1].get("opponent_tendencies"),
                ["习惯第1轮高价抢油，前线偏重装甲突击"],
            )
            self.send("vote_surrender", approve=True)
            await self.session._summary_task

            # Match 3: Different IP (10.0.0.2), same ID (Alice) -> still matches P1 with updated T2!
            self.session._client_ip = "10.0.0.2"
            self.session.handle_message({
                "type": "start_solo", "country_id": "GER", "solo_ai": True,
                "deepseek": True, "player_name": "Alice",
            })
            await self.session._ai_task
            self.assertEqual(
                seen_payloads[-1].get("opponent_tendencies"),
                ["偏好稳健控油并集中空军轰炸莫斯科"],
            )
            self.send("vote_surrender", approve=True)
            await self.session._summary_task

            # Match 4: Different IP (10.0.0.3) and different ID (Bob) -> isolated P2, no P1 tendencies!
            self.session._client_ip = "10.0.0.3"
            self.session.handle_message({
                "type": "start_solo", "country_id": "GER", "solo_ai": True,
                "deepseek": True, "player_name": "Bob",
            })
            await self.session._ai_task
            self.assertNotIn("opponent_tendencies", seen_payloads[-1])
            self.send("vote_surrender", approve=True)
            await self.session._summary_task

            # Match 5: IP 10.0.0.3 + ID Alice -> bridges P1 and P2, reads union and merges profiles!
            self.session._client_ip = "10.0.0.3"
            self.session.handle_message({
                "type": "start_solo", "country_id": "GER", "solo_ai": True,
                "deepseek": True, "player_name": "Alice",
            })
            await self.session._ai_task
            bridged = seen_payloads[-1].get("opponent_tendencies") or []
            self.assertIn("偏好稳健控油并集中空军轰炸莫斯科", bridged)
            self.assertIn("南线偏好步炮推进，注意增援乌克兰", bridged)
            self.send("vote_surrender", approve=True)
            await self.session._summary_task

            store = json.loads(experience.experience_path().read_text(encoding="utf-8"))
            self.assertEqual(list(store["players"].keys()), ["P1"])
            p1 = store["players"]["P1"]
            self.assertEqual(set(p1["ips"]), {"10.0.0.1", "10.0.0.2", "10.0.0.3"})
            self.assertEqual(set(p1["names"]), {"Alice", "AliceAlt", "Bob"})

            # Loading a save without explicit player_name restores saved human_player_name.
            restored_session = ClientSession("restored")
            restored_session.allow_deepseek = True
            restored_session.handle_message({"type": "start_solo_from_save", "save_data": saved})
            self.assertEqual(restored_session._human_player_name, "Alice")

    async def test_ai_surrender_guardrails_deepseek_and_offline(self):
        from dataclasses import replace as dc_replace

        # 1. Round 1 normal match: can_surrender is absent; DeepSeek attempting surrender is rejected.
        seen = []

        async def premature_surrender(messages, cfg, *, details=None):
            data = json.loads(messages[1]["content"])
            seen.append(data)
            return {"surrender": True, "plan_note": "开局直接投降"}, None

        with patch.object(llm_client, "choose", side_effect=premature_surrender):
            self.start()
            await self.session._ai_task
            self.assertNotIn("can_surrender", seen[0])
            st = self.send("get_state")["state"]
            self.assertIsNone(st["game_winner"])
            self.assertEqual(st["deepseek_status"], "invalid_reply")

        # 2. Round 3 with SOV capital lost: can_surrender is True; DeepSeek surrender ends the match.
        seen.clear()

        async def valid_surrender(messages, cfg, *, details=None):
            data = json.loads(messages[1]["content"])
            seen.append(data)
            if data["phase"] == "REVIEW":
                return {"match_summary": "莫斯科失守后AI主动投降。", "lessons": []}, None
            return {"surrender": True, "plan_note": "莫斯科失守且兵力枯竭"}, None

        with patch.object(llm_client, "choose", side_effect=valid_surrender):
            self.start()
            await self.session._ai_task
            st = self.session.engine.state
            sov = st.countries["SOV"]
            ger = st.countries["GER"]
            st_hopeless = dc_replace(
                st,
                round_state=dc_replace(st.round_state, round_number=3),
                planning_bids={},
                planning_orders={},
                countries={
                    **st.countries,
                    "SOV": dc_replace(sov, tile_ids=[t for t in sov.tile_ids if t != "R1"]),
                    "GER": dc_replace(ger, tile_ids=list(ger.tile_ids) + ["R1"]),
                },
            )
            self.session.engine._state = st_hopeless
            self.session._attempted = None
            self.session._ai_status = "ready"
            self.send("get_state")
            self.assertIsNotNone(self.session._ai_task)
            await self.session._ai_task
            self.assertTrue(seen[-1].get("can_surrender") or any(p.get("can_surrender") for p in seen))
            final_state = self.session.engine.state
            self.assertEqual(final_state.game_winner, "axis")
            self.assertIn("莫斯科失守且兵力枯竭", final_state.game_over_reason)
            if self.session._summary_task is not None:
                await self.session._summary_task
            self.assertIn("AI 主动投降", self.read_report())

        # 3. Offline AI surrenders in round 3 when all its ground armies are wiped out.
        offline_session = ClientSession("offline-test")
        offline_session.handle_message({
            "type": "start_solo", "country_id": "GER", "solo_ai": True, "deepseek": False,
        })
        st = offline_session.engine.state
        remaining_units = {
            k: u for k, u in st.units.items()
            if k[0] != "SOV" or u.unit_type.value != "army"
        }
        offline_session.engine._state = dc_replace(
            st,
            round_state=dc_replace(st.round_state, round_number=3),
            planning_bids={},
            planning_orders={},
            units=remaining_units,
        )
        reply = offline_session.handle_message({"type": "get_state"})
        self.assertEqual(reply["state"]["game_winner"], "axis")
        self.assertIn("投降", reply["state"]["game_over_reason"])

    def test_empty_player_name_rejected_when_explicitly_provided(self):
        s = ClientSession("name-check")
        with self.assertRaises(ValueError):
            s.handle_message({"type": "start_solo", "country_id": "GER", "player_name": ""})
        with self.assertRaises(ValueError):
            s.handle_message({"type": "start_solo", "country_id": "GER", "player_name": "   "})
        with self.assertRaises(ValueError):
            s.handle_message({"type": "create_room", "player_name": ""})
        room_reply = s.handle_message({"type": "create_room", "player_name": "HostA"})
        room_id = room_reply["lobby"]["room_id"]
        guest = ClientSession("guest-check")
        with self.assertRaises(ValueError):
            guest.handle_message({"type": "join_room", "room_id": room_id, "player_name": "  "})
