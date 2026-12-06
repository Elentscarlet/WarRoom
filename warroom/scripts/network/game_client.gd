extends Node

## WebSocket client for communicating with the local/host Python Warroom server.

signal state_received(state: Dictionary)
signal request_failed(message: String)

const DEFAULT_HOST := "127.0.0.1"
const DEFAULT_PORT := 8765
const INITIAL_SPAWN_DELAY := 0.35
const RETRY_INTERVAL := 0.2
const ATTEMPT_TIMEOUT := 1.0
const CONNECT_TIMEOUT := 8.0

var _peer := WebSocketPeer.new()
var _pending_messages: Array[Dictionary] = []
var _connecting := false
var _spawned_server := false
var _server_pid := -1
var _connect_elapsed := 0.0
var _attempt_elapsed := 0.0
var _retry_delay := 0.0


func start_solo_match(country_id: String, scenario_id: String = "eastern_front") -> void:
	_send_or_queue({
		"type": "start_solo",
		"scenario_id": scenario_id,
		"country_id": country_id,
	})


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


func _send_or_queue(payload: Dictionary) -> void:
	_pending_messages.append(payload)
	if _peer.get_ready_state() == WebSocketPeer.STATE_OPEN:
		_flush_pending()
	elif not _connecting:
		_start_connecting()


func _start_connecting() -> void:
	_connecting = true
	_connect_elapsed = 0.0
	_attempt_elapsed = 0.0
	if not _spawned_server:
		_spawn_local_server()
		if not _connecting:
			return
		_retry_delay = INITIAL_SPAWN_DELAY
		return
	_retry_delay = 0.0
	_connect_once()


func _connect_once() -> void:
	_peer = WebSocketPeer.new()
	_attempt_elapsed = 0.0
	var url := "ws://%s:%d" % [DEFAULT_HOST, DEFAULT_PORT]
	var err := _peer.connect_to_url(url)
	if err != OK:
		_schedule_retry()


func _spawn_local_server() -> void:
	_spawned_server = true
	var root_dir := ProjectSettings.globalize_path("res://").path_join("..").simplify_path()
	var script_path := root_dir.path_join("server/warroom_server/__main__.py")
	_server_pid = OS.create_process(
		"python", [script_path, "--host", DEFAULT_HOST, "--port", str(DEFAULT_PORT)]
	)
	if _server_pid <= 0:
		_connecting = false
		request_failed.emit("启动本地 Python 结算服务失败")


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
		return

	_peer.poll()
	ready_state = _peer.get_ready_state()

	if ready_state == WebSocketPeer.STATE_OPEN:
		_connecting = false
		_flush_pending()
		_drain_packets()
	elif ready_state == WebSocketPeer.STATE_CONNECTING:
		_connect_elapsed += delta
		_attempt_elapsed += delta
		if _connect_elapsed >= CONNECT_TIMEOUT:
			_connecting = false
			_peer.close()
			request_failed.emit("连接 Python 结算服务超时")
		elif _attempt_elapsed >= ATTEMPT_TIMEOUT:
			_peer.close()
			_schedule_retry()
	elif ready_state == WebSocketPeer.STATE_CLOSED and _connecting:
		_connect_elapsed += delta
		_schedule_retry()


func _flush_pending() -> void:
	while not _pending_messages.is_empty():
		var msg: Dictionary = _pending_messages.pop_front()
		_peer.send_text(JSON.stringify(msg))


func _drain_packets() -> void:
	while _peer.get_available_packet_count() > 0:
		var raw := _peer.get_packet().get_string_from_utf8()
		var parsed: Variant = JSON.parse_string(raw)
		if not (parsed is Dictionary):
			continue
		var msg_type := str(parsed.get("type", ""))
		if msg_type == "state_snapshot" and parsed.get("state") is Dictionary:
			state_received.emit(parsed["state"])
		elif msg_type == "error":
			request_failed.emit(str(parsed.get("message", "结算请求失败")))


func _exit_tree() -> void:
	if _peer.get_ready_state() == WebSocketPeer.STATE_OPEN:
		_peer.close()
	if _server_pid > 0 and OS.is_process_running(_server_pid):
		OS.kill(_server_pid)
