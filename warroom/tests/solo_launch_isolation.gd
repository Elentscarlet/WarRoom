extends SceneTree

const MAP := preload("res://scripts/flat_map.gd")
const CLIENT := preload("res://scripts/network/game_client.gd")

var failures := 0


func _check(ok: bool, message: String) -> void:
	if not ok:
		failures += 1
		push_error(message)


func _initialize() -> void:
	# 1. Stale multiplayer_client meta must NOT hijack a solo launch.
	var stale := CLIENT.new()
	set_meta("multiplayer_client", stale)
	set_meta("match_launch_mode", "solo")

	var board := MAP.new()
	_check(not board._should_enter_multiplayer(self), "solo launch ignores stale multiplayer_client")

	set_meta("match_launch_mode", "multiplayer")
	_check(board._should_enter_multiplayer(self), "multiplayer launch honors multiplayer_client")

	remove_meta("match_launch_mode")
	_check(not board._should_enter_multiplayer(self), "stale client without initial_state does not enter multiplayer")

	set_meta("multiplayer_initial_state", {"version": 1})
	_check(board._should_enter_multiplayer(self), "legacy multiplayer meta with initial_state still enters multiplayer")
	remove_meta("multiplayer_initial_state")
	remove_meta("multiplayer_client")

	# 2. Solo AI snapshot restores owned_country_ids and selected_country_id even if empty.
	for child in [board._overlay, board._railways, board._annotations, board._screen_labels,
			board._conflict_glows, board._game_client]:
		board.add_child(child)
	board.is_solo_mode = true
	board.is_multiplayer_match = false
	board.selected_country_id = ""
	var emitted := []
	board.country_selected.connect(func(cid: String) -> void: emitted.append(cid))
	board._on_match_state_received({
		"version": 1,
		"round_number": 1,
		"phase": "PLANNING",
		"scenario_id": "eastern_front",
		"solo_ai": true,
		"selected_country_id": "GER",
		"countries": {"GER": {"tile_ids": ["G1"]}, "SOV": {"tile_ids": ["R1"]}},
	})
	_check(board.owned_country_ids == ["GER"], "solo_ai owned_country_ids restored to GER")
	_check(board.selected_country_id == "GER", "solo_ai selected_country_id restored to GER")
	_check(emitted.has("GER"), "country_selected emitted when solo ownership restored")

	# 3. Solo manual snapshot grants control of all scenario countries.
	board.selected_country_id = ""
	board._on_match_state_received({
		"version": 2,
		"round_number": 1,
		"phase": "PLANNING",
		"scenario_id": "eastern_front",
		"solo_ai": false,
		"countries": {"GER": {"tile_ids": ["G1"]}, "SOV": {"tile_ids": ["R1"]}},
	})
	_check(board.owned_country_ids.has("GER") and board.owned_country_ids.has("SOV"), "solo manual owns all countries")
	_check(not board.selected_country_id.is_empty(), "solo manual sets default selected_country_id")

	# 4. game_client tracks and clears _pending_solo_request cleanly.
	var client := CLIENT.new()
	client.auto_spawn_server = false
	client._connecting = true  # prevent actual socket connect
	client._send_or_queue({"type": "start_solo", "country_id": "GER", "scenario_id": "eastern_front", "solo_ai": true})
	_check(not client._pending_solo_request.is_empty(), "start_solo saved for transient retry")
	_check(client._solo_retry_count == 0, "retry count starts at 0")
	client.disconnect_from_server()
	_check(client._pending_solo_request.is_empty(), "disconnect clears pending solo request")

	# Clean up
	client.free()
	stale.free()
	board.free()
	if failures > 0:
		print("FAIL solo_launch_isolation: ", failures, " failure(s)")
		quit(1)
	else:
		print("PASS solo_launch_isolation")
		quit(0)
