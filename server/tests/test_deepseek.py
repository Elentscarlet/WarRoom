import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from server.tests.test_engine_and_server import _encode_client_frame
from server.warroom_server.ai import llm_client
from server.warroom_server.ai.billing import Meter
from server.warroom_server.transport import ClientSession, read_ws_frame, start_ws_server


def answer(messages, cfg, *, details=None):
    data = json.loads(messages[1]["content"])
    if data["phase"] == "PLANNING":
        return {"orders": [], "oil_bid": 2}, None
    return {"allocations": {"R1": {"arm": 4, "art": 1}, "R7": {"inf": 2}, "R2": {"inf": 1}},
            "relief_payment": {}, "reserve_reason": ""}, None


class DeepSeekTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = TemporaryDirectory()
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

    async def open_battle(self):
        self.start()
        with patch.object(llm_client, "choose", return_value=(
                {"oil_bid": 1, "orders": [{"unit_id": "23", "to_tile_id": "G7"}]}, None)):
            self.send("submit_planning")
            await self.session._ai_task
        self.send("pick_turn_order_slot", slot_index=self.session.engine.state.turn_order.index(None))
        self.send("combat_open_session", tile_id="G7")
        self.assertIsNone(self.session._ai_task)

    async def test_combat_split_private_and_logged(self):
        from server.warroom_server.ai.decision import Decision
        await self.open_battle()
        before = Decision(self.session.engine.state, "SOV", "G7").messages()
        self.send("combat_set_stance", tile_id="G7", updates=[
            dict(troop="inf", from_stance="防御", to_stance="进攻", count=2)])
        choice = {"stances": {"inf": {"进攻": 3, "防御": 1}, "arm": {"进攻": 2}, "art": {"防空": 1}}}
        with patch.object(llm_client, "choose", return_value=(choice, None)) as provider:
            self.send("combat_confirm", tile_id="G7")
            self.send("get_state")
            await self.session._ai_task
            provider.assert_awaited_once()
            self.assertEqual(provider.call_args.args[0], before)
        battle = json.loads(before[1]["content"])["battle"]
        self.assertEqual(battle["forces"]["GER"]["inf"], 2)
        tokens = self.session.engine.state.combat_sessions["G7"]["tokens"]
        inf = [t for t in tokens if t["country_id"] == "SOV" and t["troop"] == "inf"]
        self.assertEqual(sum(t["stance"] == "进攻" and t["max_hp"] == 1 for t in inf), 3)
        self.assertIn("| 步兵 | 进攻 | 3 |", self.read_report())
        self.assertEqual(self.read_log()[-1]["selected"]["tile_id"], "G7")

    async def test_invalid_combat_falls_back_without_partial_changes(self):
        await self.open_battle()
        choice = {"stances": {"inf": {"进攻": 4}, "arm": {"进攻": 2}, "art": {"防空": 2}}}
        with patch.object(llm_client, "choose", return_value=(choice, None)) as provider:
            self.send("combat_confirm", tile_id="G7")
            await self.session._ai_task
            provider.assert_awaited_once()
        self.assertEqual(self.read_log()[-1]["fallback_reason"], "invalid_reply")
        self.assertEqual(self.read_log()[-1]["selected"]["stances"]["inf"], {"防御": 4})
        self.assertNotEqual(self.session.engine.state.combat_sessions["G7"]["stage"], "setup")

    async def test_combat_other_tile_does_not_cancel_inflight_ai(self):
        self.start()
        with patch.object(llm_client, "choose", return_value=(
                {"oil_bid": 1, "orders": [
                    {"unit_id": "23", "to_tile_id": "G7"},
                    {"unit_id": "29", "to_tile_id": "G8"},
                ]}, None)):
            self.send("submit_planning")
            await self.session._ai_task
        self.send("pick_turn_order_slot", slot_index=self.session.engine.state.turn_order.index(None))
        self.send("combat_open_session", tile_id="G7")
        release = asyncio.Event()
        choice = {"stances": {"inf": {"进攻": 3, "防御": 1}, "arm": {"进攻": 2}, "art": {"防空": 1}}}

        async def paused(messages, cfg, *, details=None):
            await release.wait()
            return choice, None

        with patch.object(llm_client, "choose", side_effect=paused) as provider:
            self.send("combat_confirm", tile_id="G7")
            task = self.session._ai_task
            self.assertIsNotNone(task)
            await asyncio.sleep(0)
            # Opening another conflict tile must not cancel or stale G7's in-flight DeepSeek task.
            self.send("combat_open_session", tile_id="G8")
            self.assertIs(self.session._ai_task, task)
            release.set()
            await task
            provider.assert_awaited_once()
        self.assertEqual(self.session.meter.rows[-1]["status"], "applied")
        self.assertEqual(self.send("get_state")["state"]["deepseek_status"], "ready")
        tokens = self.session.engine.state.combat_sessions["G7"]["tokens"]
        inf = [t for t in tokens if t["country_id"] == "SOV" and t["troop"] == "inf"]
        self.assertEqual(sum(t["stance"] == "进攻" for t in inf), 3)

    async def test_combat_restore_inflight(self):
        await self.open_battle()
        with patch.object(llm_client, "choose", side_effect=asyncio.Event().wait) as provider:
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
        for order in fallback["selected"]["orders"]:
            self.assertIn(order["to_tile_id"], static[order["from_tile_id"]]["neighbors"])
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
        self.assertTrue(state["planning_orders"]["SOV"])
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
        self.send("finish_refit_phase")
        self.send("resolve_morale")
        self.send("submit_production", units={})
        state = self.send("finish_production_assignment")["state"]
        self.assertEqual(state["round_number"], 2)
        self.assertEqual(state["deepseek_usage"]["blocked"], 2 + battles)
        self.connection.assert_not_called()

    async def test_charged_invalid_reply_and_reload(self):
        self.start()
        response = self.connection.return_value.getresponse.return_value
        response.status = 200
        response.read.return_value = json.dumps({
            "usage": {"prompt_cache_hit_tokens": 30, "prompt_cache_miss_tokens": 70, "completion_tokens": 10},
            "choices": [{"message": {"content": "not json"}, "finish_reason": "stop"}],
        }).encode()
        self.balance.side_effect = [(5000000000, True), (4999000000, True)]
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
        self.assertEqual(state["deepseek_usage"]["requests"], 1)
        self.assertIsNone(state["deepseek_usage"]["balance_yuan"])

    async def test_custom_model_endpoint_and_prices(self):
        text = self.template.replace("api.deepseek.com/chat", "test.invalid/v1/chat")
        text = text.replace("model = deepseek-flash", "model = deepseek-v4-pro")
        text = text.replace("thinking = enabled", "thinking = disabled").replace("# max_tokens = 65536", "max_tokens = 768")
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

    async def test_ini_key_precedence_reload_and_redaction(self):
        self.config.write_text(self.template.replace("fake-private-key", "file-only-key"), encoding="utf-8-sig")
        self.assertEqual(self.start()["deepseek_status"], "ready")
        conn = self.connection.return_value
        conn.getresponse.return_value.status = 401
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
            self.assertEqual(self.start()["deepseek_status"], "ready")
            self.assertIsNone(self.session._ai_task)
            reply = self.send("submit_planning", oil_bid=1)
            self.assertEqual(reply["state"]["deepseek_status"], "thinking")
            task = self.session._ai_task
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
            self.send("submit_production", units={})
            await self.session._ai_task
            state = self.send("get_state")["state"]
            self.assertEqual(state["deepseek_status"], "applied")
            self.assertEqual(sum(row.get("arm", 0) for row in state["pending_deployments"]["SOV"].values()), 4)
            state = self.send("finish_production_assignment")["state"]
            self.assertEqual(state["round_number"], 2)
            self.assertEqual(len(seen), 2)
            rows = self.read_log()
            self.assertEqual([r["event"] for r in rows], ["input", "output"] * 2)
            report = self.read_report()
            self.assertIn("接口未返回思考内容", report)
            self.assertIn("装甲 × 4", report)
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
            self.assertTrue(state["planning_orders"]["SOV"])
            conn.request.assert_called_once()

    async def test_timeout_and_invalid_model_action(self):
        self.start()
        with patch.object(llm_client.asyncio, "to_thread", side_effect=asyncio.TimeoutError):
            self.send("submit_planning")
            await self.session._ai_task
        self.assertEqual(self.send("get_state")["state"]["deepseek_status"], "timeout")
        self.assertEqual(self.session.meter.summary()["unknown"], 1)
        self.assertTrue(self.session.meter.summary()["balance_synced"])
        self.start()
        with patch.object(llm_client, "choose", return_value=({"id": "unknown", "oil_bid": 100}, None)) as mock:
            self.send("submit_planning")
            await self.session._ai_task
            state = self.send("get_state")["state"]
            self.assertEqual(state["deepseek_status"], "invalid_reply")
            self.assertEqual(state["planning_bids"]["SOV"], 1)
            mock.assert_awaited_once()

    async def test_engine_rejects_answer_and_uses_offline_plan(self):
        self.start()
        original = self.session.engine.submit_planning

        def reject_bid(cid, bid, orders):
            if cid == "SOV" and bid == 2:
                raise ValueError("Rejected")
            return original(cid, bid, orders)

        with patch.object(self.session.engine, "submit_planning", side_effect=reject_bid), \
                patch.object(llm_client, "choose", side_effect=answer) as mock:
            self.send("submit_planning")
            await self.session._ai_task
            state = self.send("get_state")["state"]
            self.assertEqual(state["deepseek_status"], "invalid_reply")
            self.assertEqual(state["planning_bids"]["SOV"], 1)
            mock.assert_awaited_once()

    async def test_reload_and_cancel_discard_late_answer(self):
        for reload in (True, False):
            entered = asyncio.Event()

            async def late(messages, cfg, *, details=None):
                entered.set()
                try:
                    await asyncio.Event().wait()
                except asyncio.CancelledError:
                    return answer(messages, cfg)

            self.start()
            with patch.object(llm_client, "choose", side_effect=late) as mock:
                self.send("submit_planning")
                task = self.session._ai_task
                await asyncio.wait_for(entered.wait(), 3)
                if reload:
                    save = self.send("export_save")["save_data"]
                    self.send("start_solo_from_save", save_data=save, deepseek=True)
                else:
                    self.send("cancel_planning")
                    self.send("submit_planning")
                await task
                state = self.send("get_state")["state"]
                self.assertEqual(state["planning_bids"]["SOV"], 1)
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

    async def test_unconfirm_combat_and_cancel_planning_wait_for_reconfirm(self):
        # Planning: cancelling while DeepSeek is thinking must not submit SOV offline until GER re-submits.
        entered = asyncio.Event()

        async def wait_forever(messages, cfg, *, details=None):
            entered.set()
            await asyncio.Event().wait()

        self.start()
        with patch.object(llm_client, "choose", side_effect=wait_forever) as provider:
            self.send("submit_planning")
            task = self.session._ai_task
            self.assertIsNotNone(task)
            await asyncio.wait_for(entered.wait(), 3)
            state = self.send("cancel_planning")["state"]
            self.assertEqual(state["deepseek_status"], "stale")
            self.assertNotIn("SOV", self.session.engine.state.planning_bids)
            state = self.send("submit_planning")["state"]
            self.assertEqual(state["deepseek_status"], "stale")
            self.assertIn("SOV", self.session.engine.state.planning_bids)
            try:
                await task
            except asyncio.CancelledError:
                pass
            provider.assert_awaited_once()

        # Combat: unconfirming while DeepSeek is thinking must not lock SOV offline until GER re-confirms.
        entered.clear()
        await self.open_battle()
        with patch.object(llm_client, "choose", side_effect=wait_forever) as provider:
            self.send("combat_confirm", tile_id="G7", confirmed=True)
            task = self.session._ai_task
            self.assertIsNotNone(task)
            await asyncio.wait_for(entered.wait(), 3)
            reply = self.send("combat_confirm", tile_id="G7", confirmed=False)
            self.assertEqual(reply["state"]["deepseek_status"], "stale")
            sess = self.session.engine.state.combat_sessions["G7"]
            self.assertEqual(sess["stage"], "setup")
            self.assertNotIn("SOV", sess["confirmed_countries"])
            self.send("combat_confirm", tile_id="G7", confirmed=True)
            self.assertNotEqual(self.session.engine.state.combat_sessions["G7"]["stage"], "setup")
            try:
                await task
            except asyncio.CancelledError:
                pass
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
