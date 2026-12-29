"""Public, round-ordered events shared by settlement and offline evaluation."""

from collections import defaultdict

from .phases import Phase


def public_round(state, end_countries=None):
    """Follow the snapshot reveal rules, including surrender during movement."""
    phase = state.round_state.phase
    row = {"round": state.round_state.round_number, "moves": []}
    if phase < Phase.PLANNING or (phase == Phase.PLANNING and not state.turn_order_picker_queue):
        return row
    row["bids"] = dict(state.planning_bids)
    row["order"] = [] if phase == Phase.PLANNING else [cid for cid in state.turn_order if cid]
    if phase == Phase.PLANNING:
        return row  # movement_log can still belong to the previous round.
    completed = state.completed_movement_countries()
    for entry in state.movement_log:
        cid = entry.get("country_id")
        if not cid or cid not in completed:
            continue
        move = {k: entry[k] for k in ("country_id", "order_index", "unit_id", "status",
                                      "from_tile_id", "to_tile_id", "mode") if k in entry}
        orders = state.planning_orders.get(cid, [])
        index = entry.get("order_index", -1)
        if isinstance(index, int) and 0 <= index < len(orders):
            order = orders[index]
            move.setdefault("unit_id", order.get("unit_id", ""))
            if order.get("to_tile_id") and order["to_tile_id"] != move.get("to_tile_id"):
                move["target"] = order["to_tile_id"]
        row["moves"].append(move)
    if end_countries is not None:
        row["stocks"] = {
            cid: {"oil": c.stockpile.oil, "iron": c.stockpile.iron, "osr": c.stockpile.osr,
                  "stress": c.stress} for cid, c in end_countries.items()
        }
    return row


def _battle_event(report, tiles):
    event = {k: report[k] for k in ("stage", "tile_id", "summary", "casualties",
                                    "captured_from", "captured_by", "captured_units",
                                    "dice_history", "bomb_resource_losses") if report.get(k)}
    event["kind"] = "battle"
    tile = tiles.get(event.get("tile_id"))
    if tile and event.get("captured_by"):
        event.update(vp=tile.victory_points, capital=tile.is_capital, factory=tile.can_produce_units)
    return event


def _key_events(events, countries):
    """Pick each country's largest inclusive loss and most valuable lost territory."""
    focus = []
    for cid in sorted(countries):
        biggest, territory = 0, ()
        attrition = capture = None
        for i, event in enumerate(events):
            if event["kind"] != "battle":
                continue
            losses = sum(event.get("casualties", {}).get(cid, {}).values())
            if losses > biggest:
                biggest = losses
                attrition = {"index": i, "country": cid, "reason": "loss", "count": losses}
            if event.get("captured_from") == cid and event.get("captured_by"):
                rank = (bool(event.get("capital")), event.get("vp", 0), bool(event.get("factory")), losses)
                if rank > territory:
                    territory = rank
                    capture = {"index": i, "country": cid, "reason": "territory"}
        focus.extend(item for item in (attrition, capture) if item)
    return focus


def build_replay(state):
    current = state.round_state.round_number
    rounds = {r["round"]: r for r in state.replay_rounds if 0 < r["round"] < current}
    partial = len(rounds) < current - 1
    rounds[current] = public_round(state)
    battles = defaultdict(list)
    for report in state.battle_reports:
        battles[report.get("round", current)].append(_battle_event(report, state.tiles))
    events = []
    for n in sorted(rounds.keys() | battles.keys()):
        row = rounds.get(n, {})
        if row.get("bids") or row.get("order"):
            events.append({"round": n, "kind": "initiative", "bids": row["bids"], "order": row["order"]})
        events.extend({**move, "round": n, "kind": "move"} for move in row.get("moves", []))
        events.extend({"round": n, **battle} for battle in battles[n])
        if row.get("stocks"):
            events.append({"round": n, "kind": "production", "stocks": row["stocks"]})
    return {"events": events, "partial": partial, "focus": _key_events(events, state.countries)}
