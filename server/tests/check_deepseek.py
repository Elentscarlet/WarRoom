"""Independent opening rounds. No paid calls without --live."""

import argparse
import configparser
from pathlib import Path
import asyncio
import json
from unittest.mock import patch

from server.tests.test_solo_ai import SoloAITests
from server.warroom_server.ai import llm_client
from server.warroom_server.game.phases import Phase
from server.warroom_server.transport import ClientSession


def simulate(messages, cfg, details=None):
    payload = json.loads(messages[1]["content"])
    if payload["phase"] == "PLANNING":
        reply = {"oil_bid": 1, "orders": [
            {"unit_id": uid, "to_tile_id": tid} for uid, tid in (
                ("23", "G7"), ("15", "G7"), ("29", "G8"), ("13", "G8"), ("67", "R4"),
                ("21", "R5"), ("57", "R7"), ("34", "R1"), ("58", "R6"),
            )
        ]}
    elif payload["phase"] == "COMBAT":
        battle = payload["battle"]
        reply = {"stances": {t: {options[-1]: battle["forces"]["SOV"][t]}
                             for t, options in battle["allowed"].items()}}
    else:
        reply = {"allocations": {"R1": {"art": 3, "inf": 2}, "R7": {"inf": 2}},
                 "relief_payment": {}, "reserve_reason": "保留石油用于下轮竞价"}
    return reply, dict(prompt_cache_hit_tokens=100, prompt_cache_miss_tokens=3000, completion_tokens=25)


async def run(combat=True):
    game = SoloAITests()
    game.client = ClientSession()
    game.client.allow_deepseek = True
    if not combat:
        defer = game.client._defer_ai
        game.client._defer_ai = lambda engine, cid, tid=None: tid is None and defer(engine, cid)
    game.send("start_solo", solo_ai=True, deepseek=True)

    async def submit(kind, **fields):
        reply = game.send(kind, **fields)
        status = reply["state"]["deepseek_status"]
        if status != "thinking":
            raise SystemExit("Request not started: " + status)
        task = game.client._ai_task
        await asyncio.sleep(0)
        game.assertEqual(game.send("ping")["type"], "pong")
        await task
        status = game.send("get_state")["state"]["deepseek_status"]
        print(kind, status)
        if status != "applied":
            raise SystemExit("Provider decision not applied. Stopping without retry.")

    await submit("submit_planning", orders=[], oil_bid=0)
    game.send("pick_turn_order_slot", slot_index=game.state.turn_order.index(None))
    for tid, tile in game.state.tiles.items():
        if tile.in_conflict and not tile.conflict_flipped:
            if combat:
                game.send("combat_open_session", tile_id=tid)
                await submit("combat_confirm", tile_id=tid)
                game.resolve_battle(tid)
            else:
                game.battle(tid)
    game.send("finish_combat_phase")
    game.send("finish_refit_phase")
    game.send("resolve_morale")
    if game.state.morale_resolving_penalties:
        game.send("finish_morale_penalties")
    await submit("submit_production", units={"inf": 1})
    game.send("assign_production_unit", tile_id="G1", troop="inf")
    game.send("finish_production_assignment")
    game.assertEqual(game.state.round_state.round_number, 2)
    game.assertEqual(game.state.round_state.phase, Phase.PLANNING)
    print("Round 2 reached.", flush=True)
    return game.client.meter.export()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Send up to two paid DeepSeek requests per match.")
    parser.add_argument("--live-combat", action="store_true", help="With --live, pay for battle setups too.")
    parser.add_argument("--matches", type=int, default=1, choices=range(1, 11),
                        help="Independent opening rounds.")
    args = parser.parse_args()

    async def verify():
        rows = []
        spent = 0
        for _ in range(args.matches):
            report = await run(combat=not args.live or args.live_combat)
            rows.extend(report["requests"])
            spent += report["spent"]
        print(json.dumps(rows, ensure_ascii=False))
        print("Total known CNY:", spent / 1e9)

    if args.live:
        asyncio.run(verify())
    else:
        print("Simulated provider only.")
        config = configparser.ConfigParser(interpolation=None)
        config.read(Path(__file__).parents[1] / "deepseek.example.ini", encoding="utf-8")
        config["deepseek"]["api_key"] = "mock"
        config["deepseek"]["log_ai_io"] = "false"  # Keep simulations out of player logs.
        with patch.object(llm_client, "load_settings", return_value=llm_client.Settings(config)), \
                patch.object(llm_client, "balance", return_value=(5000000000, True)), patch.object(llm_client, "_post", simulate):
            asyncio.run(verify())
