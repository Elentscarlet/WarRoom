import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from server.warroom_server import match_history
from server.warroom_server.ai import llm_client
from server.warroom_server.transport import ClientSession, RoomManager


class HallAndHistoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = TemporaryDirectory()
        self._orig_cfg = llm_client.CONFIG_PATH
        llm_client.CONFIG_PATH = Path(self._tmp.name) / "deepseek.ini"
        self.rooms = RoomManager()
        self.sessions: set[ClientSession] = set()

    def tearDown(self) -> None:
        llm_client.CONFIG_PATH = self._orig_cfg
        self._tmp.cleanup()

    def _make_session(self, player_id: str) -> ClientSession:
        sess = ClientSession(
            player_id=player_id,
            room_manager=self.rooms,
            session_registry=self.sessions,
        )
        self.sessions.add(sess)
        return sess

    def test_hall_lists_online_players_waiting_rooms_and_active_solo_matches(self) -> None:
        hall_viewer = self._make_session("p_viewer")
        host = self._make_session("p_host")
        solo = self._make_session("p_solo")

        # 1. Host creates a multiplayer room (waiting).
        room_reply = host.handle_message({
            "type": "create_room",
            "player_name": "房主甲",
            "scenario_id": "eastern_front",
        })
        room_id = room_reply["lobby"]["room_id"]
        host.handle_message({"type": "select_room_country", "country_id": "GER", "claim": True})

        # 2. Solo player starts an offline AI match.
        solo.handle_message({
            "type": "start_solo",
            "scenario_id": "eastern_front",
            "country_id": "GER",
            "solo_ai": True,
            "deepseek": False,
            "player_name": "单人乙",
        })

        # 3. Hall viewer registers and fetches hall state.
        hall = hall_viewer.handle_message({"type": "register_hall", "player_name": "围观丙"})
        self.assertEqual(hall["type"], "hall_state")

        players_by_id = {p["player_id"]: p for p in hall["online_players"]}
        self.assertEqual(set(players_by_id.keys()), {"p_viewer", "p_host", "p_solo"})
        self.assertEqual(players_by_id["p_viewer"]["activity"], "hall")
        self.assertTrue(players_by_id["p_viewer"]["is_self"])
        self.assertEqual(players_by_id["p_host"]["activity"], "room_waiting")
        self.assertEqual(players_by_id["p_host"]["room_id"], room_id)
        self.assertEqual(players_by_id["p_solo"]["activity"], "solo_offline")
        self.assertEqual(players_by_id["p_solo"]["countries"], ["GER"])

        matches = hall["active_matches"]
        self.assertEqual(len(matches), 2)
        waiting_room = next(m for m in matches if m["kind"] == "multiplayer_room")
        self.assertEqual(waiting_room["room_id"], room_id)
        self.assertEqual(waiting_room["status"], "waiting")
        self.assertTrue(waiting_room["can_join"])

        solo_match = next(m for m in matches if m["kind"] == "solo_match")
        self.assertEqual(solo_match["mode"], "solo_offline")
        self.assertEqual(solo_match["status"], "playing")
        self.assertFalse(solo_match["can_join"])

        # 4. Hall viewer can directly join the waiting room by room_id.
        join_reply = hall_viewer.handle_message({
            "type": "join_room",
            "room_id": room_id,
            "player_name": "围观丙",
        })
        self.assertEqual(join_reply["type"], "lobby_state")
        self.assertEqual(join_reply["lobby"]["room_id"], room_id)

    def test_finished_solo_match_records_history_and_attaches_final_report(self) -> None:
        solo = self._make_session("p_solo")
        viewer = self._make_session("p_viewer")

        solo.handle_message({
            "type": "start_solo",
            "scenario_id": "eastern_front",
            "country_id": "GER",
            "solo_ai": True,
            "deepseek": False,
            "player_name": "指挥官A",
        })
        # Surrender to finish the match immediately.
        end_snap = solo.handle_message({
            "type": "vote_surrender",
            "country_id": "GER",
            "vote_id": "",
            "approve": True,
        })
        self.assertEqual(end_snap["type"], "state_snapshot")
        state = end_snap["state"]
        self.assertEqual(state["game_winner"], "allies")
        self.assertIn("final_report", state)
        report = state["final_report"]
        self.assertEqual(report["winner"], "allies")
        self.assertEqual(report["mode"], "solo_offline")
        self.assertIn("GER", report["nations"])
        self.assertIn("SOV", report["nations"])
        self.assertEqual(report["nations"]["GER"]["player_name"], "指挥官A")
        self.assertEqual(report["nations"]["SOV"]["player_name"], "离线 AI")

        # Hall should no longer list the finished match as active, and should list it in recent_reports.
        hall = viewer.handle_message({"type": "get_hall_state", "player_name": "观众"})
        self.assertEqual(hall["active_matches"], [])
        self.assertEqual(len(hall["recent_reports"]), 1)
        summary = hall["recent_reports"][0]
        self.assertEqual(summary["match_id"], report["match_id"])
        self.assertEqual(summary["winner"], "allies")

        # Attach an async AI review and fetch full report via get_match_report.
        attached = match_history.attach_match_review(
            report["match_id"],
            {
                "match_summary": "苏联反攻成功。",
                "good_plays": ["稳守莫斯科"],
                "mistakes": ["德军过早投降"],
            },
        )
        self.assertTrue(attached)
        detail = viewer.handle_message({"type": "get_match_report", "match_id": report["match_id"]})
        self.assertEqual(detail["type"], "match_report")
        self.assertEqual(detail["report"]["ai_review"]["match_summary"], "苏联反攻成功。")

    def test_finished_multiplayer_match_records_history_once(self) -> None:
        p1 = self._make_session("p1")
        p2 = self._make_session("p2")

        room_id = p1.handle_message({
            "type": "create_room",
            "player_name": "德军玩家",
            "scenario_id": "eastern_front",
        })["lobby"]["room_id"]
        p2.handle_message({"type": "join_room", "room_id": room_id, "player_name": "苏军玩家"})
        p1.handle_message({"type": "select_room_country", "country_id": "GER", "claim": True})
        p2.handle_message({"type": "select_room_country", "country_id": "SOV", "claim": True})
        p1.handle_message({"type": "start_room_match"})

        # Active multiplayer match should show as playing and not joinable.
        hall_mid = p1.handle_message({"type": "get_hall_state"})
        self.assertEqual(len(hall_mid["active_matches"]), 1)
        self.assertEqual(hall_mid["active_matches"][0]["status"], "playing")
        self.assertFalse(hall_mid["active_matches"][0]["can_join"])

        # GER surrenders -> Allies win -> recorded once in match_history.
        end_snap = p1.handle_message({
            "type": "vote_surrender",
            "country_id": "GER",
            "vote_id": "",
            "approve": True,
        })
        self.assertEqual(end_snap["state"]["game_winner"], "allies")
        self.assertIn("final_report", end_snap["state"])
        self.assertEqual(end_snap["state"]["final_report"]["mode"], "multiplayer")
        self.assertEqual(end_snap["state"]["final_report"]["nations"]["GER"]["player_name"], "德军玩家")
        self.assertEqual(end_snap["state"]["final_report"]["nations"]["SOV"]["player_name"], "苏军玩家")

        # Calling get_state from p2 should not duplicate the history entry.
        p2_snap = p2.handle_message({"type": "get_state"})
        self.assertIn("final_report", p2_snap["state"])

        summaries = match_history.list_match_summaries()
        self.assertEqual(len(summaries), 1)
        self.assertEqual(summaries[0]["mode"], "multiplayer")

    def test_battle_highlights_preserve_structured_icon_fields(self) -> None:
        solo = self._make_session("p_hl")
        solo.handle_message({
            "type": "start_solo",
            "scenario_id": "eastern_front",
            "country_id": "GER",
            "solo_ai": True,
            "deepseek": False,
            "player_name": "测试员",
        })
        solo.engine.append_battle_report({
            "round": 2,
            "tile_id": "R4",
            "stage": "结算",
            "participants": ["GER", "SOV"],
            "participating_units": {"GER": {"arm": 3, "inf": 2}, "SOV": {"inf": 4, "art": 1}},
            "combat_casualties": {"GER": {"inf": 1}, "SOV": {"inf": 3, "art": 1}},
            "remaining_units": {"GER": {"arm": 3, "inf": 1}, "SOV": {"inf": 1}},
            "bomb_resource_losses": {"SOV": {"iron": 1}},
            "captured_by": "GER",
            "medals_awarded": {"GER": 1},
        })
        end_snap = solo.handle_message({
            "type": "vote_surrender",
            "country_id": "GER",
            "vote_id": "",
            "approve": True,
        })
        highlights = end_snap["state"]["final_report"]["battle_highlights"]
        self.assertEqual(len(highlights), 1)
        hl = highlights[0]
        self.assertEqual(hl["participating_units"], {"GER": {"arm": 3, "inf": 2}, "SOV": {"inf": 4, "art": 1}})
        self.assertEqual(hl["combat_casualties"], {"GER": {"inf": 1}, "SOV": {"inf": 3, "art": 1}})
        self.assertEqual(hl["remaining_units"], {"GER": {"arm": 3, "inf": 1}, "SOV": {"inf": 1}})
        self.assertEqual(hl["bomb_resource_losses"], {"SOV": {"iron": 1}})
        self.assertEqual(hl["captured_by"], "GER")
        self.assertEqual(hl["medals_awarded"], {"GER": 1})

    def test_room_auto_reclaim_policy(self) -> None:
        class _DummyWriter:
            pass

        rooms = RoomManager()
        self.assertEqual(rooms.empty_lobby_ttl, 30.0)
        self.assertEqual(rooms.empty_playing_ttl, 30 * 60.0)
        self.assertEqual(rooms.finished_room_ttl, 10 * 60.0)

        w1, w2 = _DummyWriter(), _DummyWriter()
        t0 = 1_000_000.0

        # 1. 未开局且无人 -> 30 秒后回收
        r_lobby = rooms.create_room("p1", "房主", "eastern_front")
        rooms.add_client(r_lobby, w1, "p1")  # type: ignore[arg-type]
        # 有玩家在线 -> 不限制
        self.assertEqual(rooms.cleanup_expired_rooms(now=t0 + 99_999.0), [])
        self.assertIn(r_lobby.room_id, rooms.rooms)

        # 断线重连模式离开 -> 29s 保留，30s 回收
        rooms.remove_client(r_lobby, w1, reconnecting=True, now=t0)  # type: ignore[arg-type]
        self.assertEqual(rooms.cleanup_expired_rooms(now=t0 + 29.0), [])
        self.assertIn(r_lobby.room_id, rooms.rooms)
        self.assertEqual(rooms.cleanup_expired_rooms(now=t0 + 30.0), [r_lobby.room_id])
        self.assertNotIn(r_lobby.room_id, rooms.rooms)

        # 2. 已开局且无人 -> 30 分钟后回收；中途重连取消回收；有玩家在线不限制
        s1 = ClientSession(player_id="p1", room_manager=rooms, writer=w1, session_registry=self.sessions)  # type: ignore[arg-type]
        s2 = ClientSession(player_id="p2", room_manager=rooms, writer=w2, session_registry=self.sessions)  # type: ignore[arg-type]
        rid = s1.handle_message({"type": "create_room", "player_name": "甲", "scenario_id": "eastern_front"})["lobby"]["room_id"]
        s2.handle_message({"type": "join_room", "room_id": rid, "player_name": "乙"})
        s1.handle_message({"type": "select_room_country", "country_id": "GER", "claim": True})
        s2.handle_message({"type": "select_room_country", "country_id": "SOV", "claim": True})
        s1.handle_message({"type": "start_room_match"})
        r_play = rooms.get_room(rid)

        # 仅一人离开仍有玩家在线 -> 不限制
        rooms.remove_client(r_play, w1, reconnecting=True, now=t0)  # type: ignore[arg-type]
        self.assertEqual(rooms.cleanup_expired_rooms(now=t0 + 99_999.0), [])
        self.assertIn(rid, rooms.rooms)

        # 全部离开 -> 29 分钟不回收，期间重连则重置并取消回收
        rooms.remove_client(r_play, w2, reconnecting=True, now=t0)  # type: ignore[arg-type]
        self.assertEqual(rooms.cleanup_expired_rooms(now=t0 + 29 * 60.0), [])
        self.assertIn(rid, rooms.rooms)
        rooms.add_client(r_play, w2, "p2")  # type: ignore[arg-type]
        self.assertEqual(rooms.cleanup_expired_rooms(now=t0 + 99_999.0), [])
        self.assertIn(rid, rooms.rooms)

        # 再次全部离开 -> 30 分钟后回收
        rooms.remove_client(r_play, w2, reconnecting=True, now=t0 + 100.0)  # type: ignore[arg-type]
        self.assertEqual(rooms.cleanup_expired_rooms(now=t0 + 100.0 + 30 * 60.0), [rid])
        self.assertNotIn(rid, rooms.rooms)

        # 3. 对局结束 -> 10 分钟后回收（即使仍有玩家在线）
        s3 = ClientSession(player_id="p3", room_manager=rooms, writer=w1, session_registry=self.sessions)  # type: ignore[arg-type]
        rid_fin = s3.handle_message({"type": "create_room", "player_name": "丙", "scenario_id": "eastern_front"})["lobby"]["room_id"]
        s3.handle_message({"type": "select_room_country", "country_id": "GER", "claim": True})
        s3.handle_message({"type": "start_room_match"})
        r_fin = rooms.get_room(rid_fin)
        s3.handle_message({"type": "vote_surrender", "country_id": "GER", "vote_id": "", "approve": True})
        self.assertIsNotNone(r_fin.finished_at)
        fin_ts = r_fin.finished_at
        assert fin_ts is not None
        self.assertEqual(rooms.cleanup_expired_rooms(now=fin_ts + 9 * 60.0), [])
        self.assertIn(rid_fin, rooms.rooms)
        self.assertEqual(rooms.cleanup_expired_rooms(now=fin_ts + 10 * 60.0), [rid_fin])
        self.assertNotIn(rid_fin, rooms.rooms)

    def test_hall_spectate_solo_ai_match(self) -> None:
        solo = self._make_session("p_solo")
        sandbox = self._make_session("p_sand")
        spec = self._make_session("p_spec")

        solo.handle_message({
            "type": "start_solo",
            "scenario_id": "eastern_front",
            "country_id": "GER",
            "solo_ai": True,
            "deepseek": False,
            "player_name": "单人甲",
        })
        sandbox.handle_message({
            "type": "start_solo",
            "scenario_id": "eastern_front",
            "country_id": "GER",
            "solo_ai": False,
            "deepseek": False,
            "player_name": "沙盒乙",
        })

        hall = spec.handle_message({"type": "register_hall", "player_name": "观众丙"})
        solo_entry = next(m for m in hall["active_matches"] if m["mode"] == "solo_offline")
        sand_entry = next(m for m in hall["active_matches"] if m["mode"] == "solo_sandbox")
        self.assertTrue(solo_entry["can_spectate"])
        self.assertEqual(solo_entry["spectator_count"], 0)
        self.assertFalse(sand_entry["can_spectate"])

        # Enter spectator mode for AI match.
        snap = spec.handle_message({
            "type": "spectate_match",
            "match_id": solo_entry["match_id"],
            "player_name": "观众丙",
        })
        self.assertEqual(snap["type"], "state_snapshot")
        self.assertFalse(snap["is_room_host"])
        self.assertTrue(snap["state"]["spectating"])
        self.assertEqual(snap["state"]["available_countries"], [])
        self.assertEqual(snap["state"]["countries"]["GER"]["player_name"], "单人甲")
        self.assertEqual(snap["state"]["countries"]["SOV"]["player_name"], "离线 AI")
        # Planning bids should remain hidden from spectators until revealed.
        self.assertEqual(snap["state"]["planning_bids"], {})

        # Spectator cannot mutate match state.
        with self.assertRaises(PermissionError):
            spec.handle_message({"type": "submit_planning", "country_id": "GER", "oil_bid": 0, "orders": []})
        with self.assertRaises(PermissionError):
            spec.handle_message({"type": "vote_surrender", "country_id": "GER", "vote_id": "", "approve": True})

        # Hall reflects spectator presence and spectator count.
        hall2 = spec.handle_message({"type": "get_hall_state"})
        solo_entry2 = next(m for m in hall2["active_matches"] if m["match_id"] == solo_entry["match_id"])
        self.assertEqual(solo_entry2["spectator_count"], 1)
        spec_presence = next(p for p in hall2["online_players"] if p["player_id"] == "p_spec")
        self.assertEqual(spec_presence["activity"], "spectating")

        # get_state returns live spectator snapshot.
        snap2 = spec.handle_message({"type": "get_state"})
        self.assertTrue(snap2["state"]["spectating"])

        # Leaving spectate detaches cleanly.
        left = spec.handle_message({"type": "leave_spectate"})
        self.assertEqual(left["type"], "left_room")
        self.assertEqual(len(solo._spectators), 0)

        # Cannot spectate sandbox or non-existent match.
        with self.assertRaises(ValueError):
            spec.handle_message({"type": "spectate_match", "match_id": sand_entry["match_id"]})
        with self.assertRaises(ValueError):
            spec.handle_message({"type": "spectate_match", "match_id": "nonexistent"})


if __name__ == "__main__":
    unittest.main()
