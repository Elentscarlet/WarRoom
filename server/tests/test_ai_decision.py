import json
import unittest
from dataclasses import replace
from pathlib import Path

from server.warroom_server.ai.decision import Decision
from server.warroom_server.game.engine import GameEngine
from server.warroom_server.game.models import Resources
from server.warroom_server.game.phases import Phase
from server.warroom_server.ai.manager import advance
from server.warroom_server.transport import ClientSession


EXAMPLES = Path(__file__).resolve().parents[2] / "sample" / "ai"


def fixtures():
    client = ClientSession("private-human-id")
    client.handle_message({"type": "start_solo", "country_id": "GER"})
    state = client.engine.state
    production = replace(state, round_state=replace(state.round_state, phase=Phase.PRODUCTION),
                         countries={**state.countries, "SOV": replace(state.countries["SOV"], stress=2)})
    return {"planning": state, "production": production}


def sample(name, state):
    return {"messages": Decision(state, "SOV").messages()}


def data(decision):
    return json.loads(decision.messages()[1]["content"])


class DecisionTests(unittest.TestCase):
    def setUp(self):
        self.states = fixtures()

    def test_examples_match_and_hide_secrets(self):
        for name, state in self.states.items():
            private = replace(state, planning_orders={"GER": [{"note": "classified"}]},
                              planning_bids={"GER": 3}, production_orders={"GER": {"note": "secret"}},
                              previous_operations={"GER": [{"target": "G7", "result": "hidden"}]})
            request = sample(name, private)
            self.assertEqual(request, sample(name, state))
            self.assertEqual(request, json.loads((EXAMPLES / (name + ".json")).read_text(encoding="utf-8")))
            for key in ("player_id", "private-human-id", "ai_SOV", "match_id", "planning_bids",
                        "planning_orders", "production_orders", "classified", "secret"):
                self.assertNotIn(f'"{key}"', request["messages"][1]["content"])
            rules = request["messages"][0]["content"]
            self.assertIn("G1", rules)
            self.assertIn("R1", rules)
            self.assertEqual("oil_bid" in rules, name == "planning")
            self.assertEqual("relief" in rules, name == "production")

    def test_naval_stances_exclude_transports_and_validate_before_changes(self):
        from server.warroom_server.game.combat_session import open_combat_session
        from server.warroom_server.game.models import Unit
        state = self.states["planning"]
        tid = "A-5"
        units = {("SOV", "1"): Unit("1", tid, "navy", {"CR": 2, "SS": 1}, False),
                 ("SOV", "2"): Unit("2", tid, "army", {"inf": 3}, False),
                 ("GER", "3"): Unit("3", tid, "navy", {"BB": 1}, False)}
        session = open_combat_session(tid, state.tiles[tid], units)
        state = replace(state, units=units, combat_sessions={tid: session},
                        round_state=replace(state.round_state, phase=Phase.COMBAT))
        engine = GameEngine(state)
        decision = Decision(state, "SOV", tid)
        payload = data(decision)
        self.assertNotIn("board", payload)
        self.assertNotIn("units", payload)
        battle = payload["battle"]
        self.assertTrue(battle["is_sea"])
        self.assertIn("port_support", battle)
        self.assertEqual(battle["forces"]["SOV"], {"CR": 2, "SS": 1})
        self.assertEqual(battle["allowed"]["SS"], ["潜航"])
        for invalid in ({"防御": 2}, {"进攻": True, "护航": 1}, {"护航": -1, "进攻": 3}):
            with self.assertRaises(ValueError):
                decision.submit(engine, {"stances": {"CR": invalid, "SS": {"潜航": 1}}})
            self.assertIs(engine.state, state)
        decision.submit(engine, {"stances": {"CR": {"护航": 1, "进攻": 1}, "SS": {"潜航": 1}}})
        tokens = engine.state.combat_sessions[tid]["tokens"]
        self.assertCountEqual([t["stance"] for t in tokens if t["troop"] == "CR"], ["护航", "进攻"])

    def test_briefing_in_both_phases(self):
        from server.warroom_server.ai.report import _extract_static_map
        prefixes = []
        for state in self.states.values():
            d = Decision(state, "SOV")
            payload = data(d)
            rules = d.messages()[0]["content"]
            prefixes.append(rules.split("\n\n## 当前阶段：")[0])
            self.assertIn("| ftr | 制空 | 3 | 对地0 | 2 |", rules)
            self.assertIn("兵力优势", rules)
            self.assertEqual(list(payload)[-1], "task")
            static = _extract_static_map(rules)
            board = payload["board"]
            self.assertEqual(set(board), {k for k, t in state.tiles.items() if not t.is_impassable})
            self.assertEqual(set(static), set(board))
            self.assertTrue(static["R1"]["capital"])
            self.assertEqual(static["R1"]["name"], "莫斯科")
            self.assertEqual(board["R1"]["factory_limit"], 5)
            self.assertIn("R5", static["R1"]["rail"])
            self.assertEqual(static["R4"]["ports"], ["A-5"])
            self.assertEqual(board["N14"]["neutral_garrison"]["inf"], 6)
            self.assertEqual(board["R6"]["stationed"], {"SOV": {"army": 5}})
            self.assertNotIn("moves", payload)
            self.assertNotIn("candidates", payload)
            self.assertNotIn("unit_costs", payload)
            for tile in board.values():
                self.assertNotIn("enemy_reach", tile)
                self.assertNotIn("adjacent_enemy_army", tile)
            self.assertEqual(static["R6"]["base_income"], {"oil": 2})
            self.assertEqual(sum(payload["on_map_totals"]["SOV"].values()), 52)
            self.assertEqual(sum(payload["on_map_totals"]["GER"].values()), 46)
            self.assertIn('"inf":{"oil":0,"iron":0,"osr":2}', rules)
        self.assertEqual(prefixes[0], prefixes[1])

    def test_briefing_updates_after_moves_and_damage(self):
        s = self.states["production"]
        s.units["GER", "61"].tile_id = "R6"
        s.tiles["R6"] = replace(s.tiles["R6"], in_conflict=True, railway_usable=False, bomb_tokens=1)
        s = replace(s, movement_log=(
            {"country_id": "GER", "unit_id": "61", "status": "hidden-operation"},
            {"country_id": "SOV", "unit_id": "57", "status": "invalid", "note": "hidden-note"},
        ))
        payload = data(Decision(s, "SOV"))
        tile = payload["board"]["R6"]
        self.assertEqual(tile["stationed"]["GER"]["army"], 6)
        self.assertTrue(tile["rail_disabled"])
        self.assertIn("reduced_income", tile)
        self.assertEqual(payload["current_operations"], [{"unit_id": "57", "status": "invalid"}])
        self.assertNotIn("hidden-", json.dumps(payload))

    def test_nine_independent_commands_execute_in_order(self):
        state = self.states["planning"]
        decision = Decision(state, "SOV")
        payload = data(decision)
        self.assertNotIn("candidates", payload)
        self.assertEqual(payload["max_orders"], 9)
        self.assertIn("G7", state.tiles["R4"].neighbor_ids)
        for uid, target in (("29", "A-5"), ("57", "N14")):
            decision.submit(GameEngine(state), {"orders": [{"unit_id": uid, "to_tile_id": target}], "oil_bid": 0})
        engine = GameEngine(state)
        actor = state.round_state.officers.scheduler
        moves = [("23", "G7"), ("15", "G7"), ("29", "G8"), ("13", "G8"), ("67", "R4"),
                 ("21", "R5"), ("57", "R7"), ("34", "R1"), ("58", "R6")]
        orders = [{"unit_id": uid, "to_tile_id": dest} for uid, dest in moves]
        decision.submit(engine, {"orders": orders, "oil_bid": 1})
        engine.submit_planning("GER", 0, [])
        engine.pick_turn_order_slot(actor, "SOV", 0)
        engine.pick_turn_order_slot(actor, "GER", 1)
        for i, (uid, dest) in enumerate(moves):
            engine.execute_movement_order(actor, "SOV", i)
            entry = engine.state.movement_log[-1]
            self.assertEqual((entry["unit_id"], entry["to_tile_id"], entry["status"]), (uid, dest, "moved"))
        self.assertIn("rail", {entry["mode"] for entry in engine.state.movement_log})
        self.assertEqual(engine.state.units["SOV", "26"].tile_id, "R1")

    def test_order_limit_and_fully_pinned_army(self):
        state = self.states["planning"]
        units = dict(state.units)
        units["GER", "pin"] = replace(units["SOV", "29"], tile_id="R4", strength={"inf": 8})
        sov = replace(state.countries["SOV"], max_planning_orders=1)
        state = replace(state, units=units, countries={**state.countries, "SOV": sov})
        payload = data(Decision(state, "SOV"))
        with self.assertRaises(ValueError):
            Decision(state, "SOV").submit(GameEngine(state), {
                "oil_bid": 0, "orders": [{"unit_id": "29", "to_tile_id": "G7"}]})
        self.assertEqual(payload["max_orders"], 1)
        with self.assertRaises(ValueError):
            Decision(state, "SOV").submit(GameEngine(state), {
                "oil_bid": 0, "orders": [{"unit_id": "23", "to_tile_id": "G7"},
                                         {"unit_id": "15", "to_tile_id": "G7"}]})

    def test_mixed_production_and_reserves(self):
        s = self.states["production"]
        s.countries["SOV"].stockpile = Resources(3, 6, 11)
        actor = s.round_state.officers.scheduler
        engine = GameEngine(s)
        d = Decision(s, "SOV")
        self.assertNotIn("candidates", data(d))
        self.assertEqual(data(d)["sites"]["R1"], 5)
        selection = d.submit(engine, d.offline())
        self.assertEqual(selection["units"], {"arm": 3, "inf": 4})
        self.assertEqual(selection["remaining"], {"oil": 0, "iron": 0, "osr": 0})
        engine.submit_production(actor, "GER", {"inf": 1})
        self.assertEqual(engine.state.pending_deployments["SOV"], selection["allocations"])
        self.assertEqual(engine.state.production_pool["GER"], {"inf": 1})
        self.assertFalse(engine.state.production_pool["SOV"])
        self.assertEqual(engine.state.countries["SOV"].stockpile, Resources(0, 0, 0))

    def test_mixed_branches_and_relief(self):
        s = self.states["production"]
        engine = GameEngine(s)
        engine.submit_production(s.round_state.officers.scheduler, "GER", {})
        d = Decision(engine.state, "SOV")
        allocation = {"R4": {"inf": 1, "ftr": 1, "SS": 1}, "R1": {"art": 1}}
        selected = d.submit(engine, {"allocations": allocation, "relief_payment": {"osr": 5},
                                     "reserve_reason": "下轮竞价"})
        self.assertEqual(selected["relief_count"], 1)
        self.assertEqual(engine.state.countries["SOV"].stress, 1)
        self.assertEqual(engine.state.countries["SOV"].stockpile, Resources(3, 1, 1))
        self.assertEqual(engine.state.pending_deployments["SOV"], allocation)
        refit = GameEngine(replace(engine.state, round_state=replace(s.round_state, phase=Phase.REFIT_DEPLOY),
                                   production_assigning=False))
        advance(refit, "SOV")
        self.assertFalse(refit.state.pending_deployments.get("SOV"))
        # R4 inf and R1 art reinforce existing stacks; R4 ftr and A-5 SS create new units.
        self.assertEqual(refit.state.units["SOV", "29"].strength["inf"], s.units["SOV", "29"].strength["inf"] + 1)
        self.assertEqual(refit.state.units["SOV", "26"].strength["art"], s.units["SOV", "26"].strength["art"] + 1)
        added = [u for k, u in refit.state.units.items() if k not in s.units]
        self.assertEqual(len(added), 2)
        self.assertTrue(any(u.tile_id == "R4" and u.strength == {"ftr": 1} for u in added))
        self.assertTrue(any(u.tile_id == "A-5" and u.strength == {"SS": 1} for u in added))

    def test_refit_consolidates_same_tile_units(self):
        from server.warroom_server.game.models import Unit
        s = self.states["planning"]
        units = {
            ("SOV", "21"): Unit("21", "R4", "army", {"inf": 3}, False),
            ("SOV", "22"): Unit("22", "R4", "army", {"inf": 2, "art": 1}, False),
            ("SOV", "23"): Unit("23", "R4", "army", {"arm": 2}, False),
            ("SOV", "24"): Unit("24", "R4", "army", {"inf": 2}, False),
            ("GER", "48"): s.units["GER", "48"],
        }
        sov = replace(s.countries["SOV"], unit_ids=["21", "22", "23", "24"])
        ger = replace(s.countries["GER"], unit_ids=["48"])
        state = replace(
            s, units=units, countries={"SOV": sov, "GER": ger},
            round_state=replace(s.round_state, phase=Phase.REFIT_DEPLOY),
        )
        engine = GameEngine(state)
        advance(engine, "SOV")
        sov_units = [u for (cid, _), u in engine.state.units.items() if cid == "SOV"]
        # 3+3+2+2 = 10 pieces consolidate into two stacks (7 + 3) instead of four fragments.
        self.assertEqual(sorted(sum(u.strength.values()) for u in sov_units), [3, 7])

    def test_planning_reorg_split_merge_and_atomic_rollback(self):
        from server.warroom_server.game.models import Unit
        state = self.states["planning"]
        # Test split with alias + ordering both original and newly split unit.
        engine = GameEngine(state)
        decision = Decision(state, "SOV")
        selected = decision.submit(engine, {
            "oil_bid": 1,
            "reorg": [
                {"op": "split", "unit_id": "23", "strength": {"inf": 2, "arm": 1}, "as": "spear"},
            ],
            "orders": [
                {"unit_id": "spear", "to_tile_id": "G7"},
                {"unit_id": "23", "to_tile_id": "G6"},
            ],
        })
        new_id = selected["reorg"][0]["new_unit_id"]
        self.assertEqual(engine.state.units["SOV", new_id].strength, {"inf": 2, "arm": 1})
        self.assertEqual(engine.state.units["SOV", "23"].strength, {"inf": 2, "art": 1, "arm": 1})
        self.assertEqual([o["unit_id"] for o in selected["orders"]], [new_id, "23"])

        # Test merge two same-tile units and move the combined stack with one order.
        merged_units = dict(state.units)
        merged_units["SOV", "88"] = Unit("88", "R4", "army", {"arm": 2}, False)
        sov = replace(state.countries["SOV"], unit_ids=[*state.countries["SOV"].unit_ids, "88"])
        m_state = replace(state, units=merged_units, countries={**state.countries, "SOV": sov})
        m_engine = GameEngine(m_state)
        m_sel = Decision(m_state, "SOV").submit(m_engine, {
            "oil_bid": 0,
            "reorg": [{"op": "merge", "from_unit_id": "88", "to_unit_id": "29"}],
            "orders": [{"unit_id": "29", "to_tile_id": "G8"}],
        })
        self.assertNotIn(("SOV", "88"), m_engine.state.units)
        self.assertEqual(m_engine.state.units["SOV", "29"].strength, {"inf": 4, "art": 2, "arm": 2})
        self.assertEqual(m_sel["reorg"], [{"op": "merge", "from_unit_id": "88", "to_unit_id": "29"}])

        # Test atomic rollback: valid split followed by illegal order must leave engine.state untouched.
        bad_engine = GameEngine(state)
        for bad in (
            {
                "oil_bid": 0,
                "reorg": [{"op": "split", "unit_id": "23", "strength": {"inf": 2}, "as": "s1"}],
                "orders": [{"unit_id": "s1", "to_tile_id": "G1"}],  # illegal route
            },
            {
                "oil_bid": 0,
                "reorg": [{"op": "split", "unit_id": "23", "strength": {"inf": 2}, "as": "23"}],  # collides
                "orders": [],
            },
            {
                "oil_bid": 0,
                "reorg": [{"op": "merge", "from_unit_id": "23", "to_unit_id": "29"}],  # different tiles
                "orders": [],
            },
        ):
            with self.assertRaises(ValueError):
                Decision(state, "SOV").submit(bad_engine, bad)
            self.assertIs(bad_engine.state, state)

    def test_morale_discard_prefers_osr_over_iron(self):
        s = self.states["planning"]
        sov = replace(s.countries["SOV"], stockpile=Resources(oil=4, iron=5, osr=10))
        state = replace(
            s,
            countries={**s.countries, "SOV": sov},
            round_state=replace(s.round_state, phase=Phase.MORALE),
            morale_resolving_penalties=True,
            pending_resource_discard={"SOV": 3},
        )
        engine = GameEngine(state)
        advance(engine, "SOV")
        self.assertEqual(engine.state.countries["SOV"].stockpile, Resources(oil=4, iron=5, osr=7))

    def test_bad_production_leaves_no_partial_charges(self):
        s = self.states["production"]
        d = Decision(s, "SOV")
        engine = GameEngine(s)
        valid = {"allocations": {"R1": {"inf": 1}}, "relief_payment": {}, "reserve_reason": "竞价"}
        for bad in ({"id": "old"}, dict(valid, reserve_reason=" "),
                    dict(valid, relief_payment={"iron": 4}), dict(valid, relief_payment={"osr": 15}),
                    dict(valid, relief_payment={"oil": True, "iron": 4}),
                    *(dict(valid, allocations=items) for items in (
                        {"R1": {"SS": 1}}, {"G1": {"inf": 1}}, {"R4": {"inf": 2, "art": 2}},
                        {"R1": {"inf": -1}}, {"R1": {"inf": True}}, {"R1": {"XX": 1}},
                        {"R1": {"art": 3}, "R7": {"arm": 1}}))):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                d.submit(engine, bad)
            self.assertIs(engine.state, s)

    def test_zero_resources(self):
        s = self.states["production"]
        s.countries["SOV"].stockpile = Resources(0, 0, 0)
        d = Decision(s, "SOV")
        self.assertEqual(d.submit(GameEngine(s), d.offline())["units"], {})

    def test_reject_stale_foreign_and_invalid_answers(self):
        state = self.states["planning"]
        decision = Decision(state, "SOV")
        engine = GameEngine(state)
        answer = decision.offline()
        move = {"unit_id": "23", "to_tile_id": "G7"}
        ten = [{"unit_id": uid, "to_tile_id": "R4"} for uid in
               ("23", "67", "57", "21", "26", "66", "34", "58", "15", "11")]
        for invalid in ({"id": "bad", "oil_bid": 0}, dict(answer, oil_bid=7),
                        dict(answer, oil_bid=True), dict(answer, orders=ten),
                        dict(answer, orders=[move, move]), dict(answer, orders=[dict(move, unit_id="999")]),
                        dict(answer, orders=[move, dict(move, unit_id="29", to_tile_id="G1")]),
                        dict(answer, orders=[dict(move, from_tile_id="R1")]),
                        dict(answer, orders=[dict(move, unit_id=23)])):
            with self.assertRaises(ValueError):
                decision.submit(engine, invalid)
        self.assertIs(engine.state, state)
        decision.submit(engine, answer)
        with self.assertRaises(ValueError):
            decision.submit(engine, answer)

    def test_previous_round_only(self):
        for state in self.states.values():
            state = replace(state, round_state=replace(state.round_state, round_number=3),
                            previous_operations={"SOV": [{"target": "G7", "result": "moved"}]},
                            battle_reports=({"round": 1, "tile_id": "G8", "participants": ["SOV"]},
                                            {"round": 2, "tile_id": "G7", "participants": ["SOV"]}))
            memory = data(Decision(state, "SOV"))["previous"]
            self.assertEqual(memory, {"round": 2, "targets": ["G7"], "results": {"G7": ["moved", "no_change"]},
                                      "unresolved": ["G7"]})

    def test_ai_repairs_damaged_units_by_value_and_preserves_them(self):
        from server.warroom_server.game.combat_session import open_combat_session
        from server.warroom_server.game.models import Unit
        state = self.states["planning"]
        tid = "R4"
        units = {
            ("SOV", "1"): Unit("1", tid, "army", {"arm": 1, "inf": 1}, False),
            ("SOV", "2"): Unit("2", tid, "air_force", {"bmr": 1}, False),
            ("GER", "3"): Unit("3", tid, "army", {"inf": 1}, False),
        }
        session = open_combat_session(tid, state.tiles[tid], units)
        session["stage"] = "done"
        for tok in session["tokens"]:
            if tok["country_id"] == "SOV":
                tok["hp"] = 1
                tok["max_hp"] = 2 if tok["troop"] != "arm" else 3
                if tok["troop"] == "inf":
                    tok["stance"] = "防御"
            else:
                tok["hp"] = 0
        sov = replace(state.countries["SOV"], stockpile=Resources(oil=0, iron=1, osr=1))
        state = replace(
            state,
            units=units,
            countries={**state.countries, "SOV": sov},
            combat_sessions={tid: session},
            round_state=replace(state.round_state, phase=Phase.COMBAT),
        )
        engine = GameEngine(state)
        advance(engine, "SOV")
        sess = engine.state.combat_sessions[tid]
        repaired = {t["troop"]: t["hp"] for t in sess["tokens"] if t["country_id"] == "SOV"}
        self.assertEqual(repaired["bmr"], 2)
        self.assertEqual(repaired["arm"], 3)
        self.assertEqual(repaired["inf"], 1)
        self.assertEqual(engine.state.countries["SOV"].stockpile, Resources(0, 0, 0))

    def test_ai_hit_targeting_and_black_white_synergy(self):
        from server.warroom_server.ai.manager import _pick_hit_target, _pick_bomb_target, _pick_air_landing_tile, _take, _LOW_TO_HIGH_TROOPS
        surface_tokens = [
            {"country_id": "GER", "unit_id": "1", "troop": "inf", "stance": "防御", "hp": 1, "max_hp": 2},
            {"country_id": "GER", "unit_id": "2", "troop": "arm", "stance": "进攻", "hp": 2, "max_hp": 2},
            {"country_id": "GER", "unit_id": "3", "troop": "arm", "stance": "防御", "hp": 3, "max_hp": 3},
        ]
        picked_black = _pick_hit_target(surface_tokens, "black", "surface", {"black": 1, "white": 1})
        self.assertEqual(picked_black["unit_id"], "2")
        # Same-slot mixed HP: black+white synergy must never pick a higher-HP token in a slot with a lower-HP token.
        mixed_slot_tokens = [
            {"country_id": "GER", "unit_id": "1", "troop": "arm", "stance": "进攻", "hp": 1, "max_hp": 2},
            {"country_id": "GER", "unit_id": "2", "troop": "arm", "stance": "进攻", "hp": 2, "max_hp": 2},
            {"country_id": "GER", "unit_id": "3", "troop": "art", "stance": "对地", "hp": 2, "max_hp": 2},
        ]
        picked_mixed = _pick_hit_target(mixed_slot_tokens, "black", "surface", {"black": 1, "white": 1})
        self.assertNotEqual(picked_mixed["unit_id"], "2")
        self.assertEqual(picked_mixed["unit_id"], "3")
        # Even when only the mixed-HP slot exists, must pick the min-HP token ("1") so assign_combat_hit succeeds.
        only_mixed_slot = mixed_slot_tokens[:2]
        self.assertEqual(
            _pick_hit_target(only_mixed_slot, "black", "surface", {"black": 1, "white": 1})["unit_id"],
            "1",
        )
        surface_tokens[1]["hp"] = 1
        picked_white = _pick_hit_target(surface_tokens, "white", "surface", {"white": 1})
        self.assertEqual(picked_white["unit_id"], "2")
        air_tokens = [
            {"country_id": "GER", "unit_id": "4", "troop": "ftr", "stance": "制空", "hp": 1, "max_hp": 2},
            {"country_id": "GER", "unit_id": "5", "troop": "bmr", "stance": "空地支援", "hp": 1, "max_hp": 2},
        ]
        self.assertEqual(_pick_hit_target(air_tokens, "white", "air", {"white": 1})["troop"], "bmr")
        tile = self.states["planning"].tiles["G1"]
        self.assertEqual(
            _pick_bomb_target([["resource", "osr"], ["resource", "oil"], ["deployment", "bmr"]], tile),
            ["deployment", "bmr"],
        )
        self.assertEqual(
            _pick_bomb_target([["resource", "osr"], ["resource", "oil"], ["infrastructure", ""]], tile),
            ["resource", "oil"],
        )
        self.assertEqual(_take({"arm": 2, "art": 1, "inf": 3}, 2, _LOW_TO_HIGH_TROOPS), {"inf": 2})
        s = self.states["planning"]
        s_conflict = replace(s, tiles={**s.tiles, "R4": replace(s.tiles["R4"], in_conflict=True)})
        self.assertEqual(_pick_air_landing_tile(s_conflict, "SOV", ["R4", "R1"]), "R1")

    def test_combat_summary_offline_stances_and_auto_thinking(self):
        from configparser import ConfigParser
        from server.warroom_server.ai.billing import Settings
        from server.warroom_server.game.combat_session import open_combat_session
        from server.warroom_server.game.models import Unit
        state = self.states["planning"]
        tid = "R4"
        units = {
            ("SOV", "1"): Unit("1", tid, "army", {"inf": 4, "art": 1, "arm": 1}, False),
            ("SOV", "2"): Unit("2", tid, "air_force", {"ftr": 2, "bmr": 1}, False),
            ("GER", "3"): Unit("3", tid, "army", {"inf": 4, "arm": 2}, False),
        }
        session = open_combat_session(tid, state.tiles[tid], units)
        state = replace(
            state, units=units, combat_sessions={tid: session},
            round_state=replace(state.round_state, phase=Phase.COMBAT),
        )
        decision = Decision(state, "SOV", tid)
        payload = data(decision)
        self.assertIn("repair_stockpile", payload)
        summary = payload["battle"]["summary"]
        self.assertEqual(summary["my_units"], 9)
        self.assertEqual(summary["enemy_units"], 6)
        self.assertEqual(summary["enemy_air_units"], 0)
        self.assertEqual(summary["enemy_max_air_dice"], 2)
        self.assertEqual(summary["enemy_max_surface_dice"], 16)
        off = decision.offline()["stances"]
        self.assertEqual(off["ftr"], {"对地": 2})
        self.assertEqual(off["art"], {"对地": 1})
        self.assertEqual(off["bmr"], {"空地支援": 1})
        self.assertEqual(off["inf"], {"防御": 4})
        cp = ConfigParser()
        cp.read_string(
            "[deepseek]\napi_key = test-key\nendpoint = https://api.deepseek.com/chat/completions\n"
            "balance_path = /user/balance\nmodel = deepseek-flash\nthinking = enabled\n"
            "reasoning_effort = low\ntimeout_seconds = 60\nbudget_yuan = 1.00\n"
        )
        cfg = Settings(cp)
        self.assertEqual((cfg.for_phase("COMBAT", battle_units=4).thinking, cfg.for_phase("COMBAT", battle_units=4).reasoning_effort), ("disabled", None))
        self.assertEqual((cfg.for_phase("COMBAT", battle_units=10).thinking, cfg.for_phase("COMBAT", battle_units=10).reasoning_effort), ("enabled", "low"))

        # Zero enemy air auto-corrects strictly dominated CAP fighters and AA artillery
        validated = decision.validate({"stances": {
            "inf": {"防御": 4}, "art": {"防空": 1}, "arm": {"防御": 1},
            "ftr": {"制空": 2}, "bmr": {"空地支援": 1},
        }})["stances"]
        self.assertEqual(validated["ftr"], {"对地": 2})
        self.assertEqual(validated["art"], {"对地": 1})

        # When enemy DOES have air units, CAP and AA stances are preserved as chosen
        units_with_air = {**units, ("GER", "4"): Unit("4", tid, "air_force", {"ftr": 2}, False)}
        session_air = open_combat_session(tid, state.tiles[tid], units_with_air)
        state_air = replace(state, units=units_with_air, combat_sessions={tid: session_air})
        decision_air = Decision(state_air, "SOV", tid)
        validated_air = decision_air.validate({"stances": {
            "inf": {"防御": 4}, "art": {"防空": 1}, "arm": {"防御": 1},
            "ftr": {"制空": 2}, "bmr": {"空地支援": 1},
        }})["stances"]
        self.assertEqual(validated_air["ftr"], {"制空": 2})
        self.assertEqual(validated_air["art"], {"防空": 1})

    def test_planning_accepts_country_prefixed_unit_ids(self):
        state = self.states["planning"]
        eng = GameEngine(state)
        decision = Decision(state, "SOV")
        res = decision.submit(eng, {
            "oil_bid": 0,
            "reorg": [{"op": "split", "unit_id": "SOV:26", "strength": {"inf": 1}, "as": "s1"}],
            "orders": [{"unit_id": "SOV:26", "to_tile_id": "R4"}, {"unit_id": "s1", "to_tile_id": "R5"}],
        })
        self.assertEqual(res["orders"][0]["unit_id"], "26")
        self.assertEqual(len(res["reorg"]), 1)
