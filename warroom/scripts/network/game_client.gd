extends Node

## WebSocket client for communicating with the local/host Python Warroom server.

signal state_received(state: Dictionary)
signal combat_session_updated(tile_id: String, session: Dictionary, version: int)
signal production_assignment_updated(payload: Dictionary)
signal units_updated(payload: Dictionary)
signal lobby_received(lobby: Dictionary)
signal hall_received(hall: Dictionary)
signal match_report_received(report: Dictionary)
signal save_exported(save_data: Dictionary)
signal movement_pin_choice(info: Dictionary)
signal movement_route_choice(info: Dictionary)
signal left_room()
signal spectate_ended(message: String)
signal request_failed(message: String)

const DEFAULT_HOST := "127.0.0.1"
const DEFAULT_PORT := 8765
const INITIAL_SPAWN_DELAY := 0.35
const RETRY_INTERVAL := 0.2
const ATTEMPT_TIMEOUT := 1.0
const REMOTE_ATTEMPT_TIMEOUT := 5.0
const CONNECT_TIMEOUT := 15.0
const MAX_MESSAGE_BYTES := 16 * 1024 * 1024
const HEARTBEAT_INTERVAL := 20.0

var target_host := DEFAULT_HOST
var _target_url := ""
var target_port := DEFAULT_PORT
var spawn_bind_host := DEFAULT_HOST
var auto_spawn_server := true
var _peer := WebSocketPeer.new()
var _seconds_without_reply := 0.0
var _pending_messages: Array[Dictionary] = []
var _connecting := false
var _spawned_server := false
var _server_pid := -1
var _connect_elapsed := 0.0
var _attempt_elapsed := 0.0
var _retry_delay := 0.0
var my_player_id := ""
var is_room_host := true
var _active_room_id := ""
var _active_player_name := ""
var _reconnect_token := ""
var _was_connected := false
var _heartbeat_timer := 0.0
var _joining_room := false
var _pending_solo_request: Dictionary = {}
var _solo_retry_count := 0
const MAX_SOLO_RETRIES := 3


func start_solo_match(country_id: String, scenario_id: String = "eastern_front", solo_ai: bool = false, deepseek: bool = false, ai_key: String = "", player_name: String = "", ai_provider: String = "") -> void:
	var payload := {
		"type": "start_solo",
		"solo_ai": solo_ai,
		"deepseek": deepseek,
		"scenario_id": scenario_id,
		"country_id": country_id,
	}
	if not ai_provider.strip_edges().is_empty():
		payload["ai_provider"] = ai_provider.strip_edges()
	if not ai_key.strip_edges().is_empty():
		payload["ai_key"] = ai_key.strip_edges()
	if not player_name.strip_edges().is_empty():
		payload["player_name"] = player_name.strip_edges()
	_send_or_queue(payload)


func start_solo_from_save(save_data: Dictionary, deepseek: bool = false, ai_key: String = "", player_name: String = "", ai_provider: String = "") -> void:
	var payload := {
		"type": "start_solo_from_save",
		"deepseek": deepseek,
		"save_data": save_data,
	}
	if not ai_provider.strip_edges().is_empty():
		payload["ai_provider"] = ai_provider.strip_edges()
	if not ai_key.strip_edges().is_empty():
		payload["ai_key"] = ai_key.strip_edges()
	if not player_name.strip_edges().is_empty():
		payload["player_name"] = player_name.strip_edges()
	_send_or_queue(payload)


func export_save(save_name: String = "") -> void:
	_send_or_queue({
		"type": "export_save",
		"name": save_name,
	})


func configure_remote(host: String, port: int, spawn_local: bool, bind_host: String = "", url: String = "") -> void:
	var new_host := host if not host.strip_edges().is_empty() else DEFAULT_HOST
	var new_port := port if port > 0 else DEFAULT_PORT
	var new_bind := bind_host if not bind_host.strip_edges().is_empty() else new_host
	if (
		new_host != target_host
		or url != _target_url
		or new_port != target_port
		or spawn_local != auto_spawn_server
		or new_bind != spawn_bind_host
		or _peer.get_ready_state() != WebSocketPeer.STATE_CLOSED
		or _connecting
	):
		disconnect_from_server()
	_target_url = url
	target_host = new_host
	target_port = new_port
	auto_spawn_server = spawn_local
	spawn_bind_host = new_bind


