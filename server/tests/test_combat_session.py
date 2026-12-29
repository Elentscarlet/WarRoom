import sys
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from warroom_server.game import combat_session as cs
from warroom_server.game.engine import GameEngine
from warroom_server.game.models import CountryStatus, Resources, UnitType
from warroom_server.game.phases import Phase
from warroom_server.game.save_load import deserialize_match_state, serialize_match_state
from warroom_server.scenarios import load_setup
from warroom_server.transport import ClientSession, Room, RoomManager

_PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _make_global_setup():
    sc = _PROJECT_ROOT / "warroom" / "data" / "global_war.json"
    import json

    cids = list(json.loads(sc.read_text(encoding="utf-8"))["countries"].keys())
    players = {cid: "p1" for cid in cids}
    officers = SimpleNamespace(
        scheduler="p1",
        planning=None,
        combat=None,
        economy_morale_production=None,
        lead_for=lambda _p: "p1",
    )
    return load_setup(players, officers, scenario_path=sc), sc


def _unit_from(setup, cid: str, utype: UnitType, uid: str, tid: str, strength: dict):
    base = next(
        u for (uc, _), u in setup.units.items() if uc == cid and u.unit_type == utype
    )
    return replace(base, id=uid, tile_id=tid, strength=dict(strength))


class CombatSessionP0Tests(unittest.TestCase):
    def setUp(self):
        self.setup, self.sc = _make_global_setup()
        self.countries = {
            k: replace(c, stockpile=Resources(oil=10, iron=10, osr=10))
            for k, c in self.setup.countries.items()
        }
        self.tiles = dict(self.setup.tiles)

    def test_p0_1_ocean_slots_no_port_bombing_and_stats(self):
        stances = [s["stance"] for s in cs.OCEAN_SLOTS if s["troop"] == "bmr"]
        self.assertEqual(stances, ["对海轰炸"])
        self.assertEqual(cs._SLOT_STATS[(True, "bmr", "对海轰炸")]["surface"], 3)
        self.assertEqual(cs._SLOT_STATS[(False, "arm", "进攻")]["hp"], 2)
        self.assertEqual(cs._SLOT_STATS[(False, "inf", "进攻")]["hp"], 1)

        units = {
            ("JPN", "11"): _unit_from(self.setup, "JPN", UnitType.AIR_FORCE, "11", "P-1", {"bmr": 1}),
            ("USA", "12"): _unit_from(self.setup, "USA", UnitType.NAVY, "12", "P-1", {"BB": 1}),
        }
        sess = cs.open_combat_session("P-1", self.tiles["P-1"], units)
        with self.assertRaises(ValueError):
            cs.set_combat_stances(sess, "JPN", [{"troop": "bmr", "to_stance": "港口轰炸", "count": 1}])
        by_s = cs._tokens_by_side(sess)
        self.assertEqual(cs._compute_stage_power(by_s["axis"], "bombing", True), 0)
        self.assertEqual(cs._compute_stage_power(by_s["axis"], "surface", True), 3)

    def test_p0_2_skip_air_when_no_aircraft_and_pure_air_skips_surface(self):
        units = {
            ("GER", "11"): _unit_from(self.setup, "GER", UnitType.ARMY, "11", "R1", {"inf": 2}),
            ("SOV", "12"): _unit_from(self.setup, "SOV", UnitType.ARMY, "12", "R1", {"inf": 2}),
        }
        sess = cs.open_combat_session("R1", self.tiles["R1"], units)
        for p in sess["participants"]:
            sess = cs.confirm_combat_session(sess, p, True, self.countries, self.tiles)
        self.assertEqual(sess["stage"], "surface")

        # Pure air battle -> air -> done (never surface)
        air_units = {
            ("GER", "11"): _unit_from(self.setup, "GER", UnitType.AIR_FORCE, "11", "R1", {"ftr": 1}),
            ("SOV", "12"): _unit_from(self.setup, "SOV", UnitType.AIR_FORCE, "12", "R1", {"ftr": 1}),
        }
        air_sess = cs.open_combat_session("R1", self.tiles["R1"], air_units)
        for p in air_sess["participants"]:
            air_sess = cs.confirm_combat_session(air_sess, p, True, self.countries, self.tiles)
        self.assertEqual(air_sess["stage"], "air")
        with patch.object(cs, "roll_d12_batch", return_value={"yellow": 1}):
            air_sess, c2, t2 = cs.roll_or_advance_combat(air_sess, self.countries, self.tiles)  # batch 1 (axis)
            air_sess, c2, t2 = cs.roll_or_advance_combat(air_sess, c2, t2)  # batch 2 (allies)
            air_sess, c2, t2 = cs.roll_or_advance_combat(air_sess, c2, t2)  # done
        self.assertEqual(air_sess["stage"], "done")

    def test_p0_3_advantage_locked_and_alternating_10_batches_and_port_status(self):
        # 12 vs 21 dice with axis first -> 10, 10, 2, 10, 1
        units = {
            ("GER", "11"): _unit_from(self.setup, "GER", UnitType.ARMY, "11", "R1", {"arm": 3}),  # 防御: 2*3=6? Set to 进攻 -> 4*3=12
            ("SOV", "12"): _unit_from(self.setup, "SOV", UnitType.ARMY, "12", "R1", {"arm": 5, "art": 1}),  # 进攻5*4 + 对地1*2? Wait: 5*4=20 + inf(防御:1)=21
        }
        units[("SOV", "12")] = replace(units[("SOV", "12")], strength={"arm": 5, "inf": 1})
        sess = cs.open_combat_session("R1", self.tiles["R1"], units, turn_order=("GER", "SOV"))
        sess = cs.set_combat_stances(sess, "GER", [{"troop": "arm", "to_stance": "进攻", "count": 3}])
        sess = cs.set_combat_stances(sess, "SOV", [{"troop": "arm", "to_stance": "进攻", "count": 5}, {"troop": "inf", "to_stance": "防御", "count": 1}])
        for p in sess["participants"]:
            sess = cs.confirm_combat_session(sess, p, True, self.countries, self.tiles)
        self.assertEqual(sess["stage"], "surface")
        self.assertEqual(sess["surface_advantage"], "allies")

        batch_seq = []
        with patch.object(cs, "roll_d12_batch", side_effect=lambda n: {"yellow": 0, "blue": 0, "green": 0, "red": 0, "black": 0, "white": n} if n else {}):
            c_cur, t_cur = self.countries, self.tiles
            while sess["stage"] == "surface":
                sess, c_cur, t_cur = cs.roll_or_advance_combat(sess, c_cur, t_cur)
                if sess["rolled"]:
                    ax_c = sum(sess["raw_rolls"].get("axis", {}).values())
                    al_c = sum(sess["raw_rolls"].get("allies", {}).values())
                    batch_seq.append((ax_c, al_c))
        self.assertEqual(
            batch_seq,
            [(10, 0), (0, 10), (2, 0), (0, 10), (0, 1)],
        )

        # Also test allies first -> (0, 10), (10, 0), (0, 10), (2, 0), (0, 1)
        sess_al = cs.open_combat_session("R1", self.tiles["R1"], units, turn_order=("SOV", "GER"))
        sess_al = cs.set_combat_stances(sess_al, "GER", [{"troop": "arm", "to_stance": "进攻", "count": 3}])
        sess_al = cs.set_combat_stances(sess_al, "SOV", [{"troop": "arm", "to_stance": "进攻", "count": 5}, {"troop": "inf", "to_stance": "防御", "count": 1}])
        for p in sess_al["participants"]:
            sess_al = cs.confirm_combat_session(sess_al, p, True, self.countries, self.tiles)
        batch_seq_al = []
        with patch.object(cs, "roll_d12_batch", side_effect=lambda n: {"yellow": 0, "blue": 0, "green": 0, "red": 0, "black": 0, "white": n} if n else {}):
            c_cur, t_cur = self.countries, self.tiles
            while sess_al["stage"] == "surface":
                sess_al, c_cur, t_cur = cs.roll_or_advance_combat(sess_al, c_cur, t_cur)
                if sess_al["rolled"]:
                    ax_c = sum(sess_al["raw_rolls"].get("axis", {}).values())
                    al_c = sum(sess_al["raw_rolls"].get("allies", {}).values())
                    batch_seq_al.append((ax_c, al_c))
        self.assertEqual(
            batch_seq_al,
            [(0, 10), (10, 0), (0, 10), (2, 0), (0, 1)],
        )

        # Port support remains valid in blue (LABOR_AND_CIVIL_UNREST), fails in yellow (DYSFUNCTIONAL_INFRASTRUCTURE) or worse
        self.assertTrue(cs._has_port_support("P-1", "axis", self.countries, self.tiles))
        blue_countries = dict(self.countries)
        blue_countries["JPN"] = replace(blue_countries["JPN"], status=CountryStatus.LABOR_AND_CIVIL_UNREST)
        self.assertTrue(cs._has_port_support("P-1", "axis", blue_countries, self.tiles))
        yellow_countries = dict(self.countries)
        yellow_countries["JPN"] = replace(yellow_countries["JPN"], status=CountryStatus.DYSFUNCTIONAL_INFRASTRUCTURE)
        self.assertFalse(cs._has_port_support("P-1", "axis", yellow_countries, self.tiles))

    def test_p0_4_color_order_black_white_sub_and_escort(self):
        # Blue two slots pending -> green rejected
        sea_units = {
            ("JPN", "11"): _unit_from(self.setup, "JPN", UnitType.NAVY, "11", "P-1", {"CR": 2, "CV": 1}),
            ("USA", "12"): _unit_from(self.setup, "USA", UnitType.NAVY, "12", "P-1", {"BB": 1}),
        }
        sess = cs.open_combat_session("P-1", self.tiles["P-1"], sea_units, turn_order=("USA", "JPN"))
        sess = cs.set_combat_stances(sess, "JPN", [{"troop": "CR", "to_stance": "进攻", "count": 1}])
        for p in sess["participants"]:
            sess = cs.confirm_combat_session(sess, p, True, self.countries, self.tiles)
        with patch.object(cs, "roll_d12_batch", return_value={"blue": 1, "green": 1}):
            sess, _, _ = cs.roll_or_advance_combat(sess, self.countries, self.tiles)
        with self.assertRaises(ValueError):
            cs.assign_combat_hit(sess, "JPN", "green", "CV", "防空", actor_country_id="USA")
        # Attacker cannot force escort on green; attacker targets CV, then defender can choose escort
        sess = cs.assign_combat_hit(sess, "JPN", "blue", "CR", "进攻", actor_country_id="USA")
        with self.assertRaises(ValueError):
            cs.assign_combat_hit(sess, "JPN", "green", "CR", "护航", actor_country_id="USA")
        sess = cs.assign_combat_hit(sess, "JPN", "green", "CV", "防空", actor_country_id="USA")
        sess = cs.assign_combat_hit(sess, "JPN", "green", "CR", "护航", actor_country_id="JPN")
        self.assertEqual(sess["pending_hits"]["axis"], {})

        # Submarine same-batch yellow + white -> escaped; same-batch yellow + yellow -> sunk
        sub_units = {
            ("GER", "11"): _unit_from(self.setup, "GER", UnitType.NAVY, "11", "A-8", {"SS": 1}),
            ("UK", "12"): _unit_from(self.setup, "UK", UnitType.NAVY, "12", "A-8", {"BB": 1}),
        }
        s_sub = cs.open_combat_session("A-8", self.tiles["A-8"], sub_units, turn_order=("UK", "GER"))
        for p in s_sub["participants"]:
            s_sub = cs.confirm_combat_session(s_sub, p, True, self.countries, self.tiles)
        with patch.object(cs, "roll_d12_batch", return_value={"yellow": 1, "white": 1}):
            s_sub, _, _ = cs.roll_or_advance_combat(s_sub, self.countries, self.tiles)
        ger_ss = next(t for t in s_sub["tokens"] if t["country_id"] == "GER")
        self.assertEqual(ger_ss["hp"], 1)
        self.assertTrue(ger_ss["escaped"])

    def test_p0_5_repairs_max_hp_port_free_and_zero_stockpile_death(self):
        # Defense arm 1/3 pays 1 resource -> 3/3
        units = {
            ("GER", "11"): _unit_from(self.setup, "GER", UnitType.ARMY, "11", "R1", {"arm": 1}),
            ("SOV", "12"): _unit_from(self.setup, "SOV", UnitType.ARMY, "12", "R1", {"inf": 1}),
        }
        sess = cs.open_combat_session("R1", self.tiles["R1"], units)
        sess["stage"] = "done"
        sess["tokens"][0]["hp"] = 1
        sess, c2 = cs.repair_combat_unit(sess, "GER", "arm", "防御", "iron", self.countries, self.tiles)
        self.assertEqual(sess["tokens"][0]["hp"], 3)
        self.assertEqual(c2["GER"].stockpile.iron, 9)

        # USA BB 1/3 at P-1 with USA-controlled port and 0 stockpile auto-recovers to 3/3
        zero_countries = {
            k: replace(c, stockpile=Resources(oil=0, iron=0, osr=0))
            for k, c in self.countries.items()
        }
        # Give USA J1 (connected to P-1) so USA has port support at P-1
        zero_countries["USA"] = replace(zero_countries["USA"], tile_ids=[*zero_countries["USA"].tile_ids, "J1"])
        sea_u = {
            ("USA", "11"): _unit_from(self.setup, "USA", UnitType.NAVY, "11", "P-1", {"BB": 1}),
            ("JPN", "12"): _unit_from(self.setup, "JPN", UnitType.NAVY, "12", "P-1", {"SS": 1}),
        }
        s_sea = cs.open_combat_session("P-1", self.tiles["P-1"], sea_u)
        s_sea["stage"] = "done"
        usa_bb = next(t for t in s_sea["tokens"] if t["country_id"] == "USA")
        usa_bb["hp"] = 1
        cs._apply_post_combat_auto_repairs(s_sea, zero_countries, self.tiles)
        self.assertEqual(usa_bb["hp"], 3)

        # Zero stockpile art at 1/2 dies in tally_surviving_units
        s_land = cs.open_combat_session("R1", self.tiles["R1"], {
            ("GER", "11"): _unit_from(self.setup, "GER", UnitType.ARMY, "11", "R1", {"art": 1}),
        })
        s_land["stage"] = "done"
        s_land["tokens"][0]["hp"] = 1
        surv = cs.tally_surviving_units(s_land)
        self.assertEqual(surv[0]["strength"], {})

    def test_p1_1_per_bomber_4_dice_and_cumulative_cap(self):
        # G7 base_production: oil=0, iron=2, osr=1
        units = {
            ("SOV", "11"): _unit_from(self.setup, "SOV", UnitType.AIR_FORCE, "11", "G7", {"bmr": 2}),
        }
        sess = cs.open_combat_session("G7", self.tiles["G7"], units)
        for p in sess["participants"]:
            sess = cs.confirm_combat_session(sess, p, True, self.countries, self.tiles)
        self.assertEqual(sess["stage"], "bombing")
        with patch.object(cs, "roll_d12_batch", return_value={"blue": 4}) as mock_roll:
            c2, t2 = self.countries, self.tiles
            for batch in (1, 2):
                sess, c2, t2 = cs.roll_or_advance_combat(sess, c2, t2)
                self.assertEqual(mock_roll.call_args[0][0], 4)
                for index in range(1, 5):
                    pending = sess["pending_bombing"]
                    self.assertEqual(pending["die_id"], f"{batch}-{index}")
                    target = ["resource", "iron"] if batch == 1 and index <= 2 else ["miss", ""]
                    self.assertEqual(pending["options"], [target])
                    sess, c2, t2, _ = cs.assign_bombing_die(sess, "SOV", *target, c2, t2, {}, "blue")
                self.assertEqual(c2["GER"].stockpile.iron, 8)
            sess, c2, t2 = cs.roll_or_advance_combat(sess, c2, t2)
            self.assertEqual(sess["stage"], "done")

    def _raid(self, troops, bombers=1):
        eng = GameEngine.from_scenario(
            {cid: "p1" for cid in self.countries}, self.setup.round_state.officers, scenario_path=self.sc
        )
        tile = replace(self.tiles["G7"], in_conflict=True, conflict_production=Resources(1, 1, 1),
                       can_produce_units=True, production_unit_limit=3)
        bomber = _unit_from(self.setup, "SOV", UnitType.AIR_FORCE, "91", "G7", {"bmr": bombers})
        eng._state = replace(
            eng.state, round_state=replace(eng.state.round_state, phase=Phase.COMBAT),
            tiles={**self.tiles, "G7": tile}, turn_order=tuple(self.countries),
            countries={cid: replace(c, unit_ids=["91"] if cid == "SOV" else [])
                       for cid, c in self.countries.items()},
            units={("SOV", "91"): bomber}, pending_deployments={"GER": {"G7": troops}},
        )
        eng.combat_open_session("G7")
        eng.combat_confirm("SOV", "G7", True)
        return eng

    def test_raid_color_choices_save_and_casualties(self):
        import json
        eng = self._raid({"inf": 1, "CR": 1, "BB": 1})
        with patch.object(cs, "roll_d12_batch", return_value={"yellow": 1, "blue": 1, "red": 1, "green": 1}):
            eng.combat_auto_roll("G7")
        pending = eng.state.combat_sessions["G7"]["pending_bombing"]
        self.assertEqual(pending["options"], [["resource", "osr"], ["deployment", "inf"]])
        with self.assertRaises(ValueError):
            eng.combat_roll_or_advance("G7")
        for color, troop in (("blue", "CR"), ("yellow", "BB")):
            with self.assertRaises(ValueError):
                eng.combat_assign_bombing_die("SOV", "G7", color, "deployment", troop)
        eng.combat_assign_bombing_die("SOV", "G7", "yellow", "deployment", "inf")
        data = json.loads(json.dumps(serialize_match_state(eng.state)))
        restored, _ = deserialize_match_state(data)
        client = ClientSession("p1")
        client.engine = eng = GameEngine(restored)
        for color, kind, key in (("blue", "resource", "iron"), ("green", "miss", ""), ("red", "deployment", "BB")):
            client.handle_message({"type": "combat_assign_bombing_die", "country_id": "SOV",
                                   "tile_id": "G7", "color": color, "target_kind": kind, "target_key": key})
        self.assertEqual(eng.state.countries["GER"].stockpile, Resources(10, 9, 10))
        self.assertEqual(eng.state.pending_deployments["GER"]["G7"], {"CR": 1})
        eng.combat_roll_or_advance("G7")
        eng.combat_finalize("G7", "SOV")
        self.assertEqual(eng.state.round_casualties["GER"], {"inf": 1, "BB": 1})
        report = eng.state.battle_reports[-1]
        self.assertEqual(report["casualties"]["GER"], {"inf": 1, "BB": 1})
        self.assertEqual(report["combat_casualties"], {})
        self.assertEqual(report["bomb_casualties"], {"GER": {"inf": 1, "BB": 1}})
        self.assertEqual(report["bomb_resource_losses"], {"GER": {"iron": 1}})
        saved = json.loads(json.dumps(serialize_match_state(eng.state)))
        restored, _ = deserialize_match_state(saved)
        self.assertEqual(restored.battle_reports[-1], report)

    def test_report_distinguishes_identical_field_and_factory_losses(self):
        eng = self._raid({"inf": 1})
        with patch.object(cs, "roll_d12_batch", return_value={"yellow": 1, "blue": 3}):
            eng.combat_auto_roll("G7")
        eng.combat_assign_bombing_die("SOV", "G7", "yellow", "deployment", "inf")
        eng.combat_assign_bombing_die("SOV", "G7", "blue", "resource", "iron")
        for _ in range(2):
            eng.combat_assign_bombing_die("SOV", "G7", "blue", "miss", "")
        army = _unit_from(self.setup, "GER", UnitType.ARMY, "12", "G7", {"inf": 3})
        eng._state = replace(eng.state, units={**eng.state.units, ("GER", "12"): army})
        eng.resolve_tile_battle("G7", [
            {"country_id": "GER", "unit_id": "12", "strength": {"inf": 1}},
            {"country_id": "SOV", "unit_id": "91", "strength": {"bmr": 1}},
        ])
        report = eng.state.battle_reports[-1]
        self.assertEqual(report["combat_casualties"], {"GER": {"inf": 2}})
        self.assertEqual(report["bomb_casualties"], {"GER": {"inf": 1}})
        self.assertEqual(report["bomb_resource_losses"], {"GER": {"iron": 1}})
        self.assertEqual(report["casualties"], {"GER": {"inf": 3}})
        self.assertEqual(eng.state.casualty_totals()["axis"], 3)

    def test_raid_green_choice_and_black_share_resource_cap(self):
        eng = self._raid({"ftr": 1, "CV": 1, "arm": 1})
        with patch.object(cs, "roll_d12_batch", return_value={"green": 1, "black": 1, "red": 2}):
            eng.combat_auto_roll("G7")
        options = eng.state.combat_sessions["G7"]["pending_bombing"]["options"]
        self.assertEqual({key for kind, key in options}, {"ftr", "CV", "arm"})
        eng.combat_assign_bombing_die("SOV", "G7", "green", "deployment", "CV")
        eng.combat_assign_bombing_die("SOV", "G7", "red", "resource", "oil")
        eng.combat_assign_bombing_die("SOV", "G7", "red", "miss", "")
        with self.assertRaises(ValueError):
            eng.combat_assign_bombing_black("SOV", "G7", "resource", "oil")
        eng.combat_assign_bombing_black("SOV", "G7", "deployment", "ftr")
        self.assertEqual(eng.state.round_casualties["GER"], {"CV": 1, "ftr": 1})
        self.assertEqual(eng.state.countries["GER"].stockpile.oil, 9)

    def test_each_bomb_die_requires_confirmation_even_for_forced_hits_and_misses(self):
        eng = self._raid({"arm": 1})
        client = ClientSession("p1")
        client.engine = eng
        with patch.object(cs, "roll_d12_batch", return_value={"white": 2, "green": 2}):
            eng.combat_auto_roll("G7")
        self.assertEqual(eng.state.tiles["G7"].bomb_tokens, 0)
        msg = {"type": "combat_assign_bombing_die", "country_id": "SOV", "tile_id": "G7",
               "color": "white", "target_kind": "infrastructure", "die_id": "1-1"}
        client.handle_message(msg)
        with self.assertRaises(ValueError):
            client.handle_message(msg)
        self.assertEqual(eng.state.tiles["G7"].bomb_tokens, 1)
        client.handle_message({**msg, "die_id": "1-2"})
        self.assertEqual(eng.state.pending_deployments["GER"]["G7"], {"arm": 1})
        with self.assertRaises(ValueError):
            eng.combat_assign_bombing_die("SOV", "G7", "green", "miss", "")
        eng.combat_assign_bombing_die("SOV", "G7", "green", "deployment", "arm")
        self.assertEqual(eng.state.round_casualties["GER"], {"arm": 1})
        with self.assertRaises(ValueError):
            eng.combat_roll_or_advance("G7")
        eng.combat_assign_bombing_die("SOV", "G7", "green", "miss", "")
        self.assertNotIn("pending_bombing", eng.state.combat_sessions["G7"])

    def test_eight_bombers_get_eight_full_batches(self):
        eng = self._raid({}, 8)
        with patch.object(cs, "roll_d12_batch", return_value={"yellow": 4}) as roll:
            for i in range(32):
                eng.combat_auto_roll("G7")
                self.assertEqual(roll.call_count, i // 4 + 1)
                target = ("resource", "osr") if i == 0 else ("miss", "")
                eng.combat_assign_bombing_die("SOV", "G7", "yellow", *target)
        self.assertEqual([call.args[0] for call in roll.call_args_list], [4] * 8)
        self.assertEqual(eng.state.countries["GER"].stockpile.osr, 9)

    def test_bomb_excess_blocks_both_deployment_paths_until_owner_discards(self):
        eng = self._raid({"inf": 2, "art": 1})
        with patch.object(cs, "roll_d12_batch", return_value={"white": 2, "green": 2}):
            eng.combat_auto_roll("G7")
        for _ in range(2):
            eng.combat_assign_bombing_die("SOV", "G7", "white", "infrastructure", "")
        for _ in range(2):
            eng.combat_assign_bombing_die("SOV", "G7", "green", "miss", "")
        eng.combat_roll_or_advance("G7")
        eng.combat_finalize("G7", "SOV")
        army = _unit_from(self.setup, "GER", UnitType.ARMY, "12", "G7", {"inf": 1})
        eng._state = replace(eng.state, round_state=replace(eng.state.round_state, phase=Phase.REFIT_DEPLOY),
                             units={("GER", "12"): army})
        self.assertEqual(eng.state.to_snapshot()["deployment_excess"]["GER"]["G7"], 2)
        with self.assertRaises(ValueError):
            eng.deploy_create_unit("GER", "G7", {"inf": 1})
        with self.assertRaises(ValueError):
            eng.deploy_add_to_unit("GER", "G7", "12", {"inf": 1})
        with self.assertRaises(ValueError):
            eng.destroy_pending_deployment("GER", "G7", "arm")
        host, owner = ClientSession("host"), ClientSession("p1")
        host.room = owner.room = Room("test", "host", engine=eng)
        msg = {"type": "destroy_pending_deployment", "country_id": "GER", "tile_id": "G7", "troop": "art"}
        with self.assertRaises(PermissionError):
            host.handle_message(msg)
        for troop in ("art", "inf"):
            owner.handle_message({**msg, "troop": troop})
        with self.assertRaises(ValueError):
            eng.destroy_pending_deployment("GER", "G7", "inf")
        eng.deploy_add_to_unit("GER", "G7", "12", {"inf": 1})
        self.assertEqual(eng.state.round_casualties["GER"], {"art": 1, "inf": 1})
        self.assertEqual(len(eng.state.battle_reports), 1)
        report = eng.state.battle_reports[0]
        self.assertEqual(report["bomb_excess_casualties"], {"GER": {"art": 1, "inf": 1}})
        self.assertEqual(report["casualties"], report["bomb_excess_casualties"])
        self.assertEqual(report["combat_casualties"], {})
        self.assertEqual(eng.state.units["GER", "12"].strength["inf"], 2)

    def test_bombed_port_allows_naval_deployment_but_not_port_advantage(self):
        eng = self._raid({"SS": 1})
        port = next(port for tile in self.tiles.values() for port in tile.ports
                    if port.sea_tile in self.tiles)
        tile = replace(eng.state.tiles["G7"], ports=(port,))
        countries = {"GER": replace(self.countries["GER"], tile_ids=["G7"], status=CountryStatus.START)}
        self.assertTrue(cs._has_port_support(port.sea_tile, "axis", countries, {"G7": tile}))
        damaged = cs._apply_bomb_token(tile)
        self.assertFalse(cs._has_port_support(port.sea_tile, "axis", countries, {"G7": damaged}))
        eng._state = replace(eng.state, round_state=replace(eng.state.round_state, phase=Phase.REFIT_DEPLOY),
                             tiles={**eng.state.tiles, "G7": damaged}, combat_sessions={})
        eng.deploy_create_unit("GER", "G7", {"SS": 1})
        ship = next(unit for (cid, _), unit in eng.state.units.items() if cid == "GER")
        self.assertEqual(ship.tile_id, port.sea_tile)

    def test_convoy_raid_unique_colors_and_a5_coastal_targets(self):
        officers = self.setup.round_state.officers
        eng = GameEngine.from_scenario(
            {cid: "p1" for cid in self.countries},
            officers,
            scenario_path=self.sc,
        )
        eng._state = replace(
            eng._state,
            round_state=eng._state.round_state.advance("p1", expected_round=1, expected_phase=Phase.ECONOMY),
        )
        # Put UK air in A-5 (German coastal convoys) and GER SS in A-8 (UK convoy: oil=1, iron=1, osr=1)
        eng._state = replace(
            eng._state,
            round_state=replace(eng._state.round_state, phase=Phase.COMBAT),
            countries={
                k: replace(c, stockpile=Resources(oil=10, iron=10, osr=10))
                for k, c in eng._state.countries.items()
            },
            units={
                ("UK", "91"): _unit_from(self.setup, "UK", UnitType.AIR_FORCE, "91", "A-5", {"bmr": 2}),
                ("GER", "92"): _unit_from(self.setup, "GER", UnitType.NAVY, "92", "A-8", {"SS": 3}),
            },
        )
        raids = eng._state._compute_pending_sea_raids()
        raid_tids = [r["sea_tile_id"] for r in raids]
        a5 = next(r for r in raids if r["sea_tile_id"] == "A-5")
        self.assertEqual({t["id"] for t in a5["targets"]}, {"port:G1", "port:G9"})
        self.assertEqual(a5["raider_countries"], ["UK"])
        self.assertIn("A-8", raid_tids)

        # In A-8 with UK convoy (osr=1), rolling two yellows still deducts at most 1 osr
        with patch("warroom_server.game.engine.choice", side_effect=["yellow", "yellow", "black"]):
            st_after = eng.execute_sea_raid("A-8")
        self.assertEqual(st_after.countries["UK"].stockpile.osr, 9)
        self.assertEqual(st_after.countries["UK"].stockpile.oil, 9)  # black substituted 1 missing color

    def test_p1_4_engine_full_combat_lifecycle_and_duplicate_finalize(self):
        officers = self.setup.round_state.officers
        eng = GameEngine.from_scenario(
            {cid: "p1" for cid in self.countries},
            officers,
            scenario_path=self.sc,
        )
        tiles = dict(eng._state.tiles)
        tiles["R1"] = replace(tiles["R1"], in_conflict=True)
        eng._state = replace(
            eng._state,
            round_state=replace(eng._state.round_state, phase=Phase.COMBAT),
            tiles=tiles,
            countries={
                k: replace(c, stockpile=Resources(oil=10, iron=10, osr=10))
                for k, c in eng._state.countries.items()
            },
            units={
                ("GER", "91"): _unit_from(self.setup, "GER", UnitType.ARMY, "91", "R1", {"inf": 2}),
                ("SOV", "92"): _unit_from(self.setup, "SOV", UnitType.ARMY, "92", "R1", {"inf": 1}),
            },
        )
        eng.combat_open_session("R1")
        eng.combat_confirm("GER", "R1", True)
        eng.combat_confirm("SOV", "R1", True)
        with patch.object(cs, "roll_d12_batch", side_effect=[{"yellow": 1}, {"yellow": 0}]):
            eng.combat_roll_or_advance("R1")  # batch 1 (axis)
            eng.combat_roll_or_advance("R1")  # batch 2 (allies)
            eng.combat_roll_or_advance("R1")  # done
        self.assertEqual(eng._state.combat_sessions["R1"]["stage"], "done")
        st_fin = eng.combat_finalize("R1", country_id="SOV")
        self.assertNotIn("R1", st_fin.combat_sessions)
        batches = st_fin.battle_reports[-1]["dice_history"]
        self.assertEqual([b["stage"] for b in batches], ["surface", "surface"])
        self.assertEqual(batches[0]["axis"], {"yellow": 1})
        self.assertNotIn("dice_history", st_fin.to_snapshot()["battle_reports"][-1])
        with self.assertRaises(ValueError):
            eng.combat_finalize("R1", country_id="SOV")

    def test_both_sides_must_confirm_roll_and_finish_allocating(self):
        officers = self.setup.round_state.officers
        eng = GameEngine.from_scenario(
            {cid: "p1" for cid in self.countries},
            officers,
            scenario_path=self.sc,
        )
        tiles = dict(eng._state.tiles)
        tiles["R1"] = replace(tiles["R1"], in_conflict=True)
        eng._state = replace(
            eng._state,
            round_state=replace(eng._state.round_state, phase=Phase.COMBAT),
            tiles=tiles,
            units={
                ("GER", "91"): _unit_from(self.setup, "GER", UnitType.ARMY, "91", "R1", {"inf": 2}),
                ("SOV", "92"): _unit_from(self.setup, "SOV", UnitType.ARMY, "92", "R1", {"inf": 2}),
            },
        )
        eng.combat_open_session("R1")
        eng.combat_set_stance("SOV", "R1", [{"troop": "inf", "to_stance": "进攻", "count": 1}])
        eng.combat_confirm("GER", "R1", True)
        eng.combat_confirm("SOV", "R1", True)

        # First country confirms roll -> still waiting
        st1 = eng.combat_roll_or_advance("R1", country_id="GER")
        self.assertFalse(st1.combat_sessions["R1"]["rolled"])
        self.assertEqual(st1.combat_sessions["R1"]["roll_confirmations"], ["GER"])

        # Second country confirms roll -> batch 1 (axis) rolls!
        with patch.object(cs, "roll_d12_batch", side_effect=[{"yellow": 1}, {"yellow": 0}]):
            st2 = eng.combat_roll_or_advance("R1", country_id="SOV")
            self.assertTrue(st2.combat_sessions["R1"]["rolled"])
            self.assertEqual(st2.combat_sessions["R1"]["roll_confirmations"], [])
            self.assertEqual(st2.combat_sessions["R1"]["pending_hits"]["allies"], {"yellow": 1})

            # Cannot continue while pending hits remain
            with self.assertRaises(ValueError):
                eng.combat_roll_or_advance("R1", country_id="GER")

            # After allocating hit, batch 2 (allies) rolls, then advances to done
            eng.combat_assign_hit("SOV", "R1", "yellow", "inf", "进攻", actor_country_id="GER")
            st3 = eng.combat_roll_or_advance("R1", country_id="GER")
            self.assertEqual(st3.combat_sessions["R1"]["active_batch_side"], "allies")
            st4 = eng.combat_roll_or_advance("R1", country_id="GER")
            self.assertEqual(st4.combat_sessions["R1"]["stage"], "done")

    def test_submerged_ss_white_immune_and_free_survival(self):
        # 1 HP SS is submerged (潜航): immune to white dice, survives done stage with 0 cost, cannot be paid-repaired
        ss_tok = {
            "country_id": "GER",
            "unit_id": "51",
            "troop": "SS",
            "stance": "进攻",
            "hp": 1,
            "max_hp": 2,
            "escaped": False,
        }
        self.assertFalse(cs._can_hit_token("white", ss_tok, "surface"))
        self.assertTrue(cs._can_hit_token("yellow", ss_tok, "surface"))

        zero_countries = {
            cid: replace(c, stockpile=Resources(oil=0, iron=0, osr=0))
            for cid, c in self.countries.items()
        }
        sess = {
            "tile_id": "A-1",
            "is_sea": True,
            "stage": "done",
            "tokens": [dict(ss_tok)],
        }
        cs._apply_post_combat_auto_repairs(sess, zero_countries, self.tiles)
        self.assertTrue(sess["tokens"][0]["escaped"])

        # Cannot charge resources to repair a 1 HP SS even if escaped flag wasn't set
        sess_unescaped = {
            "tile_id": "A-1",
            "is_sea": True,
            "stage": "done",
            "tokens": [dict(ss_tok)],
        }
        with self.assertRaises(ValueError):
            cs.repair_combat_unit(
                sess_unescaped, "GER", "SS", "进攻", "osr", zero_countries, self.tiles
            )
        surviving = cs.tally_surviving_units(sess_unescaped)
        self.assertEqual(
            surviving, [{"country_id": "GER", "unit_id": "51", "strength": {"SS": 1}}]
        )

    def test_cruiser_escort_defender_priority_ally_and_decline(self):
        # UK CR(护航) protects USA BB (ally mutual protection); blue resolves before red;
        # damaged CR can still escort; sinking CR loses escort; declining escort hands hit to attacker;
        # no CV/BB -> escort inactive.
        sea_units = {
            ("UK", "21"): _unit_from(self.setup, "UK", UnitType.NAVY, "21", "A-1", {"CR": 1}),
            ("USA", "22"): _unit_from(self.setup, "USA", UnitType.NAVY, "22", "A-1", {"BB": 1}),
            ("GER", "23"): _unit_from(self.setup, "GER", UnitType.NAVY, "23", "A-1", {"BB": 1}),
        }
        sess = cs.open_combat_session("A-1", self.tiles["A-1"], sea_units, turn_order=("GER", "UK", "USA"))
        for p in sess["participants"]:
            sess = cs.confirm_combat_session(sess, p, True, self.countries, self.tiles)
        # GER rolls 1 blue + 2 red against Allies; Allies roll nothing
        with patch.object(cs, "roll_d12_batch", side_effect=[{"blue": 1, "red": 2}, {}]):
            sess, _, _ = cs.roll_or_advance_combat(sess, self.countries, self.tiles)
        # Blue auto-applied to UK CR (only blue target), leaving CR at 1 HP and 2 red pending
        uk_cr = next(t for t in sess["tokens"] if t["country_id"] == "UK")
        self.assertEqual(uk_cr["hp"], 1)
        self.assertEqual(sess["pending_hits"]["allies"], {"red": 2})

        # Attacker specifies USA BB as red target -> creates pending_escort_target
        sess = cs.assign_combat_hit(sess, "USA", "red", "BB", "防空", actor_country_id="GER")
        self.assertIsNotNone(sess["pending_escort_target"])
        # While pending_escort_target is awaiting defender decision, GER cannot assign again
        with self.assertRaises(PermissionError):
            cs.assign_combat_hit(sess, "USA", "red", "BB", "防空", actor_country_id="GER")

        # Damaged 1 HP CR(护航) can intercept 1 red hit -> CR sinks (0 HP), escort capability lost
        sess = cs.assign_combat_hit(sess, "UK", "red", "CR", "护航", actor_country_id="UK")
        uk_cr = next(t for t in sess["tokens"] if t["country_id"] == "UK")
        self.assertEqual(uk_cr["hp"], 0)
        # Remaining 1 red hit auto-applies to USA BB (only remaining red target)
        usa_bb = next(t for t in sess["tokens"] if t["country_id"] == "USA")
        self.assertEqual(usa_bb["hp"], 2)
        self.assertEqual(sess["pending_hits"]["allies"], {})

        # Test decline_combat_escort: attacker picks BB -> defender declines -> hit lands on BB
        sess2 = cs.open_combat_session("A-1", self.tiles["A-1"], sea_units, turn_order=("GER", "UK", "USA"))
        for p in sess2["participants"]:
            sess2 = cs.confirm_combat_session(sess2, p, True, self.countries, self.tiles)
        with patch.object(cs, "roll_d12_batch", side_effect=[{"red": 1}, {}]):
            sess2, _, _ = cs.roll_or_advance_combat(sess2, self.countries, self.tiles)
        sess2 = cs.assign_combat_hit(sess2, "USA", "red", "BB", "防空", actor_country_id="GER")
        sess2 = cs.decline_combat_escort(sess2, "UK")
        usa_bb2 = next(t for t in sess2["tokens"] if t["country_id"] == "USA")
        self.assertEqual(usa_bb2["hp"], 2)
        self.assertEqual(sess2["pending_hits"]["allies"], {})

        # Black die aimed at SS hits SS directly without triggering CV/CR escort
        black_units = {
            ("UK", "21"): _unit_from(self.setup, "UK", UnitType.NAVY, "21", "A-1", {"CR": 1, "SS": 1}),
            ("USA", "22"): _unit_from(self.setup, "USA", UnitType.NAVY, "22", "A-1", {"CV": 1}),
            ("GER", "23"): _unit_from(self.setup, "GER", UnitType.NAVY, "23", "A-1", {"BB": 1, "CR": 1, "SS": 1}),
        }
        sess3 = cs.open_combat_session("A-1", self.tiles["A-1"], black_units, turn_order=("GER", "UK", "USA"))
        for p in sess3["participants"]:
            sess3 = cs.confirm_combat_session(sess3, p, True, self.countries, self.tiles)
        with patch.object(cs, "roll_d12_batch", side_effect=[{"black": 1}, {}]):
            sess3, _, _ = cs.roll_or_advance_combat(sess3, self.countries, self.tiles)
        sess3 = cs.assign_combat_hit(sess3, "UK", "black", "SS", "潜航", actor_country_id="GER")
        self.assertIsNone(sess3["pending_escort_target"])
        self.assertEqual(sess3["pending_hits"]["allies"], {})
        uk_ss3 = next(t for t in sess3["tokens"] if t["country_id"] == "UK" and t["troop"] == "SS")
        self.assertEqual(uk_ss3["hp"], 1)
        self.assertTrue(uk_ss3["escaped"])

        # Without CV or BB, escort is inactive
        no_cap_tokens = [
            {"country_id": "UK", "unit_id": "21", "troop": "CR", "stance": "护航", "hp": 2, "max_hp": 2, "escaped": False},
            {"country_id": "UK", "unit_id": "21", "troop": "SS", "stance": "进攻", "hp": 2, "max_hp": 2, "escaped": False},
        ]
        self.assertFalse(cs._has_escortable_capital(no_cap_tokens, "black", "surface"))

    def test_allied_same_stance_targets_require_choice_and_respect_country(self):
        # UK (first) and USA both have 2/2 inf in 防御 stance -> auto_allocate must pause
        units = {
            ("UK", "11"): _unit_from(self.setup, "UK", UnitType.ARMY, "11", "G1", {"inf": 1}),
            ("USA", "12"): _unit_from(self.setup, "USA", UnitType.ARMY, "12", "G1", {"inf": 1}),
            ("GER", "13"): _unit_from(self.setup, "GER", UnitType.ARMY, "13", "G1", {"inf": 1}),
        }
        sess = cs.open_combat_session("G1", self.tiles["G1"], units, turn_order=("GER", "UK", "USA"))
        for p in sess["participants"]:
            sess = cs.confirm_combat_session(sess, p, True, self.countries, self.tiles)
        with patch.object(cs, "roll_d12_batch", side_effect=[{"yellow": 1}, {"yellow": 0}]):
            sess, _, _ = cs.roll_or_advance_combat(sess, self.countries, self.tiles)
        # Auto-allocate must NOT silently hit UK; yellow hit stays pending
        self.assertEqual(sess["pending_hits"]["allies"], {"yellow": 1})

        # GER explicitly targets USA -> USA drops to 1/2, UK stays 2/2
        sess = cs.assign_combat_hit(sess, "USA", "yellow", "inf", "防御", actor_country_id="GER")
        uk_tok = next(t for t in sess["tokens"] if t["country_id"] == "UK")
        usa_tok = next(t for t in sess["tokens"] if t["country_id"] == "USA")
        self.assertEqual(usa_tok["hp"], 1)
        self.assertEqual(uk_tok["hp"], 2)

        # Now USA is 1/2 (damaged) and UK is 2/2 -> damaged-first forbids hitting UK before USA
        sess["pending_hits"]["allies"] = {"yellow": 1}
        with self.assertRaises(ValueError):
            cs.assign_combat_hit(sess, "UK", "yellow", "inf", "防御", actor_country_id="GER")

    def test_p0_solo_client_session_explicit_repair_and_forfeit(self):
        client = ClientSession("p1", RoomManager())
        client.handle_message({"type": "start_solo", "scenario_id": "global_war", "country_id": "GER"})
        eng = client.engine
        tiles = dict(eng._state.tiles)
        tiles["R1"] = replace(tiles["R1"], in_conflict=True)
        eng._state = replace(
            eng._state,
            round_state=replace(eng._state.round_state, phase=Phase.COMBAT),
            tiles=tiles,
            countries={
                k: replace(c, stockpile=Resources(oil=10, iron=10, osr=10))
                for k, c in eng._state.countries.items()
            },
            units={
                ("GER", "91"): _unit_from(self.setup, "GER", UnitType.ARMY, "91", "R1", {"inf": 1}),
                ("SOV", "92"): _unit_from(self.setup, "SOV", UnitType.ARMY, "92", "R1", {"inf": 1}),
                ("UK", "93"): _unit_from(self.setup, "UK", UnitType.ARMY, "93", "R1", {"art": 1}),
            },
        )
        client.handle_message({"type": "combat_open_session", "tile_id": "R1"})
        with patch.object(cs, "roll_d12_batch", side_effect=[{"yellow": 1, "blue": 1}, {"yellow": 1}]):
            # Confirming auto-rolls batch 1 (GER: 1 yellow + 1 blue -> SOV inf 1/2, UK art 1/2)
            # and batch 2 (Allies: 1 yellow -> GER inf 1/2) without any manual roll click.
            client.handle_message({"type": "combat_confirm", "country_id": "GER", "tile_id": "R1", "confirmed": True})
            self.assertEqual(eng.state.combat_sessions["R1"]["batch_index"], 2)
            # Advance to done (stage advancement stays manual)
            client.handle_message({"type": "combat_roll_or_advance", "tile_id": "R1", "country_id": "GER"})
        self.assertEqual(eng.state.combat_sessions["R1"]["stage"], "done")

        # GER repairs and finalizes -> must NOT auto-forfeit SOV or UK!
        client.handle_message({"type": "combat_repair_unit", "country_id": "GER", "tile_id": "R1", "troop": "inf", "stance": "防御", "resource": "iron"})
        client.handle_message({"type": "combat_finalize", "tile_id": "R1", "country_id": "GER"})
        self.assertIn("R1", eng.state.combat_sessions)
        self.assertEqual(eng.state.countries["SOV"].stockpile.iron, 10)
        self.assertEqual(eng.state.countries["UK"].stockpile.iron, 10)

        # UK explicitly forfeits (no repair), SOV still pending -> stays open
        client.handle_message({"type": "combat_finalize", "tile_id": "R1", "country_id": "UK"})
        self.assertIn("R1", eng.state.combat_sessions)

        # SOV repairs and confirms -> now finalizes!
        client.handle_message({"type": "combat_repair_unit", "country_id": "SOV", "tile_id": "R1", "troop": "inf", "stance": "防御", "resource": "iron"})
        client.handle_message({"type": "combat_finalize", "tile_id": "R1", "country_id": "SOV"})
        self.assertNotIn("R1", eng.state.combat_sessions)
        self.assertEqual(eng.state.countries["GER"].stockpile.iron, 9)
        self.assertEqual(eng.state.countries["SOV"].stockpile.iron, 9)
        self.assertEqual(eng.state.countries["UK"].stockpile.iron, 10)
        self.assertEqual(eng.state.units[("GER", "91")].strength, {"inf": 1})
        self.assertEqual(eng.state.units[("SOV", "92")].strength, {"inf": 1})
        self.assertNotIn(("UK", "93"), eng.state.units)
        self.assertTrue(eng.state.tiles["R1"].in_conflict)

    def test_p0_escort_decline_preserves_exact_token_and_white_die(self):
        # USA unit 01 has [3/3, 1/3] BB(防空), UK has CR(护航) 2/2.
        # GER targets damaged 1/3 BB with white die -> UK declines -> exact 1/3 BB becomes 0/3 ([3, 0, 2]).
        sea_units = {
            ("USA", "01"): _unit_from(self.setup, "USA", UnitType.NAVY, "01", "A-1", {"BB": 2}),
            ("UK", "02"): _unit_from(self.setup, "UK", UnitType.NAVY, "02", "A-1", {"CR": 1}),
            ("GER", "03"): _unit_from(self.setup, "GER", UnitType.NAVY, "03", "A-1", {"BB": 1, "CR": 1}),
        }
        for reverse_order in (False, True):
            sess = cs.open_combat_session("A-1", self.tiles["A-1"], sea_units, turn_order=("GER", "USA", "UK"))
            usa_bbs = [t for t in sess["tokens"] if t["country_id"] == "USA" and t["troop"] == "BB"]
            if reverse_order:
                usa_bbs[0]["hp"] = 1
                damaged_tid = usa_bbs[0]["token_id"]
                full_tid = usa_bbs[1]["token_id"]
            else:
                usa_bbs[1]["hp"] = 1
                damaged_tid = usa_bbs[1]["token_id"]
                full_tid = usa_bbs[0]["token_id"]
            sess["stage"] = "surface"
            sess["rolled"] = True
            sess["surface_advantage"] = "axis"
            sess["pending_hits"] = {"axis": {}, "allies": {"white": 1}}

            sess = cs.assign_combat_hit(sess, "USA", "white", "BB", "防空", actor_country_id="GER", unit_id="01")
            self.assertEqual(sess["pending_escort_target"]["token_id"], damaged_tid)
            # USA has no CR -> cannot intercept using USA (no cross-country fallback)
            with self.assertRaises(ValueError):
                cs.assign_combat_hit(sess, "USA", "white", "CR", "护航", actor_country_id="USA")
            # Decline escort -> exact damaged BB sinks (0 HP), full-HP BB stays 3/3!
            sess_dec = cs.decline_combat_escort(sess, "UK")
            by_tid = {t["token_id"]: t["hp"] for t in sess_dec["tokens"]}
            self.assertEqual(by_tid[full_tid], 3)
            self.assertEqual(by_tid[damaged_tid], 0)
            # Accept escort -> UK CR intercepts to 1/2, damaged BB stays 1/3!
            sess_acc = cs.assign_combat_hit(sess, "UK", "white", "CR", "护航", actor_country_id="UK")
            by_tid_acc = {t["token_id"]: t["hp"] for t in sess_acc["tokens"]}
            uk_cr = next(t for t in sess_acc["tokens"] if t["country_id"] == "UK")
            self.assertEqual(uk_cr["hp"], 1)
            self.assertEqual(by_tid_acc[damaged_tid], 1)

            # Black die also binds exact damaged BB token_id
            sess_blk = dict(sess)
            sess_blk["pending_escort_target"] = None
            sess_blk["pending_hits"] = {"axis": {}, "allies": {"black": 1}}
            sess_blk = cs.assign_combat_hit(sess_blk, "USA", "black", "BB", "防空", actor_country_id="GER", unit_id="01")
            self.assertEqual(sess_blk["pending_escort_target"]["token_id"], damaged_tid)
            sess_blk_dec = cs.decline_combat_escort(sess_blk, "USA")
            by_tid_blk = {t["token_id"]: t["hp"] for t in sess_blk_dec["tokens"]}
            self.assertEqual(by_tid_blk[full_tid], 3)
            self.assertEqual(by_tid_blk[damaged_tid], 0)

    def test_post_combat_repair_confirmation_gate(self):
        officers = self.setup.round_state.officers
        eng = GameEngine.from_scenario(
            {cid: "p1" for cid in self.countries},
            officers,
            scenario_path=self.sc,
        )
        tiles = dict(eng._state.tiles)
        tiles["R1"] = replace(tiles["R1"], in_conflict=True)
        eng._state = replace(
            eng._state,
            round_state=replace(eng._state.round_state, phase=Phase.COMBAT),
            tiles=tiles,
            countries={
                k: replace(c, stockpile=Resources(oil=5, iron=5, osr=5))
                for k, c in eng._state.countries.items()
            },
            units={
                ("GER", "91"): _unit_from(self.setup, "GER", UnitType.ARMY, "91", "R1", {"inf": 1}),
                ("SOV", "92"): _unit_from(self.setup, "SOV", UnitType.ARMY, "92", "R1", {"inf": 1}),
            },
        )
        eng.combat_open_session("R1")
        eng.combat_confirm("GER", "R1", True)
        eng.combat_confirm("SOV", "R1", True)
        with patch.object(cs, "roll_d12_batch", side_effect=[{"yellow": 1}, {"yellow": 1}]):
            eng.combat_roll_or_advance("R1", country_id="GER")
            eng.combat_roll_or_advance("R1", country_id="SOV")  # batch 1 (GER -> SOV 1/2)
            eng.combat_roll_or_advance("R1", country_id="GER")  # batch 2 (SOV -> GER 1/2)
            eng.combat_roll_or_advance("R1", country_id="GER")  # -> done
        self.assertEqual(eng._state.combat_sessions["R1"]["stage"], "done")

        # Cannot force finalize without repair confirmation from both sides
        with self.assertRaises(ValueError):
            eng.combat_finalize("R1")
        with self.assertRaises(ValueError):
            eng.combat_finalize("R1", country_id="JPN")

        # GER confirms -> still waiting for SOV
        st1 = eng.combat_finalize("R1", country_id="GER")
        self.assertIn("R1", st1.combat_sessions)
        self.assertEqual(st1.combat_sessions["R1"]["repair_confirmations"], ["GER"])
        # Repeat request by GER does not finalize prematurely
        st1_rep = eng.combat_finalize("R1", country_id="GER")
        self.assertIn("R1", st1_rep.combat_sessions)

        # SOV confirms -> finalizes and removes session
        st2 = eng.combat_finalize("R1", country_id="SOV")
        self.assertNotIn("R1", st2.combat_sessions)
        with self.assertRaises(ValueError):
            eng.combat_finalize("R1", country_id="SOV")

    def test_p1_bombing_flipped_production_and_black_targets_and_white_persist(self):
        officers = self.setup.round_state.officers
        eng = GameEngine.from_scenario(
            {cid: "p1" for cid in self.countries},
            officers,
            scenario_path=self.sc,
        )
        tiles = dict(eng._state.tiles)
        # G7 flipped conflict_production = (0, 1, 0) (iron=1, osr=0)
        tiles["G7"] = replace(
            tiles["G7"],
            in_conflict=True,
            conflict_production=Resources(oil=0, iron=1, osr=0),
            railway_usable=True,
            port_usable=True,
        )
        eng._state = replace(
            eng._state,
            round_state=replace(eng._state.round_state, phase=Phase.COMBAT),
            tiles=tiles,
            countries={
                k: replace(c, stockpile=Resources(oil=10, iron=10, osr=10))
                for k, c in eng._state.countries.items()
            },
            units={
                ("SOV", "91"): _unit_from(self.setup, "SOV", UnitType.AIR_FORCE, "91", "G7", {"bmr": 1}),
                ("SOV", "92"): _unit_from(self.setup, "SOV", UnitType.ARMY, "92", "G7", {"inf": 1}),
            },
            pending_deployments={"GER": {"G7": {"inf": 1}}},
        )
        eng.combat_open_session("G7")
        # Keep the only invading infantry alive for the capture assertion below.
        with patch.object(cs, "roll_d12_batch", return_value={"red": 2}):
            eng.combat_confirm("SOV", "G7", True)
        # Skip air -> bombing
        self.assertEqual(eng.state.combat_sessions["G7"]["stage"], "bombing")
        with patch.object(cs, "roll_d12_batch", return_value={"blue": 2, "black": 1, "white": 1}):
            eng.combat_roll_or_advance("G7", country_id="SOV")
        eng.combat_assign_bombing_die("SOV", "G7", "white", "infrastructure", "")
        eng.combat_assign_bombing_die("SOV", "G7", "blue", "resource", "iron")
        eng.combat_assign_bombing_die("SOV", "G7", "blue", "miss", "")
        # Flipped G7 only has iron=1, osr=0 -> only 1 iron deducted! Black die NOT auto-spent!
        self.assertEqual(eng.state.countries["GER"].stockpile.iron, 9)
        self.assertEqual(eng.state.countries["GER"].stockpile.osr, 10)
        self.assertEqual(eng.state.combat_sessions["G7"]["pending_bombing_black"]["allies"], 1)
        # White die disabled railway & port
        self.assertFalse(eng.state.tiles["G7"].railway_usable)
        self.assertFalse(eng.state.tiles["G7"].port_usable)
        # Cannot advance while bombing black die is pending
        with self.assertRaises(ValueError):
            eng.combat_roll_or_advance("G7", country_id="SOV")
        # Spend black die on destroying GER's pending deployment on G7
        eng.combat_assign_bombing_black("SOV", "G7", "deployment", "inf")
        self.assertEqual(eng.state.pending_deployments.get("GER", {}).get("G7", {}), {})
        self.assertEqual(eng.state.combat_sessions["G7"]["pending_bombing_black"]["allies"], 0)
        # Advance to done -> finalize (SOV captures G7)
        eng.combat_roll_or_advance("G7", country_id="SOV")
        self.assertEqual(eng.state.combat_sessions["G7"]["stage"], "done")
        eng.combat_finalize("G7", country_id="SOV")
        report = eng.state.battle_reports[-1]
        self.assertEqual(report["captured_by"], "SOV")
        self.assertEqual(report["bomb_resource_losses"], {"GER": {"iron": 1}})
        self.assertEqual(report["bomb_casualties"], {"GER": {"inf": 1}})
        # Permanent infrastructure damage persists after capture!
        self.assertFalse(eng.state.tiles["G7"].railway_usable)
        self.assertFalse(eng.state.tiles["G7"].port_usable)

    def test_p1_sea_raid_10_plus_2_and_combat_start_snapshot(self):
        officers = self.setup.round_state.officers
        eng = GameEngine.from_scenario(
            {cid: "p1" for cid in self.countries},
            officers,
            scenario_path=self.sc,
        )
        tiles = dict(eng._state.tiles)
        # A-8 has UK convoy; test 12 SS (2 fleets of 6) -> 10 white + 2 yellow -> batch 2 yellow hits UK osr!
        eng._state = replace(
            eng._state,
            round_state=replace(eng._state.round_state, phase=Phase.COMBAT),
            tiles=tiles,
            countries={
                k: replace(c, stockpile=Resources(oil=10, iron=10, osr=10))
                for k, c in eng._state.countries.items()
            },
            units={
                ("GER", "51"): _unit_from(self.setup, "GER", UnitType.NAVY, "51", "A-8", {"SS": 6}),
                ("GER", "52"): _unit_from(self.setup, "GER", UnitType.NAVY, "52", "A-8", {"SS": 6}),
            },
        )
        pending = eng.state._compute_pending_sea_raids()
        a8 = next(r for r in pending if r["sea_tile_id"] == "A-8")
        self.assertEqual(a8["dice_count"], 12)
        with patch("warroom_server.game.engine.choice", side_effect=["white"] * 10 + ["yellow", "yellow"]):
            st_after = eng.execute_sea_raid("A-8", target_owner="UK")
        # 2nd batch yellow hit UK's osr once (10 -> 9)
        self.assertEqual(st_after.countries["UK"].stockpile.osr, 9)

        # Sea tile contested at start of COMBAT cannot be raided even after in_conflict clears
        eng._state = replace(eng._state, combat_start_contested_sea_tiles=("A-8",), raided_sea_tiles=(), raided_sea_targets=())
        pending_blocked = eng.state._compute_pending_sea_raids()
        self.assertFalse(any(r["sea_tile_id"] == "A-8" for r in pending_blocked))

    def test_escaped_sub_retreat_clears_conflict_skips_same_round_combat_and_surfaces_in_refit(self):
        from warroom_server.game.save_load import deserialize_match_state, serialize_match_state
        officers = self.setup.round_state.officers
        eng = GameEngine.from_scenario(
            {cid: "p1" for cid in self.countries},
            officers,
            scenario_path=self.sc,
        )
        # Put GER SS in A-8 vs UK BB, plus an adjacent sea tile with another UK fleet to verify dived immunity.
        adj_sea = cs.valid_sub_retreat_tiles("A-8", "GER", eng.state.countries, eng.state.tiles, eng.state.scenario_id)[0]
        tiles = dict(eng.state.tiles)
        tiles["A-8"] = replace(tiles["A-8"], in_conflict=True, conflict_flipped=False)
        units = {
            ("GER", "11"): _unit_from(self.setup, "GER", UnitType.NAVY, "11", "A-8", {"SS": 1}),
            ("UK", "12"): _unit_from(self.setup, "UK", UnitType.NAVY, "12", "A-8", {"BB": 1}),
            ("UK", "13"): _unit_from(self.setup, "UK", UnitType.NAVY, "13", adj_sea, {"CR": 1}),
        }
        countries = {
            cid: replace(c, unit_ids=[]) for cid, c in eng.state.countries.items()
        }
        countries["GER"] = replace(countries["GER"], unit_ids=["11"])
        countries["UK"] = replace(countries["UK"], unit_ids=["12", "13"])
        eng._state = replace(
            eng.state,
            round_state=replace(eng.state.round_state, phase=Phase.COMBAT),
            turn_order=tuple(countries.keys()),
            tiles=tiles,
            units=units,
            countries=countries,
        )
        eng.combat_open_session("A-8")
        eng.combat_confirm("GER", "A-8", True)
        eng.combat_confirm("UK", "A-8", True)
        with patch.object(cs, "roll_d12_batch", side_effect=[{}, {"yellow": 1}]):
            eng.combat_roll_or_advance("A-8", country_id="GER")
            eng.combat_roll_or_advance("A-8", country_id="UK")  # batch 1 (GER)
            eng.combat_roll_or_advance("A-8", country_id="GER")  # batch 2 (UK -> GER SS 1/2 escaped)
            eng.combat_roll_or_advance("A-8", country_id="GER")  # -> done
        snap = eng.state.to_snapshot()["combat_sessions"]["A-8"]
        self.assertEqual(snap["stage"], "done")
        self.assertIn("GER", snap["escaped_sub_options"])
        self.assertIn(adj_sea, snap["escaped_sub_options"]["GER"]["valid_tiles"])

        # Invalid non-adjacent retreat rejected
        with self.assertRaises(ValueError):
            eng.combat_retreat_sub("GER", "A-8", "G1")

        # Choose adjacent sea tile and finalize
        eng.combat_retreat_sub("GER", "A-8", adj_sea)
        # UK finalizing alone waits for GER's sub retreat confirmation
        eng.combat_finalize("A-8", country_id="UK")
        self.assertIn("A-8", eng.state.combat_sessions)
        eng.combat_finalize("A-8", country_id="GER")
        self.assertNotIn("A-8", eng.state.combat_sessions)

        # Original tile A-8 conflict cleared because GER's only ship left!
        self.assertFalse(eng.state.tiles["A-8"].in_conflict)
        self.assertEqual(eng.state.round_casualties.get("GER", {}), {})

        # GER sub is now in adj_sea with dived=True, does NOT trigger conflict or raid during COMBAT
        ger_subs = [u for (c, _), u in eng.state.units.items() if c == "GER"]
        self.assertEqual(len(ger_subs), 1)
        self.assertEqual(ger_subs[0].tile_id, adj_sea)
        self.assertEqual(ger_subs[0].strength, {"SS": 1})
        self.assertTrue(ger_subs[0].dived)
        self.assertFalse(eng.state.tiles[adj_sea].in_conflict)
        self.assertFalse(any(r["sea_tile_id"] == adj_sea for r in eng.state._compute_pending_sea_raids()))

        # Save/load preserves dived flag
        restored, _ = deserialize_match_state(serialize_match_state(eng.state))
        restored_ger = [u for (c, _), u in restored.units.items() if c == "GER"]
        self.assertTrue(restored_ger[0].dived)

        # Entering REFIT_DEPLOY surfaces the dived submarine and marks shared enemy sea tile contested for next round
        eng.finish_combat_phase(officers.scheduler)
        self.assertEqual(eng.state.round_state.phase, Phase.REFIT_DEPLOY)
        surfaced = [u for (c, _), u in eng.state.units.items() if c == "GER"][0]
        self.assertFalse(surfaced.dived)
        self.assertTrue(eng.state.tiles[adj_sea].in_conflict)

    def test_escaped_sub_splits_from_mixed_fleet_on_retreat(self):
        officers = self.setup.round_state.officers
        eng = GameEngine.from_scenario(
            {cid: "p1" for cid in self.countries},
            officers,
            scenario_path=self.sc,
        )
        adj_sea = cs.valid_sub_retreat_tiles("A-8", "GER", eng.state.countries, eng.state.tiles, eng.state.scenario_id)[0]
        tiles = dict(eng.state.tiles)
        tiles["A-8"] = replace(tiles["A-8"], in_conflict=True, conflict_flipped=False)
        tiles[adj_sea] = replace(tiles[adj_sea], in_conflict=True, conflict_flipped=False)
        units = {
            ("GER", "11"): _unit_from(self.setup, "GER", UnitType.NAVY, "11", "A-8", {"CR": 1, "SS": 1}),
            ("UK", "12"): _unit_from(self.setup, "UK", UnitType.NAVY, "12", "A-8", {"BB": 1}),
            ("GER", "13"): _unit_from(self.setup, "GER", UnitType.NAVY, "13", adj_sea, {"CR": 1}),
            ("UK", "14"): _unit_from(self.setup, "UK", UnitType.NAVY, "14", adj_sea, {"BB": 1}),
        }
        countries = dict(eng.state.countries)
        countries["GER"] = replace(countries["GER"], unit_ids=["11", "13"])
        countries["UK"] = replace(countries["UK"], unit_ids=["12", "14"])
        eng._state = replace(
            eng.state,
            round_state=replace(eng.state.round_state, phase=Phase.COMBAT),
            turn_order=tuple(countries.keys()),
            tiles=tiles,
            units=units,
            countries=countries,
        )
        eng.combat_open_session("A-8")
        eng.combat_confirm("GER", "A-8", True)
        eng.combat_confirm("UK", "A-8", True)
        with patch.object(cs, "roll_d12_batch", side_effect=[{}, {"yellow": 1}]):
            eng.combat_roll_or_advance("A-8", country_id="GER")
            eng.combat_roll_or_advance("A-8", country_id="UK")  # batch 1 (GER)
            eng.combat_roll_or_advance("A-8", country_id="GER")  # batch 2 (UK -> GER SS 1/2 escaped)
            eng.combat_roll_or_advance("A-8", country_id="GER")  # -> done
        eng.combat_retreat_sub("GER", "A-8", adj_sea)
        eng.combat_finalize("A-8", country_id="GER")

        # CR stays in A-8 (still contested vs UK BB), while SS splits into new dived fleet in adj_sea
        self.assertTrue(eng.state.tiles["A-8"].in_conflict)
        self.assertEqual(eng.state.units[("GER", "11")].tile_id, "A-8")
        self.assertEqual(eng.state.units[("GER", "11")].strength, {"CR": 1})
        new_subs = [u for (c, uid), u in eng.state.units.items() if c == "GER" and uid not in ("11", "13")]
        self.assertEqual(len(new_subs), 1)
        self.assertEqual(new_subs[0].tile_id, adj_sea)
        self.assertEqual(new_subs[0].strength, {"SS": 1})
        self.assertTrue(new_subs[0].dived)

        # Same-round battle in adj_sea excludes the dived sub and leaves it intact even if GER CR sinks
        eng.combat_open_session(adj_sea)
        adj_tokens = eng.state.combat_sessions[adj_sea]["tokens"]
        self.assertFalse(any(t["troop"] == "SS" for t in adj_tokens))
        eng.combat_confirm("GER", adj_sea, True)
        eng.combat_confirm("UK", adj_sea, True)
        with patch.object(cs, "roll_d12_batch", side_effect=[{}, {"blue": 2}]):
            eng.combat_roll_or_advance(adj_sea, country_id="GER")
            eng.combat_roll_or_advance(adj_sea, country_id="UK")  # batch 1 (GER)
            eng.combat_roll_or_advance(adj_sea, country_id="GER")  # batch 2 (UK sinks GER CR)
            eng.combat_roll_or_advance(adj_sea, country_id="GER")  # -> done
        eng.combat_finalize(adj_sea, country_id="UK")
        # GER CR sunk, dived sub survives untouched and does not keep adj_sea in conflict during COMBAT
        self.assertNotIn(("GER", "13"), eng.state.units)
        self.assertFalse(eng.state.tiles[adj_sea].in_conflict)
        sub_after = eng.state.units[("GER", new_subs[0].id)]
        self.assertTrue(sub_after.dived)
        self.assertEqual(sub_after.strength, {"SS": 1})


if __name__ == "__main__":
    unittest.main()
