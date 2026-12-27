extends SceneTree

const MAP := preload("res://scripts/flat_map.gd")
const HUD := preload("res://scripts/flat_map_hud.gd")
var failures := 0


func _check(ok: bool, message: String) -> void:
	if not ok:
		failures += 1
		push_error(message)


func _buttons(hud: CanvasLayer, board: Node2D, units: Dictionary, available: int,
		troop := "inf", bombed := false) -> Array:
	var branch := "navy" if troop == "SS" else ("air_force" if troop == "ftr" else "army")
	board._on_units_updated({
		"units": units,
		"command_tokens": {"GER": {branch: {"available": available}}},
		"pending_deployments": {"GER": {"G1": {troop: 2}}},
		"deployment_excess": {"GER": {"G1": 1}} if bombed else {},
	})
	var list := VBoxContainer.new()
	hud._orders_list = list
	hud._render_refit_deployments("GER", board.pending_deployments.GER)
	var buttons := []
	for row in list.get_children():
		for child in row.get_children():
			if child is Button and not child.disabled:
				buttons.append(child.text)
	list.free()
	return buttons


func _initialize() -> void:
	var board := MAP.new()
	for child in [board._overlay, board._railways, board._annotations, board._screen_labels,
			board._conflict_glows, board._game_client]:
		board.add_child(child)
	var hud := HUD.new()
	hud._map = board
	board.current_phase = "REFIT_DEPLOY"
	board.selected_country_id = "GER"
	# Capture outgoing messages without opening a connection.
	board._game_client._connecting = true
	board._tiles.append({"id": "G1"})
	board._tiles_by_id.G1 = board._tiles[0]
	board._country_command_tokens = {"GER": {"army": {"available": 1}}}
	var unit := {"country_id": "GER", "tile_id": "G1", "unit_type": "army", "id": "07", "strength": {"inf": 8}}
	var units := {"GER:07": unit}
	_check(_buttons(hud, board, {}, 0) == ["销毁1(无牌)"], "Pending marker must not block disposal")
	_check(_buttons(hud, board, units, 0) == ["销毁1(无牌)"], "Full stack and no tokens")
	unit.strength.inf = 7
	_check(_buttons(hud, board, units, 0) == ["入#07"], "Reinforce a real stack first")
	unit.strength.inf = 0
	_check(_buttons(hud, board, units, 0) == ["销毁1(无牌)"], "Empty stack cannot receive troops")
	_check(_buttons(hud, board, {}, 1) == ["建新(2)"], "Merge freed a token")
	_check(_buttons(hud, board, {}, 0, "inf", true) == ["销毁 1 个"], "Bomb excess takes priority")
	unit.unit_type = "air_force"
	unit.strength = {"ftr": 1}
	unit.is_carrier_air = true
	_check(_buttons(hud, board, units, 0, "ftr") == ["销毁1(无牌)"], "Carrier markers are not air commands")
	unit.is_carrier_air = false
	_check(_buttons(hud, board, units, 0, "ftr") == ["入#07"], "Air command with room")
	var sea := {"id": "A-1", "kind": "sea", "scenario_enabled": true}
	board._tiles.append(sea)
	board._tiles_by_id["A-1"] = sea
	board._ports_by_land.G1 = [{"sea_tile": "A-1"}]
	unit.tile_id = "A-1"
	unit.unit_type = "navy"
	unit.strength = {"SS": 7}
	_check(_buttons(hud, board, units, 0, "SS") == ["入#07"], "Use the fleet in a port-connected sea")
	unit.strength.SS = 8
	_check(_buttons(hud, board, units, 0, "SS") == ["销毁1(无牌)"], "Full fleet")
	board._on_units_updated({"version": 2, "units": {}, "pending_deployments": {"GER": {"G1": {"SS": 1}}}})
	var sent: Array = board._game_client._pending_messages
	_check(sent == [{"type": "get_state"}], "Request current token counts from a legacy server")
	hud._orders_list = VBoxContainer.new()
	hud._orders_title = Label.new()
	hud._break_pact_button = Button.new()
	hud._confirm_planning_button = Button.new()
	for control in [hud._orders_list, hud._orders_title, hud._break_pact_button, hud._confirm_planning_button]:
		hud.add_child(control)
	hud._refresh_orders_list()
	_check(hud._confirm_planning_button.disabled, "Pending units prevent confirmation")
	for row in hud._orders_list.get_children():
		for child in row.get_children():
			if child is Button and child.text == "销毁1(无牌)":
				child.pressed.emit()
	_check(sent.back() == {"type": "destroy_pending_deployment", "country_id": "GER",
			"tile_id": "G1", "troop": "SS"}, "Discard the selected troop at the production site")
	board._on_units_updated({"version": 3, "units": {}, "pending_deployments": {}, "command_tokens": {}})
	hud._refresh_orders_list()
	_check(not hud._confirm_planning_button.disabled, "Last pending unit cleared, allow confirmation")
	hud.free()
	board.free()
	print("Refit deployment failures: ", failures)
	quit(1 if failures else 0)