func disconnect_from_server() -> void:
	_joining_room = false
	_connecting = false
	_retry_delay = 0.0
	_connect_elapsed = 0.0
	_attempt_elapsed = 0.0
	_pending_messages.clear()
	_pending_solo_request.clear()
	_solo_retry_count = 0
	my_player_id = ""
	_active_room_id = ""
	_reconnect_token = ""
	_was_connected = false
	_heartbeat_timer = 0.0
	if _peer.get_ready_state() != WebSocketPeer.STATE_CLOSED:
		_peer.close()
	_peer = WebSocketPeer.new()
	if _server_pid > 0 and OS.is_process_running(_server_pid):
		OS.kill(_server_pid)
	_server_pid = -1
	_spawned_server = false


func create_room(player_name: String, scenario_id: String = "eastern_front", player_id: String = "") -> void:
	_active_player_name = player_name
	_active_room_id = ""
	_reconnect_token = ""
	var msg := {
		"type": "create_room",
		"player_name": player_name,
		"scenario_id": scenario_id,
	}
	if not player_id.is_empty():
		msg["player_id"] = player_id
	_send_or_queue(msg)


func create_room_from_save(player_name: String, save_data: Dictionary, player_id: String = "") -> void:
	_active_player_name = player_name
	_active_room_id = ""
	_reconnect_token = ""
	var msg := {
		"type": "create_room_from_save",
		"player_name": player_name,
		"save_data": save_data,
	}
	if not player_id.is_empty():
		msg["player_id"] = player_id
	_send_or_queue(msg)


func join_room(room_id: String, player_name: String, player_id: String = "") -> void:
	_active_player_name = player_name
	_active_room_id = ""
	_reconnect_token = ""
	var msg := {
		"type": "join_room",
		"room_id": room_id,
		"player_name": player_name,
	}
	if not player_id.is_empty():
		msg["player_id"] = player_id
	_send_or_queue(msg)


func leave_room() -> void:
	_active_room_id = ""
	_reconnect_token = ""
	_was_connected = false
	_send_or_queue({"type": "leave_room"})


func set_room_scenario(scenario_id: String) -> void:
	_send_or_queue({"type": "set_room_scenario", "scenario_id": scenario_id})


func select_room_country(country_id: String, claim: bool = true) -> void:
	_send_or_queue({
		"type": "select_room_country",
		"country_id": country_id,
		"claim": claim,
	})


func start_room_match() -> void:
	_send_or_queue({"type": "start_room_match"})


func get_state() -> void:
	_send_or_queue({"type": "get_state"})


func is_ws_open() -> bool:
	return _peer.get_ready_state() == WebSocketPeer.STATE_OPEN


func register_hall(player_name: String = "") -> void:
	var payload := {"type": "register_hall"}
	if not player_name.strip_edges().is_empty():
		payload["player_name"] = player_name.strip_edges()
	_send_or_queue(payload)


func get_hall_state(player_name: String = "") -> void:
	var payload := {"type": "get_hall_state"}
	if not player_name.strip_edges().is_empty():
		payload["player_name"] = player_name.strip_edges()
	_send_or_queue(payload)


func get_match_report(match_id: String) -> void:
	_send_or_queue({"type": "get_match_report", "match_id": match_id})


func spectate_match(match_id: String, player_name: String = "") -> void:
	_active_room_id = ""
	_reconnect_token = ""
	_pending_solo_request.clear()
	_solo_retry_count = 0
	var payload := {"type": "spectate_match", "match_id": match_id}
	if not player_name.strip_edges().is_empty():
		payload["player_name"] = player_name.strip_edges()
	_send_or_queue(payload)


func leave_spectate() -> void:
	_send_or_queue({"type": "leave_spectate"})


