from dataclasses import replace
from pathlib import Path
import unittest
from unittest.mock import patch

from server.warroom_server.ai.manager import _step as ai_step
from server.warroom_server.game import combat_session as cs
from server.warroom_server.game.engine import GameEngine
from server.warroom_server.game.models import (
    COMMAND_TOKEN_LIMITS,
    Unit,
    UnitType,
    available_command_tokens,
)
from server.warroom_server.game.phases import OfficerAssignments, Phase
from server.warroom_server.transport import ClientSession


GLOBAL_SCENARIO = Path(__file__).resolve().parents[2] / "warroom" / "data" / "global_war.json"
ALL_PLAYERS = {cid: f"p_{cid}" for cid in ("GER", "ITA", "JPN", "SOV", "UK", "USA", "CHN")}


class CommandTokenLimitsTests(unittest.TestCase):
    def _new_engine(self) -> GameEngine:
        return GameEngine.from_scenario(
            ALL_PLAYERS,
            OfficerAssignments(scheduler="p_GER"),
            scenario_path=GLOBAL_SCENARIO,
        )

    def test_official_limits_sum_175_and_carrier_air_exempt(self):
        total = sum(sum(branch_map.values()) for branch_map in COMMAND_TOKEN_LIMITS.values())
        self.assertEqual(total, 175)
        self.assertEqual(COMMAND_TOKEN_LIMITS["JPN"], {UnitType.ARMY: 21, UnitType.AIR_FORCE: 9, UnitType.NAVY: 9})
        self.assertEqual(COMMAND_TOKEN_LIMITS["UK"], {UnitType.ARMY: 15, UnitType.AIR_FORCE: 8, UnitType.NAVY: 9})
        self.assertEqual(COMMAND_TOKEN_LIMITS["GER"], {UnitType.ARMY: 15, UnitType.AIR_FORCE: 8, UnitType.NAVY: 6})
        self.assertEqual(COMMAND_TOKEN_LIMITS["USA"], {UnitType.ARMY: 12, UnitType.AIR_FORCE: 9, UnitType.NAVY: 8})
        self.assertEqual(COMMAND_TOKEN_LIMITS["SOV"], {UnitType.ARMY: 12, UnitType.AIR_FORCE: 6, UnitType.NAVY: 3})
        self.assertEqual(COMMAND_TOKEN_LIMITS["ITA"], {UnitType.ARMY: 8, UnitType.AIR_FORCE: 5, UnitType.NAVY: 4})
        self.assertEqual(COMMAND_TOKEN_LIMITS["CHN"], {UnitType.ARMY: 8, UnitType.AIR_FORCE: 0, UnitType.NAVY: 0})

        eng = self._new_engine()
        snap = eng.state.to_snapshot()
        ger_ct = snap["countries"]["GER"]["command_tokens"]
        self.assertEqual(ger_ct["army"]["limit"], 15)
        self.assertEqual(ger_ct["air_force"]["limit"], 8)
        self.assertEqual(ger_ct["navy"]["limit"], 6)
        self.assertEqual(ger_ct["air_force"]["used"], 7)

        # Adding a carrier fighter token does NOT consume an Air Command Token (rulebook p. 4)
        units = dict(eng.state.units)
        units[("GER", "99")] = Unit("99", "A-8", UnitType.AIR_FORCE, {"ftr": 1}, False, is_carrier_air=True)
        self.assertEqual(available_command_tokens("GER", UnitType.AIR_FORCE, units), 1)

    def test_split_blocked_at_limit_and_unblocked_after_merge(self):
        eng = self._new_engine()
        # Fill CHN to exact 8/8 Army commands
        units = {
            ("CHN", f"{i:02d}"): Unit(f"{i:02d}", "C1", UnitType.ARMY, {"inf": 2}, False)
            for i in range(1, 9)
        }
        countries = dict(eng.state.countries)
        countries["CHN"] = replace(countries["CHN"], unit_ids=[f"{i:02d}" for i in range(1, 9)])
        eng._state = replace(
            eng.state,
            round_state=replace(eng.state.round_state, phase=Phase.PLANNING),
            countries=countries,
            units=units,
        )
        with self.assertRaises(ValueError):
            eng.split_unit("CHN", "01", {"inf": 1})

        # Merge two stacks -> frees 1 token (7/8) -> split now succeeds!
        eng.merge_units("CHN", "02", "01")
        self.assertEqual(available_command_tokens("CHN", UnitType.ARMY, eng.state.units), 1)
        eng.split_unit("CHN", "01", {"inf": 1})
        self.assertEqual(available_command_tokens("CHN", UnitType.ARMY, eng.state.units), 0)

    def test_pinning_split_cancels_movement_when_no_command_token(self):
        eng = self._new_engine()
        # CHN at 8/8 Army commands: unit 01 on C1 (3 inf) pinned by 1 JPN inf on C1, trying to move to C2
        units = {
            ("CHN", "01"): Unit("01", "C1", UnitType.ARMY, {"inf": 3}, False),
            ("JPN", "51"): Unit("51", "C1", UnitType.ARMY, {"inf": 1}, False),
        }
        for i in range(2, 9):
            units[("CHN", f"{i:02d}")] = Unit(f"{i:02d}", "C2", UnitType.ARMY, {"inf": 1}, False)
        countries = {cid: replace(c, unit_ids=[]) for cid, c in eng.state.countries.items()}
        countries["CHN"] = replace(countries["CHN"], unit_ids=[f"{i:02d}" for i in range(1, 9)])
        countries["JPN"] = replace(countries["JPN"], unit_ids=["51"])
        eng._state = replace(
            eng.state,
            round_state=replace(eng.state.round_state, phase=Phase.MOVEMENT),
            turn_order=("CHN", "JPN", "GER", "ITA", "SOV", "UK", "USA"),
            movement_turn_index=0,
            planning_orders={"CHN": [{"unit_id": "01", "to_tile_id": "C2"}]},
            movement_order_states={"CHN": ("pending",)},
            countries=countries,
            units=units,
        )
        pin_info = eng.state.to_snapshot()["movement_pin_info"]
        self.assertTrue(pin_info["0"]["no_command_token"])

        eng.execute_movement_order("p_GER", "CHN", 0)
        # Rulebook p. 9: movement order canceled, unit stays unmoved and unsplit
        self.assertEqual(eng.state.units[("CHN", "01")].tile_id, "C1")
        self.assertEqual(eng.state.units[("CHN", "01")].strength, {"inf": 3})
        self.assertEqual(len([u for (c, _), u in eng.state.units.items() if c == "CHN"]), 8)
        self.assertEqual(eng.state.movement_log[-1]["status"], "cancelled_no_command_token")
        self.assertEqual(eng.state.movement_order_states["CHN"][0], "invalid")

    def test_deploy_blocked_at_limit_and_destroy_without_casualty_penalty(self):
        eng = self._new_engine()
        # Fill ITA to 8/8 Army commands, all full (8 inf each) on I1 -> cannot create new OR add to existing
        units = {
            ("ITA", f"{i:02d}"): Unit(f"{i:02d}", "I1", UnitType.ARMY, {"inf": 8}, False)
            for i in range(1, 9)
        }
        countries = {cid: replace(c, unit_ids=[]) for cid, c in eng.state.countries.items()}
        countries["ITA"] = replace(countries["ITA"], unit_ids=[f"{i:02d}" for i in range(1, 9)])
        eng._state = replace(
            eng.state,
            round_state=replace(eng.state.round_state, phase=Phase.REFIT_DEPLOY),
            countries=countries,
            units=units,
            pending_deployments={"ITA": {"I1": {"inf": 1}}},
            round_casualties={},
        )
        with self.assertRaises(ValueError):
            eng.deploy_create_unit("ITA", "I1", {"inf": 1})

        # Destroy due to lack of Command Tokens -> succeeds and does NOT go to Casualty List (rulebook p. 20)
        eng.destroy_pending_deployment("ITA", "I1", "inf")
        self.assertEqual(eng.state.pending_deployments.get("ITA", {}), {})
        self.assertEqual(eng.state.round_casualties, {})

    def test_refit_last_token_merge_reinforce_discard_and_confirm(self):
        eng = self._new_engine()
        session = ClientSession("p_GER")
        session.engine = eng
        units = {
            ("ITA", f"{i:02d}"): Unit(f"{i:02d}", "I1", UnitType.ARMY, {"inf": 2 if i <= 2 else 8}, False)
            for i in range(1, 8)
        }
        countries = {cid: replace(c, unit_ids=[]) for cid, c in eng.state.countries.items()}
        countries["ITA"] = replace(countries["ITA"], unit_ids=[uid for _, uid in units])
        eng._state = replace(
            eng.state, countries=countries, units=units,
            round_state=replace(eng.state.round_state, phase=Phase.REFIT_DEPLOY),
            round_neutral_defense_units=(("ITA", "07"),),
            phase_confirmations=tuple(cid for cid in countries if cid != "ITA"),
            pending_deployments={"ITA": {"I2": {"inf": 1}, "I3": {"art": 1}, "I1": {"inf": 5}}},
        )

        def update(action, available, **fields):
            reply = session.handle_message(dict(type=action, country_id="ITA", **fields))
            self.assertEqual(reply["type"], "units_update")
            tokens = reply["command_tokens"]["ITA"]
            self.assertEqual(tokens, eng.state.to_snapshot()["countries"]["ITA"]["command_tokens"])
            self.assertEqual(tokens["army"]["available"], available)
            self.assertEqual(available_command_tokens("ITA", UnitType.ARMY, eng.state.units), available)

        update("deploy_create_unit", 0, tile_id="I2", deploy_strength={"inf": 1})
        update("merge_units", 1, source_unit_id="02", target_unit_id="01")
        update("deploy_create_unit", 0, tile_id="I3", deploy_strength={"art": 1})
        scrap = dict(type="destroy_pending_deployment", country_id="ITA", tile_id="I1", troop="inf")
        with self.assertRaises(ValueError):
            session.handle_message(scrap)
        update("deploy_add_to_unit", 0, tile_id="I1", target_unit_id="01", deploy_strength={"inf": 4})
        with self.assertRaises(ValueError):
            eng.finish_refit_phase("p_GER", "ITA")
        session.handle_message(scrap)
        self.assertFalse(eng.state.pending_deployments.get("ITA"))
        self.assertFalse(eng.state.round_casualties)
        session.handle_message(dict(type="finish_refit_phase", country_id="ITA"))
        self.assertEqual(eng.state.round_state.phase, Phase.MORALE)

    def test_ai_refit_merges_to_free_token_or_destroys_without_deadlock(self):
        eng = self._new_engine()
        # Case 1: SOV at 12/12 Army commands, two small units on R2 can merge to free a token for pending on R1
        units = {
            ("SOV", f"{i:02d}"): Unit(f"{i:02d}", "R1", UnitType.ARMY, {"inf": 8}, False)
            for i in range(1, 11)
        }
        units[("SOV", "11")] = Unit("11", "R2", UnitType.ARMY, {"inf": 2}, False)
        units[("SOV", "12")] = Unit("12", "R2", UnitType.ARMY, {"inf": 2}, False)
        countries = {cid: replace(c, unit_ids=[]) for cid, c in eng.state.countries.items()}
        countries["SOV"] = replace(countries["SOV"], unit_ids=[f"{i:02d}" for i in range(1, 13)])
        eng._state = replace(
            eng.state,
            round_state=replace(eng.state.round_state, phase=Phase.REFIT_DEPLOY),
            countries=countries,
            units=units,
            pending_deployments={"SOV": {"R1": {"inf": 1}}},
        )
        # Step 1: AI merges 11 + 12 on R2 to free 1 Army Command Token
        ai_step(eng, "SOV")
        self.assertEqual(available_command_tokens("SOV", UnitType.ARMY, eng.state.units), 1)
        # Step 2: AI now deploys the pending inf on R1
        ai_step(eng, "SOV")
        self.assertEqual(eng.state.pending_deployments.get("SOV", {}), {})
        self.assertEqual(available_command_tokens("SOV", UnitType.ARMY, eng.state.units), 0)

        # Case 2: All 12/12 Army stacks are 8/8 full -> AI destroys excess pending unit with 0 casualties
        units_full = {
            ("SOV", f"{i:02d}"): Unit(f"{i:02d}", "R1", UnitType.ARMY, {"inf": 8}, False)
            for i in range(1, 13)
        }
        countries["SOV"] = replace(countries["SOV"], unit_ids=[f"{i:02d}" for i in range(1, 13)])
        eng._state = replace(
            eng.state,
            round_state=replace(eng.state.round_state, phase=Phase.REFIT_DEPLOY),
            countries=countries,
            units=units_full,
            pending_deployments={"SOV": {"R1": {"inf": 1}}},
            round_casualties={},
        )
        ai_step(eng, "SOV")
        self.assertEqual(eng.state.pending_deployments.get("SOV", {}), {})
        self.assertEqual(eng.state.round_casualties, {})

    def test_escaped_sub_retreat_respects_navy_command_token_limit(self):
        eng = self._new_engine()
        adj_sea = cs.valid_sub_retreat_tiles("A-8", "GER", eng.state.countries, eng.state.tiles, eng.state.scenario_id)[0]
        tiles = dict(eng.state.tiles)
        tiles["A-8"] = replace(tiles["A-8"], in_conflict=True, conflict_flipped=False)

        # GER at 6/6 Navy commands: fleet 01 has CR + SS (mixed). CR survives -> cannot split SS out!
        units = {
            ("GER", "01"): Unit("01", "A-8", UnitType.NAVY, {"CR": 1, "SS": 1}, False),
            ("UK", "02"): Unit("02", "A-8", UnitType.NAVY, {"BB": 1}, False),
        }
        for i in range(2, 7):
            units[("GER", f"{i:02d}")] = Unit(f"{i:02d}", adj_sea, UnitType.NAVY, {"SS": 1}, False)
        countries = {cid: replace(c, unit_ids=[]) for cid, c in eng.state.countries.items()}
        countries["GER"] = replace(countries["GER"], unit_ids=[f"{i:02d}" for i in range(1, 7)])
        countries["UK"] = replace(countries["UK"], unit_ids=["02"])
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
            eng.combat_roll_or_advance("A-8", country_id="UK")
            eng.combat_roll_or_advance("A-8", country_id="GER")
            eng.combat_roll_or_advance("A-8", country_id="GER")
        snap = eng.state.to_snapshot()["combat_sessions"]["A-8"]
        ger_sub_opt = snap.get("escaped_sub_options", {}).get("GER", {})
        self.assertFalse(ger_sub_opt.get("can_retreat", True))
        self.assertEqual(ger_sub_opt.get("valid_tiles"), [])
        self.assertEqual(ger_sub_opt.get("blocked_reason"), "navy_command_limit")
        self.assertEqual(ger_sub_opt.get("navy_limit"), 6)
        with self.assertRaises(ValueError):
            eng.combat_retreat_sub("GER", "A-8", adj_sea)

        # Solo SS fleet at 6/6 Navy CAN retreat because its own Naval Command Token is recycled!
        units_solo = dict(units)
        units_solo[("GER", "01")] = Unit("01", "A-8", UnitType.NAVY, {"SS": 1}, False)
        eng._state = replace(eng.state, units=units_solo, combat_sessions={})
        eng.combat_open_session("A-8")
        eng.combat_confirm("GER", "A-8", True)
        eng.combat_confirm("UK", "A-8", True)
        with patch.object(cs, "roll_d12_batch", side_effect=[{}, {"yellow": 1}]):
            eng.combat_roll_or_advance("A-8", country_id="GER")
            eng.combat_roll_or_advance("A-8", country_id="UK")
            eng.combat_roll_or_advance("A-8", country_id="GER")
            eng.combat_roll_or_advance("A-8", country_id="GER")
        snap2 = eng.state.to_snapshot()["combat_sessions"]["A-8"]
        self.assertIn("GER", snap2.get("escaped_sub_options", {}))
        eng.combat_retreat_sub("GER", "A-8", adj_sea)
        eng.combat_finalize("A-8", country_id="GER")
        self.assertEqual(available_command_tokens("GER", UnitType.NAVY, eng.state.units), 0)
        self.assertFalse(eng.state.tiles["A-8"].in_conflict)

        # Edge case: GER at 6/6 Navy has CR(1/2 damaged) + SS(1/2 escaped); picks retreat BEFORE repairing CR ->
        # repairing CR clears the invalid retreat so Navy never exceeds 6/6 on finalize!
        units_race = {
            ("GER", "01"): Unit("01", "A-8", UnitType.NAVY, {"CR": 1, "SS": 1}, False),
            ("UK", "02"): Unit("02", "A-8", UnitType.NAVY, {"BB": 1}, False),
        }
        for i in range(2, 7):
            units_race[("GER", f"{i:02d}")] = Unit(f"{i:02d}", adj_sea, UnitType.NAVY, {"SS": 1}, False)
        countries_race = {cid: replace(c, unit_ids=[]) for cid, c in eng.state.countries.items()}
        countries_race["GER"] = replace(
            countries_race["GER"],
            unit_ids=[f"{i:02d}" for i in range(1, 7)],
            stockpile=replace(countries_race["GER"].stockpile, iron=5),
        )
        countries_race["UK"] = replace(countries_race["UK"], unit_ids=["02"])
        tiles_race = dict(eng.state.tiles)
        tiles_race["A-8"] = replace(tiles_race["A-8"], in_conflict=True, conflict_flipped=False)
        eng._state = replace(
            eng.state,
            round_state=replace(eng.state.round_state, phase=Phase.COMBAT),
            tiles=tiles_race,
            units=units_race,
            countries=countries_race,
            combat_sessions={},
        )
        eng.combat_open_session("A-8")
        eng.combat_confirm("GER", "A-8", True)
        eng.combat_confirm("UK", "A-8", True)
        with patch.object(cs, "roll_d12_batch", side_effect=[{}, {"blue": 1, "yellow": 1}]):
            eng.combat_roll_or_advance("A-8", country_id="GER")
            eng.combat_roll_or_advance("A-8", country_id="UK")
            eng.combat_roll_or_advance("A-8", country_id="GER")
            eng.combat_roll_or_advance("A-8", country_id="GER")
        # Before repair, CR is 1/2 (would die -> fleet freed), so retreat is initially selectable
        eng.combat_retreat_sub("GER", "A-8", adj_sea)
        # Now GER repairs CR -> fleet 01 will NOT be freed -> retreat is automatically cleared
        eng.combat_repair_unit("GER", "A-8", "CR", "护航", "iron")
        self.assertNotIn("GER", eng.state.combat_sessions["A-8"].get("escaped_sub_retreats", {}))
        eng.combat_finalize("A-8", country_id="GER")
        self.assertEqual(available_command_tokens("GER", UnitType.NAVY, eng.state.units), 0)
        self.assertEqual(eng.state.units[("GER", "01")].strength, {"CR": 1, "SS": 1})

    def test_china_mobilization_blocked_at_8_army_commands(self):
        eng = self._new_engine()
        units = {
            ("CHN", f"{i:02d}"): Unit(f"{i:02d}", "C1", UnitType.ARMY, {"inf": 1}, False)
            for i in range(1, 9)
        }
        countries = dict(eng.state.countries)
        countries["CHN"] = replace(countries["CHN"], unit_ids=[f"{i:02d}" for i in range(1, 9)])
        eng._state = replace(
            eng.state,
            round_state=replace(eng.state.round_state, phase=Phase.PRODUCTION),
            production_assigning=True,
            production_pool={"CHN": {"inf": 1}},
            countries=countries,
            units=units,
        )
        with self.assertRaises(ValueError):
            eng.assign_production_unit("CHN", "C4", "inf", 1)


if __name__ == "__main__":
    unittest.main()
