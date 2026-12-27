extends SceneTree

const MAP := preload("res://scripts/flat_map.gd")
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
	board.free()
	print("Map selection failures: ", failures)
	quit(1 if failures else 0)