func combat_open_session(tile_id: String) -> void:
	_send_or_queue({"type": "combat_open_session", "tile_id": tile_id})


func combat_set_stance(country_id: String, tile_id: String, updates: Array) -> void:
	_send_or_queue({
		"type": "combat_set_stance",
		"country_id": country_id,
		"tile_id": tile_id,
		"updates": updates,
	})


func combat_confirm(country_id: String, tile_id: String, confirmed: bool = true) -> void:
	_send_or_queue({
		"type": "combat_confirm",
		"country_id": country_id,
		"tile_id": tile_id,
		"confirmed": confirmed,
	})


func combat_roll_or_advance(tile_id: String, country_id: String = "") -> void:
	var msg := {"type": "combat_roll_or_advance", "tile_id": tile_id}
	if not country_id.is_empty():
		msg["country_id"] = country_id
	_send_or_queue(msg)


func combat_assign_hit(
	country_id: String, tile_id: String, color: String, troop: String, stance: String, actor_country_id: String = "", unit_id: String = ""
) -> void:
	var msg := {
		"type": "combat_assign_hit",
		"country_id": country_id,
		"tile_id": tile_id,
		"color": color,
		"troop": troop,
		"stance": stance,
	}
	if not actor_country_id.is_empty():
		msg["actor_country_id"] = actor_country_id
	if not unit_id.is_empty():
		msg["unit_id"] = unit_id
	_send_or_queue(msg)


func combat_decline_escort(country_id: String, tile_id: String) -> void:
	_send_or_queue({
		"type": "combat_decline_escort",
		"country_id": country_id,
		"tile_id": tile_id,
	})


func combat_assign_bombing_die(
	country_id: String, tile_id: String, target_kind: String, target_key: String, color: String, die_id: String
) -> void:
	_send_or_queue({
		"type": "combat_assign_bombing_die",
		"die_id": die_id,
		"color": color,
		"country_id": country_id,
		"tile_id": tile_id,
		"target_kind": target_kind,
		"target_key": target_key,
	})


func combat_repair_unit(
	country_id: String, tile_id: String, troop: String, stance: String, resource: String
) -> void:
	_send_or_queue({
		"type": "combat_repair_unit",
		"country_id": country_id,
		"tile_id": tile_id,
		"troop": troop,
		"stance": stance,
		"resource": resource,
	})


func combat_retreat_sub(
	country_id: String, tile_id: String, dest_tile_id: String
) -> void:
	_send_or_queue({
		"type": "combat_retreat_sub",
		"country_id": country_id,
		"tile_id": tile_id,
		"dest_tile_id": dest_tile_id,
	})


func combat_finalize(tile_id: String, country_id: String = "", controller: String = "", medals: Array = []) -> void:
	var msg := {"type": "combat_finalize", "tile_id": tile_id, "country_id": country_id}
	if not controller.is_empty():
		msg["controller"] = controller
		msg["medals"] = medals
	_send_or_queue(msg)


func settle_economy(expected_round: int) -> void:
	_send_or_queue({
		"type": "settle_economy",
		"expected_round": expected_round,
	})


func submit_planning(country_id: String, oil_bid: int, orders: Array) -> void:
	_send_or_queue({
		"type": "submit_planning",
		"country_id": country_id,
		"oil_bid": oil_bid,
		"orders": orders,
	})


func cancel_planning(country_id: String) -> void:
	_send_or_queue({
		"type": "cancel_planning",
		"country_id": country_id,
	})


func pick_turn_order_slot(country_id: String, slot_index: int) -> void:
	_send_or_queue({
		"type": "pick_turn_order_slot",
		"country_id": country_id,
		"slot_index": slot_index,
	})


func execute_movement_order(country_id: String, order_index: int, leave_strength: Dictionary = {}, leave_by_tile: Dictionary = {}, version: int = -1, path: Array = []) -> void:
	var msg := {
		"type": "execute_movement_order",
		"country_id": country_id,
		"order_index": order_index,
	}
	if not leave_strength.is_empty():
		msg["leave_strength"] = leave_strength
	if not leave_by_tile.is_empty():
		msg["leave_by_tile"] = leave_by_tile
		msg["version"] = version
	if not path.is_empty():
		msg["path"] = path
		if version >= 0:
			msg["version"] = version
	_send_or_queue(msg)


