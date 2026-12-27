extends SceneTree

const MAP := preload("res://scripts/flat_map.gd")
const HUD := preload("res://scripts/flat_map_hud.gd")
var failures := 0


func _check(ok: bool, message: String) -> void:
	if not ok:
		failures += 1
		push_error(message)


func _initialize() -> void:
	var board := MAP.new()
	# Keep the map off-tree to avoid starting a match.
	for child in [board._overlay, board._railways, board._annotations, board._screen_labels,
			board._conflict_glows, board._game_client]:
		board.add_child(child)
	var a := Vector2(5, 5)
	var b := Vector2(25, 5)
	board._tiles.append({"id": "G1"})
	for id in ["1", "2"]:
		var p := a if id == "1" else b
		var unit := {"country_id": "GER", "id": id, "unit_type": "air_force", "tile_id": "G1"}
		unit["strength"] = {"ftr": 5 if id == "1" else 4}
		board.refit_pending_air.append({"country_id": "GER", "unit_id": id})
		board._drawn_unit_cards.append({
			"unit": unit,
			"polygon": PackedVector2Array([p + Vector2(-4, -4), p + Vector2(4, -4), p + Vector2(0, 4)])
		})
	for phase in ["PLANNING", "REFIT_DEPLOY"]:
		board.current_phase = phase
		board.selected_country_id = "GER"
		board._select_at(a)
		board._select_at(b, true)
		var group := board.get_refit_selected_units()
		_check(group.size() == 2 and group[0].id == "1" and group[1].id == "2", phase + " Ctrl addition")
		_check(board.get_selected_unit().is_empty(), phase + " single cleared")
		board._select_at(b, true)
		_check(board.get_refit_selected_units().size() == 1, phase + " Ctrl removal")
		board._select_at(b)
		_check(board.get_refit_selected_units().is_empty() and board.get_selected_unit().get("id") == "2",
				phase + " plain click")
		board._select_at(a, true)
		var first: Dictionary = board._drawn_unit_cards[0].unit.duplicate(true)
		var second: Dictionary = board._drawn_unit_cards[1].unit.duplicate(true)
		first.strength.ftr = 3
		var split := first.duplicate(true)
		split.id = "3"
		split.strength.ftr = 2
		var updates := []
		var on_change := func(units: Array): updates.append(units.size())
		board.refit_selection_changed.connect(on_change)
		board._sync_units_from_server({"1": first, "2": second, "3": split})
		group = board.get_refit_selected_units()
		_check(group.size() == 2 and group[0].id == "2" and group[1].id == "1"
				and group[0].strength.ftr + group[1].strength.ftr == 7, phase + " split strength and order")
		first.country_id = "JPN"
		board._sync_units_from_server({"1": first, "2": second, "3": split})
		group = board.get_refit_selected_units()
		_check(group.size() == 1 and group[0].id == "2", phase + " removed unit")
		_check(updates == [2, 1], phase + " selection updates")
		board.refit_selection_changed.disconnect(on_change)
		board.selected_country_id = "JPN"
		_check(board.get_refit_selected_units().is_empty(), phase + " country change")
		board.selected_country_id = "GER"
		board._select_at(a)
		board.selected_country_id = "JPN"
		_check(board.get_selected_unit().is_empty(), phase + " single country change")
	board.current_phase = "PLANNING"
	board.selected_country_id = "GER"
	board._tiles_by_id["G1"] = {"id": "G1"}
	var air: Dictionary = board._drawn_unit_cards[0].unit
	board._selected_unit = air
	_check(board._issue_selected_order("G2"), "first order accepted")
	board._selected_unit = air
	_check(not board.issue_stay_in_place_order(), "stay cannot override move")
	_check(not board._issue_selected_order("G3"), "duplicate move blocked")
	_check(board.get_planning_orders().size() == 1 and board.get_planning_orders()[0].to_tile_id == "G2",
			"first target kept")
	board.remove_planning_order(0)
	board._selected_unit = air
	_check(board.issue_stay_in_place_order(), "can reissue after removal")

	var hud := HUD.new()
	hud._map = board
	hud._round_orders_btn = Button.new()
	hud.add_child(hud._round_orders_btn)
	hud._build_round_orders_panel(Theme.new())
	hud._round_orders_panel.visible = true
	hud._refresh_round_orders()
	_check(hud._round_orders_btn.text == "指令 (0)", "draft not counted")
	_check(hud._orders_for_review("GER").is_empty(), "local draft hidden in review")
	var snapshot := {"phase": "MOVEMENT", "active_movement_country": "GER",
			"planning_orders": {"GER": board.get_planning_orders(), "SOV": [{"unit_id": "1"}]}}
	board._on_match_state_received(snapshot)
	hud._refresh_round_orders()
	_check(hud._round_orders_btn.text == "指令 (0)", "active and future orders not counted")
	_check(board.get_orders_for_display().size() == 1, "acting country can execute")
	_check(hud._orders_for_review("GER").is_empty(), "unfinished turn hidden")
	_check(hud._get_country_phase_status("GER").active, "active badge")
	_check(not hud._get_country_phase_status("SOV").done, "hidden orders do not count as done")
	snapshot.active_movement_country = "SOV"
	snapshot["completed_movement_countries"] = ["GER"]
	board._on_match_state_received(snapshot)
	hud._refresh_round_orders()
	_check(hud._round_orders_btn.text == "指令 (1)", "only completed orders counted")
	_check(hud._get_country_phase_status("GER").done and hud._get_country_phase_status("SOV").active,
			"status advances with public orders")
	_check(hud._orders_for_review("GER").size() == 1 and hud._orders_for_review("SOV").is_empty(),
			"review reveals only completed country")
	_check(board.get_orders_for_display().is_empty(), "waiting panel hides other country")
	for scenario in ["global_war", "eastern_front"]:
		board._on_match_state_received({"phase": "PRODUCTION", "scenario_id": scenario,
				"available_trades": {"GER": [{"tile_id": "N"}]}})
		_check(board.neutral_trade_enabled == (scenario == "global_war")
				and board.available_trades.has("GER") == board.neutral_trade_enabled, scenario + " trade")
	hud.free()
	board.free()
	print("Map selection failures: ", failures)
	quit(1 if failures else 0)