func choose_neutral_defender(defender: String, version: int) -> void:
	_send_or_queue({"type": "choose_neutral_defender", "defender": defender, "version": version})


func skip_movement_order(country_id: String, order_index: int) -> void:
	_send_or_queue({
		"type": "skip_movement_order",
		"country_id": country_id,
		"order_index": order_index,
	})


func dispatch_carrier_aircraft(country_id: String, fleet_unit_id: String, to_tile_id: String) -> void:
	_send_or_queue({
		"type": "dispatch_carrier_aircraft",
		"country_id": country_id,
		"fleet_unit_id": fleet_unit_id,
		"to_tile_id": to_tile_id,
	})


func finish_carrier_phase(country_id: String = "") -> void:
	_send_or_queue({
		"type": "finish_carrier_phase",
		"country_id": country_id,
	})


func deduct_country_resources(country_id: String, deltas: Dictionary) -> void:
	_send_or_queue({
		"type": "deduct_country_resources",
		"country_id": country_id,
		"deltas": deltas,
	})


func destroy_tile_infrastructure(tile_id: String) -> void:
	_send_or_queue({
		"type": "destroy_tile_infrastructure",
		"tile_id": tile_id,
	})


func destroy_pending_deployment(country_id: String, tile_id: String, troop: String = "") -> void:
	_send_or_queue({
		"type": "destroy_pending_deployment",
		"country_id": country_id,
		"tile_id": tile_id,
		"troop": troop,
	})


func resolve_tile_battle(tile_id: String, surviving_units: Array) -> void:
	_send_or_queue({
		"type": "resolve_tile_battle",
		"tile_id": tile_id,
		"surviving_units": surviving_units,
	})


func finish_combat_phase(country_id: String = "") -> void:
	_send_or_queue({
		"type": "finish_combat_phase",
		"country_id": country_id,
	})


func append_battle_report(report: Dictionary) -> void:
	_send_or_queue({
		"type": "append_battle_report",
		"report": report,
	})


func execute_sea_raid(sea_tile_id: String, assignments: Dictionary = {}) -> void:
	var payload := {"type": "execute_sea_raid", "sea_tile_id": sea_tile_id}
	if not assignments.is_empty():
		payload["assignments"] = assignments
	_send_or_queue(payload)


func undo_air_action(country_id: String, unit_id: String) -> void:
	_send_or_queue({"type": "undo_air_action", "country_id": country_id, "unit_id": unit_id})


func land_air_unit(country_id: String, unit_id: String, to_tile_id: String) -> void:
	_send_or_queue({
		"type": "land_air_unit",
		"country_id": country_id,
		"unit_id": unit_id,
		"to_tile_id": to_tile_id,
	})


func merge_units(country_id: String, source_unit_id: String, target_unit_id: String) -> void:
	_send_or_queue({
		"type": "merge_units",
		"country_id": country_id,
		"source_unit_id": source_unit_id,
		"target_unit_id": target_unit_id,
	})


func split_unit(country_id: String, source_unit_id: String, split_strength: Dictionary) -> void:
	_send_or_queue({
		"type": "split_unit",
		"country_id": country_id,
		"source_unit_id": source_unit_id,
		"split_strength": split_strength,
	})


func finish_refit_phase(country_id: String = "") -> void:
	_send_or_queue({
		"type": "finish_refit_phase",
		"country_id": country_id,
	})


func resolve_morale(country_id: String = "") -> void:
	_send_or_queue({
		"type": "resolve_morale",
		"country_id": country_id,
	})


func spend_medal_reduce_stress(country_id: String, count: int = 1) -> void:
	_send_or_queue({
		"type": "spend_medal_reduce_stress",
		"country_id": country_id,
		"count": count,
	})


func spend_medals_reduce_status(country_id: String) -> void:
	_send_or_queue({
		"type": "spend_medals_reduce_status",
		"country_id": country_id,
	})


func finish_morale_penalties(country_id: String = "") -> void:
	_send_or_queue({
		"type": "finish_morale_penalties",
		"country_id": country_id,
	})


func discard_morale_resources(country_id: String, payment: Dictionary) -> void:
	_send_or_queue({
		"type": "discard_morale_resources",
		"country_id": country_id,
		"payment": payment,
	})


func desert_morale_troop(country_id: String, unit_id: String, troop: String, count: int = 1) -> void:
	_send_or_queue({
		"type": "desert_morale_troop",
		"country_id": country_id,
		"unit_id": unit_id,
		"troop": troop,
		"count": count,
	})


func submit_production(
	country_id: String, units: Dictionary, relief_count: int, relief_payment: Dictionary
) -> void:
	_send_or_queue({
		"type": "submit_production",
		"country_id": country_id,
		"units": units,
		"relief_count": relief_count,
		"relief_payment": relief_payment,
	})


func cancel_production(country_id: String) -> void:
	_send_or_queue({
		"type": "cancel_production",
		"country_id": country_id,
	})


func execute_trade(country_id: String, neutral_tile_id: String, give_resource: String) -> void:
	_send_or_queue({
		"type": "execute_trade",
		"country_id": country_id,
		"neutral_tile_id": neutral_tile_id,
		"give_resource": give_resource,
	})


func vote_surrender(country_id: String, vote_id: String, approve: bool) -> void:
	_send_or_queue({
		"type": "vote_surrender", "country_id": country_id,
		"vote_id": vote_id, "approve": approve,
	})


func break_soviet_japanese_pact(country_id: String) -> void:
	_send_or_queue({
		"type": "break_soviet_japanese_pact",
		"country_id": country_id,
	})


func assign_production_unit(country_id: String, tile_id: String, troop: String, count: int = 1) -> void:
	_send_or_queue({
		"type": "assign_production_unit",
		"country_id": country_id,
		"tile_id": tile_id,
		"troop": troop,
		"count": count,
	})


func unassign_production_unit(country_id: String, tile_id: String, troop: String, count: int = 1) -> void:
	_send_or_queue({
		"type": "unassign_production_unit",
		"country_id": country_id,
		"tile_id": tile_id,
		"troop": troop,
		"count": count,
	})


func discard_production_unit(country_id: String, troop: String, count: int = 1) -> void:
	_send_or_queue({
		"type": "discard_production_unit",
		"country_id": country_id,
		"troop": troop,
		"count": count,
	})


func finish_production_assignment(country_id: String = "") -> void:
	_send_or_queue({
		"type": "finish_production_assignment",
		"country_id": country_id,
	})


func deploy_create_unit(country_id: String, tile_id: String, deploy_strength: Dictionary) -> void:
	_send_or_queue({
		"type": "deploy_create_unit",
		"country_id": country_id,
		"tile_id": tile_id,
		"deploy_strength": deploy_strength,
	})


func deploy_add_to_unit(
	country_id: String, tile_id: String, target_unit_id: String, deploy_strength: Dictionary
) -> void:
	_send_or_queue({
		"type": "deploy_add_to_unit",
		"country_id": country_id,
		"tile_id": tile_id,
		"target_unit_id": target_unit_id,
		"deploy_strength": deploy_strength,
	})


func _can_auto_rejoin() -> bool:
	return not _active_room_id.is_empty() and not my_player_id.is_empty() and not _reconnect_token.is_empty()


func _queue_rejoin_if_needed() -> void:
	if not _can_auto_rejoin():
		return
	if not _pending_messages.is_empty() and str(_pending_messages[0].get("type", "")) == "join_room":
		return
	var rejoin_msg := {
		"type": "join_room",
		"room_id": _active_room_id,
		"player_id": my_player_id,
		"player_name": _active_player_name if not _active_player_name.is_empty() else "玩家",
		"reconnect_token": _reconnect_token,
	}
	_pending_messages.push_front(rejoin_msg)


func _send_or_queue(payload: Dictionary) -> void:
	var msg_type := str(payload.get("type", ""))
	if msg_type in ["start_solo", "start_solo_from_save"]:
		_pending_solo_request = payload.duplicate(true)
		_solo_retry_count = 0
	if _peer.get_ready_state() != WebSocketPeer.STATE_OPEN:
		if msg_type not in ["create_room", "create_room_from_save", "join_room", "leave_room", "spectate_match", "leave_spectate", "start_solo", "start_solo_from_save", "ping", "register_hall", "get_hall_state", "get_match_report"]:
			_queue_rejoin_if_needed()
	_pending_messages.append(payload)
	if _peer.get_ready_state() == WebSocketPeer.STATE_OPEN:
		_flush_pending()
	elif not _connecting:
		_start_connecting()


func _pick_free_local_port() -> int:
	var srv := TCPServer.new()
	if srv.listen(0, "127.0.0.1") == OK:
		var free_port := srv.get_local_port()
		srv.stop()
		if free_port > 0:
			return free_port
	return DEFAULT_PORT + 1 + (randi() % 200)


func _start_connecting() -> void:
	_connecting = true
	_connect_elapsed = 0.0
	_attempt_elapsed = 0.0
	if auto_spawn_server and not _spawned_server:
		_spawn_local_server()
		if not _connecting:
			return
		_retry_delay = INITIAL_SPAWN_DELAY
		return
	_retry_delay = 0.0
	_connect_once()


func _connect_once() -> void:
	_seconds_without_reply = 0.0
	_peer = WebSocketPeer.new()
	_peer.inbound_buffer_size = MAX_MESSAGE_BYTES
	_peer.outbound_buffer_size = MAX_MESSAGE_BYTES
	_attempt_elapsed = 0.0
	var url := _target_url if not _target_url.is_empty() else "ws://%s:%d" % [target_host, target_port]
	var err := _peer.connect_to_url(url)
	if err != OK:
		_schedule_retry()


func _spawn_local_server() -> void:
	_spawned_server = true
	var bind_host := spawn_bind_host
	var bin_args := PackedStringArray(["--host", bind_host, "--port", str(target_port)])

	# 1. Packaged build: prefer standalone bundled warroom-server binary next to the game executable.
	for server_bin: String in _bundled_server_candidates():
		_server_pid = OS.create_process(server_bin, bin_args)
		if _server_pid > 0:
			return

	# 2. Development fallback: run server/warroom_server/__main__.py via local Python.
	var root_dir := ProjectSettings.globalize_path("res://").path_join("..").simplify_path()
	var script_path := root_dir.path_join("server/warroom_server/__main__.py")
	if FileAccess.file_exists(script_path):
		var server_args := [script_path, "--host", bind_host, "--port", str(target_port)]
		for candidate: Array in _python_candidates(root_dir):
			var executable: String = candidate[0]
			var prefix_args: Array = candidate[1]
			var args := PackedStringArray()
			for arg in prefix_args:
				args.append(str(arg))
			for arg in server_args:
				args.append(str(arg))
			_server_pid = OS.create_process(executable, args)
			if _server_pid > 0:
				return

	_connecting = false
	request_failed.emit("启动本地结算服务失败（未找到内置 warroom-server 或 Python 环境）")


func _bundled_server_candidates() -> Array[String]:
	var candidates: Array[String] = []
	var env_bin := OS.get_environment("WARROOM_SERVER_BIN").strip_edges()
	if not env_bin.is_empty() and FileAccess.file_exists(env_bin):
		candidates.append(env_bin)

	var exe_dir := OS.get_executable_path().get_base_dir()
	var bin_name := "warroom-server.exe" if OS.get_name() == "Windows" else "warroom-server"
	var rel_paths := [
		bin_name,
		"server".path_join(bin_name),
		"warroom-server".path_join(bin_name),
	]
	for rel: String in rel_paths:
		var full_path := exe_dir.path_join(rel)
		if FileAccess.file_exists(full_path):
			candidates.append(full_path)
	return candidates


func _python_candidates(root_dir: String) -> Array[Array]:
	var candidates: Array[Array] = []
	var env_python := OS.get_environment("WARROOM_PYTHON").strip_edges()
	if not env_python.is_empty() and FileAccess.file_exists(env_python):
		candidates.append([env_python, []])

	var local_paths := [
		root_dir.path_join("server/.venv/Scripts/python.exe"),
		root_dir.path_join("server/.venv/bin/python"),
		root_dir.path_join(".venv/Scripts/python.exe"),
		root_dir.path_join(".venv/bin/python"),
	]
	var local_app_data := OS.get_environment("LOCALAPPDATA").strip_edges()
	if not local_app_data.is_empty():
		local_paths.append(local_app_data.path_join("Python/bin/python.exe"))

	for path: String in local_paths:
		if FileAccess.file_exists(path):
			candidates.append([path, []])

	if OS.get_name() == "Windows":
		candidates.append(["py", ["-3"]])
	candidates.append(["python3", []])
	candidates.append(["python", []])
	return candidates


func _schedule_retry() -> void:
	if _connect_elapsed >= CONNECT_TIMEOUT:
		_connecting = false
		request_failed.emit("连接 Python 结算服务超时")
		return
	_retry_delay = RETRY_INTERVAL


func _process(delta: float) -> void:
	if _retry_delay > 0.0:
		_connect_elapsed += delta
		_retry_delay = maxf(0.0, _retry_delay - delta)
		if _retry_delay == 0.0 and _connecting:
			_connect_once()
		return

	var ready_state := _peer.get_ready_state()
	if ready_state == WebSocketPeer.STATE_CLOSED and not _connecting:
		if _was_connected and _can_auto_rejoin():
			_was_connected = false
			_heartbeat_timer = 0.0
			_queue_rejoin_if_needed()
			_start_connecting()
		elif _was_connected and not _pending_solo_request.is_empty():
			_retry_pending_solo_request()
		return

	_peer.poll()
	ready_state = _peer.get_ready_state()

	if ready_state == WebSocketPeer.STATE_OPEN:
		_connecting = false
		_was_connected = true
		_flush_pending()
		_seconds_without_reply += delta
		_drain_packets()
		if _seconds_without_reply >= HEARTBEAT_INTERVAL * 3 and _can_auto_rejoin():
			_peer.close()
			_was_connected = false
			_heartbeat_timer = 0.0
			_queue_rejoin_if_needed()
			_start_connecting()
			return
		_heartbeat_timer += delta
		if _heartbeat_timer >= HEARTBEAT_INTERVAL:
			_heartbeat_timer = 0.0
			_peer.send_text('{"type":"ping"}')
	elif ready_state == WebSocketPeer.STATE_CONNECTING:
		_connect_elapsed += delta
		_attempt_elapsed += delta
		if _connect_elapsed >= CONNECT_TIMEOUT:
			_connecting = false
			_peer.close()
			request_failed.emit("连接 Python 结算服务超时")
		elif _attempt_elapsed >= (ATTEMPT_TIMEOUT if auto_spawn_server else REMOTE_ATTEMPT_TIMEOUT):
			_peer.close()
			_schedule_retry()
	elif ready_state == WebSocketPeer.STATE_CLOSED:
		if _connecting:
			_connect_elapsed += delta
			_schedule_retry()
		elif _was_connected and _can_auto_rejoin():
			_was_connected = false
			_heartbeat_timer = 0.0
			_queue_rejoin_if_needed()
			_start_connecting()
		elif _was_connected and not _pending_solo_request.is_empty():
			_retry_pending_solo_request()


func _retry_pending_solo_request() -> void:
	if _solo_retry_count >= MAX_SOLO_RETRIES:
		_was_connected = false
		_pending_solo_request.clear()
		_solo_retry_count = 0
		request_failed.emit("本地结算服务连接中断，请重试")
		return
	_solo_retry_count += 1
	_was_connected = false
	_heartbeat_timer = 0.0
	_pending_messages.push_front(_pending_solo_request.duplicate(true))
	if auto_spawn_server:
		if _server_pid > 0 and not OS.is_process_running(_server_pid):
			_server_pid = -1
		if _server_pid <= 0 or _solo_retry_count >= 2:
			if _server_pid > 0 and OS.is_process_running(_server_pid):
				OS.kill(_server_pid)
			_server_pid = -1
			target_port = _pick_free_local_port()
			_target_url = ""
			_spawned_server = false
	_start_connecting()


func _flush_pending() -> void:
	while not _pending_messages.is_empty():
		var msg: Dictionary = _pending_messages.pop_front()
		if msg.get("type") == "join_room":
			_joining_room = true
		var err := _peer.send_text(JSON.stringify(msg))
		if err != OK:
			request_failed.emit("发送请求 %s 失败：%s" % [msg.get("type", ""), error_string(err)])


func _drain_packets() -> void:
	while _peer.get_available_packet_count() > 0:
		var raw := _peer.get_packet().get_string_from_utf8()
		var parsed: Variant = JSON.parse_string(raw)
		if not (parsed is Dictionary):
			continue
		var msg_type := str(parsed.get("type", ""))
		_seconds_without_reply = 0.0
		if msg_type == "pong":
			continue
		if msg_type == "state_snapshot" and parsed.get("state") is Dictionary:
			_pending_solo_request.clear()
			_solo_retry_count = 0
			if _joining_room:
				parsed["state"]["choose_country_on_join"] = true
				_joining_room = false
			if parsed.has("my_player_id"):
				my_player_id = str(parsed.get("my_player_id", ""))
			if parsed.has("room_id"):
				_active_room_id = str(parsed.get("room_id", _active_room_id))
			if parsed.has("reconnect_token"):
				_reconnect_token = str(parsed.get("reconnect_token", _reconnect_token))
			if parsed.has("is_room_host"):
				is_room_host = bool(parsed.get("is_room_host", true))
			state_received.emit(parsed["state"])
		elif msg_type == "combat_session_update":
			var tid_u := str(parsed.get("tile_id", ""))
			var sess_u: Variant = parsed.get("session", null)
			var ver_u := int(parsed.get("version", 0))
			if not tid_u.is_empty() and sess_u is Dictionary:
				combat_session_updated.emit(tid_u, sess_u, ver_u)
		elif msg_type == "production_assignment_update":
			production_assignment_updated.emit(parsed)
		elif msg_type == "units_update":
			units_updated.emit(parsed)
		elif msg_type == "lobby_state" and parsed.get("lobby") is Dictionary:
			_joining_room = false
			my_player_id = str(parsed["lobby"].get("my_player_id", my_player_id))
			_active_room_id = str(parsed["lobby"].get("room_id", _active_room_id))
			_reconnect_token = str(parsed["lobby"].get("reconnect_token", _reconnect_token))
			is_room_host = (my_player_id == str(parsed["lobby"].get("host_player_id", "")))
			lobby_received.emit(parsed["lobby"])
		elif msg_type == "hall_state":
			hall_received.emit(parsed)
		elif msg_type == "match_report" and parsed.get("report") is Dictionary:
			match_report_received.emit(parsed["report"])
		elif msg_type == "movement_pin_choice":
			movement_pin_choice.emit(parsed)
		elif msg_type == "movement_route_choice":
			movement_route_choice.emit(parsed)
		elif msg_type == "save_exported" and parsed.get("save_data") is Dictionary:
			save_exported.emit(parsed["save_data"])
		elif msg_type == "left_room":
			_active_room_id = ""
			_reconnect_token = ""
			_was_connected = false
			left_room.emit()
		elif msg_type == "spectate_ended":
			_pending_solo_request.clear()
			_solo_retry_count = 0
			spectate_ended.emit(str(parsed.get("message", "观战已结束")))
		elif msg_type == "error":
			_joining_room = false
			_pending_solo_request.clear()
			_solo_retry_count = 0
			request_failed.emit(str(parsed.get("message", "结算请求失败")))


func _exit_tree() -> void:
	if _peer.get_ready_state() == WebSocketPeer.STATE_OPEN:
		_peer.close()
	if _server_pid > 0 and OS.is_process_running(_server_pid):
		OS.kill(_server_pid)
