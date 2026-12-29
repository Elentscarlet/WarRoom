extends Node2D

## Horizontally wrapping world board in equirectangular coordinates.

signal tile_selected(info: Dictionary)
signal tile_hovered(info: Dictionary)
signal country_selected(country_id: String)
signal match_state_updated(state: Dictionary)
signal combat_session_updated(tile_id: String, session: Dictionary)
signal production_assignment_updated
signal units_updated()
signal match_error(message: String)
signal unit_selected(unit: Dictionary)
signal planning_orders_changed(orders: Array)
signal planning_confirmed(oil_bid: int, orders: Array)
signal conflict_tile_selected(tile_id: String)
signal edit_state_changed(enabled: bool, undo_count: int, dirty: bool, selected_tile: Dictionary)
signal unit_split_requested(unit: Dictionary)
signal refit_selection_changed(units: Array)
signal save_exported(save_data: Dictionary)
signal pin_leave_choice_requested(order_index: int, pin_info: Dictionary)
signal route_choice_requested(order_index: int, route_info: Dictionary)

const MAX_PLANNING_ORDERS := 9
const USER_PREFS := preload("res://scripts/user_prefs.gd")

var selected_country_id := "":
	set(value):
		if selected_country_id == value:
			return
		selected_country_id = value
		var had_single := not _selected_unit.is_empty()
		_selected_unit = {}
		if not _refit_selected_units.is_empty():
			clear_refit_selection()
		if had_single:
			_screen_labels.queue_redraw()
			unit_selected.emit(_selected_unit)

var is_solo_mode := true
var solo_ai := false
var is_spectating := false
var _session_ai_key: String = ""
var is_multiplayer_match := false
var is_loading_solo_save := false
var _loaded_drafts: Dictionary = {}
var is_room_host := true
var my_player_id := ""
var owned_country_ids: Array[String] = []
var available_countries: Array = []
var mobilized_infantry: Dictionary = {}
var casualty_totals: Dictionary = {}
var _requested_country := ""
var combat_sessions: Dictionary = {}
var game_winner := ""
var game_over_reason := ""
var final_report: Dictionary = {}
var surrender_votes: Dictionary = {}
var current_round := 1
var current_phase := ""
var pact_active := false
var restricted_army_tiles: Dictionary = {}
var neutral_choice: Dictionary = {}
var match_version := 0
var player_count := 2
var turn_order: Array = []
var pending_turn_order_country := ""
var active_movement_country := ""
var planning_bids: Dictionary = {}
var server_planning_orders: Dictionary = {}
var movement_order_states: Dictionary = {}
var completed_movement_countries: Array = []
var movement_log: Array = []
var movement_pin_info: Dictionary = {}
var carrier_pending_fleets: Array = []
var air_actions: Array = []
var refit_pending_air: Array = []
var round_casualties: Dictionary = {}
var phase_confirmations: Array = []
var battle_reports: Array = []
var production_assigning := false
var production_pool: Dictionary = {}
var pending_deployments: Dictionary = {}
var deployment_excess: Dictionary = {}
var selected_production_troop := ""
var morale_resolving_penalties := false
var morale_status_reduced_countries: Array = []
var pending_resource_discard: Dictionary = {}
var pending_desertions: Dictionary = {}
var pending_sea_raids: Array = []
var completed_sea_raids: Array = []
var available_trades: Dictionary = {}
var neutral_trade_enabled := false
var round_traded_countries: Array = []

const DATA_PATH := "res://data/board_tiles.json"
const RAILWAYS_PATH := "res://data/railways.json"
const STRAITS_PATH := "res://data/straits.json"
const PORTS_PATH := "res://data/ports.json"
const CONVOYS_PATH := "res://data/convoys.json"
const NEUTRALS_PATH := "res://data/neutrals.json"
const UNITS_PATH := "res://data/units.json"
const SCENARIO_PATH := "res://data/eastern_front.json"
const SCENARIO_PATHS := {
	"eastern_front": "res://data/eastern_front.json",
	"war_in_europe": "res://data/war_in_europe.json",
	"war_in_the_pacific": "res://data/war_in_the_pacific.json",
	"global_war": "res://data/global_war.json",
}
const COMMON_PATH := "res://data/common.json"
const OVERLAY_LAYER := preload("res://scripts/flat_map_overlay.gd")
const ISLAND_MARKER := preload("res://scripts/island_marker.gd")
const GAME_CLIENT := preload("res://scripts/network/game_client.gd")

# Logical map size in pixels; the basemap is 2:1, so W = 2 * H.
const MAP_WIDTH := 8192.0
const MAP_HEIGHT := 4096.0
const TERRAIN_SOUTH_OFFSET_DEGREES := 0.35

const ZOOM_STEP := 1.2
const MAX_ZOOM := 6.0
const DRAG_THRESHOLD := 5.0

const LABEL_BASE_PIXELS := 18.0
const LABEL_OUTLINE_PIXELS := 3.0
const TILE_ID_FRAME := preload("res://assets/resources/frame.png")
const CONFLICT_FRONT_ICON := preload("res://assets/resources/conflict_front.png")
const CONFLICT_BACK_ICON := preload("res://assets/resources/conflict_back.png")
const TILE_STAT_ICONS := [
	preload("res://assets/resources/sv.png"),
	preload("res://assets/resources/oil.png"),
	preload("res://assets/resources/iron.png"),
	preload("res://assets/resources/osr.png"),
]
const RESOURCE_ICON_MAP := {
	"oil": TILE_STAT_ICONS[1],
	"iron": TILE_STAT_ICONS[2],
	"osr": TILE_STAT_ICONS[3],
}
const BORDER_PIXELS := 1.6
const BORDER_PIXELS_ACTIVE := 2.6

# Some rings in board_tiles.json are self-intersecting; those cannot be
# triangulated directly, so they are pre-split into grid cells at load time.
const FILL_CELL_SIZE := MAP_WIDTH / 60.0

const FLASH_DURATION := 0.62

const HIT_ORDER := {
	"island": 0,
	"land": 1,
	"impassable": 2,
	"sea": 3,
}

const RENDER_ORDER := {
	"sea": 1,
	"land": 2,
	"impassable": 2,
	"island": 3,
}

const FACTION_PALETTES := {
	"USA": {
		"fill": Color(0.20, 0.44, 0.74, 0.18),
		"border": Color(0.46, 0.74, 0.98, 0.88),
	},
	"UK": {
		"fill": Color(0.68, 0.56, 0.34, 0.16),
		"border": Color(0.92, 0.78, 0.50, 0.85),
	},
	"Germany": {
		"fill": Color(0.48, 0.52, 0.56, 0.18),
		"border": Color(0.78, 0.83, 0.87, 0.85),
	},
	"Italy": {
		"fill": Color(0.42, 0.54, 0.22, 0.18),
		"border": Color(0.72, 0.86, 0.40, 0.88),
	},
	"USSR": {
		"fill": Color(0.62, 0.30, 0.28, 0.17),
		"border": Color(0.92, 0.52, 0.48, 0.85),
	},
	"Japan": {
		"fill": Color(0.74, 0.39, 0.24, 0.17),
		"border": Color(0.96, 0.62, 0.42, 0.88),
	},
	"China": {
		"fill": Color(0.72, 0.56, 0.23, 0.17),
		"border": Color(0.96, 0.80, 0.42, 0.88),
	},
	"Neutral": {
		"fill": Color(0.64, 0.64, 0.62, 0.15),
		"border": Color(0.80, 0.80, 0.78, 0.78),
	},
	"ProAlliedNeutral": {
		"fill": Color(0.32, 0.72, 0.52, 0.18),
		"border": Color(0.56, 0.92, 0.72, 0.86),
	},
	"Impassable": {
		"fill": Color(0.80, 0.78, 0.72, 0.14),
		"border": Color(0.88, 0.86, 0.80, 0.58),
	},
	"Sea": {
		"fill": Color(0.24, 0.68, 0.68, 0.06),
		"border": Color(0.48, 0.88, 0.86, 0.56),
	},
}

const TILE_ID_FACTION_COLORS := {
	"USA": Color("26528af0"),
	"UK": Color("8d6e35f0"),
	"Germany": Color("3b443ef0"),
	"Italy": Color("4a6128f0"),
	"USSR": Color("8f2d2af0"),
	"Japan": Color("963b22f0"),
	"China": Color("997324f0"),
	"Neutral": Color("5c5c5af0"),
	"ProAlliedNeutral": Color("2f7352f0"),
}

const INACTIVE_PALETTE := {
	"fill": Color(0.36, 0.36, 0.36, 0.80),
	"border": Color(0.67, 0.67, 0.67, 0.58),
}
const INACTIVE_LABEL_COLOR := Color("b0b0b0")
const UNIT_SYMBOLS := preload("res://scripts/unit_symbols.gd")
const COMPACT_UNIT_MAX_ZOOM := 0.8
const STACK_UNIT_MIN_ZOOM := 2.0
const UNIT_CARD_GAP := 6.0
const UNIT_STACK_GAP := 10.0

const FLASH_COLOR := Color(1.0, 0.90, 0.55)
const EDIT_EDGE_COLOR := Color(0.32, 0.92, 1.0, 0.92)
const EDIT_SELECTED_FILL := Color(0.18, 0.84, 1.0, 0.34)
const EDIT_SELECTED_BORDER := Color(0.32, 0.92, 1.0, 1.0)
const EDIT_NEIGHBOR_FILL := Color(1.0, 0.74, 0.20, 0.24)
const EDIT_NEIGHBOR_BORDER := Color(1.0, 0.78, 0.26, 0.92)
const EDIT_NEIGHBOR_EDGE_COLOR := Color(1.0, 0.78, 0.26, 0.78)
const EDIT_VERTEX_COLOR := Color(1.0, 1.0, 1.0, 0.95)
const EDIT_VERTEX_BORDER := Color(0.06, 0.14, 0.20, 0.95)
const EDIT_VERTEX_ACTIVE := Color(1.0, 0.68, 0.22, 1.0)
const EDIT_MIDPOINT_COLOR := Color(0.45, 0.96, 0.88, 0.78)
const EDIT_SNAP_COLOR := Color(0.38, 1.0, 0.52, 0.95)
const EDIT_BOX_FILL := Color(1.0, 0.35, 0.32, 0.16)
const EDIT_BOX_BORDER := Color(1.0, 0.42, 0.38, 0.92)
const EDIT_VERTEX_DELETE := Color(1.0, 0.32, 0.32, 1.0)
const EDIT_HANDLE_HIT_PX := 10.0
const EDIT_MIDPOINT_HIT_PX := 8.0
const EDIT_SNAP_VERTEX_PX := 12.0
const EDIT_SNAP_EDGE_PX := 10.0
const EDIT_SHARED_TOLERANCE_PX := 0.5
const MIN_SEA_RING_AREA_PX2 := 5.0

const SEA_LABEL_COLOR := Color(0.78, 0.96, 0.95, 0.92)
const IMPASSABLE_LABEL_COLOR := Color(0.86, 0.84, 0.78, 0.82)
const LAND_LABEL_COLOR := Color(0.96, 0.99, 0.96, 1.0)
const LABEL_OUTLINE_COLOR := Color(0.02, 0.07, 0.10, 0.92)

@onready var _camera: Camera2D = $Camera2D

# Switchable basemaps. "linear" is plain equirectangular; "miller" re-projects
# the texture (MapChart exports) back onto equirectangular latitudes.
const BASEMAP_VARIANTS := [
	{
		"name": "地形图",
		"path": "res://assets/world_terrain.jpg",
		"projection": "linear",
		"lat_top": 90.0,
		"lat_bottom": -90.0,
		"south_offset": TERRAIN_SOUTH_OFFSET_DEGREES,
		"labels": true,
	},
	{
		"name": "省界图",
		"path": "res://assets/world_provinces.svg",
		"projection": "linear",
		"lat_top": 90.0,
		"lat_bottom": -90.0,
		"south_offset": TERRAIN_SOUTH_OFFSET_DEGREES,
		"labels": true,
	},
]

const EDIT_BASEMAP_VARIANT := {
	"name": "省界底图",
	"path": "res://assets/world_provinces.svg",
	"projection": "linear",
	"lat_top": 90.0,
	"lat_bottom": -90.0,
	"south_offset": TERRAIN_SOUTH_OFFSET_DEGREES,
	"labels": false,
}

signal basemap_changed(name: String, labels_visible: bool)

@export_range(0, 1, 1) var start_basemap := 0
@export_range(8, 256, 1) var basemap_strips := 64

var _basemap_index := 0
var _basemap_projection := "linear"
var _basemap_lat_top := 90.0
var _basemap_lat_bottom := -90.0
var _basemap_south_offset := TERRAIN_SOUTH_OFFSET_DEGREES

var _texture: Texture2D
var _tiles: Array[Dictionary] = []
var _tiles_by_id: Dictionary = {}
var _hit_order: Array[Dictionary] = []
var _render_order: Array[Dictionary] = []
var _overlay := OVERLAY_LAYER.new()
var _railways := Node2D.new()
var _annotations := Node2D.new()
var _screen_labels := Node2D.new()
var _conflict_glows := Node2D.new()
var _stat_number_font := FontVariation.new()
var _unit_display_mode := "auto"
var _units_by_tile: Dictionary = {}
var _country_stockpiles: Dictionary = {}
var country_player_names: Dictionary = {}
var _country_incomes: Dictionary = {}
var _country_morale: Dictionary = {}
var _country_command_tokens: Dictionary = {}
var _game_client := GAME_CLIENT.new()

var _labels_visible := true

var _hovered_id := ""
var _selected_id := ""
var _flash_times: Dictionary = {}
var _selected_unit: Dictionary = {}
var _railway_edges: Array[Array] = []
var _strait_edges: Array[Dictionary] = []
var _ports_by_land: Dictionary = {}
var _port_coast_points: Array[Dictionary] = []
var _disabled_ports: Dictionary = {}
var _disabled_railways: Dictionary = {}
var _bombed_tiles: Dictionary = {}
var _convoys_by_sea: Dictionary = {}
var _neutrals_by_tile: Dictionary = {}
var _hovered_stacked_unit: Dictionary = {}
var _hovered_compact_key := ""
var _unit_selection_phase := 0.0
var _drawn_unit_cards: Array[Dictionary] = []
var _drawn_compact_badges: Array[Dictionary] = []
var _drawn_conflict_tokens: Array[Dictionary] = []
var _confirmed_conflict_tiles: Dictionary = {}
var _refit_selected_units: Array[Dictionary] = []
var _refit_box_active := false
var _refit_box_start := Vector2.ZERO
var _refit_box_end := Vector2.ZERO
var _planning_orders_by_country: Dictionary = {}
var _planning_confirmed_by_country: Dictionary = {}

var _press_position := Vector2.ZERO
var _press_button: MouseButton = MOUSE_BUTTON_NONE
var _pressing := false
var _dragging := false

var _edit_mode := false
var _pre_edit_basemap_index := 0
var _pre_edit_labels_visible := true
var _edit_link_neighbors := true
var _edit_snap_enabled := true
var _edit_box_mode := false
var _edit_dirty := false
var _edit_modified_ids: Dictionary = {}
var _edit_neighbor_ids: Dictionary = {}
var _edit_undo_stack: Array[Dictionary] = []
var _edit_drag_active := false
var _edit_drag_targets: Array[Dictionary] = []
var _edit_hover_handle: Dictionary = {}
var _edit_snap_point := Vector2.INF
var _edit_box_active := false
var _edit_box_start := Vector2.ZERO
var _edit_box_end := Vector2.ZERO


func _should_enter_multiplayer(tree: SceneTree) -> bool:
	if tree == null:
		return false
	var launch_mode: String = str(tree.get_meta("match_launch_mode", ""))
	if launch_mode == "multiplayer":
		return tree.has_meta("multiplayer_client")
	if launch_mode == "solo":
		return false
	return tree.has_meta("multiplayer_client") and tree.has_meta("multiplayer_initial_state")


func _enter_tree() -> void:
	# Initialize multiplayer / solo-save flags before child HUD._ready() runs.
	var tree := get_tree()
	if _should_enter_multiplayer(tree):
		var shared_client: Variant = tree.get_meta("multiplayer_client")
		if shared_client is Node and is_instance_valid(shared_client):
			if _game_client != shared_client and _game_client.get_parent() == null:
				_game_client.free()
			_game_client = shared_client
			is_solo_mode = false
			is_multiplayer_match = true
			my_player_id = str(tree.get_meta("multiplayer_player_id", ""))
			if my_player_id.is_empty() and "my_player_id" in _game_client:
				my_player_id = str(_game_client.my_player_id)
			if "is_room_host" in _game_client:
				is_room_host = bool(_game_client.is_room_host)
			return
	is_solo_mode = true
	is_multiplayer_match = false
	is_spectating = false
	is_room_host = true
	my_player_id = ""
	owned_country_ids.clear()
	if tree != null and tree.has_meta("solo_save_data"):
		is_loading_solo_save = true


func _ready() -> void:
	RenderingServer.set_default_clear_color(Color("0b1622"))
	texture_filter = CanvasItem.TEXTURE_FILTER_LINEAR_WITH_MIPMAPS

	_overlay.z_index = 1
	add_child(_overlay)
	_railways.z_index = 2
	_railways.draw.connect(_draw_railways)
	add_child(_railways)
	_annotations.z_index = 3
	_annotations.draw.connect(_draw_annotations)
	add_child(_annotations)
	var label_layer := CanvasLayer.new()
	label_layer.layer = 1
	add_child(label_layer)
	var glow_material := ShaderMaterial.new()
	glow_material.shader = preload("res://shaders/conflict_glow.gdshader")
	_conflict_glows.material = glow_material
	label_layer.add_child(_conflict_glows)
	label_layer.add_child(_screen_labels)
	_screen_labels.texture_filter = CanvasItem.TEXTURE_FILTER_LINEAR_WITH_MIPMAPS
	_stat_number_font.base_font = ThemeDB.fallback_font
	_stat_number_font.variation_embolden = 0.9
	_screen_labels.draw.connect(_draw_screen_labels)
	_load_tiles(_load_enabled_tile_ids())
	_load_railways()
	_load_straits()
	_load_ports()
	_load_convoys()
	_load_neutrals()
	for tile in _render_order:
		var palette := _tile_palette(tile)
		_overlay.add_tile(tile["id"], tile["fills"], tile["outlines"], palette["fill"], palette["border"])
		tile.erase("fills")
		tile.erase("outlines")
	apply_basemap(start_basemap)
	get_viewport().size_changed.connect(_on_viewport_resized)
	var tree := get_tree()
	if _should_enter_multiplayer(tree):
		var shared_client: Variant = tree.get_meta("multiplayer_client")
		if shared_client is Node and is_instance_valid(shared_client):
			_game_client = shared_client
			is_solo_mode = false
			is_multiplayer_match = true
			my_player_id = str(tree.get_meta("multiplayer_player_id", ""))
			if my_player_id.is_empty() and "my_player_id" in _game_client:
				my_player_id = str(_game_client.my_player_id)
	if tree != null and tree.has_meta("match_launch_mode"):
		tree.remove_meta("match_launch_mode")
	_game_client.state_received.connect(_on_match_state_received)
	if _game_client.has_signal("combat_session_updated"):
		_game_client.combat_session_updated.connect(_on_combat_session_updated)
	if _game_client.has_signal("production_assignment_updated"):
		_game_client.production_assignment_updated.connect(_on_production_assignment_updated)
	if _game_client.has_signal("units_updated"):
		_game_client.units_updated.connect(_on_units_updated)
	_game_client.movement_pin_choice.connect(_on_movement_pin_choice)
	if _game_client.has_signal("movement_route_choice"):
		_game_client.movement_route_choice.connect(_on_movement_route_choice)
	_game_client.request_failed.connect(_on_match_request_failed)
	if _game_client.has_signal("spectate_ended"):
		_game_client.spectate_ended.connect(_on_match_request_failed)
	if _game_client.has_signal("save_exported"):
		_game_client.save_exported.connect(_on_save_exported)
	if _game_client.get_parent() == null:
		add_child(_game_client)
	if is_solo_mode and tree != null and tree.has_meta("solo_server_target"):
		var target: Variant = tree.get_meta("solo_server_target")
		if target is Dictionary and not bool(target.get("is_local", true)):
			_game_client.configure_remote(
				str(target.get("host", "127.0.0.1")),
				int(target.get("port", 8765)),
				false,
				"",
				str(target.get("url", "")),
			)
	if tree != null and tree.has_meta("solo_save_data"):
		var save_payload: Variant = tree.get_meta("solo_save_data")
		tree.remove_meta("solo_save_data")
		if save_payload is Dictionary:
			if save_payload.get("local_drafts") is Dictionary:
				_loaded_drafts = save_payload["local_drafts"]
				save_payload.erase("local_drafts")
			if save_payload.get("deepseek", false) and save_payload.get("solo_ai", false):
				var ai_cid: String = str(save_payload.get("ai_country_id", "GER" if str(save_payload.get("selected_country_id", "GER")) == "SOV" else "SOV"))
				var ai_name: String = "德国" if ai_cid == "GER" else "苏联"
				var saved_prov: String = str(save_payload.get("ai_provider", "deepseek"))
				var prov_label: String = "Gemini" if saved_prov == "gemini_cli" else "DeepSeek"
				var dialog := ConfirmationDialog.new()
				dialog.title = "恢复%s AI" % ai_name
				dialog.ok_button_text = "继续使用 %s" % prov_label
				dialog.cancel_button_text = "改用强化学习 AI"
				var box := VBoxContainer.new()
				box.add_theme_constant_override("separation", 8)
				var info_lbl := Label.new()
				info_lbl.text = "继续使用 %s 将发送%s视角的战况、地图及规则。" % [prov_label, ai_name]
				info_lbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
				info_lbl.custom_minimum_size.x = 380
				box.add_child(info_lbl)
				var key_input := LineEdit.new()
				key_input.placeholder_text = "若服务端启用了 AI 密钥，请在此输入（未启用可留空）"
				key_input.text = _session_ai_key if not _session_ai_key.is_empty() else USER_PREFS.get_ai_key()
				box.add_child(key_input)
				var remember_check := CheckBox.new()
				remember_check.text = "记住密钥（下次自动填充）"
				remember_check.button_pressed = USER_PREFS.is_remember_ai_key()
				box.add_child(remember_check)
				dialog.add_child(box)
				add_child(dialog)
				dialog.confirmed.connect(func():
					var entered: String = key_input.text.strip_edges()
					if not entered.is_empty():
						_session_ai_key = entered
					USER_PREFS.set_ai_key(entered, remember_check.button_pressed)
					_game_client.start_solo_from_save(save_payload, true, entered, get_solo_player_name(), saved_prov)
				)
				dialog.canceled.connect(func(): _game_client.start_solo_from_save(save_payload, false, "", get_solo_player_name(), "rl"))
				dialog.visibility_changed.connect(func():
					if not dialog.visible:
						dialog.queue_free()
				)
				dialog.popup_centered()
			else:
				_game_client.start_solo_from_save(save_payload, false, "", get_solo_player_name())
	if tree != null and tree.has_meta("multiplayer_initial_state"):
		var init_st: Variant = tree.get_meta("multiplayer_initial_state")
		tree.remove_meta("multiplayer_initial_state")
		if init_st is Dictionary:
			_on_match_state_received(init_st)
			if not owned_country_ids.is_empty():
				selected_country_id = owned_country_ids[0]
				var sc_now: String = get_selected_scenario_id()
				var focus_tid: String = str(COUNTRY_FOCUS_TILES.get(selected_country_id, ""))
				if sc_now == "war_in_the_pacific":
					if selected_country_id == "USA":
						focus_tid = "U3"
					elif selected_country_id == "UK":
						focus_tid = "B18"
				if not focus_tid.is_empty():
					_focus_camera_on_tile(focus_tid)
				country_selected.emit(selected_country_id)
			elif is_spectating:
				var raw_c: Variant = init_st.get("countries", {})
				if raw_c is Dictionary and not raw_c.is_empty():
					var first_cid: String = str(raw_c.keys()[0])
					var focus_tid: String = str(COUNTRY_FOCUS_TILES.get(first_cid, ""))
					if not focus_tid.is_empty():
						_focus_camera_on_tile(focus_tid)


## Switches the basemap between the terrain relief and the MapChart drawing.
func apply_basemap(index: int, reset_camera: bool = true) -> void:
	_basemap_index = clampi(index, 0, BASEMAP_VARIANTS.size() - 1)
	_apply_basemap_variant(BASEMAP_VARIANTS[_basemap_index], reset_camera)


func _apply_basemap_variant(variant: Dictionary, reset_camera: bool) -> void:
	var path := str(variant["path"])
	var texture := load(path)
	if texture == null:
		push_error("Missing basemap texture: %s" % path)
		return

	_texture = texture
	_basemap_projection = str(variant["projection"])
	_basemap_lat_top = float(variant["lat_top"])
	_basemap_lat_bottom = float(variant["lat_bottom"])
	_basemap_south_offset = float(variant.get("south_offset", 0.0))
	_labels_visible = bool(variant["labels"])

	if reset_camera:
		_reset_view()
	else:
		_refresh_camera_view()
	basemap_changed.emit(str(variant["name"]), _labels_visible)


func cycle_basemap() -> void:
	apply_basemap((_basemap_index + 1) % BASEMAP_VARIANTS.size(), false)


func get_basemap_name() -> String:
	return str(BASEMAP_VARIANTS[_basemap_index]["name"])


var _battle_overlay_active: bool = false


func set_battle_overlay_active(active: bool) -> void:
	if _battle_overlay_active == active:
		return
	_battle_overlay_active = active
	if not active and _screen_labels != null:
		_screen_labels.queue_redraw()


func _process(delta: float) -> void:
	if _battle_overlay_active:
		return
	if not _flash_times.is_empty():
		for id in _flash_times.keys():
			var elapsed: float = float(_flash_times[id]) + delta
			if elapsed >= FLASH_DURATION:
				_flash_times.erase(id)
			else:
				_flash_times[id] = elapsed
			_refresh_tile_style(id)

	if not _selected_unit.is_empty():
		_unit_selection_phase = fposmod(_unit_selection_phase + delta * 28.0, 12.0)
		_screen_labels.queue_redraw()

	if not _dragging:
		_update_hover()


# ---------------------------------------------------------------------------
# Coordinates
# ---------------------------------------------------------------------------

static func lonlat_to_map(lon: float, lat: float) -> Vector2:
	return Vector2(
		(lon + 180.0) / 360.0 * MAP_WIDTH,
		(90.0 - lat) / 180.0 * MAP_HEIGHT
	)


func map_to_lonlat(point: Vector2) -> Vector2:
	var lat := 90.0 - point.y / MAP_HEIGHT * 180.0
	if lat < -90.0 or lat > 90.0:
		return Vector2.INF
	var lon := wrapf(point.x / MAP_WIDTH * 360.0 - 180.0, -180.0, 180.0)
	return Vector2(lon, lat)


## Mouse position on the map in degrees, or Vector2.INF when the pointer is
## outside the map vertically / outside the window.
func get_coordinate_under_mouse() -> Vector2:
	var mouse := get_viewport().get_mouse_position()
	if not get_viewport_rect().has_point(mouse):
		return Vector2.INF
	var world := _screen_to_world(mouse)
	return map_to_lonlat(to_local(world))


# ---------------------------------------------------------------------------
# Public API used by the HUD
# ---------------------------------------------------------------------------

func get_tile(id: String) -> Dictionary:
	return _tiles_by_id.get(id, {})


func get_selected_tile() -> Dictionary:
	return get_tile(_selected_id)


func get_country_stockpile(country_id: String) -> Dictionary:
	return _country_stockpiles.get(country_id, {})


func get_country_income(country_id: String) -> Dictionary:
	return _country_incomes.get(country_id, {})


func get_country_morale(country_id: String) -> Dictionary:
	return _country_morale.get(country_id, {"status": "start", "stress": 0, "pressure_limit": 6, "medals": 0, "max_planning_orders": 9})


func get_command_tokens(country_id: String) -> Dictionary:
	var raw: Variant = _country_command_tokens.get(country_id, {})
	return raw if raw is Dictionary else {}


func get_max_planning_orders() -> int:
	return int(get_country_morale(selected_country_id).get("max_planning_orders", MAX_PLANNING_ORDERS))


func get_all_country_morales() -> Dictionary:
	return _country_morale.duplicate(true)


func get_all_country_stockpiles() -> Dictionary:
	return _country_stockpiles.duplicate(true)


func deduct_country_resources(country_id: String, deltas: Dictionary) -> void:
	if _game_client != null:
		_game_client.deduct_country_resources(country_id, deltas)


func destroy_tile_infrastructure(tile_id: String) -> void:
	if _game_client != null:
		_game_client.destroy_tile_infrastructure(tile_id)


func destroy_pending_deployment(country_id: String, tile_id: String, troop: String = "") -> void:
	if _game_client != null:
		_game_client.destroy_pending_deployment(country_id, tile_id, troop)


func combat_open_session(tile_id: String) -> void:
	if _game_client != null:
		_game_client.combat_open_session(tile_id)


func combat_set_stance(country_id: String, tile_id: String, updates: Array) -> void:
	if _game_client != null:
		_game_client.combat_set_stance(country_id, tile_id, updates)


func combat_confirm(country_id: String, tile_id: String, confirmed: bool = true) -> void:
	if _game_client != null:
		_game_client.combat_confirm(country_id, tile_id, confirmed)


func combat_roll_or_advance(tile_id: String, country_id: String = "") -> void:
	if _game_client != null:
		_game_client.combat_roll_or_advance(tile_id, country_id)


func combat_assign_hit(
	country_id: String, tile_id: String, color: String, troop: String, stance: String, actor_country_id: String = "", unit_id: String = ""
) -> void:
	if _game_client != null:
		_game_client.combat_assign_hit(country_id, tile_id, color, troop, stance, actor_country_id, unit_id)


func combat_decline_escort(country_id: String, tile_id: String) -> void:
	if _game_client != null:
		_game_client.combat_decline_escort(country_id, tile_id)


func combat_assign_bombing_die(
	country_id: String, tile_id: String, target_kind: String, target_key: String, color: String, die_id: String
) -> void:
	if _game_client != null:
		_game_client.combat_assign_bombing_die(country_id, tile_id, target_kind, target_key, color, die_id)


func combat_repair_unit(
	country_id: String, tile_id: String, troop: String, stance: String, resource: String
) -> void:
	if _game_client != null:
		_game_client.combat_repair_unit(country_id, tile_id, troop, stance, resource)


func combat_retreat_sub(
	country_id: String, tile_id: String, dest_tile_id: String
) -> void:
	if _game_client != null:
		_game_client.combat_retreat_sub(country_id, tile_id, dest_tile_id)


func combat_finalize(tile_id: String, country_id: String = "", controller: String = "", medals: Array = []) -> void:
	if _game_client != null:
		_game_client.combat_finalize(tile_id, country_id, controller, medals)


func resolve_tile_battle(tile_id: String, surviving_units: Array) -> void:
	_confirmed_conflict_tiles.erase(tile_id)
	if _game_client != null:
		_game_client.resolve_tile_battle(tile_id, surviving_units)


func _focus_camera_on_tile(focus_tile_id: String) -> bool:
	var tile := get_tile(focus_tile_id)
	if tile.is_empty():
		return false

	var label: Vector2 = tile["label"]
	var focal_point := lonlat_to_map(label.x, label.y)
	var bounds: Rect2 = tile["bounds"]
	# Frame the polygon under the label so remote islands do not shrink the view.
	for ring: PackedVector2Array in tile["rings"]:
		if Geometry2D.is_point_in_polygon(focal_point, ring):
			bounds = Rect2(ring[0], Vector2.ZERO)
			for point in ring:
				bounds = bounds.expand(point)
			break
	var half_extent := (bounds.position - focal_point).abs().max(
		(bounds.end - focal_point).abs()
	)
	var frame_size := (2.0 * half_extent).max(Vector2.ONE)
	var viewport := get_viewport_rect().size
	var zoom := 0.68 * minf(viewport.x / frame_size.x, viewport.y / frame_size.y)
	var distance_to_map_edge := minf(focal_point.y, MAP_HEIGHT - focal_point.y)
	var centered_zoom := viewport.y / maxf(2.0 * distance_to_map_edge, 1.0)

	_camera.position = focal_point
	_camera.zoom = Vector2.ONE * clampf(maxf(zoom, centered_zoom), _fit_zoom(), MAX_ZOOM)
	_clamp_camera()
	_refresh_camera_view()
	return true


func get_planning_drafts() -> Dictionary:
	return _planning_orders_by_country.duplicate(true)


func request_save_game(save_name: String = "") -> void:
	if _game_client != null and _game_client.has_method("export_save"):
		_game_client.export_save(save_name)


func disconnect_match_client() -> void:
	if _game_client != null and is_instance_valid(_game_client) and _game_client.has_method("disconnect_from_server"):
		_game_client.disconnect_from_server()


func _on_save_exported(save_data: Dictionary) -> void:
	save_exported.emit(save_data)


func get_solo_player_name() -> String:
	var tree := get_tree()
	if tree != null and tree.has_meta("solo_player_name"):
		var s := str(tree.get_meta("solo_player_name", "")).strip_edges()
		if not s.is_empty():
			return s
	return USER_PREFS.get_player_name()


func select_country(country_id: String, focus_tile_id: String, use_ai: bool = false, deepseek: bool = false, ai_key: String = "", ai_provider: String = "") -> bool:
	if not _focus_camera_on_tile(focus_tile_id):
		return false
	if not ai_key.strip_edges().is_empty():
		_session_ai_key = ai_key.strip_edges()
	solo_ai = use_ai
	selected_country_id = country_id
	country_selected.emit(country_id)
	_game_client.start_solo_match(country_id, get_selected_scenario_id(), solo_ai, deepseek, ai_key, get_solo_player_name(), ai_provider)
	return true


func get_selected_scenario_id() -> String:
	var tree := get_tree()
	if tree != null and tree.has_meta("selected_scenario_id"):
		return str(tree.get_meta("selected_scenario_id", "eastern_front"))
	return "eastern_front"


const COUNTRY_FOCUS_TILES := {
	"GER": "G1",
	"ITA": "T1",
	"JPN": "J1",
	"SOV": "R1",
	"UK": "B1",
	"USA": "U1",
	"CHN": "C1",
}

func claim_active_country(cid: String) -> void:
	if not is_multiplayer_match or not available_countries.has(cid):
		return
	if owned_country_ids.has(cid):
		switch_solo_country(cid)
	else:
		_requested_country = cid
		_game_client.select_room_country(cid, true)


func switch_solo_country(country_id: String) -> bool:
	if selected_country_id.is_empty() or solo_ai:
		return false
	if is_multiplayer_match:
		if not owned_country_ids.has(country_id):
			return false
	elif not is_solo_mode:
		return false
	if country_id == selected_country_id:
		return true
	var focus_tile := str(COUNTRY_FOCUS_TILES.get(country_id, ""))
	if focus_tile.is_empty():
		return false
	return _focus_country(country_id, focus_tile)


func _focus_country(country_id: String, focus_tile_id: String) -> bool:
	var tile := get_tile(focus_tile_id)
	if tile.is_empty():
		return false

	var label: Vector2 = tile["label"]
	var focal_point := lonlat_to_map(label.x, label.y)
	var bounds: Rect2 = tile["bounds"]
	for ring: PackedVector2Array in tile["rings"]:
		if Geometry2D.is_point_in_polygon(focal_point, ring):
			bounds = Rect2(ring[0], Vector2.ZERO)
			for point in ring:
				bounds = bounds.expand(point)
			break
	var half_extent := (bounds.position - focal_point).abs().max(
		(bounds.end - focal_point).abs()
	)
	var frame_size := (2.0 * half_extent).max(Vector2.ONE)
	var viewport := get_viewport_rect().size
	var zoom := 0.68 * minf(viewport.x / frame_size.x, viewport.y / frame_size.y)
	var distance_to_map_edge := minf(focal_point.y, MAP_HEIGHT - focal_point.y)
	var centered_zoom := viewport.y / maxf(2.0 * distance_to_map_edge, 1.0)

	_camera.position = focal_point
	_camera.zoom = Vector2.ONE * clampf(maxf(zoom, centered_zoom), _fit_zoom(), MAX_ZOOM)
	_clamp_camera()
	_refresh_camera_view()

	selected_country_id = country_id
	country_selected.emit(country_id)
	planning_orders_changed.emit(get_planning_orders())
	return true


func _on_production_assignment_updated(payload: Dictionary) -> void:
	var ver := int(payload.get("version", 0))
	if ver > match_version:
		match_version = ver
	var raw_pool: Variant = payload.get("production_pool", {})
	production_pool = raw_pool if raw_pool is Dictionary else {}
	var raw_deps: Variant = payload.get("pending_deployments", {})
	pending_deployments = raw_deps if raw_deps is Dictionary else {}
	var raw_mob: Variant = payload.get("mobilized_infantry", {})
	mobilized_infantry = raw_mob if raw_mob is Dictionary else {}
	var raw_conf: Variant = payload.get("phase_confirmations", [])
	phase_confirmations = raw_conf if raw_conf is Array else []
	_refresh_pending_production_markers()
	production_assignment_updated.emit()


func _on_units_updated(payload: Dictionary) -> void:
	var ver := int(payload.get("version", 0))
	if ver > match_version:
		match_version = ver
	if payload.get("command_tokens") is Dictionary:
		_country_command_tokens = payload["command_tokens"]
	elif current_phase == "REFIT_DEPLOY":
		# Older servers include token counts only in full snapshots.
		request_state_sync()
	var raw_deps: Variant = payload.get("pending_deployments", {})
	if raw_deps is Dictionary:
		pending_deployments = raw_deps
	var raw_excess: Variant = payload.get("deployment_excess", {})
	if raw_excess is Dictionary:
		deployment_excess = raw_excess
	if payload.has("refit_pending_air"):
		var raw_refit: Variant = payload.get("refit_pending_air", [])
		refit_pending_air = raw_refit if raw_refit is Array else []
	var raw_units: Variant = payload.get("units")
	if raw_units is Dictionary:
		_sync_units_from_server(raw_units)
	units_updated.emit()


func _refresh_pending_production_markers() -> void:
	var touched := {}
	for tid_k in _units_by_tile.keys():
		var arr: Array = _units_by_tile[tid_k]
		var kept: Array = []
		var removed := false
		for u in arr:
			if u is Dictionary and bool((u as Dictionary).get("is_pending_production", false)):
				removed = true
			else:
				kept.append(u)
		if removed:
			_units_by_tile[tid_k] = kept
			touched[str(tid_k)] = true
	for cid in pending_deployments:
		var t_map: Variant = pending_deployments[cid]
		if not (t_map is Dictionary):
			continue
		for tid in t_map:
			var u_map: Variant = t_map[tid]
			if not (u_map is Dictionary):
				continue
			var by_type := {"army": {}, "navy": {}, "air_force": {}}
			for tk in u_map:
				var c := int(u_map[tk])
				if c <= 0:
					continue
				var t_str := str(tk)
				var utype := "army" if t_str in ["inf", "art", "arm"] else ("navy" if t_str in ["BB", "CV", "CR", "SS"] else "air_force")
				by_type[utype][t_str] = c
			for utype in ["army", "navy", "air_force"]:
				var st_d: Dictionary = by_type[utype]
				if st_d.is_empty():
					continue
				var tid_s := str(tid)
				if not _units_by_tile.has(tid_s):
					_units_by_tile[tid_s] = []
				_units_by_tile[tid_s].append({
					"country_id": str(cid),
					"id": "",
					"tile_id": tid_s,
					"unit_type": utype,
					"strength": st_d,
					"used": false,
					"is_carrier_air": false,
					"is_pending_production": true,
				})
				touched[tid_s] = true
	for tile in _tiles:
		var tid_s := str(tile["id"])
		if touched.has(tid_s):
			tile["units"] = _units_by_tile.get(tid_s, [])
	_screen_labels.queue_redraw()


func _on_combat_session_updated(tile_id: String, session: Dictionary, version: int) -> void:
	if version > match_version:
		match_version = version
	combat_sessions[tile_id] = session
	combat_session_updated.emit(tile_id, session)


func _on_match_state_received(state: Dictionary) -> void:
	var initial_snapshot := match_version == 0
	var previous_owned := owned_country_ids.duplicate()
	available_countries = state.get("available_countries", [])
	mobilized_infantry = state.get("mobilized_infantry", {})
	casualty_totals = state.get("casualty_totals", {})
	var prev_round := current_round
	var prev_phase := current_phase
	match_version = int(state.get("version", 0))
	current_round = int(state.get("round_number", 1))
	current_phase = str(state.get("phase", ""))
	pact_active = bool(state.get("pact_active", false))
	restricted_army_tiles = state.get("restricted_army_tiles", {})
	neutral_choice = state.get("neutral_choice", {})
	if current_round > prev_round or (current_phase == "PLANNING" and prev_phase != "PLANNING"):
		_planning_orders_by_country.clear()
		_planning_confirmed_by_country.clear()
		_confirmed_conflict_tiles.clear()
		_selected_unit = {}
	if current_phase == "PLANNING":
		var srv_conf: Variant = state.get("confirmed_countries", [])
		_planning_confirmed_by_country.clear()
		if srv_conf is Array:
			for c_id in srv_conf:
				_planning_confirmed_by_country[str(c_id)] = true
	player_count = int(state.get("player_count", 2))
	var raw_turn_order: Variant = state.get("turn_order", [])
	turn_order = raw_turn_order if raw_turn_order is Array else []
	var pending: Variant = state.get("pending_turn_order_country")
	pending_turn_order_country = str(pending) if pending != null else ""
	var raw_bids: Variant = state.get("planning_bids", {})
	planning_bids = raw_bids if raw_bids is Dictionary else {}
	var raw_orders: Variant = state.get("planning_orders", {})
	server_planning_orders = raw_orders if raw_orders is Dictionary else {}
	if is_loading_solo_save:
		state["local_drafts"] = _loaded_drafts
		_loaded_drafts = {}
	if current_phase == "PLANNING" and initial_snapshot:
		var draft_orders: Variant = state.get("local_drafts", {}).get("orders", {})
		var restored_orders: Dictionary = draft_orders.duplicate() if draft_orders is Dictionary else {}
		for cid in server_planning_orders:
			if planning_bids.has(cid) or not restored_orders.has(cid):
				restored_orders[cid] = server_planning_orders[cid]
		for cid in restored_orders:
			if not restored_orders[cid] is Array:
				continue
			var orders: Array[Dictionary] = []
			var seen_units := {}
			for order in restored_orders[cid]:
				if order is Dictionary and not seen_units.has(str(order.get("unit_id", ""))):
					seen_units[str(order.get("unit_id", ""))] = true
					orders.append(order.duplicate(true))
			_planning_orders_by_country[cid] = orders
	var raw_order_states: Variant = state.get("movement_order_states", {})
	movement_order_states = raw_order_states if raw_order_states is Dictionary else {}
	completed_movement_countries = state.get("completed_movement_countries", [])
	var raw_mv_log: Variant = state.get("movement_log", [])
	movement_log = raw_mv_log if raw_mv_log is Array else []
	var raw_pin_info: Variant = state.get("movement_pin_info", {})
	movement_pin_info = raw_pin_info if raw_pin_info is Dictionary else {}
	var active_mv: Variant = state.get("active_movement_country")
	active_movement_country = str(active_mv) if active_mv != null else ""
	var raw_carrier: Variant = state.get("carrier_pending_fleets", [])
	carrier_pending_fleets = raw_carrier if raw_carrier is Array else []
	air_actions = state.get("air_actions", [])
	var raw_refit: Variant = state.get("refit_pending_air", [])
	refit_pending_air = raw_refit if raw_refit is Array else []
	var raw_cas: Variant = state.get("round_casualties", {})
	round_casualties = raw_cas if raw_cas is Dictionary else {}
	var raw_conf: Variant = state.get("phase_confirmations", [])
	phase_confirmations = raw_conf if raw_conf is Array else []
	var raw_reports: Variant = state.get("battle_reports", [])
	battle_reports = raw_reports if raw_reports is Array else []
	production_assigning = bool(state.get("production_assigning", false))
	var raw_pool: Variant = state.get("production_pool", {})
	production_pool = raw_pool if raw_pool is Dictionary else {}
	deployment_excess = state.get("deployment_excess", {})
	var raw_deps: Variant = state.get("pending_deployments", {})
	pending_deployments = raw_deps if raw_deps is Dictionary else {}
	morale_resolving_penalties = bool(state.get("morale_resolving_penalties", false))
	var raw_reduced: Variant = state.get("morale_status_reduced_countries", [])
	morale_status_reduced_countries = raw_reduced if raw_reduced is Array else []
	var raw_discard: Variant = state.get("pending_resource_discard", {})
	pending_resource_discard = raw_discard if raw_discard is Dictionary else {}
	var raw_desert: Variant = state.get("pending_desertions", {})
	pending_desertions = raw_desert if raw_desert is Dictionary else {}
	var raw_raids: Variant = state.get("pending_sea_raids", [])
	pending_sea_raids = raw_raids if raw_raids is Array else []
	var raw_craids: Variant = state.get("completed_sea_raids", [])
	completed_sea_raids = raw_craids if raw_craids is Array else []
	neutral_trade_enabled = state.get("scenario_id", "") == "global_war"
	var raw_trades: Variant = state.get("available_trades", {}) if neutral_trade_enabled else {}
	available_trades = raw_trades if raw_trades is Dictionary else {}
	var raw_traded: Variant = state.get("round_traded_countries", [])
	round_traded_countries = raw_traded if raw_traded is Array else []
	is_multiplayer_match = is_multiplayer_match or bool(state.get("is_multiplayer", false))
	is_spectating = bool(state.get("spectating", false))
	solo_ai = bool(state.get("solo_ai", false))
	if _game_client != null and "is_room_host" in _game_client:
		is_room_host = bool(_game_client.is_room_host)
	var raw_cs: Variant = state.get("combat_sessions", {})
	combat_sessions = raw_cs if raw_cs is Dictionary else {}
	var raw_win: Variant = state.get("game_winner")
	game_winner = str(raw_win) if raw_win != null else ""
	game_over_reason = str(state.get("game_over_reason", ""))
	var raw_fr: Variant = state.get("final_report")
	final_report = raw_fr if raw_fr is Dictionary else {}
	surrender_votes = state.get("surrender_votes", {})
	if is_multiplayer_match and not my_player_id.is_empty():
		owned_country_ids.clear()
		var raw_c_map: Variant = state.get("countries", {})
		if raw_c_map is Dictionary:
			for cid_k in raw_c_map.keys():
				var centry: Variant = raw_c_map[cid_k]
				if centry is Dictionary and str(centry.get("player_id", "")) == my_player_id:
					owned_country_ids.append(str(cid_k))
		if not owned_country_ids.is_empty() and not owned_country_ids.has(selected_country_id):
			selected_country_id = owned_country_ids[0]
		if owned_country_ids.is_empty():
			selected_country_id = ""
		if owned_country_ids.has(_requested_country):
			selected_country_id = _requested_country
			_requested_country = ""
		if previous_owned != owned_country_ids and not initial_snapshot:
			state["ownership_changed"] = true
			for cid in owned_country_ids:
				if not previous_owned.has(cid):
					var restored: Array[Dictionary] = []
					restored.assign(server_planning_orders.get(cid, []))
					_planning_orders_by_country[cid] = restored
	elif not is_multiplayer_match and not is_spectating:
		if solo_ai:
			var human_cid: String = str(state.get("selected_country_id", selected_country_id))
			if human_cid.is_empty():
				human_cid = "GER"
			owned_country_ids.assign([human_cid])
			if selected_country_id != human_cid:
				selected_country_id = human_cid
				state["ownership_changed"] = true
		else:
			var raw_c_all: Variant = state.get("countries", {})
			if raw_c_all is Dictionary and not raw_c_all.is_empty():
				var all_cids: Array[String] = []
				for cid_k in raw_c_all.keys():
					all_cids.append(str(cid_k))
				owned_country_ids.assign(all_cids)
				if selected_country_id.is_empty() or not owned_country_ids.has(selected_country_id):
					selected_country_id = owned_country_ids[0]
					state["ownership_changed"] = true
		if is_loading_solo_save:
			is_loading_solo_save = false
			var raw_c_solo: Variant = state.get("countries", {})
			if raw_c_solo is Dictionary and not raw_c_solo.is_empty():
				var first_cid := str(state.get("selected_country_id", raw_c_solo.keys()[0]))
				selected_country_id = first_cid
				var sc_loaded: String = str(state.get("scenario_id", get_selected_scenario_id()))
				var focus_tid: String = str(COUNTRY_FOCUS_TILES.get(first_cid, ""))
				if sc_loaded == "war_in_the_pacific":
					if first_cid == "USA":
						focus_tid = "U3"
					elif first_cid == "UK":
						focus_tid = "B18"
				if not focus_tid.is_empty():
					_focus_camera_on_tile(focus_tid)
				country_selected.emit(selected_country_id)
	if current_phase != "PRODUCTION":
		selected_production_troop = ""
	if not _can_reorganize_units() and not _refit_selected_units.is_empty():
		_refit_selected_units.clear()
		refit_selection_changed.emit(_refit_selected_units)

	var raw_units: Variant = state.get("units")
	if raw_units is Dictionary:
		_sync_units_from_server(raw_units)

	var raw_conflicts: Variant = state.get("conflict_tiles", [])
	var conflict_set := {}
	if raw_conflicts is Array:
		for tid in raw_conflicts:
			conflict_set[str(tid)] = true
	var raw_flipped: Variant = state.get("conflict_flipped_tiles", [])
	var flipped_set := {}
	if raw_flipped is Array:
		for tid in raw_flipped:
			flipped_set[str(tid)] = true
	for tile in _tiles:
		var tid_s := str(tile["id"])
		tile["in_conflict"] = conflict_set.has(tid_s)
		tile["conflict_flipped"] = flipped_set.has(tid_s)
	_screen_labels.queue_redraw()

	var raw_disabled_ports: Variant = state.get("disabled_port_tiles", [])
	_disabled_ports.clear()
	if raw_disabled_ports is Array:
		for tid_p in raw_disabled_ports:
			_disabled_ports[str(tid_p)] = true
	var raw_disabled_rail: Variant = state.get("disabled_railway_tiles", [])
	_disabled_railways.clear()
	if raw_disabled_rail is Array:
		for tid_r in raw_disabled_rail:
			_disabled_railways[str(tid_r)] = true
	var raw_bombed: Variant = state.get("bombed_tiles", {})
	_bombed_tiles.clear()
	if raw_bombed is Dictionary:
		for tid_b in raw_bombed.keys():
			_bombed_tiles[str(tid_b)] = int(raw_bombed[tid_b])
	var raw_limits: Variant = state.get("tile_production_limits", {})
	if raw_limits is Dictionary and not raw_limits.is_empty():
		for tile in _tiles:
			var tid_l := str(tile["id"])
			if raw_limits.has(tid_l) and tile["economy"] is Dictionary:
				tile["economy"]["production_unit_limit"] = int(raw_limits[tid_l])
	_screen_labels.queue_redraw()
	_railways.queue_redraw()
	var countries: Variant = state.get("countries", {})
	if countries is Dictionary:
		var country_to_faction := {
			"GER": "Germany",
			"SOV": "USSR",
			"USA": "USA",
			"UK": "UK",
			"ITA": "Italy",
			"JPN": "Japan",
			"CHN": "China",
		}
		var owner_by_tile := {}
		country_player_names.clear()
		for country_id in countries:
			var entry: Variant = countries[country_id]
			if entry is Dictionary:
				if entry.has("player_name"):
					var player_name := str(entry["player_name"]).strip_edges()
					country_player_names[country_id] = player_name if not player_name.is_empty() else "AI"
				if entry.get("stockpile") is Dictionary:
					_country_stockpiles[country_id] = entry["stockpile"]
				var exp_inc: Variant = entry.get("expected_income", entry.get("income", null))
				if exp_inc is Dictionary:
					_country_incomes[country_id] = exp_inc
				_country_morale[country_id] = {
					"status": str(entry.get("status", "start")),
					"stress": int(entry.get("stress", 0)),
					"pressure_limit": int(entry.get("pressure_limit", 6)),
					"medals": int(entry.get("medals", 0)),
					"max_planning_orders": int(entry.get("max_planning_orders", MAX_PLANNING_ORDERS)),
				}
				var raw_ct: Variant = entry.get("command_tokens", null)
				if raw_ct is Dictionary:
					_country_command_tokens[country_id] = raw_ct
				if entry.get("tile_ids") is Array:
					var fac: String = str(country_to_faction.get(str(country_id), str(country_id)))
					for tid_val in entry["tile_ids"]:
						owner_by_tile[str(tid_val)] = fac
		if not owner_by_tile.is_empty():
			for tile in _tiles:
				var tid_s := str(tile["id"])
				var old_fac := str(tile.get("faction", ""))
				var new_fac := old_fac
				if owner_by_tile.has(tid_s):
					new_fac = str(owner_by_tile[tid_s])
				elif old_fac in ["Germany", "USSR", "USA", "UK", "Italy", "Japan", "China"]:
					new_fac = "Neutral"
				if new_fac != old_fac:
					tile["faction"] = new_fac
					_refresh_tile_style(tid_s)
			queue_redraw()
			_screen_labels.queue_redraw()
	if state.get("ownership_changed", false) and not selected_country_id.is_empty():
		country_selected.emit(selected_country_id)
	match_state_updated.emit(state)


func _sync_units_from_server(raw_units: Dictionary) -> void:
	var prev_sel_cid := str(_selected_unit.get("country_id", ""))
	var prev_sel_uid := str(_selected_unit.get("id", ""))
	var prev_sel_tid := str(_selected_unit.get("tile_id", ""))
	_units_by_tile.clear()
	for unit_val in raw_units.values():
		if not (unit_val is Dictionary):
			continue
		var tile_id := str(unit_val.get("tile_id", ""))
		if tile_id.is_empty():
			continue
		if not _units_by_tile.has(tile_id):
			_units_by_tile[tile_id] = []
		_units_by_tile[tile_id].append(unit_val.duplicate(true))
	for cid in pending_deployments:
		var t_map: Variant = pending_deployments[cid]
		if not (t_map is Dictionary):
			continue
		for tid in t_map:
			var u_map: Variant = t_map[tid]
			if not (u_map is Dictionary):
				continue
			var by_type := {"army": {}, "navy": {}, "air_force": {}}
			for tk in u_map:
				var c := int(u_map[tk])
				if c <= 0:
					continue
				var t_str := str(tk)
				var utype := "army" if t_str in ["inf", "art", "arm"] else ("navy" if t_str in ["BB", "CV", "CR", "SS"] else "air_force")
				by_type[utype][t_str] = c
			for utype in ["army", "navy", "air_force"]:
				var st_d: Dictionary = by_type[utype]
				if st_d.is_empty():
					continue
				var tid_s := str(tid)
				if not _units_by_tile.has(tid_s):
					_units_by_tile[tid_s] = []
				_units_by_tile[tid_s].append({
					"country_id": str(cid),
					"id": "",
					"tile_id": tid_s,
					"unit_type": utype,
					"strength": st_d,
					"used": false,
					"is_carrier_air": false,
					"is_pending_production": true,
				})
	for tile in _tiles:
		var tid := str(tile["id"])
		tile["units"] = _units_by_tile.get(tid, [])
	var restored_sel := {}
	if not prev_sel_cid.is_empty() and not prev_sel_uid.is_empty() and not prev_sel_tid.is_empty():
		for candidate in _units_by_tile.get(prev_sel_tid, []):
			if candidate is Dictionary and str(candidate.get("country_id", "")) == prev_sel_cid and str(candidate.get("id", "")) == prev_sel_uid:
				restored_sel = (candidate as Dictionary).duplicate(true)
				break
	_selected_unit = restored_sel
	if not _refit_selected_units.is_empty():
		var refreshed: Array[Dictionary] = []
		for selected in _refit_selected_units:
			var current := find_unit(str(selected["country_id"]), str(selected["id"]))
			if not current.is_empty():
				refreshed.append(current)
		if refreshed != _refit_selected_units:
			_refit_selected_units = refreshed
			refit_selection_changed.emit(_refit_selected_units)
	_hovered_stacked_unit = {}
	_hovered_compact_key = ""
	_screen_labels.queue_redraw()


func _on_match_request_failed(message: String) -> void:
	_requested_country = ""
	push_error("Match request failed: %s" % message)
	match_error.emit(message)


func request_state_sync() -> void:
	if _game_client != null and match_version > 0:
		_game_client.get_state()


func zoom_in() -> void:
	_zoom_by(ZOOM_STEP)


func zoom_out() -> void:
	_zoom_by(1.0 / ZOOM_STEP)


func reset_view() -> void:
	_reset_view()


func set_overlays_visible(visible_flag: bool) -> void:
	_overlay.visible = visible_flag
	_railways.visible = visible_flag


func set_labels_visible(visible_flag: bool) -> void:
	_labels_visible = visible_flag
	_screen_labels.queue_redraw()


func redraw_screen_labels() -> void:
	if _screen_labels != null:
		_screen_labels.queue_redraw()


func set_unit_display_mode(mode: String) -> void:
	if mode in ["auto", "formation", "stacked"]:
		_unit_display_mode = mode
		_screen_labels.queue_redraw()


func get_zoom() -> float:
	return _camera.zoom.x


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------

func _load_enabled_tile_ids() -> Dictionary:
	var sc_path := str(SCENARIO_PATHS.get(get_selected_scenario_id(), SCENARIO_PATH))
	var file := FileAccess.open(sc_path, FileAccess.READ)
	if file == null:
		push_error("Failed to open scenario: %s" % sc_path)
		return {}
	var scenario: Variant = JSON.parse_string(file.get_as_text())
	if not scenario is Dictionary or not scenario.get("countries") is Dictionary:
		push_error("Invalid scenario: %s" % sc_path)
		return {}

	var enabled_ids := {}
	for country_id in scenario["countries"]:
		var country: Dictionary = scenario["countries"][country_id]
		_country_stockpiles[country_id] = country["initial_stockpile"]
		for tile_id in country["controlled_tiles"]:
			enabled_ids[tile_id] = true
	for field in ["neutral_tiles", "impassable_tiles", "sea_tiles"]:
		for tile_id in scenario.get(field, []):
			enabled_ids[tile_id] = true

	var global_units_data: Variant = _read_json(UNITS_PATH)
	var global_units: Dictionary = global_units_data.get("units", {}) if global_units_data is Dictionary else {}
	for country_id in scenario["countries"]:
		var country: Dictionary = scenario["countries"][country_id]
		var country_units: Array = country.get("units", global_units.get(country_id, []))
		for unit in country_units:
			var tile_id: String = str(unit.get("tile_id", ""))
			if not enabled_ids.has(tile_id):
				continue
			if not _units_by_tile.has(tile_id):
				_units_by_tile[tile_id] = []
			var marker: Dictionary = unit.duplicate()
			marker["country_id"] = country_id
			_units_by_tile[tile_id].append(marker)
	return enabled_ids


func _load_tiles(enabled_ids: Dictionary) -> void:
	var file := FileAccess.open(DATA_PATH, FileAccess.READ)
	if file == null:
		push_error("Failed to open board tiles data: %s" % DATA_PATH)
		return
	var parsed: Variant = JSON.parse_string(file.get_as_text())
	if not (parsed is Dictionary):
		push_error("Invalid JSON in %s" % DATA_PATH)
		return

	var common: Variant = JSON.parse_string(FileAccess.get_file_as_string(COMMON_PATH))
	var definitions: Dictionary = common.get("tiles", {}) if common is Dictionary else {}

	for item in parsed.get("tiles", []):
		if not (item is Dictionary):
			continue
		var center_raw: Array = item.get("center", [0.0, 0.0])
		var label_raw: Array = item.get("label", center_raw)
		var center := Vector2(float(center_raw[0]), float(center_raw[1]))
		var label := Vector2(float(label_raw[0]), float(label_raw[1]))
		var center_x := lonlat_to_map(center.x, center.y).x
		var map_rings := _read_map_rings(item.get("polygons", []), center_x)
		if map_rings.is_empty():
			continue

		var kind := str(item.get("kind", "land"))
		var id := str(item.get("id", ""))
		var outlines: Array[PackedVector2Array] = map_rings
		if kind == "sea" and item.has("outlines"):
			var sea_outlines := _read_map_rings(item["outlines"], center_x)
			if not sea_outlines.is_empty():
				outlines = sea_outlines
		if kind == "sea":
			map_rings = _filter_valid_sea_rings(map_rings)
			outlines = _filter_valid_sea_rings(outlines)
			if map_rings.is_empty():
				continue
		var marker := ISLAND_MARKER.from_tile(item)
		if marker.z > 0.0:
			outlines = [_ring_to_map(ISLAND_MARKER.vertices(marker))]
		var visual_rings := outlines if marker.z > 0.0 else map_rings
		var fill_rings: Array[Dictionary] = []
		for ring in visual_rings:
			fill_rings.append_array(_fill_pieces(ring))
		var edit_rings: Array[PackedVector2Array] = outlines if (kind == "sea" and not outlines.is_empty()) else map_rings
		var bounds := Rect2()
		var first := true
		for projected in edit_rings:
			for point in projected:
				if first:
					bounds = Rect2(point, Vector2.ZERO)
					first = false
				else:
					bounds = bounds.expand(point)

		var tile_units: Array = _units_by_tile.get(id, [])
		var has_axis_u := false
		var has_allies_u := false
		for tu in tile_units:
			if str(tu.get("country_id", "")) in ["GER", "ITA", "JPN"]:
				has_axis_u = true
			else:
				has_allies_u = true
		var init_conflict := has_axis_u and has_allies_u
		var tile := {
			"id": id,
			"scenario_enabled": enabled_ids.is_empty() or enabled_ids.has(id),
			"in_conflict": init_conflict,
			"conflict_flipped": init_conflict,
			"economy": definitions.get(id, {}),
			"units": tile_units,
			"name": str(item.get("name", "")),
			"name_zh": str(item.get("name_zh", "")),
			"kind": kind,
			"faction": str(item.get("faction", "Neutral")),
			"original_faction": str(item.get("faction", "Neutral")),
			"center": center,
			"label": label,
			"label_scale": float(item.get("label_scale", 1.0)),
			"neighbors": item.get("neighbors", []),
			"marker": marker,
			"rings": edit_rings if kind == "sea" else map_rings,
			"outlines": outlines,
			"fills": fill_rings,
			"bounds": bounds,
			"center_x": lonlat_to_map(center.x, center.y).x,
			"hit_rank": int(HIT_ORDER.get(kind, 2)),
			"render_rank": int(RENDER_ORDER.get(kind, 2)),
		}
		_tiles.append(tile)
		_tiles_by_id[tile["id"]] = tile

	_hit_order = _tiles.duplicate()
	_hit_order.sort_custom(func(a: Dictionary, b: Dictionary) -> bool:
		return int(a["hit_rank"]) < int(b["hit_rank"])
	)

	_render_order = _tiles.duplicate()
	_render_order.sort_custom(func(a: Dictionary, b: Dictionary) -> bool:
		return int(a["render_rank"]) < int(b["render_rank"])
	)


func _read_json(path: String) -> Variant:
	if not FileAccess.file_exists(path):
		return null
	var file := FileAccess.open(path, FileAccess.READ)
	if file == null:
		return null
	return JSON.parse_string(file.get_as_text())


func _load_ports() -> void:
	_ports_by_land.clear()
	_port_coast_points.clear()
	var parsed: Variant = _read_json(PORTS_PATH)
	if not (parsed is Dictionary):
		return
	for entry in parsed.get("ports", []):
		if entry is Dictionary:
			var lid := str(entry.get("land_tile", ""))
			var sid := str(entry.get("sea_tile", ""))
			if not _ports_by_land.has(lid):
				_ports_by_land[lid] = []
			_ports_by_land[lid].append(entry)
			var pos: Array = entry.get("position", [])
			var coast_pt := lonlat_to_map(float(pos[0]), float(pos[1])) if pos.size() == 2 else _compute_port_coast_point(lid, sid)
			if coast_pt != Vector2.INF:
				_port_coast_points.append({
					"land_tile": lid,
					"sea_tile": sid,
					"world_pos": coast_pt,
					"resources": entry.get("resources", {}),
				})


func _compute_port_coast_point(land_id: String, sea_id: String) -> Vector2:
	var land_tile: Dictionary = _tiles_by_id.get(land_id, {})
	var sea_tile: Dictionary = _tiles_by_id.get(sea_id, {})
	if land_tile.is_empty() or sea_tile.is_empty():
		return Vector2.INF
	var sea_pts: Array[Vector2] = []
	for s_ring in sea_tile.get("outlines", []):
		if s_ring is PackedVector2Array:
			for sp: Vector2 in s_ring:
				sea_pts.append(sp)
	if sea_pts.is_empty():
		return Vector2.INF

	var land_pts: Array[Vector2] = []
	var land_dists: Array[float] = []
	var global_min_d2 := INF
	for l_ring in land_tile.get("outlines", []):
		if not (l_ring is PackedVector2Array):
			continue
		for pt: Vector2 in l_ring:
			var best_d2 := INF
			for sp: Vector2 in sea_pts:
				var dx: float = wrapf(pt.x - sp.x, -MAP_WIDTH * 0.5, MAP_WIDTH * 0.5)
				var dy: float = pt.y - sp.y
				var d2: float = dx * dx + dy * dy
				if d2 < best_d2:
					best_d2 = d2
			land_pts.append(pt)
			land_dists.append(best_d2)
			if best_d2 < global_min_d2:
				global_min_d2 = best_d2

	if land_pts.is_empty():
		return Vector2.INF
	var tol_d2 := pow(sqrt(global_min_d2) + 8.0, 2.0)
	var shared: Array[Vector2] = []
	for i in range(land_pts.size()):
		if land_dists[i] <= tol_d2:
			shared.append(land_pts[i])
	if shared.is_empty():
		return land_pts[0]
	return shared[shared.size() / 2]


func _load_neutrals() -> void:
	_neutrals_by_tile.clear()
	var parsed: Variant = _read_json(NEUTRALS_PATH)
	if parsed is Dictionary:
		var raw_n: Variant = parsed.get("neutrals", {})
		if raw_n is Dictionary:
			_neutrals_by_tile = raw_n


func _load_convoys() -> void:
	_convoys_by_sea.clear()
	var parsed: Variant = _read_json(CONVOYS_PATH)
	if not (parsed is Dictionary):
		return
	for entry in parsed.get("convoys", []):
		if entry is Dictionary:
			var sid := str(entry.get("sea_tile", ""))
			if not _convoys_by_sea.has(sid):
				_convoys_by_sea[sid] = []
			_convoys_by_sea[sid].append(entry)


func _load_railways() -> void:
	_railway_edges.clear()
	if not FileAccess.file_exists(RAILWAYS_PATH):
		return
	var file := FileAccess.open(RAILWAYS_PATH, FileAccess.READ)
	if file == null:
		return
	var parsed: Variant = JSON.parse_string(file.get_as_text())
	if not (parsed is Dictionary):
		return
	for edge in parsed.get("edges", []):
		if edge is Array and edge.size() >= 2:
			var a := str(edge[0])
			var b := str(edge[1])
			if _tiles_by_id.has(a) and _tiles_by_id.has(b):
				_railway_edges.append([a, b])


func _load_straits() -> void:
	_strait_edges.clear()
	if not FileAccess.file_exists(STRAITS_PATH):
		return
	var file := FileAccess.open(STRAITS_PATH, FileAccess.READ)
	if file == null:
		return
	var parsed: Variant = JSON.parse_string(file.get_as_text())
	if not (parsed is Dictionary):
		return
	for edge in parsed.get("edges", []):
		if edge is Dictionary:
			var a := str(edge.get("a", ""))
			var b := str(edge.get("b", ""))
			var from_arr: Variant = edge.get("from", [])
			var to_arr: Variant = edge.get("to", [])
			if _tiles_by_id.has(a) and _tiles_by_id.has(b) and from_arr is Array and to_arr is Array and from_arr.size() >= 2 and to_arr.size() >= 2:
				_strait_edges.append({
					"a": a,
					"b": b,
					"from": Vector2(float(from_arr[0]), float(from_arr[1])),
					"to": Vector2(float(to_arr[0]), float(to_arr[1])),
				})


func _read_map_rings(raw_rings: Array, reference_x: float = NAN) -> Array[PackedVector2Array]:
	var rings: Array[PackedVector2Array] = []
	for raw_ring in raw_rings:
		var ring := PackedVector2Array()
		for pt in raw_ring:
			ring.append(Vector2(float(pt[0]), float(pt[1])))
		if ring.size() >= 3:
			rings.append(_ring_to_map(ring, reference_x))
	return rings


static func _ring_map_area(ring: PackedVector2Array) -> float:
	var n := ring.size()
	if n < 3:
		return 0.0
	var sum := 0.0
	for i in n:
		var a := ring[i]
		var b := ring[(i + 1) % n]
		sum += a.x * b.y - b.x * a.y
	return absf(sum) * 0.5


func _filter_valid_sea_rings(rings: Array[PackedVector2Array]) -> Array[PackedVector2Array]:
	var kept: Array[PackedVector2Array] = []
	for ring in rings:
		if _ring_map_area(ring) >= MIN_SEA_RING_AREA_PX2:
			kept.append(ring)
	return kept if not kept.is_empty() else rings


## Unwrap a ring across the antimeridian before drawing its repeated copies.
func _ring_to_map(ring: PackedVector2Array, reference_x: float = NAN) -> PackedVector2Array:
	var projected := PackedVector2Array()
	var previous_x := 0.0
	for index in ring.size():
		var lon := ring[index].x
		var lat := ring[index].y
		var x := (lon + 180.0) / 360.0 * MAP_WIDTH
		if index == 0 and not is_nan(reference_x):
			while x - reference_x > MAP_WIDTH * 0.5:
				x -= MAP_WIDTH
			while reference_x - x > MAP_WIDTH * 0.5:
				x += MAP_WIDTH
		elif index > 0:
			while x - previous_x > MAP_WIDTH * 0.5:
				x -= MAP_WIDTH
			while previous_x - x > MAP_WIDTH * 0.5:
				x += MAP_WIDTH
		projected.append(Vector2(x, (90.0 - lat) / 180.0 * MAP_HEIGHT))
		previous_x = x
	return projected


## Triangulate once at load time. Cut self-intersecting legacy rings into cells.
func _fill_pieces(ring: PackedVector2Array) -> Array[Dictionary]:
	if ring.size() < 3:
		return []
	var triangles := Geometry2D.triangulate_polygon(ring)
	if not triangles.is_empty():
		return [{"points": ring, "indices": triangles}]

	var pieces: Array[Dictionary] = []
	var bounds := Rect2(ring[0], Vector2.ZERO)
	for point in ring:
		bounds = bounds.expand(point)

	var x0 := floorf(bounds.position.x / FILL_CELL_SIZE) * FILL_CELL_SIZE
	var y0 := floorf(bounds.position.y / FILL_CELL_SIZE) * FILL_CELL_SIZE
	var x1 := bounds.end.x
	var y1 := bounds.end.y

	var cell_x := x0
	while cell_x < x1:
		var next_x := minf(cell_x + FILL_CELL_SIZE, x1 + 0.01)
		var cell_y := y0
		while cell_y < y1:
			var next_y := minf(cell_y + FILL_CELL_SIZE, y1 + 0.01)
			var cell := PackedVector2Array([
				Vector2(cell_x, cell_y),
				Vector2(next_x, cell_y),
				Vector2(next_x, next_y),
				Vector2(cell_x, next_y),
			])
			for piece in Geometry2D.intersect_polygons(ring, cell):
				var indices := Geometry2D.triangulate_polygon(piece)
				if not indices.is_empty():
					pieces.append({"points": piece, "indices": indices})
			cell_y += FILL_CELL_SIZE
		cell_x += FILL_CELL_SIZE

	return pieces


# ---------------------------------------------------------------------------
# Hit testing
# ---------------------------------------------------------------------------

func get_tile_at_map_point(point: Vector2) -> Dictionary:
	var lon_lat := map_to_lonlat(point)
	if not lon_lat.is_finite():
		return {}
	var closest_marker := {}
	var closest_distance := INF
	for tile in _hit_order:
		if tile["kind"] == "sea" and not closest_marker.is_empty():
			return closest_marker
		if _tile_contains(tile, lon_lat):
			return tile
		var distance := ISLAND_MARKER.hit_distance_squared(tile["marker"], lon_lat)
		if distance < closest_distance:
			closest_marker = tile
			closest_distance = distance
	return closest_marker


func _tile_contains(tile: Dictionary, lon_lat: Vector2) -> bool:
	var map_x := (lon_lat.x + 180.0) / 360.0 * MAP_WIDTH
	var center_x: float = tile["center_x"]
	var query_x := center_x + wrapf(map_x - center_x, -MAP_WIDTH * 0.5, MAP_WIDTH * 0.5)
	var query := Vector2(query_x, (90.0 - lon_lat.y) / 180.0 * MAP_HEIGHT)

	var bounds: Rect2 = tile["bounds"]
	if not bounds.has_point(query):
		return false

	for ring in tile["rings"]:
		if Geometry2D.is_point_in_polygon(query, ring):
			return true
	return false


func _tile_under_mouse() -> Dictionary:
	var point := _screen_to_world(get_viewport().get_mouse_position())
	return get_tile_at_map_point(to_local(point))


func _update_hover() -> void:
	var mouse := get_viewport().get_mouse_position()
	var in_view := get_viewport_rect().has_point(mouse)
	var next_hovered_unit := _get_hovered_stacked_unit_at_screen(mouse) if in_view else {}
	var next_compact_key := _get_hovered_compact_badge_key_at_screen(mouse) if in_view else ""
	var hover_changed := (next_hovered_unit.is_empty() != _hovered_stacked_unit.is_empty()) or (
		not next_hovered_unit.is_empty() and not _is_same_unit(next_hovered_unit, _hovered_stacked_unit)
	) or (next_compact_key != _hovered_compact_key)
	if hover_changed:
		_hovered_stacked_unit = next_hovered_unit.duplicate() if not next_hovered_unit.is_empty() else {}
		_hovered_compact_key = next_compact_key
		_screen_labels.queue_redraw()

	var tile := _tile_under_mouse()
	var id := str(tile.get("id", ""))
	if id == _hovered_id:
		return
	var previous := _hovered_id
	_hovered_id = id
	_refresh_tile_style(previous)
	_refresh_tile_style(id)
	tile_hovered.emit(_tile_info(tile) if not tile.is_empty() else {})


func _get_hovered_stacked_unit_at_screen(screen_position: Vector2) -> Dictionary:
	if _camera.zoom.x < COMPACT_UNIT_MAX_ZOOM or not _should_draw_stacked_units():
		return {}
	for index in range(_drawn_unit_cards.size() - 1, -1, -1):
		var card: Dictionary = _drawn_unit_cards[index]
		if not bool(card.get("stacked", false)):
			continue
		var polygon: PackedVector2Array = card["polygon"]
		if Geometry2D.is_point_in_polygon(screen_position, polygon):
			return card["unit"]
	return {}


func _get_hovered_compact_badge_key_at_screen(screen_position: Vector2) -> String:
	if _camera.zoom.x >= COMPACT_UNIT_MAX_ZOOM:
		return ""
	for index in range(_drawn_compact_badges.size() - 1, -1, -1):
		var badge: Dictionary = _drawn_compact_badges[index]
		var rect: Rect2 = badge["rect"]
		if rect.grow(3.0).has_point(screen_position):
			return str(badge["key"])
	return ""


func _tile_info(tile: Dictionary) -> Dictionary:
	if tile.is_empty():
		return {}
	var tid := str(tile["id"])
	return {
		"id": tile["id"],
		"name": tile["name"],
		"name_zh": tile["name_zh"],
		"kind": tile["kind"],
		"faction": tile["faction"],
		"center": tile["center"],
		"neighbors": tile["neighbors"],
		"units": tile["units"],
		"economy": tile.get("economy", {}),
		"bomb_tokens": int(_bombed_tiles.get(tid, 0)),
		"railway_disabled": bool(_disabled_railways.get(tid, false)),
		"port_disabled": bool(_disabled_ports.get(tid, false)),
	}


# ---------------------------------------------------------------------------
# Camera
# ---------------------------------------------------------------------------

func _fit_zoom() -> float:
	var viewport := get_viewport_rect().size
	return minf(viewport.x / MAP_WIDTH, viewport.y / MAP_HEIGHT)


func _reset_view() -> void:
	_camera.zoom = Vector2.ONE * _fit_zoom()
	_camera.position = Vector2(MAP_WIDTH * 0.5, MAP_HEIGHT * 0.5)
	_clamp_camera()
	_refresh_camera_view()


func _on_viewport_resized() -> void:
	_camera.zoom = Vector2.ONE * maxf(_camera.zoom.x, _fit_zoom())
	_clamp_camera()
	_refresh_camera_view()


func _refresh_camera_view() -> void:
	_overlay.update_view(get_viewport_rect().size.x / _camera.zoom.x, MAP_WIDTH, _camera.zoom.x)
	queue_redraw()
	_railways.queue_redraw()
	_annotations.queue_redraw()
	_screen_labels.queue_redraw()


func _zoom_by(factor: float) -> void:
	_zoom_at(get_viewport().get_mouse_position(), factor)


func _zoom_at(screen_position: Vector2, factor: float) -> void:
	var viewport_center := get_viewport_rect().size * 0.5
	var center := _camera.position
	var current_zoom := _camera.zoom.x
	var target := clampf(current_zoom * factor, _fit_zoom(), MAX_ZOOM)
	if is_equal_approx(target, current_zoom):
		return

	var before := center + (screen_position - viewport_center) / current_zoom
	var after := center + (screen_position - viewport_center) / target
	_camera.zoom = Vector2.ONE * target
	_camera.position += before - after
	_clamp_camera()
	_refresh_camera_view()


## World position (map space) currently drawn at the given screen position.
## Uses the camera position directly: Camera2D caches its canvas transform until
## the next frame, which would make input handling one frame stale.
func _screen_to_world(screen_position: Vector2) -> Vector2:
	return _camera.position + (screen_position - get_viewport_rect().size * 0.5) / _camera.zoom


func _pan_by(screen_delta: Vector2) -> void:
	_camera.position -= screen_delta / _camera.zoom.x
	_clamp_camera()
	queue_redraw()
	_railways.queue_redraw()
	_annotations.queue_redraw()
	_screen_labels.queue_redraw()


func _clamp_camera() -> void:
	var view := get_viewport_rect().size / _camera.zoom
	var half := view * 0.5
	var position := _camera.position

	if view.y >= MAP_HEIGHT:
		position.y = MAP_HEIGHT * 0.5
	else:
		position.y = clampf(position.y, half.y, MAP_HEIGHT - half.y)

	position.x = fposmod(position.x, MAP_WIDTH)
	_camera.position = position


# ---------------------------------------------------------------------------
# Input
# ---------------------------------------------------------------------------

func _unhandled_input(event: InputEvent) -> void:
	if event is InputEventMouseButton:
		var button := event as InputEventMouseButton
		match button.button_index:
			MOUSE_BUTTON_LEFT, MOUSE_BUTTON_RIGHT:
				if button.pressed:
					if _edit_mode and button.button_index == MOUSE_BUTTON_LEFT:
						if (_edit_box_mode or button.alt_pressed) and not _selected_id.is_empty():
							_edit_box_active = true
							_edit_box_start = button.position
							_edit_box_end = button.position
							_annotations.queue_redraw()
							_screen_labels.queue_redraw()
							get_viewport().set_input_as_handled()
							return
						if _try_begin_edit_drag(button.position):
							get_viewport().set_input_as_handled()
							return
					_press_position = button.position
					_press_button = button.button_index
					_pressing = true
					_dragging = false
				else:
					if _refit_box_active and button.button_index == MOUSE_BUTTON_LEFT:
						_finish_refit_box_select()
						_pressing = false
						_dragging = false
						_press_button = MOUSE_BUTTON_NONE
						get_viewport().set_input_as_handled()
						return
					if _edit_box_active and button.button_index == MOUSE_BUTTON_LEFT:
						_finish_edit_box_delete()
						get_viewport().set_input_as_handled()
						return
					if _edit_drag_active and button.button_index == MOUSE_BUTTON_LEFT:
						_finish_edit_drag()
						get_viewport().set_input_as_handled()
						return
					if (
						_pressing
						and not _dragging
						and button.button_index == _press_button
						and button.position.distance_to(_press_position) < DRAG_THRESHOLD
					):
						if button.button_index == MOUSE_BUTTON_LEFT:
							_select_at(button.position, button.ctrl_pressed or Input.is_key_pressed(KEY_CTRL))
						elif _edit_mode:
							_try_delete_edit_vertex(button.position)
						elif _can_reorganize_units():
							if not _try_right_click_split_unit(button.position) and current_phase == "PLANNING":
								_select_at(button.position, false)
						elif current_phase == "PLANNING":
							_select_at(button.position, false)
					_pressing = false
					_dragging = false
					_press_button = MOUSE_BUTTON_NONE
			MOUSE_BUTTON_WHEEL_UP:
				if button.pressed:
					_zoom_at(button.position, 1.15)
					get_viewport().set_input_as_handled()
			MOUSE_BUTTON_WHEEL_DOWN:
				if button.pressed:
					_zoom_at(button.position, 1.0 / 1.15)
					get_viewport().set_input_as_handled()

	elif event is InputEventMouseMotion:
		var motion := event as InputEventMouseMotion
		if _refit_box_active:
			_refit_box_end = motion.position
			_screen_labels.queue_redraw()
			get_viewport().set_input_as_handled()
			return
		if _edit_box_active:
			_edit_box_end = motion.position
			_annotations.queue_redraw()
			_screen_labels.queue_redraw()
			get_viewport().set_input_as_handled()
			return
		if _edit_drag_active:
			_update_edit_drag(motion.position)
			get_viewport().set_input_as_handled()
			return
		if _pressing and _press_button != MOUSE_BUTTON_NONE:
			if (
				not _edit_mode
				and _can_reorganize_units()
				and _press_button == MOUSE_BUTTON_LEFT
				and motion.ctrl_pressed
				and motion.position.distance_to(_press_position) >= DRAG_THRESHOLD
			):
				_refit_box_active = true
				_refit_box_start = _press_position
				_refit_box_end = motion.position
				_screen_labels.queue_redraw()
				get_viewport().set_input_as_handled()
				return
			if not _dragging and motion.position.distance_to(_press_position) >= DRAG_THRESHOLD:
				_dragging = true
				if not _hovered_stacked_unit.is_empty() or not _hovered_compact_key.is_empty():
					_hovered_stacked_unit = {}
					_hovered_compact_key = ""
					_screen_labels.queue_redraw()
			if _dragging:
				_pan_by(motion.relative)
				get_viewport().set_input_as_handled()
		else:
			if _edit_mode:
				_update_edit_hover(motion.position)
			_update_hover()

	elif event is InputEventKey:
		var key := event as InputEventKey
		if not key.pressed or key.echo or key.alt_pressed or key.meta_pressed:
			return
		if key.ctrl_pressed:
			if _edit_mode and key.keycode == KEY_Z:
				undo_tile_edit()
				get_viewport().set_input_as_handled()
			return
		match key.keycode:
			KEY_R, KEY_HOME:
				_reset_view()
			KEY_PLUS, KEY_EQUAL, KEY_KP_ADD:
				zoom_in()
			KEY_MINUS, KEY_KP_SUBTRACT:
				zoom_out()
			_:
				return
		get_viewport().set_input_as_handled()


func get_planning_orders() -> Array[Dictionary]:
	if not _planning_orders_by_country.has(selected_country_id):
		var empty_orders: Array[Dictionary] = []
		_planning_orders_by_country[selected_country_id] = empty_orders
	return _planning_orders_by_country[selected_country_id]


func remove_planning_order(index: int) -> void:
	var orders := get_planning_orders()
	if index < 0 or index >= orders.size():
		return
	orders.remove_at(index)
	_screen_labels.queue_redraw()
	planning_orders_changed.emit(orders)


func reorder_planning_order(from_index: int, to_index: int) -> void:
	var orders := get_planning_orders()
	if from_index < 0 or from_index >= orders.size():
		return
	if to_index < 0 or to_index >= orders.size() or from_index == to_index:
		return
	var moved: Dictionary = orders[from_index]
	orders.remove_at(from_index)
	orders.insert(to_index, moved)
	planning_orders_changed.emit(orders)


func vote_surrender(cid: String, vote_id: String, approve: bool) -> void:
	if game_winner.is_empty() and ((is_solo_mode and not solo_ai) or owned_country_ids.has(cid)):
		_game_client.vote_surrender(cid, vote_id, approve)


func choose_neutral_defender(defender: String) -> void:
	_game_client.choose_neutral_defender(defender, match_version)


func can_break_pact() -> bool:
	return (
		pact_active and current_phase == "PLANNING" and game_winner.is_empty()
		and selected_country_id in ["JPN", "SOV"]
		and ((is_solo_mode and not solo_ai) or owned_country_ids.has(selected_country_id))
	)


func break_soviet_japanese_pact(country_id: String) -> void:
	if country_id == selected_country_id and can_break_pact():
		_game_client.break_soviet_japanese_pact(country_id)


func is_planning_confirmed() -> bool:
	return bool(_planning_confirmed_by_country.get(selected_country_id, false))


func is_country_planning_confirmed(country_id: String) -> bool:
	return bool(_planning_confirmed_by_country.get(country_id, false))


func confirm_planning(oil_bid: int) -> void:
	_planning_confirmed_by_country[selected_country_id] = true
	_selected_unit = {}
	if not _refit_selected_units.is_empty():
		_refit_selected_units.clear()
		refit_selection_changed.emit(_refit_selected_units)
	_screen_labels.queue_redraw()
	unit_selected.emit(_selected_unit)
	var orders := get_planning_orders().duplicate(true)
	_game_client.submit_planning(selected_country_id, maxi(0, oil_bid), orders)
	planning_confirmed.emit(maxi(0, oil_bid), orders)


func cancel_planning_confirmation() -> void:
	if not pending_turn_order_country.is_empty():
		return
	_planning_confirmed_by_country[selected_country_id] = false
	_game_client.cancel_planning(selected_country_id)
	planning_orders_changed.emit(get_planning_orders())


func pick_turn_order_slot(slot_index: int) -> void:
	if pending_turn_order_country.is_empty():
		return
	if pending_turn_order_country != selected_country_id:
		return
	_game_client.pick_turn_order_slot(pending_turn_order_country, slot_index)


func get_active_orders_country() -> String:
	return selected_country_id


func get_orders_for_display() -> Array:
	if current_phase == "MOVEMENT":
		if selected_country_id != active_movement_country:
			return []
		var raw: Variant = server_planning_orders.get(active_movement_country, [])
		return raw if raw is Array else []
	return get_planning_orders()


func get_movement_order_states() -> Array:
	var target_cid := active_movement_country if (current_phase == "MOVEMENT" and not active_movement_country.is_empty()) else selected_country_id
	var raw: Variant = movement_order_states.get(target_cid, [])
	return raw if raw is Array else []


func execute_next_movement_order() -> void:
	var states := get_movement_order_states()
	for idx in range(states.size()):
		if str(states[idx]) == "pending":
			execute_movement_order(idx)
			return


func execute_movement_order(order_index: int, leave_strength: Dictionary = {}) -> void:
	if current_phase != "MOVEMENT" or active_movement_country.is_empty():
		return
	if active_movement_country != selected_country_id:
		return
	var states := get_movement_order_states()
	if order_index < 0 or order_index >= states.size():
		return
	if str(states[order_index]) == "pending":
		var key_str: String = str(order_index)
		if leave_strength.is_empty() and movement_pin_info.has(key_str):
			var p_v: Variant = movement_pin_info[key_str]
			if p_v is Dictionary:
				var p_info: Dictionary = p_v
				var str_v: Variant = p_info.get("strength", {})
				var str_map: Dictionary = str_v if str_v is Dictionary else {}
				var distinct_types := 0
				for k in str_map.keys():
					if int(str_map.get(k, 0)) > 0:
						distinct_types += 1
				if distinct_types >= 2 and not bool(p_info.get("no_command_token", false)):
					pin_leave_choice_requested.emit(order_index, p_info)
					return
		_game_client.execute_movement_order(selected_country_id, order_index, leave_strength)


func _on_movement_pin_choice(info: Dictionary) -> void:
	if info.get("country_id") == selected_country_id and int(info["version"]) == match_version:
		pin_leave_choice_requested.emit(int(info["order_index"]), info)


func _on_movement_route_choice(info: Dictionary) -> void:
	if info.get("country_id") == selected_country_id and int(info["version"]) == match_version:
		route_choice_requested.emit(int(info["order_index"]), info)


func resume_routed_order(cid: String, order_index: int, version: int, path: Array) -> void:
	if selected_country_id != cid or active_movement_country != cid or match_version != version:
		match_error.emit("局面已变化，请重新执行移动指令。")
		return
	var clean_path: Array[String] = []
	for t in path:
		clean_path.append(str(t))
	_game_client.execute_movement_order(cid, order_index, {}, {}, version, clean_path)


func resume_pinned_order(cid: String, order_index: int, version: int, choices: Dictionary, path: Array = []) -> void:
	if selected_country_id != cid or active_movement_country != cid or match_version != version:
		match_error.emit("局面已变化，请重新执行移动指令。")
		return
	# JSON numbers received from the server are floats in Godot.
	for strength in choices.values():
		for troop in strength:
			strength[troop] = int(strength[troop])
	var clean_path: Array[String] = []
	for t in path:
		clean_path.append(str(t))
	_game_client.execute_movement_order(cid, order_index, {}, choices, version, clean_path)


func get_selected_unit() -> Dictionary:
	return _selected_unit.duplicate(true)


func has_planning_order(unit_id: String) -> bool:
	for order in get_planning_orders():
		if str(order.get("unit_id", "")) == unit_id:
			return true
	return false


func _issue_selected_order(target_id: String) -> bool:
	var uid := str(_selected_unit.get("id", ""))
	if uid.is_empty() or str(_selected_unit.get("country_id", "")) != selected_country_id:
		return false
	if has_planning_order(uid):
		match_error.emit("该部队已有指令，请先撤销原指令。")
		return false
	var orders := get_planning_orders()
	if orders.size() >= get_max_planning_orders():
		return false
	orders.append({
		"country_id": selected_country_id,
		"unit_id": uid,
		"unit_type": str(_selected_unit.get("unit_type", "")),
		"from_tile_id": str(_selected_unit.get("tile_id", "")),
		"to_tile_id": target_id,
	})
	planning_orders_changed.emit(orders)
	_selected_unit = {}
	_screen_labels.queue_redraw()
	unit_selected.emit(_selected_unit)
	return true


func issue_stay_in_place_order() -> bool:
	if _edit_mode or current_phase != "PLANNING" or is_planning_confirmed() or _selected_unit.is_empty():
		return false
	var utype: String = str(_selected_unit.get("unit_type", ""))
	if utype not in ["air_force", "navy"]:
		return false
	var tid: String = str(_selected_unit.get("tile_id", ""))
	var tile: Dictionary = get_tile(tid)
	if tile.is_empty():
		return false
	if utype == "navy" and str(tile.get("kind", "")) != "sea":
		return false
	return _issue_selected_order(tid)


func skip_movement_order(order_index: int) -> void:
	if current_phase != "MOVEMENT" or active_movement_country.is_empty():
		return
	if active_movement_country != selected_country_id:
		return
	var states := get_movement_order_states()
	if order_index < 0 or order_index >= states.size():
		return
	if str(states[order_index]) == "pending":
		_game_client.skip_movement_order(selected_country_id, order_index)


func is_carrier_fleet_available(country_id: String, unit_id: String) -> bool:
	for entry in carrier_pending_fleets:
		if entry is Dictionary and str(entry.get("country_id", "")) == country_id and str(entry.get("unit_id", "")) == unit_id:
			return true
	return false


func find_unit(country_id: String, unit_id: String) -> Dictionary:
	for tile in _tiles:
		var u_list: Array = tile.get("units", [])
		for u_v in u_list:
			if u_v is Dictionary:
				var u: Dictionary = u_v
				if str(u.get("country_id", "")) == country_id and str(u.get("id", "")) == unit_id:
					return u.duplicate(true)
	return {}


func focus_tile(tile_id: String) -> bool:
	var tile: Dictionary = get_tile(tile_id)
	if tile.is_empty():
		return false
	var label_ll: Vector2 = tile["label"]
	_camera.position = lonlat_to_map(label_ll.x, label_ll.y)
	if _camera.zoom.x < 0.65:
		var target_z: float = clampf(0.65, _fit_zoom(), MAX_ZOOM)
		_camera.zoom = Vector2(target_z, target_z)
	_clamp_camera()
	_refresh_camera_view()
	_flash_times[tile_id] = 0.0
	_screen_labels.queue_redraw()
	return true


func focus_and_select_unit(country_id: String, unit_id: String) -> bool:
	var u: Dictionary = find_unit(country_id, unit_id)
	if u.is_empty():
		return false
	var tid: String = str(u.get("tile_id", ""))
	var tile: Dictionary = get_tile(tid)
	if tile.is_empty():
		return false
	var label_ll: Vector2 = tile["label"]
	_camera.position = lonlat_to_map(label_ll.x, label_ll.y)
	if _camera.zoom.x < 0.65:
		var target_z: float = clampf(0.65, _fit_zoom(), MAX_ZOOM)
		_camera.zoom = Vector2(target_z, target_z)
	_clamp_camera()
	_refresh_camera_view()
	_selected_unit = u
	_flash_times[tid] = 0.0
	_screen_labels.queue_redraw()
	unit_selected.emit(_selected_unit)
	return true


func finish_carrier_phase() -> void:
	if current_phase == "CARRIER_AIRCRAFT" and not selected_country_id.is_empty():
		_game_client.finish_carrier_phase(selected_country_id)


func finish_combat_phase() -> void:
	if current_phase == "COMBAT" and not selected_country_id.is_empty():
		_game_client.finish_combat_phase(selected_country_id)


func append_battle_report(report: Dictionary) -> void:
	if _game_client != null:
		_game_client.append_battle_report(report)


func execute_sea_raid(sea_tile_id: String, assignments: Dictionary = {}) -> void:
	if current_phase == "COMBAT" and _game_client != null:
		_game_client.execute_sea_raid(sea_tile_id, assignments)


func get_refit_selected_units() -> Array[Dictionary]:
	return _refit_selected_units.duplicate(true)


func clear_refit_selection() -> void:
	_refit_selected_units.clear()
	_screen_labels.queue_redraw()
	refit_selection_changed.emit(_refit_selected_units)


func get_refit_pending_air_entry(country_id: String, unit_id: String) -> Dictionary:
	for entry in refit_pending_air:
		if entry is Dictionary and str(entry.get("country_id", "")) == country_id and str(entry.get("unit_id", "")) == unit_id:
			return entry
	return {}


func undo_air_action(unit_id: String) -> void:
	if current_phase in ["CARRIER_AIRCRAFT", "REFIT_DEPLOY"] and not selected_country_id.is_empty():
		_game_client.undo_air_action(selected_country_id, unit_id)


func land_air_unit(unit_id: String, to_tile_id: String) -> void:
	if current_phase == "REFIT_DEPLOY" and not selected_country_id.is_empty():
		_game_client.land_air_unit(selected_country_id, unit_id, to_tile_id)


func _can_reorganize_units() -> bool:
	return not selected_country_id.is_empty() and (
		current_phase == "REFIT_DEPLOY"
		or (current_phase == "PLANNING" and not is_planning_confirmed() and pending_turn_order_country.is_empty())
	)


func merge_units(source_unit_id: String, target_unit_id: String) -> void:
	if _can_reorganize_units():
		if current_phase == "PLANNING":
			var orders := get_planning_orders()
			var changed := false
			for i in range(orders.size() - 1, -1, -1):
				if str(orders[i].get("unit_id", "")) == source_unit_id:
					orders.remove_at(i)
					changed = true
			if changed:
				planning_orders_changed.emit(orders)
		_game_client.merge_units(selected_country_id, source_unit_id, target_unit_id)


func split_unit(source_unit_id: String, split_strength: Dictionary) -> void:
	if _can_reorganize_units():
		_game_client.split_unit(selected_country_id, source_unit_id, split_strength)


func finish_refit_phase() -> void:
	if current_phase == "REFIT_DEPLOY" and not selected_country_id.is_empty():
		_game_client.finish_refit_phase(selected_country_id)


func resolve_morale() -> void:
	if current_phase == "MORALE" and not selected_country_id.is_empty():
		_game_client.resolve_morale(selected_country_id)


func spend_medal_reduce_stress(count: int = 1) -> void:
	if current_phase == "MORALE" and not selected_country_id.is_empty():
		_game_client.spend_medal_reduce_stress(selected_country_id, count)


func spend_medals_reduce_status() -> void:
	if current_phase == "MORALE" and not selected_country_id.is_empty():
		_game_client.spend_medals_reduce_status(selected_country_id)


func discard_morale_resources(payment: Dictionary) -> void:
	if current_phase == "MORALE" and not selected_country_id.is_empty():
		_game_client.discard_morale_resources(selected_country_id, payment)


func desert_morale_troop(unit_id: String, troop: String, count: int = 1) -> void:
	if current_phase == "MORALE" and not selected_country_id.is_empty():
		_game_client.desert_morale_troop(selected_country_id, unit_id, troop, count)


func finish_morale_penalties() -> void:
	if current_phase == "MORALE" and not selected_country_id.is_empty():
		_game_client.finish_morale_penalties(selected_country_id)


func submit_production(units: Dictionary, relief_count: int, relief_payment: Dictionary) -> void:
	if current_phase == "PRODUCTION" and not selected_country_id.is_empty():
		_game_client.submit_production(selected_country_id, units, relief_count, relief_payment)


func cancel_production() -> void:
	if current_phase == "PRODUCTION" and not selected_country_id.is_empty():
		_game_client.cancel_production(selected_country_id)


func execute_trade(neutral_tile_id: String, give_resource: String) -> void:
	if neutral_trade_enabled and current_phase == "PRODUCTION" and not selected_country_id.is_empty():
		_game_client.execute_trade(selected_country_id, neutral_tile_id, give_resource)


func has_production_port(tile_id: String, troop: String) -> bool:
	return troop not in ["BB", "CV", "CR", "SS"] or not get_port_sea_tiles(tile_id).is_empty()


func assign_production_unit(tile_id: String, troop: String, count: int = 1) -> void:
	if current_phase == "PRODUCTION" and not selected_country_id.is_empty():
		if not has_production_port(tile_id, troop):
			match_error.emit("%s 没有通往当前剧本开放海域的港口，无法生产军舰" % tile_id)
			return
		_game_client.assign_production_unit(selected_country_id, tile_id, troop, count)


func unassign_production_unit(tile_id: String, troop: String, count: int = 1) -> void:
	if current_phase == "PRODUCTION" and not selected_country_id.is_empty():
		_game_client.unassign_production_unit(selected_country_id, tile_id, troop, count)


func discard_production_unit(troop: String, count: int = 1) -> void:
	if current_phase == "PRODUCTION" and not selected_country_id.is_empty():
		_game_client.discard_production_unit(selected_country_id, troop, count)


func finish_production_assignment() -> void:
	if current_phase == "PRODUCTION" and not selected_country_id.is_empty():
		_game_client.finish_production_assignment(selected_country_id)


func deploy_create_unit(tile_id: String, deploy_strength: Dictionary) -> void:
	if current_phase == "REFIT_DEPLOY" and not selected_country_id.is_empty():
		_game_client.deploy_create_unit(selected_country_id, tile_id, deploy_strength)


func deploy_add_to_unit(tile_id: String, target_unit_id: String, deploy_strength: Dictionary) -> void:
	if current_phase == "REFIT_DEPLOY" and not selected_country_id.is_empty():
		_game_client.deploy_add_to_unit(selected_country_id, tile_id, target_unit_id, deploy_strength)


func get_producible_tiles_for(country_id: String) -> Array[Dictionary]:
	var country_to_faction := {
		"GER": "Germany", "SOV": "USSR", "USA": "USA", "UK": "UK",
		"ITA": "Italy", "JPN": "Japan", "CHN": "China",
	}
	var fac: String = str(country_to_faction.get(country_id, country_id))
	var out: Array[Dictionary] = []
	for tile in _tiles:
		if not bool(tile.get("scenario_enabled", false)):
			continue
		if str(tile.get("faction", "")) != fac:
			continue
		var econ: Dictionary = tile.get("economy", {})
		if bool(econ.get("can_produce_units", false)):
			out.append(tile)
		elif country_id == "CHN" and str(tile.get("original_faction", "")) == "China" and int(econ.get("victory_points", 0)) > 0:
			out.append(tile)
	return out


func _select_at(screen_position: Vector2, ctrl_pressed: bool = false) -> void:
	var is_ctrl := ctrl_pressed
	if not _edit_mode:
		var conflict_tid := _get_conflict_token_at_screen(screen_position)
		if not conflict_tid.is_empty():
			conflict_tile_selected.emit(conflict_tid)
			return

	if not _edit_mode and current_phase == "REFIT_DEPLOY" and not selected_country_id.is_empty():
		var clicked_air := _get_friendly_unit_at_screen(screen_position)
		if not clicked_air.is_empty():
			var pending_entry := get_refit_pending_air_entry(selected_country_id, str(clicked_air.get("id", "")))
			if not pending_entry.is_empty() and not is_ctrl:
				if not _refit_selected_units.is_empty():
					clear_refit_selection()
				if _is_same_unit(clicked_air, _selected_unit):
					_selected_unit = {}
				else:
					_selected_unit = clicked_air.duplicate()
				_screen_labels.queue_redraw()
				unit_selected.emit(_selected_unit)
				return
			if is_ctrl:
				_ctrl_select_unit(clicked_air)
			else:
				if not _selected_unit.is_empty():
					_selected_unit = {}
					unit_selected.emit(_selected_unit)
				_select_single_refit_unit(clicked_air)
			return
		if not _selected_unit.is_empty():
			var sel_entry := get_refit_pending_air_entry(selected_country_id, str(_selected_unit.get("id", "")))
			if not sel_entry.is_empty():
				var dest_tile := get_tile_at_map_point(to_local(_screen_to_world(screen_position)))
				var dest_id := str(dest_tile.get("id", ""))
				var valid_tiles: Array = sel_entry.get("valid_tiles", [])
				if not dest_id.is_empty() and valid_tiles.has(dest_id):
					land_air_unit(str(_selected_unit.get("id", "")), dest_id)
					_selected_unit = {}
					_screen_labels.queue_redraw()
					unit_selected.emit(_selected_unit)
					return
		if not is_ctrl and not _refit_selected_units.is_empty():
			clear_refit_selection()

	if not _edit_mode and current_phase == "CARRIER_AIRCRAFT" and not selected_country_id.is_empty():
		var clicked_unit := _get_friendly_unit_at_screen(screen_position)
		if not clicked_unit.is_empty() and is_carrier_fleet_available(selected_country_id, str(clicked_unit.get("id", ""))):
			if _is_same_unit(clicked_unit, _selected_unit):
				_selected_unit = {}
			else:
				_selected_unit = clicked_unit.duplicate()
			_screen_labels.queue_redraw()
			unit_selected.emit(_selected_unit)
			return
		if not _selected_unit.is_empty():
			var dest_tile := get_tile_at_map_point(to_local(_screen_to_world(screen_position)))
			var dest_id := str(dest_tile.get("id", ""))
			var src_id := str(_selected_unit.get("tile_id", ""))
			var src_tile := get_tile(src_id)
			var neighbors: Array = src_tile.get("neighbors", [])
			if not dest_id.is_empty() and str(dest_tile.get("kind", "")) != "impassable" and (dest_id == src_id or neighbors.has(dest_id)):
				_game_client.dispatch_carrier_aircraft(selected_country_id, str(_selected_unit.get("id", "")), dest_id)
				_selected_unit = {}
				_screen_labels.queue_redraw()
				unit_selected.emit(_selected_unit)
				return

	if not _edit_mode and current_phase == "PLANNING" and not selected_country_id.is_empty() and not is_planning_confirmed():
		var clicked_unit := _get_friendly_unit_at_screen(screen_position)
		if not clicked_unit.is_empty():
			if is_ctrl and pending_turn_order_country.is_empty():
				_ctrl_select_unit(clicked_unit)
				return
			if not _refit_selected_units.is_empty():
				clear_refit_selection()
			if _is_same_unit(clicked_unit, _selected_unit):
				_selected_unit = {}
			else:
				_selected_unit = clicked_unit.duplicate()
			_screen_labels.queue_redraw()
			unit_selected.emit(_selected_unit)
			return
		if not is_ctrl and not _refit_selected_units.is_empty():
			clear_refit_selection()

	var point := to_local(_screen_to_world(screen_position))
	var tile := get_tile_at_map_point(point)
	var id := str(tile.get("id", ""))

	var sel_type: String = str(_selected_unit.get("unit_type", ""))
	var allow_same_tile: bool = sel_type in ["air_force", "navy"]
	if (
		not _edit_mode
		and current_phase == "PLANNING"
		and not is_planning_confirmed()
		and not _selected_unit.is_empty()
		and id != ""
		and (id != str(_selected_unit.get("tile_id", "")) or allow_same_tile)
		and (sel_type != "navy" or str(tile.get("kind", "")) == "sea")
	):
		_issue_selected_order(id)

	if not _edit_mode and current_phase == "PRODUCTION" and not selected_production_troop.is_empty() and id != "":
		var pool_c: Variant = production_pool.get(selected_country_id, {})
		if pool_c is Dictionary and int(pool_c.get(selected_production_troop, 0)) > 0:
			assign_production_unit(id, selected_production_troop, 1)

	var previous := _selected_id
	var prev_neighbors := _edit_neighbor_ids.keys()
	_selected_id = id
	_update_edit_neighbor_ids()
	if id != "":
		_flash_times[id] = 0.0
	_refresh_tile_style(previous)
	_refresh_tile_style(id)
	for nb_id in prev_neighbors:
		_refresh_tile_style(str(nb_id))
	for nb_id in _edit_neighbor_ids.keys():
		_refresh_tile_style(str(nb_id))
	tile_selected.emit(_tile_info(tile))
	if _edit_mode:
		_edit_hover_handle = {}
		_annotations.queue_redraw()
		_emit_edit_state()


func _get_conflict_token_at_screen(screen_position: Vector2) -> String:
	for index in range(_drawn_conflict_tokens.size() - 1, -1, -1):
		var entry: Dictionary = _drawn_conflict_tokens[index]
		var rect: Rect2 = entry["rect"]
		if rect.has_point(screen_position):
			return str(entry["tile_id"])
	return ""


func get_port_sea_tiles(land_tile_id: String) -> Array[String]:
	var result: Array[String] = []
	for entry in _ports_by_land.get(land_tile_id, []):
		if entry is Dictionary:
			var sid: String = str(entry.get("sea_tile", ""))
			var sea := get_tile(sid)
			if sea.get("kind") == "sea" and sea.get("scenario_enabled", false) and not result.has(sid):
				result.append(sid)
	return result


func get_sea_port_support(sea_tile_id: String) -> Dictionary:
	var support := {"axis": false, "allies": false}
	var axis_factions := ["Germany", "Italy", "Japan"]
	var allied_factions := ["USA", "UK", "USSR", "China"]
	var faction_to_cid := {
		"Germany": "GER", "Italy": "ITA", "Japan": "JPN",
		"USSR": "SOV", "USA": "USA", "UK": "UK", "China": "CHN",
	}
	for lid in _ports_by_land:
		if bool(_disabled_ports.get(str(lid), false)):
			continue
		for entry in _ports_by_land[lid]:
			if str(entry.get("sea_tile", "")) == sea_tile_id:
				var ltile := get_tile(str(lid))
				var fac := str(ltile.get("faction", ""))
				var owner_cid: String = str(faction_to_cid.get(fac, ""))
				if not owner_cid.is_empty():
					var m_info := get_country_morale(owner_cid)
					if not (str(m_info.get("status", "start")) in ["start", "labor_and_civil_unrest"]):
						continue
				if fac in axis_factions:
					support["axis"] = true
				elif fac in allied_factions:
					support["allies"] = true
	return support


func get_battle_participants(tile_id: String) -> Dictionary:
	var tile := get_tile(tile_id)
	if tile.is_empty() or bool(tile.get("conflict_flipped", false)):
		return {}
	var is_sea := str(tile.get("kind", "")) == "sea"
	var participants: Array[Dictionary] = []
	for u in tile.get("units", []):
		if not (u is Dictionary):
			continue
		if bool(u.get("is_pending_production", false)):
			continue
		if is_sea and str(u.get("unit_type", "")) == "army":
			continue
		participants.append(u.duplicate(true))
	var t_info := _tile_info(tile)
	t_info["port_support"] = get_sea_port_support(tile_id) if is_sea else {"axis": false, "allies": false}
	t_info["port_raid_targets"] = get_sea_port_raid_targets(tile_id) if is_sea else []
	return {
		"tile": t_info,
		"is_sea": is_sea,
		"units": participants,
	}


func get_sea_port_raid_targets(sea_tile_id: String) -> Array[Dictionary]:
	var targets: Array[Dictionary] = []
	var faction_to_cid := {
		"Germany": "GER", "USSR": "SOV", "USA": "USA", "UK": "UK",
		"Italy": "ITA", "Japan": "JPN", "China": "CHN",
	}
	for lid in _ports_by_land:
		# Loss of port advantage does not deactivate coastal convoys.
		var ltile := get_tile(str(lid))
		var fac := str(ltile.get("faction", ""))
		var owner_cid: String = str(faction_to_cid.get(fac, fac))
		if owner_cid.is_empty() or owner_cid == "Neutral":
			continue
		for entry in _ports_by_land[lid]:
			if str(entry.get("sea_tile", "")) == sea_tile_id:
				var p_res_v: Variant = entry.get("resources", {})
				var p_res: Dictionary = p_res_v if p_res_v is Dictionary else {}
				if int(p_res.get("oil", 0)) + int(p_res.get("iron", 0)) + int(p_res.get("osr", 0)) <= 0:
					continue
				targets.append({
					"owner": owner_cid,
					"label": "%s港口" % str(lid),
					"resources": p_res,
				})
	for ce in _convoys_by_sea.get(sea_tile_id, []):
		if ce is Dictionary:
			var c_res_v: Variant = ce.get("resources", {})
			var c_res: Dictionary = c_res_v if c_res_v is Dictionary else {}
			if int(c_res.get("oil", 0)) + int(c_res.get("iron", 0)) + int(c_res.get("osr", 0)) <= 0:
				continue
			targets.append({
				"owner": str(ce.get("country_id", "")),
				"label": "%s护航" % str(ce.get("country_id", "")),
				"resources": c_res,
			})
	return targets


func _get_friendly_unit_at_screen(screen_position: Vector2) -> Dictionary:
	for index in range(_drawn_unit_cards.size() - 1, -1, -1):
		var card: Dictionary = _drawn_unit_cards[index]
		var unit: Dictionary = card["unit"]
		if bool(unit.get("is_pending_production", false)):
			continue
		if str(unit.get("country_id", "")) != selected_country_id:
			continue
		var polygon: PackedVector2Array = card["polygon"]
		if Geometry2D.is_point_in_polygon(screen_position, polygon):
			return unit
	return {}


static func _is_same_unit(a: Dictionary, b: Dictionary) -> bool:
	if a.is_empty() or b.is_empty():
		return false
	return a.get("country_id") == b.get("country_id") and a.get("id") == b.get("id")


# ---------------------------------------------------------------------------
# Drawing
# ---------------------------------------------------------------------------

func _visible_world_rect() -> Rect2:
	var size := get_viewport_rect().size / _camera.zoom
	var center := _camera.get_screen_center_position()
	return Rect2(center - size * 0.5, size)


func _draw() -> void:
	if _texture == null:
		return

	var view := _visible_world_rect()
	var copy_from := int(floor(view.position.x / MAP_WIDTH)) - 1
	var copy_to := int(ceil(view.end.x / MAP_WIDTH)) + 1

	for copy in range(copy_from, copy_to + 1):
		_draw_basemap(float(copy) * MAP_WIDTH)


func _draw_railways() -> void:
	if _railway_edges.is_empty():
		return
	var view := _visible_world_rect()
	var copy_from := int(floor(view.position.x / MAP_WIDTH)) - 1
	var copy_to := int(ceil(view.end.x / MAP_WIDTH)) + 1
	var zoom := _camera.zoom.x
	var outer_width := clampf(3.4 / zoom, 0.8, 8.0)
	var inner_width := clampf(1.6 / zoom, 0.4, 4.0)
	var dash_len := clampf(5.5 / zoom, 2.0, 14.0)

	for edge in _railway_edges:
		var tile_a: Dictionary = _tiles_by_id.get(str(edge[0]), {})
		var tile_b: Dictionary = _tiles_by_id.get(str(edge[1]), {})
		if tile_a.is_empty() or tile_b.is_empty():
			continue
		var label_a: Vector2 = tile_a["label"]
		var label_b: Vector2 = tile_b["label"]
		var p_a := lonlat_to_map(label_a.x, label_a.y)
		var p_b := lonlat_to_map(label_b.x, label_b.y)
		p_b.x = p_a.x + wrapf(p_b.x - p_a.x, -MAP_WIDTH * 0.5, MAP_WIDTH * 0.5)

		var active: bool = _edit_mode or (bool(tile_a["scenario_enabled"]) and bool(tile_b["scenario_enabled"]))
		var disrupted: bool = bool(_disabled_railways.get(str(tile_a["id"]), false)) or bool(_disabled_railways.get(str(tile_b["id"]), false))
		var alpha := 0.90 if active else 0.25
		var outer_color := Color(0.06, 0.08, 0.11, alpha)
		var inner_color := Color(0.88, 0.34, 0.34, alpha) if disrupted else Color(0.93, 0.90, 0.80, alpha)

		var seg_rect := Rect2(p_a, Vector2.ZERO).expand(p_b).grow(outer_width * 2.0)
		for copy in range(copy_from, copy_to + 1):
			var offset := Vector2(float(copy) * MAP_WIDTH, 0.0)
			var shifted_rect := seg_rect
			shifted_rect.position += offset
			if not view.intersects(shifted_rect):
				continue
			var a := p_a + offset
			var b := p_b + offset
			_railways.draw_line(a, b, outer_color, outer_width, true)
			_railways.draw_dashed_line(a, b, inner_color, inner_width, dash_len, true, true)

	_draw_straits(view, copy_from, copy_to, zoom)


func _draw_straits(view: Rect2, copy_from: int, copy_to: int, zoom: float) -> void:
	if _strait_edges.is_empty():
		return
	var line_width := clampf(2.6 / zoom, 0.8, 7.0)
	var dash_len := clampf(6.0 / zoom, 2.0, 14.0)
	var cap_radius := clampf(3.6 / zoom, 1.0, 8.0)

	for edge in _strait_edges:
		var tile_a: Dictionary = _tiles_by_id.get(str(edge["a"]), {})
		var tile_b: Dictionary = _tiles_by_id.get(str(edge["b"]), {})
		if tile_a.is_empty() or tile_b.is_empty():
			continue
		var from_ll: Vector2 = edge["from"]
		var to_ll: Vector2 = edge["to"]
		var p_a := lonlat_to_map(from_ll.x, from_ll.y)
		var p_b := lonlat_to_map(to_ll.x, to_ll.y)
		p_b.x = p_a.x + wrapf(p_b.x - p_a.x, -MAP_WIDTH * 0.5, MAP_WIDTH * 0.5)

		var active: bool = _edit_mode or (bool(tile_a["scenario_enabled"]) and bool(tile_b["scenario_enabled"]))
		var alpha := 0.94 if active else 0.32
		var strait_bg := Color(0.08, 0.05, 0.04, alpha * 0.85)
		var strait_fg := Color(1.0, 0.58, 0.20, alpha)

		var seg_rect := Rect2(p_a, Vector2.ZERO).expand(p_b).grow(cap_radius * 2.0)
		for copy in range(copy_from, copy_to + 1):
			var offset := Vector2(float(copy) * MAP_WIDTH, 0.0)
			var shifted_rect := seg_rect
			shifted_rect.position += offset
			if not view.intersects(shifted_rect):
				continue
			var a := p_a + offset
			var b := p_b + offset
			_railways.draw_line(a, b, strait_bg, line_width * 1.6, true)
			_railways.draw_dashed_line(a, b, strait_fg, line_width, dash_len, true, true)
			_railways.draw_circle(a, cap_radius, strait_fg)
			_railways.draw_circle(b, cap_radius, strait_fg)


func _draw_annotations() -> void:
	var view := _visible_world_rect()
	var copy_from := int(floor(view.position.x / MAP_WIDTH)) - 1
	var copy_to := int(ceil(view.end.x / MAP_WIDTH)) + 1
	_draw_edit_overlay(view, copy_from, copy_to)


func _draw_basemap(offset: float) -> void:
	if _texture == null:
		return

	if _basemap_projection == "linear":
		var south_offset := _basemap_south_offset / 180.0 * MAP_HEIGHT
		draw_texture_rect(_texture, Rect2(offset, south_offset, MAP_WIDTH, MAP_HEIGHT), false)
		return

	# Re-project a Miller basemap back onto equirectangular latitudes by drawing
	# it in horizontal strips, so the lon/lat tiles line up with its coastlines.
	var texture_height := float(_texture.get_height())
	var texture_width := float(_texture.get_width())
	var top_y := _miller_y(_basemap_lat_top)
	var bottom_y := _miller_y(_basemap_lat_bottom)
	var strips := maxi(8, basemap_strips)
	var previous_lat := _basemap_lat_top

	for index in range(strips):
		var next_lat := _miller_lat(lerp(top_y, bottom_y, float(index + 1) / float(strips)))
		var y0 := (90.0 - previous_lat) / 180.0 * MAP_HEIGHT
		var y1 := (90.0 - next_lat) / 180.0 * MAP_HEIGHT
		var strip_height := texture_height / float(strips)
		var source := Rect2(
			0.0,
			float(index) * strip_height - 0.5,
			texture_width,
			strip_height + 1.0
		)
		draw_texture_rect_region(
			_texture,
			Rect2(offset, y0 - 0.5, MAP_WIDTH, (y1 - y0) + 1.0),
			source
		)
		previous_lat = next_lat


static func _miller_y(lat_degrees: float) -> float:
	var phi := deg_to_rad(clampf(lat_degrees, -89.9, 89.9))
	return 1.25 * log(tan(PI * 0.25 + 0.4 * phi))


static func _miller_lat(y: float) -> float:
	return rad_to_deg((atan(exp(y / 1.25)) - PI * 0.25) / 0.4)


func _effective_tile_faction_key(tile_id: String, faction: String) -> String:
	if faction == "Neutral" and _neutrals_by_tile.has(tile_id):
		var n_entry: Variant = _neutrals_by_tile[tile_id]
		if n_entry is Dictionary and bool(n_entry.get("pro_allied", false)):
			return "ProAlliedNeutral"
	return faction


func _tile_palette(tile: Dictionary) -> Dictionary:
	if not tile["scenario_enabled"] and not _edit_mode:
		return INACTIVE_PALETTE
	var fkey := _effective_tile_faction_key(str(tile.get("id", "")), str(tile.get("faction", "Neutral")))
	return FACTION_PALETTES.get(fkey, FACTION_PALETTES["Neutral"])


func _refresh_all_tile_styles() -> void:
	for tile in _tiles:
		_refresh_tile_style(str(tile["id"]))


func _refresh_tile_style(id: String) -> void:
	var tile := get_tile(id)
	if tile.is_empty():
		return
	var palette := _tile_palette(tile)
	var fill: Color = palette["fill"]
	var border: Color = palette["border"]

	var hovered := id == _hovered_id
	var selected := id == _selected_id
	var edit_neighbor := _edit_mode and not selected and _edit_neighbor_ids.has(id)
	var flash := _flash_strength(id)

	if edit_neighbor:
		fill = fill.lerp(EDIT_NEIGHBOR_FILL, 0.58)
		fill.a = maxf(fill.a, EDIT_NEIGHBOR_FILL.a)
		border = EDIT_NEIGHBOR_BORDER
	if hovered:
		fill.a = maxf(fill.a, minf(fill.a + 0.10, 0.42))
		border = border.lightened(0.15)
	if selected:
		if _edit_mode:
			fill = fill.lerp(EDIT_SELECTED_FILL, 0.65)
			fill.a = maxf(fill.a, EDIT_SELECTED_FILL.a)
			border = EDIT_SELECTED_BORDER
		else:
			fill.a = maxf(fill.a, minf(fill.a + 0.14, 0.48))
			border = border.lightened(0.30)
	if flash > 0.0:
		var highlight := FLASH_COLOR if tile["scenario_enabled"] else Color("d2d2d2")
		highlight.a = fill.a
		fill = fill.lerp(highlight, flash * 0.85)
		border = border.lerp(Color(highlight, 1.0), flash)

	var border_width := BORDER_PIXELS_ACTIVE if (hovered or selected) else (2.1 if edit_neighbor else BORDER_PIXELS)
	_overlay.set_tile_style(id, fill, border, border_width)


func _draw_screen_labels() -> void:
	# Keep the halo geometry in sync with labels. The shader animates it without redrawing the map.
	RenderingServer.canvas_item_clear(_conflict_glows.get_canvas_item())
	_drawn_unit_cards.clear()
	_drawn_compact_badges.clear()
	_drawn_conflict_tokens.clear()
	var viewport := get_viewport_rect()
	var cull_rect := viewport.grow(140.0)
	var world_view := _visible_world_rect()
	var copy_from := int(floor(world_view.position.x / MAP_WIDTH)) - 1
	var copy_to := int(ceil(world_view.end.x / MAP_WIDTH)) + 1
	for tile in _render_order:
		if not _labels_visible and tile["units"].is_empty():
			continue
		var label: Vector2 = tile["label"]
		var center := lonlat_to_map(label.x, label.y)
		for copy in range(copy_from, copy_to + 1):
			var world := center + Vector2(float(copy) * MAP_WIDTH, 0.0)
			var screen := ((world - _camera.position) * _camera.zoom + viewport.size * 0.5).round()
			if cull_rect.has_point(screen):
				_draw_tile_label(tile, screen)

	_draw_coastline_ports(viewport, copy_from, copy_to)
	_draw_planning_order_arrows(viewport.size, copy_from, copy_to)
	_draw_hovered_stacked_unit_tooltip(viewport.size)
	_draw_refit_selection_overlay()
	_draw_edit_box_rect()


func _draw_planning_order_arrows(viewport_size: Vector2, copy_from: int, copy_to: int) -> void:
	if _edit_mode or current_phase != "PLANNING" or selected_country_id.is_empty():
		return
	var orders := get_planning_orders()
	if orders.is_empty():
		return
	var font := ThemeDB.fallback_font
	for ord_idx in range(orders.size()):
		var ord: Dictionary = orders[ord_idx]
		var warn := precheck_planning_order(ord, ord_idx, orders)
		var arrow_col := Color("ff6b6b") if not warn.is_empty() else Color("ffd43b")
		var cid := str(ord.get("country_id", selected_country_id))
		var from_id := str(ord.get("from_tile_id", ""))
		var to_id := str(ord.get("to_tile_id", ""))
		var uid := str(ord.get("unit_id", ""))
		var from_tile := get_tile(from_id)
		var to_tile := get_tile(to_id)
		if from_tile.is_empty() or to_tile.is_empty():
			continue
		var fl: Vector2 = from_tile["label"]
		var tl: Vector2 = to_tile["label"]
		var world_a := lonlat_to_map(fl.x, fl.y)
		var world_b := lonlat_to_map(tl.x, tl.y)
		if world_b.x - world_a.x > MAP_WIDTH * 0.5:
			world_b.x -= MAP_WIDTH
		elif world_b.x - world_a.x < -MAP_WIDTH * 0.5:
			world_b.x += MAP_WIDTH

		var card_centers: Array[Vector2] = []
		for card in _drawn_unit_cards:
			var u: Dictionary = card["unit"]
			if str(u.get("country_id", "")) == cid and str(u.get("id", "")) == uid:
				card_centers.append((card["rect"] as Rect2).get_center())

		var pairs: Array[Array] = []
		if not card_centers.is_empty():
			for sc_a in card_centers:
				var best_sb := Vector2.ZERO
				var best_d := INF
				for copy in range(copy_from, copy_to + 1):
					var offset := Vector2(float(copy) * MAP_WIDTH, 0.0)
					var cand_sb := (((world_b + offset) - _camera.position) * _camera.zoom + viewport_size * 0.5)
					var d := sc_a.distance_to(cand_sb)
					if d < best_d:
						best_d = d
						best_sb = cand_sb
				pairs.append([sc_a, best_sb])
		else:
			for copy in range(copy_from, copy_to + 1):
				var offset := Vector2(float(copy) * MAP_WIDTH, 0.0)
				var sa := (((world_a + offset) - _camera.position) * _camera.zoom + viewport_size * 0.5)
				var sb := (((world_b + offset) - _camera.position) * _camera.zoom + viewport_size * 0.5)
				pairs.append([sa, sb])

		for p in pairs:
			var sa: Vector2 = p[0]
			var sb: Vector2 = p[1]
			if from_id == to_id:
				var radius := 18.0
				var center := sa + Vector2(0.0, -radius * 0.72)
				_screen_labels.draw_arc(center, radius, -PI * 0.35, PI * 1.45, 24, Color("07111ed8"), 4.6, true)
				_screen_labels.draw_arc(center, radius, -PI * 0.35, PI * 1.45, 24, arrow_col, 2.4, true)
				var end_ang := PI * 1.45
				var tip := center + Vector2(cos(end_ang), sin(end_ang)) * radius
				var tang := Vector2(-sin(end_ang), cos(end_ang)).normalized()
				var perp := Vector2(-tang.y, tang.x)
				var w1 := tip - tang * 9.0 + perp * 5.0
				var w2 := tip - tang * 9.0 - perp * 5.0
				_screen_labels.draw_colored_polygon(PackedVector2Array([tip, w1, w2]), arrow_col)
				continue
			var dir := (sb - sa)
			var dist := dir.length()
			if dist < 4.0:
				continue
			var udir := dir / dist
			var end_pt := sb - udir * 12.0
			_screen_labels.draw_dashed_line(sa, end_pt, Color("07111ed8"), 4.6, 8.0, true, true)
			_screen_labels.draw_dashed_line(sa, end_pt, arrow_col, 2.4, 8.0, true, true)
			_screen_labels.draw_circle(sa, 5.0, Color("07111ed8"))
			_screen_labels.draw_circle(sa, 3.5, arrow_col)
			var perp := Vector2(-udir.y, udir.x)
			var tip := sb - udir * 5.0
			var w1 := tip - udir * 11.0 + perp * 6.0
			var w2 := tip - udir * 11.0 - perp * 6.0
			_screen_labels.draw_colored_polygon(PackedVector2Array([tip + udir * 1.5, w1 + perp * 1.5, w2 - perp * 1.5]), Color("07111ed8"))
			_screen_labels.draw_colored_polygon(PackedVector2Array([tip, w1, w2]), arrow_col)
			if not uid.is_empty():
				var mid := (sa + end_pt) * 0.5 + perp * 10.0
				_draw_label_text(font, "#" + uid, mid, 12, arrow_col, 2)


func precheck_planning_order(order: Dictionary, order_index: int = -1, all_orders: Array = []) -> String:
	var cid := str(order.get("country_id", selected_country_id))
	var uid := str(order.get("unit_id", ""))
	var from_id := str(order.get("from_tile_id", ""))
	var to_id := str(order.get("to_tile_id", ""))
	var unit_type := str(order.get("unit_type", ""))

	if uid.is_empty() or to_id.is_empty():
		return "指令缺少部队或目标地块"

	if order_index > 0:
		for prev_i in range(mini(order_index, all_orders.size())):
			var prev: Dictionary = all_orders[prev_i]
			if str(prev.get("country_id", cid)) == cid and str(prev.get("unit_id", "")) == uid:
				return "该部队已在第 %d 条指令中行动" % (prev_i + 1)

	var from_tile := get_tile(from_id)
	var to_tile := get_tile(to_id)
	if from_tile.is_empty():
		return "未找到起点地块 %s" % from_id
	if to_tile.is_empty():
		return "未找到目标地块 %s" % to_id
	if from_id == to_id:
		if unit_type == "air_force":
			if str(to_tile.get("kind", "")) == "impassable" or not bool(to_tile.get("scenario_enabled", true)):
				return "目标地块不可通行"
			return ""
		if unit_type == "navy":
			if str(from_tile.get("kind", "")) != "sea":
				return "海军只能在海域间移动"
			var raw_nbrs: Variant = from_tile.get("neighbors", [])
			var has_sea_nbr := false
			if raw_nbrs is Array:
				for nb_v in (raw_nbrs as Array):
					var nb_id := str(nb_v)
					if nb_id == from_id:
						continue
					var nb_tile := get_tile(nb_id)
					if not nb_tile.is_empty() and str(nb_tile.get("kind", "")) == "sea" and bool(nb_tile.get("scenario_enabled", true)):
						has_sea_nbr = true
						break
			if not has_sea_nbr:
				return "当前海域无连通相邻海域，无法执行原地往返"
			return ""
		return "起点与目标相同"
	if not bool(to_tile.get("scenario_enabled", true)):
		return "目标地块未在当前剧本启用"
	if str(to_tile.get("kind", "")) == "impassable":
		return "目标地块不可通行"

	var start_sea := str(from_tile.get("kind", "")) == "sea"
	var dest_sea := str(to_tile.get("kind", "")) == "sea"

	if unit_type == "army" and to_id in restricted_army_tiles.get(cid, []):
		return "中苏互不侵犯条约禁止陆军进入对方控制的原始领土" if cid in ["CHN", "SOV"] else "斯大林主义禁止进入无轴心国陆军的苏控原始苏联领土"

	if cid == "CHN" and unit_type == "army" and dest_sea:
		return "中国陆军不可下海"

	if unit_type == "air_force":
		if not _precheck_step_reachable(from_id, to_id, 2, false, true):
			return "超出空军2格航程"
		return ""

	if unit_type == "navy":
		if not start_sea or not dest_sea:
			return "海军只能在海域间移动"
		if not _precheck_step_reachable(from_id, to_id, 2, true):
			return "超出海军2格航程或无连通海域"
		return ""

	# Army movement precheck
	if not start_sea and not dest_sea:
		var neighbors: Array = from_tile.get("neighbors", [])
		if neighbors.has(to_id):
			return ""
		if _precheck_railway_reachable(from_id, to_id, cid):
			return ""
		return "超出陆军1格移动（且无可用己方/盟友铁路连通）"
	if not start_sea and dest_sea:
		if not _precheck_step_reachable(from_id, to_id, 2, true):
			return "超出陆军出海2格范围"
		return ""
	if start_sea and not dest_sea:
		var neighbors: Array = from_tile.get("neighbors", [])
		if not neighbors.has(to_id):
			return "海上陆军仅能登陆相邻陆地"
		return ""
	# Sea to sea for embarked army
	if not _precheck_step_reachable(from_id, to_id, 2, true):
		return "超出海上2格航程"
	return ""


func _precheck_step_reachable(start_id: String, dest_id: String, max_steps: int, sea_only_next: bool, allow_impassable_transit: bool = false) -> bool:
	var queue: Array[Array] = [[start_id, 0]]
	var visited: Dictionary = {start_id: 0}
	while not queue.is_empty():
		var cur: Array = queue.pop_front()
		var cur_id: String = str(cur[0])
		var steps: int = int(cur[1])
		if steps >= max_steps:
			continue
		var tile := get_tile(cur_id)
		var neighbors: Array = tile.get("neighbors", [])
		for nb_v in neighbors:
			var nb := str(nb_v)
			var nb_tile := get_tile(nb)
			if nb_tile.is_empty() or not bool(nb_tile.get("scenario_enabled", true)):
				continue
			var is_impassable := str(nb_tile.get("kind", "")) == "impassable"
			if is_impassable and not allow_impassable_transit:
				continue
			if sea_only_next and str(nb_tile.get("kind", "")) != "sea":
				continue
			if nb == dest_id:
				return not is_impassable
			var next_steps := steps + 1
			if not visited.has(nb) or int(visited[nb]) > next_steps:
				visited[nb] = next_steps
				queue.append([nb, next_steps])
	return false


func _precheck_railway_reachable(start_id: String, dest_id: String, country_id: String) -> bool:
	if _railway_edges.is_empty():
		return false
	if bool(_disabled_railways.get(start_id, false)) or bool(_disabled_railways.get(dest_id, false)):
		return false
	var axis_factions := ["Germany", "Italy", "Japan"]
	var allied_factions := ["USA", "UK", "USSR", "China"]
	var is_axis := country_id in ["GER", "ITA", "JPN"]
	var friendly_factions := axis_factions if is_axis else allied_factions

	var start_tile := get_tile(start_id)
	var dest_tile := get_tile(dest_id)
	if not (str(start_tile.get("faction", "")) in friendly_factions) or not (str(dest_tile.get("faction", "")) in friendly_factions):
		return false

	var adj: Dictionary = {}
	for edge in _railway_edges:
		var a := str(edge[0])
		var b := str(edge[1])
		if not adj.has(a):
			adj[a] = []
		if not adj.has(b):
			adj[b] = []
		adj[a].append(b)
		adj[b].append(a)

	var queue: Array[String] = [start_id]
	var visited: Dictionary = {start_id: true}
	while not queue.is_empty():
		var cur: String = str(queue.pop_front())
		for nb_v in adj.get(cur, []):
			var nb := str(nb_v)
			if visited.has(nb):
				continue
			var nb_tile := get_tile(nb)
			if nb_tile.is_empty() or not bool(nb_tile.get("scenario_enabled", true)):
				continue
			if str(nb_tile.get("kind", "")) == "sea" or bool(_disabled_railways.get(nb, false)):
				continue
			if nb in restricted_army_tiles.get(country_id, []):
				continue
			if not (str(nb_tile.get("faction", "")) in friendly_factions):
				continue
			if nb == dest_id:
				return true
			visited[nb] = true
			queue.append(nb)
	return false


func _try_right_click_split_unit(screen_position: Vector2) -> bool:
	if _edit_mode or not _can_reorganize_units():
		return false
	var clicked_unit := _get_friendly_unit_at_screen(screen_position)
	if not clicked_unit.is_empty():
		unit_split_requested.emit(clicked_unit.duplicate(true))
		return true
	return false


func _select_single_refit_unit(unit: Dictionary) -> void:
	if _refit_selected_units.size() == 1 and _is_same_unit(_refit_selected_units[0], unit):
		_refit_selected_units.clear()
	else:
		_refit_selected_units = [unit.duplicate(true)]
	_screen_labels.queue_redraw()
	refit_selection_changed.emit(_refit_selected_units)


func _ctrl_select_unit(unit: Dictionary) -> void:
	var had_single := not _selected_unit.is_empty()
	if had_single:
		_refit_selected_units = [_selected_unit.duplicate(true)]
		_selected_unit = {}
	_toggle_refit_selected_unit(unit)
	if had_single:
		unit_selected.emit(_selected_unit)


func _toggle_refit_selected_unit(unit: Dictionary) -> void:
	for idx in range(_refit_selected_units.size()):
		if _is_same_unit(_refit_selected_units[idx], unit):
			_refit_selected_units.remove_at(idx)
			_screen_labels.queue_redraw()
			refit_selection_changed.emit(_refit_selected_units)
			return
	_refit_selected_units.append(unit.duplicate(true))
	_screen_labels.queue_redraw()
	refit_selection_changed.emit(_refit_selected_units)


func _finish_refit_box_select() -> void:
	var box := Rect2(_refit_box_start, _refit_box_end - _refit_box_start).abs()
	_refit_box_active = false
	var picked: Array[Dictionary] = []
	for card in _drawn_unit_cards:
		var unit: Dictionary = card["unit"]
		if bool(unit.get("is_pending_production", false)):
			continue
		if str(unit.get("country_id", "")) != selected_country_id:
			continue
		var rect: Rect2 = card["rect"]
		if box.intersects(rect):
			var already := false
			for existing in picked:
				if _is_same_unit(existing, unit):
					already = true
					break
			if not already:
				picked.append(unit.duplicate(true))
	if not _selected_unit.is_empty():
		_selected_unit = {}
		unit_selected.emit(_selected_unit)
	_refit_selected_units = picked
	_screen_labels.queue_redraw()
	refit_selection_changed.emit(_refit_selected_units)


func _draw_refit_selection_overlay() -> void:
	if _can_reorganize_units() and not _refit_selected_units.is_empty():
		for card in _drawn_unit_cards:
			var unit: Dictionary = card["unit"]
			for sel in _refit_selected_units:
				if _is_same_unit(unit, sel):
					var rect: Rect2 = card["rect"]
					var pulse := 0.55 + 0.45 * sin(_unit_selection_phase * 4.0)
					_screen_labels.draw_rect(rect.grow(4.0), Color(0.23, 0.79, 0.86, 0.22 * pulse), true)
					_screen_labels.draw_rect(rect.grow(3.0), Color("3bc9db"), false, 2.5)
					break
	if _refit_box_active:
		var box := Rect2(_refit_box_start, _refit_box_end - _refit_box_start).abs()
		_screen_labels.draw_rect(box, Color(0.23, 0.79, 0.86, 0.16), true)
		_screen_labels.draw_rect(box, Color("3bc9db"), false, 1.8)


func _draw_hovered_stacked_unit_tooltip(viewport_size: Vector2) -> void:
	if _dragging:
		return
	if _camera.zoom.x < COMPACT_UNIT_MAX_ZOOM:
		_hovered_stacked_unit = {}
		if _hovered_compact_key.is_empty():
			return
		for index in range(_drawn_compact_badges.size() - 1, -1, -1):
			var badge: Dictionary = _drawn_compact_badges[index]
			if str(badge["key"]) == _hovered_compact_key:
				var anchor_rect: Rect2 = badge["rect"]
				_screen_labels.draw_rect(anchor_rect.grow(2.0), Color("e9d5a8b8"), false, 1.8)
				UNIT_SYMBOLS.draw_compact_group_tooltip(
					_screen_labels, ThemeDB.fallback_font, _stat_number_font, badge["units"], anchor_rect, viewport_size
				)
				return
		_hovered_compact_key = ""
		return

	_hovered_compact_key = ""
	if _hovered_stacked_unit.is_empty():
		return
	if not _should_draw_stacked_units():
		_hovered_stacked_unit = {}
		return
	for index in range(_drawn_unit_cards.size() - 1, -1, -1):
		var card: Dictionary = _drawn_unit_cards[index]
		if not bool(card.get("stacked", false)):
			continue
		var unit: Dictionary = card["unit"]
		if _is_same_unit(unit, _hovered_stacked_unit):
			var anchor_rect: Rect2 = card["rect"]
			if not _is_same_unit(unit, _selected_unit):
				_screen_labels.draw_rect(anchor_rect.grow(2.0), Color("e9d5a8b8"), false, 1.8)
			UNIT_SYMBOLS.draw_unit_tooltip(
				_screen_labels, ThemeDB.fallback_font, _stat_number_font, unit, anchor_rect, viewport_size
			)
			return
	_hovered_stacked_unit = {}


func _draw_tile_label(tile: Dictionary, center: Vector2) -> void:
	var scale: float = tile["label_scale"]
	var font := ThemeDB.fallback_font
	var font_size := roundi(LABEL_BASE_PIXELS * 0.8 * clampf(scale, 0.42, 1.35))

	var color: Color = LAND_LABEL_COLOR
	match str(tile["kind"]):
		"sea":
			color = SEA_LABEL_COLOR
		"impassable":
			color = IMPASSABLE_LABEL_COLOR
	if not tile["scenario_enabled"]:
		color = INACTIVE_LABEL_COLOR

	var bottom := center.y
	var row_top_y := center.y - 16.0
	if _labels_visible:
		var economy: Dictionary = tile["economy"]
		if tile["scenario_enabled"] and not economy.is_empty():
			var icon_size := clampf(46.0 * 0.8 * _ui_zoom_scale(), 11.0, 36.8)
			var row_top := roundf(center.y - icon_size * 0.5)
			row_top_y = row_top
			bottom = row_top + _draw_tile_stats(str(tile["id"]), str(tile["faction"]), economy, Vector2(center.x, row_top), icon_size)
		else:
			_draw_label_text(font, tile["id"], center, font_size, color, int(LABEL_OUTLINE_PIXELS))
			row_top_y = center.y - roundf(font.get_height(font_size) * 0.5)
			bottom += roundf(font.get_height(font_size) * 0.5) + 3.0

	var sea_id_str := str(tile["id"])
	if _labels_visible and _neutrals_by_tile.has(sea_id_str):
		var n_entry: Dictionary = _neutrals_by_tile[sea_id_str]
		var tr_res: Variant = n_entry.get("trade_resource")
		if tr_res is String and RESOURCE_ICON_MAP.has(str(tr_res)):
			var tr_key := str(tr_res)
			var is_pro_allied := bool(n_entry.get("pro_allied", false))
			var zoom_n := _camera.zoom.x
			var c_scale := _ui_zoom_scale()
			var badge_r := clampf(21.0 * 0.8 * c_scale, 7.0, 16.8)
			var tex_sz := clampf(26.0 * 0.8 * c_scale, 9.0, 20.8)
			var bg_col := Color("184830f0") if is_pro_allied else Color("2b2d30f0")
			var ring_col := Color("51cf66") if is_pro_allied else Color("dee2e6")
			var res_ring: Color = {"oil": Color("ff6b6b"), "iron": Color("4dabf7"), "osr": Color("fcc419")}.get(tr_key, Color.WHITE)
			var badge_c := Vector2(center.x, bottom + badge_r + 3.0)
			_screen_labels.draw_circle(badge_c, badge_r + 2.0, Color("081018d8"))
			_screen_labels.draw_circle(badge_c, badge_r, bg_col)
			var tex_rect := Rect2(badge_c - Vector2(tex_sz * 0.5, tex_sz * 0.5), Vector2(tex_sz, tex_sz))
			_screen_labels.draw_texture_rect(RESOURCE_ICON_MAP[tr_key], tex_rect, false)
			_screen_labels.draw_arc(badge_c, badge_r, 0.0, TAU, 28, ring_col, maxf(1.2, 2.2 * c_scale), true)
			_screen_labels.draw_arc(badge_c, badge_r - maxf(1.5, 2.6 * c_scale), 0.0, TAU, 28, res_ring, maxf(1.0, 1.3 * c_scale), true)
			if zoom_n >= 0.25:
				var tag_txt := "亲同盟" if is_pro_allied else "中立"
				var tag_col := Color("8ce99a") if is_pro_allied else Color("e9ecef")
				_draw_label_text(font, tag_txt, Vector2(badge_c.x, badge_c.y + badge_r + 6.0), maxi(6, roundi(9.0 * c_scale)), tag_col, 2)
				bottom += badge_r * 2.0 + 16.0
			else:
				bottom += badge_r * 2.0 + 5.0
	if _labels_visible and _convoys_by_sea.has(sea_id_str):
		for ce in _convoys_by_sea[sea_id_str]:
			var c_cid := str(ce.get("country_id", ""))
			var c_name := str(UNIT_SYMBOLS.COUNTRY_NAMES.get(c_cid, c_cid))
			var cr: Dictionary = ce.get("resources", {})
			var res_items := _collect_nonzero_res_items(cr)
			var c_scale_cv := _ui_zoom_scale()
			var icon_sz := clampf(18.0 * 0.8 * c_scale_cv, 8.0, 14.4)
			var lbl_sz := maxi(6, roundi(11.0 * 0.8 * c_scale_cv))
			var lbl_txt := "护航(%s)" % c_name
			var lbl_w := font.get_string_size(lbl_txt, HORIZONTAL_ALIGNMENT_LEFT, -1, lbl_sz).x
			var icons_w := res_items.size() * (icon_sz + 3.0)
			var tot_w := lbl_w + (4.0 + icons_w if not res_items.is_empty() else 0.0)
			var start_x := center.x - tot_w * 0.5
			var row_cy := bottom + maxf(6.0, icon_sz * 0.55)
			_draw_label_text(font, lbl_txt, Vector2(start_x + lbl_w * 0.5, row_cy), lbl_sz, Color("74c0fc"), 2)
			if not res_items.is_empty():
				_draw_resource_icon_row(res_items, Vector2(start_x + lbl_w + 4.0, row_cy - icon_sz * 0.5), icon_sz)
			bottom += icon_sz + 3.0

	if bool(tile.get("in_conflict", false)):
		var tid_str := str(tile["id"])
		var conflict_size := clampf(38.0 * _ui_zoom_scale(), 14.0, 38.0)
		var conflict_rect := Rect2(
			roundf(center.x - conflict_size * 0.5),
			roundf(row_top_y - conflict_size - 4.0),
			conflict_size,
			conflict_size
		)
		var is_flipped := bool(tile.get("conflict_flipped", false))
		var is_confirmed := bool(_confirmed_conflict_tiles.get(tid_str, false))
		if not is_flipped and not is_confirmed:
			RenderingServer.canvas_item_add_texture_rect(
				_conflict_glows.get_canvas_item(), conflict_rect.grow(conflict_size * 0.5),
				CONFLICT_FRONT_ICON.get_rid()
			)
		_screen_labels.draw_texture_rect(CONFLICT_BACK_ICON if is_flipped else CONFLICT_FRONT_ICON, conflict_rect, false)
		if not is_flipped:
			_drawn_conflict_tokens.append({"tile_id": tid_str, "rect": conflict_rect})

	var units: Array = tile["units"]
	if not units.is_empty():
		_draw_unit_markers(font, units, Vector2(center.x, bottom))


func set_conflict_tile_confirmed(tile_id: String, confirmed: bool) -> void:
	_confirmed_conflict_tiles[tile_id] = confirmed
	_screen_labels.queue_redraw()


func _draw_tile_stats(tile_id: String, faction: String, economy: Dictionary, origin: Vector2, icon_size: float) -> float:
	var production: Dictionary = economy["base_production"]
	var values := [
		str(int(economy["victory_points"])), str(int(production["oil"])),
		str(int(production["iron"])), str(int(production["osr"])),
	]
	var can_produce := bool(economy.get("can_produce_units", false))
	var bomb_cnt := int(_bombed_tiles.get(tile_id, 0))
	var gap := 4.0
	var id_font_size := mini(roundi(icon_size * 0.42), floori(icon_size * 0.92 / maxf(float(tile_id.length()), 1.0)))
	var id_text_width := _stat_number_font.get_string_size(tile_id, HORIZONTAL_ALIGNMENT_LEFT, -1, id_font_size).x
	var id_width := maxf(icon_size, ceilf(id_text_width + icon_size * 0.36))
	var extra_icons := (1 if can_produce else 0) + (1 if bomb_cnt > 0 else 0)
	var total_width := id_width + gap + (TILE_STAT_ICONS.size() + extra_icons) * (icon_size + gap) - gap
	var left := roundf(origin.x - total_width * 0.5)

	var id_rect := Rect2(left, origin.y, id_width, icon_size)
	var backdrop_inset := icon_size * 0.07
	var fkey := _effective_tile_faction_key(tile_id, faction)
	var id_bg: Color = TILE_ID_FACTION_COLORS.get(fkey, Color("0b0f14e8"))
	_screen_labels.draw_rect(id_rect.grow(-backdrop_inset), id_bg)
	_screen_labels.draw_texture_rect(TILE_ID_FRAME, id_rect, false)
	_draw_label_text(_stat_number_font, tile_id, id_rect.get_center(), id_font_size, Color.WHITE, 2)
	left += id_width + gap

	for index in range(TILE_STAT_ICONS.size()):
		var rect := Rect2(left, origin.y, icon_size, icon_size)
		_screen_labels.draw_texture_rect(TILE_STAT_ICONS[index], rect, false)
		var value: String = values[index]
		var font_size := mini(roundi(icon_size * 0.55), floori(icon_size * 1.45 / value.length()))
		_draw_label_text(
			_stat_number_font, value, rect.get_center(), font_size, Color.WHITE, 4
		)
		left += icon_size + gap

	if can_produce:
		var f_rect := Rect2(left, origin.y, icon_size, icon_size)
		_draw_factory_icon(f_rect)
		var prod_limit := int(economy.get("production_unit_limit", economy.get("victory_points", 0)))
		var p_str := str(prod_limit)
		var p_font_size := mini(roundi(icon_size * 0.48), floori(icon_size * 1.35 / p_str.length()))
		_draw_label_text(
			_stat_number_font,
			p_str,
			Vector2(f_rect.get_center().x, f_rect.position.y + f_rect.size.y * 0.68),
			p_font_size,
			Color("ffd43b"),
			3
		)
		left += icon_size + gap
	if bomb_cnt > 0:
		var b_rect := Rect2(left, origin.y, icon_size, icon_size)
		var bc := b_rect.get_center()
		var br := icon_size * 0.42
		_screen_labels.draw_circle(bc, br, Color("7f1d1de8"))
		_screen_labels.draw_arc(bc, br, 0.0, TAU, 24, Color("ff8787"), 1.6, true)
		var b_str := "-%d" % bomb_cnt
		var b_fs := mini(roundi(icon_size * 0.46), floori(icon_size * 1.35 / b_str.length()))
		_draw_label_text(_stat_number_font, b_str, bc, b_fs, Color("ffe3e3"), 3)
		left += icon_size + gap
	return icon_size + 5.0


func _collect_nonzero_res_items(res_dict: Variant) -> Array[Dictionary]:
	var items: Array[Dictionary] = []
	if not (res_dict is Dictionary):
		return items
	for rk in ["oil", "iron", "osr"]:
		var cnt := int(res_dict.get(rk, 0))
		if cnt > 0:
			items.append({"key": rk, "count": cnt})
	return items


func _draw_resource_icon_row(items: Array[Dictionary], origin: Vector2, icon_sz: float) -> float:
	var x := origin.x
	for item in items:
		var rk := str(item["key"])
		var cnt := int(item["count"])
		var rect := Rect2(x, origin.y, icon_sz, icon_sz)
		if RESOURCE_ICON_MAP.has(rk):
			_screen_labels.draw_texture_rect(RESOURCE_ICON_MAP[rk], rect, false)
		var fs := maxi(9, mini(roundi(icon_sz * 0.62), floori(icon_sz * 1.2 / maxf(float(str(cnt).length()), 1.0))))
		_draw_label_text(_stat_number_font, str(cnt), rect.get_center(), fs, Color.WHITE, 3)
		x += icon_sz + 2.0
	return x - origin.x


func _draw_coastline_ports(viewport: Rect2, copy_from: int, copy_to: int) -> void:
	if not _labels_visible or _port_coast_points.is_empty():
		return
	var cull_rect := viewport.grow(100.0)
	var zoom := _camera.zoom.x
	var c_scale := _ui_zoom_scale()
	var port_sz := clampf(38.0 * 0.8 * c_scale, 11.0, 30.4)
	var res_sz := clampf(24.0 * 0.8 * c_scale, 8.0, 19.2)
	for p_info in _port_coast_points:
		var lid := str(p_info["land_tile"])
		var land_tile: Dictionary = _tiles_by_id.get(lid, {})
		if land_tile.is_empty() or (not _edit_mode and not bool(land_tile.get("scenario_enabled", true))):
			continue
		var world_pt: Vector2 = p_info["world_pos"]
		var port_disabled := bool(_disabled_ports.get(lid, false))
		var res_items := _collect_nonzero_res_items(p_info.get("resources", {}))
		for copy in range(copy_from, copy_to + 1):
			var world := world_pt + Vector2(float(copy) * MAP_WIDTH, 0.0)
			var screen := ((world - _camera.position) * _camera.zoom + viewport.size * 0.5).round()
			if not cull_rect.has_point(screen):
				continue
			var port_rect := Rect2(screen - Vector2(port_sz * 0.5, port_sz * 0.5), Vector2(port_sz, port_sz))
			_draw_port_icon(port_rect, port_disabled)
			if zoom >= 0.22 and not res_items.is_empty():
				var row_w := res_items.size() * (res_sz + 2.0) - 2.0
				var row_origin := Vector2(screen.x - row_w * 0.5, port_rect.end.y + 3.0)
				_draw_resource_icon_row(res_items, row_origin, res_sz)


func _draw_port_icon(rect: Rect2, disabled: bool) -> void:
	var c := rect.get_center()
	var r := rect.size.x * 0.44
	_screen_labels.draw_circle(c, r, Color("1a1b1ee8") if disabled else Color("0d2738e8"))
	_screen_labels.draw_arc(c, r, 0.0, TAU, 24, Color("ff6b6b") if disabled else Color("4dabf7"), 1.6, true)
	var col := Color("868e96") if disabled else Color("66d9e8")
	var top := Vector2(c.x, rect.position.y + rect.size.y * 0.22)
	var bot := Vector2(c.x, rect.position.y + rect.size.y * 0.64)
	_screen_labels.draw_circle(top, rect.size.x * 0.07, col)
	_screen_labels.draw_line(top, bot, col, 1.8)
	_screen_labels.draw_line(Vector2(c.x - rect.size.x * 0.16, rect.position.y + rect.size.y * 0.36), Vector2(c.x + rect.size.x * 0.16, rect.position.y + rect.size.y * 0.36), col, 1.6)
	_screen_labels.draw_arc(Vector2(c.x, rect.position.y + rect.size.y * 0.48), rect.size.x * 0.20, 0.2, PI - 0.2, 12, col, 1.8)


func _draw_factory_icon(rect: Rect2) -> void:
	var c := rect.get_center()
	var r := rect.size.x * 0.44
	_screen_labels.draw_circle(c, r, Color("162a3be8"))
	_screen_labels.draw_arc(c, r, 0.0, TAU, 24, Color("e9d5a8"), 1.6, true)
	# Sawtooth factory silhouette + smokestack
	var x0 := rect.position.x + rect.size.x * 0.22
	var x1 := rect.position.x + rect.size.x * 0.78
	var y_bot := rect.position.y + rect.size.y * 0.76
	var y_mid := rect.position.y + rect.size.y * 0.48
	var y_top := rect.position.y + rect.size.y * 0.34
	var w := x1 - x0
	var pts := PackedVector2Array([
		Vector2(x0, y_bot),
		Vector2(x0, y_top),
		Vector2(x0 + w * 0.34, y_mid),
		Vector2(x0 + w * 0.34, y_top),
		Vector2(x0 + w * 0.68, y_mid),
		Vector2(x0 + w * 0.68, rect.position.y + rect.size.y * 0.22),
		Vector2(x0 + w * 0.86, rect.position.y + rect.size.y * 0.22),
		Vector2(x0 + w * 0.86, y_mid),
		Vector2(x1, y_mid),
		Vector2(x1, y_bot),
	])
	_screen_labels.draw_colored_polygon(pts, Color("c9d5d9d8"))


func _draw_label_text(
		font: Font, value: String, center: Vector2, size: int, color: Color, outline: int
) -> void:
	var width := font.get_string_size(value, HORIZONTAL_ALIGNMENT_LEFT, -1, size).x
	var baseline := (center + Vector2(-width * 0.5, font.get_ascent(size) - font.get_height(size) * 0.5)).round()
	if outline > 0:
		_screen_labels.draw_string_outline(
			font, baseline, value, HORIZONTAL_ALIGNMENT_LEFT, -1, size, outline, LABEL_OUTLINE_COLOR
		)
	_screen_labels.draw_string(font, baseline, value, HORIZONTAL_ALIGNMENT_LEFT, -1, size, color)


func _should_draw_stacked_units() -> bool:
	match _unit_display_mode:
		"formation":
			return false
		"stacked":
			return true
		_:
			return _camera.zoom.x >= STACK_UNIT_MIN_ZOOM


func _draw_unit_markers(font: Font, units: Array, origin: Vector2) -> void:
	if _camera.zoom.x < COMPACT_UNIT_MAX_ZOOM:
		_draw_compact_units(units, origin)
		return

	if _should_draw_stacked_units():
		_draw_stacked_unit_markers(units, origin)
	else:
		_draw_formation_unit_markers(font, units, origin)


func _draw_formation_unit_markers(font: Font, units: Array, origin: Vector2) -> void:
	var f_scale := _ui_zoom_scale()
	var card_size := UNIT_SYMBOLS.get_formation_card_size() * f_scale
	var gap := UNIT_CARD_GAP * f_scale
	var total_width := float(units.size()) * card_size.x + float(maxi(0, units.size() - 1)) * gap
	var left := roundf(origin.x - total_width * 0.5)
	for unit in units:
		var rect := Rect2(Vector2(left, roundf(origin.y)), card_size)
		_drawn_unit_cards.append({
			"unit": unit,
			"polygon": _rect_polygon(rect),
			"rect": rect,
			"stacked": false,
		})
		UNIT_SYMBOLS.draw_formation_counter(_screen_labels, font, _stat_number_font, unit, rect)
		if _is_same_unit(unit, _selected_unit):
			_draw_selected_unit_highlight(rect)
		left += card_size.x + gap


func _draw_stacked_unit_markers(units: Array, origin: Vector2) -> void:
	var footprints: Array[Vector2] = []
	var total_width := -UNIT_STACK_GAP
	var max_height := 0.0
	for unit in units:
		var footprint := UNIT_SYMBOLS.get_stack_footprint(unit)
		footprints.append(footprint)
		total_width += footprint.x + UNIT_STACK_GAP
		max_height = maxf(max_height, footprint.y)

	var left := roundf(origin.x - total_width * 0.5)
	for idx in range(units.size()):
		var unit: Dictionary = units[idx]
		var footprint: Vector2 = footprints[idx]
		var stack_top := roundf(origin.y + max_height - footprint.y)
		var stack_bounds := UNIT_SYMBOLS.draw_stacked_unit_chips(
			_screen_labels, _stat_number_font, unit, Vector2(left, stack_top)
		)
		_drawn_unit_cards.append({
			"unit": unit,
			"polygon": _rect_polygon(stack_bounds),
			"rect": stack_bounds,
			"stacked": true,
		})
		if _is_same_unit(unit, _selected_unit):
			_draw_selected_unit_highlight(stack_bounds)
		left += footprint.x + UNIT_STACK_GAP


func _ui_zoom_scale() -> float:
	if _camera.zoom.x >= 1.2:
		return 1.0
	if _camera.zoom.x >= COMPACT_UNIT_MAX_ZOOM:
		return lerpf(0.75, 1.0, (_camera.zoom.x - COMPACT_UNIT_MAX_ZOOM) / (1.2 - COMPACT_UNIT_MAX_ZOOM))
	return clampf(0.75 * (_camera.zoom.x / COMPACT_UNIT_MAX_ZOOM), 0.28, 0.75)


func _compact_scale() -> float:
	if _camera.zoom.x >= COMPACT_UNIT_MAX_ZOOM:
		return 1.0
	return clampf(_camera.zoom.x / COMPACT_UNIT_MAX_ZOOM, 0.42, 1.0)


func _draw_compact_units(units: Array, origin: Vector2) -> void:
	var groups := {}
	for unit in units:
		var is_cv := bool(unit.get("is_carrier_air", false))
		var is_pending := bool(unit.get("is_pending_production", false))
		var key := "%s:%s:%s:%s" % [unit["country_id"], unit["unit_type"], "cv" if is_cv else "std", "p" if is_pending else "a"]
		if groups.has(key):
			groups[key]["count"] += 1
			groups[key]["units"].append(unit)
		else:
			groups[key] = {
				"key": key,
				"type": unit["unit_type"],
				"country": unit["country_id"],
				"count": 1,
				"is_cv": is_cv,
				"tile_id": str(unit.get("tile_id", "")),
				"units": [unit],
			}
	var c_scale := _compact_scale()
	var badge_size := clampf(24.0 * 0.85 * c_scale, 9.0, 20.4)
	var gap := maxf(2.0, 4.0 * 0.85 * c_scale)
	var total_width := float(groups.size()) * badge_size + float(maxi(0, groups.size() - 1)) * gap
	var left := roundf(origin.x - total_width * 0.5)
	for group in groups.values():
		var rect := Rect2(left, roundf(origin.y), badge_size, badge_size)
		UNIT_SYMBOLS.draw_compact_badge(
			_screen_labels, _stat_number_font, group["type"], group["country"], int(group["count"]), rect
		)
		if bool(group.get("is_cv", false)):
			_screen_labels.draw_rect(Rect2(rect.position.x + 2.0, rect.end.y - 3.5, rect.size.x - 4.0, 2.5), Color("38bdf8"))
		_drawn_compact_badges.append({
			"key": "%s|%s|%d" % [str(group["tile_id"]), str(group["key"]), roundi(rect.position.x)],
			"rect": rect,
			"units": group["units"],
		})
		left += badge_size + gap


func _draw_selected_unit_highlight(rect: Rect2) -> void:
	var fill_poly := _rect_polygon(rect)
	_screen_labels.draw_colored_polygon(fill_poly, Color("ffd24c30"))
	var outline_poly := _rect_polygon(rect.grow(3.0))
	_draw_dashed_polygon(outline_poly, Color("ffd24c"), 2.5, 7.0, 5.0, _unit_selection_phase)


func _draw_dashed_polygon(
		points: PackedVector2Array, color: Color, width: float,
		dash_len: float, gap_len: float, offset: float
) -> void:
	if points.size() < 2:
		return
	var pattern := dash_len + gap_len
	var cursor := -fposmod(offset, pattern)
	for index in range(points.size()):
		var start := points[index]
		var finish := points[(index + 1) % points.size()]
		var segment := finish - start
		var length := segment.length()
		if length <= 0.001:
			continue
		var dir := segment / length
		var pos := cursor
		while pos < length:
			var dash_start := maxf(pos, 0.0)
			var dash_end := minf(pos + dash_len, length)
			if dash_end > dash_start:
				_screen_labels.draw_line(
					start + dir * dash_start, start + dir * dash_end, color, width, true
				)
			pos += pattern
		cursor = fposmod(cursor - length, pattern) - pattern
		if cursor < -pattern:
			cursor += pattern


static func _rect_polygon(rect: Rect2) -> PackedVector2Array:
	return PackedVector2Array([
		rect.position, Vector2(rect.end.x, rect.position.y),
		rect.end, Vector2(rect.position.x, rect.end.y),
	])


func _flash_strength(id: String) -> float:
	if not _flash_times.has(id):
		return 0.0
	var elapsed: float = _flash_times[id]
	if elapsed < 0.11:
		return elapsed / 0.11
	if elapsed < 0.28:
		return 1.0 - (elapsed - 0.11) / 0.17
	if elapsed < 0.38:
		return 0.75 * (elapsed - 0.28) / 0.10
	if elapsed < FLASH_DURATION:
		return 0.75 - 0.75 * (elapsed - 0.38) / (FLASH_DURATION - 0.38)
	return 0.0


# ---------------------------------------------------------------------------
# Temporary polygon division editor
# ---------------------------------------------------------------------------

func set_edit_mode(enabled: bool) -> void:
	if _edit_mode == enabled:
		return
	_edit_mode = enabled
	_edit_drag_active = false
	_edit_box_active = false
	_edit_snap_point = Vector2.INF
	_edit_drag_targets.clear()
	_edit_hover_handle = {}
	if enabled:
		_pre_edit_basemap_index = _basemap_index
		_pre_edit_labels_visible = _labels_visible
		_apply_basemap_variant(EDIT_BASEMAP_VARIANT, false)
	else:
		apply_basemap(_pre_edit_basemap_index, false)
		set_labels_visible(_pre_edit_labels_visible)
		basemap_changed.emit(get_basemap_name(), _labels_visible)
	_update_edit_neighbor_ids()
	_refresh_all_tile_styles()
	_railways.queue_redraw()
	_annotations.queue_redraw()
	_screen_labels.queue_redraw()
	_emit_edit_state()


func _update_edit_neighbor_ids() -> void:
	_edit_neighbor_ids.clear()
	if not _edit_mode or _selected_id.is_empty():
		return
	var tile := get_tile(_selected_id)
	if tile.is_empty():
		return
	for nb in tile.get("neighbors", []):
		var nb_id := str(nb)
		if not nb_id.is_empty() and nb_id != _selected_id:
			_edit_neighbor_ids[nb_id] = true


func is_edit_mode() -> bool:
	return _edit_mode


func set_edit_link_neighbors(linked: bool) -> void:
	_edit_link_neighbors = linked


func is_edit_link_neighbors() -> bool:
	return _edit_link_neighbors


func set_edit_snap_enabled(enabled: bool) -> void:
	_edit_snap_enabled = enabled


func is_edit_snap_enabled() -> bool:
	return _edit_snap_enabled


func set_edit_box_mode(enabled: bool) -> void:
	_edit_box_mode = enabled
	if not enabled and _edit_box_active:
		_edit_box_active = false
		_annotations.queue_redraw()
		_screen_labels.queue_redraw()


func is_edit_box_mode() -> bool:
	return _edit_box_mode


func _emit_edit_state() -> void:
	var tile := get_tile(_selected_id) if not _selected_id.is_empty() else {}
	edit_state_changed.emit(_edit_mode, _edit_undo_stack.size(), _edit_dirty, _tile_info(tile))


func _screen_to_tile_local(tile: Dictionary, screen_position: Vector2) -> Vector2:
	var local := to_local(_screen_to_world(screen_position))
	var center_x: float = tile["center_x"]
	var query_x := center_x + wrapf(local.x - center_x, -MAP_WIDTH * 0.5, MAP_WIDTH * 0.5)
	return Vector2(query_x, clampf(local.y, 0.0, MAP_HEIGHT))


func _points_coincident(a: Vector2, b: Vector2, tol: float = EDIT_SHARED_TOLERANCE_PX) -> bool:
	if absf(a.y - b.y) > tol:
		return false
	return absf(wrapf(a.x - b.x, -MAP_WIDTH * 0.5, MAP_WIDTH * 0.5)) <= tol


func _find_edit_handle(screen_position: Vector2) -> Dictionary:
	if _selected_id.is_empty():
		return {}
	var tile := get_tile(_selected_id)
	if tile.is_empty():
		return {}
	var zoom := _camera.zoom.x
	var query := _screen_to_tile_local(tile, screen_position)
	var rings: Array[PackedVector2Array] = tile["rings"]

	var best_vertex := {}
	var best_vertex_dist := EDIT_HANDLE_HIT_PX / zoom
	for r_idx in rings.size():
		var ring := rings[r_idx]
		for v_idx in ring.size():
			var d := query.distance_to(ring[v_idx])
			if d <= best_vertex_dist:
				best_vertex_dist = d
				best_vertex = {
					"kind": "vertex",
					"ring_index": r_idx,
					"vertex_index": v_idx,
					"pos": ring[v_idx],
				}
	if not best_vertex.is_empty():
		return best_vertex

	var best_mid := {}
	var best_mid_dist := EDIT_MIDPOINT_HIT_PX / zoom
	var min_edge_len := 12.0 / zoom
	for r_idx in rings.size():
		var ring := rings[r_idx]
		var count := ring.size()
		if count < 2:
			continue
		for v_idx in count:
			var next_idx := (v_idx + 1) % count
			var a := ring[v_idx]
			var b := ring[next_idx]
			if a.distance_to(b) < min_edge_len:
				continue
			var mid := (a + b) * 0.5
			var d := query.distance_to(mid)
			if d <= best_mid_dist:
				best_mid_dist = d
				best_mid = {
					"kind": "midpoint",
					"ring_index": r_idx,
					"vertex_index": v_idx,
					"next_index": next_idx,
					"a": a,
					"b": b,
					"pos": mid,
				}
	return best_mid


func _update_edit_hover(screen_position: Vector2) -> void:
	var next_handle := _find_edit_handle(screen_position)
	var changed: bool = (
		str(next_handle.get("kind", "")) != str(_edit_hover_handle.get("kind", ""))
		or int(next_handle.get("ring_index", -1)) != int(_edit_hover_handle.get("ring_index", -1))
		or int(next_handle.get("vertex_index", -1)) != int(_edit_hover_handle.get("vertex_index", -1))
	)
	if changed:
		_edit_hover_handle = next_handle
		_annotations.queue_redraw()


func _collect_linked_vertices(ref_point: Vector2, primary_tile_id: String, primary_ring_idx: int, primary_v_idx: int) -> Array[Dictionary]:
	var targets: Array[Dictionary] = [{
		"tile_id": primary_tile_id,
		"ring_index": primary_ring_idx,
		"vertex_index": primary_v_idx,
		"offset_x": 0.0,
	}]
	var link := _edit_link_neighbors and not Input.is_key_pressed(KEY_SHIFT)
	for tile in _tiles:
		var tid: String = tile["id"]
		if not link and tid != primary_tile_id:
			continue
		var rings: Array[PackedVector2Array] = tile["rings"]
		for r_idx in rings.size():
			var ring := rings[r_idx]
			for v_idx in ring.size():
				if tid == primary_tile_id and r_idx == primary_ring_idx and v_idx == primary_v_idx:
					continue
				if _points_coincident(ref_point, ring[v_idx]):
					var offset_x := roundf((ring[v_idx].x - ref_point.x) / MAP_WIDTH) * MAP_WIDTH
					targets.append({
						"tile_id": tid,
						"ring_index": r_idx,
						"vertex_index": v_idx,
						"offset_x": offset_x,
					})
	return targets


func _push_edit_undo(tile_ids: Array[String]) -> void:
	var snapshot := {}
	for tid in tile_ids:
		if snapshot.has(tid):
			continue
		var tile := get_tile(tid)
		if tile.is_empty():
			continue
		var copied_rings: Array[PackedVector2Array] = []
		for ring: PackedVector2Array in tile["rings"]:
			copied_rings.append(ring.duplicate())
		snapshot[tid] = copied_rings
	if snapshot.is_empty():
		return
	_edit_undo_stack.append({
		"rings": snapshot,
		"was_dirty": _edit_dirty,
		"modified_ids": _edit_modified_ids.duplicate(),
	})


func _try_begin_edit_drag(screen_position: Vector2) -> bool:
	var handle := _find_edit_handle(screen_position)
	if handle.is_empty():
		return false
	var tile := get_tile(_selected_id)
	if tile.is_empty():
		return false

	var r_idx: int = int(handle["ring_index"])
	if handle["kind"] == "vertex":
		var v_idx: int = int(handle["vertex_index"])
		var ref_point: Vector2 = tile["rings"][r_idx][v_idx]
		var targets := _collect_linked_vertices(ref_point, _selected_id, r_idx, v_idx)
		var affected_ids: Array[String] = []
		for t in targets:
			affected_ids.append(str(t["tile_id"]))
		_push_edit_undo(affected_ids)
		_edit_drag_targets = targets
		_edit_drag_active = true
		_annotations.queue_redraw()
		return true

	# Midpoint: insert a new vertex into the selected edge (and matching neighbor edge if linked)
	var v_idx: int = int(handle["vertex_index"])
	var a: Vector2 = handle["a"]
	var b: Vector2 = handle["b"]
	var mid: Vector2 = handle["pos"]
	var link := _edit_link_neighbors and not Input.is_key_pressed(KEY_SHIFT)

	var insertions: Array[Dictionary] = [{
		"tile_id": _selected_id,
		"ring_index": r_idx,
		"insert_at": v_idx + 1,
		"point": mid,
		"offset_x": 0.0,
	}]
	if link:
		for other in _tiles:
			var oid: String = other["id"]
			if oid == _selected_id:
				continue
			var orings: Array[PackedVector2Array] = other["rings"]
			for or_idx in orings.size():
				var oring := orings[or_idx]
				var ocount := oring.size()
				for ov_idx in ocount:
					var onext := (ov_idx + 1) % ocount
					var oa := oring[ov_idx]
					var ob := oring[onext]
					if (_points_coincident(a, oa) and _points_coincident(b, ob)) or (_points_coincident(a, ob) and _points_coincident(b, oa)):
						var offset_x := roundf((oa.x - a.x) / MAP_WIDTH) * MAP_WIDTH
						insertions.append({
							"tile_id": oid,
							"ring_index": or_idx,
							"insert_at": ov_idx + 1,
							"point": Vector2(mid.x + offset_x, mid.y),
							"offset_x": offset_x,
						})
						break

	var affected_ids: Array[String] = []
	for ins in insertions:
		affected_ids.append(str(ins["tile_id"]))
	_push_edit_undo(affected_ids)

	_edit_drag_targets.clear()
	for ins in insertions:
		var target_tile := get_tile(str(ins["tile_id"]))
		var ring: PackedVector2Array = target_tile["rings"][int(ins["ring_index"])]
		var idx: int = int(ins["insert_at"])
		ring.insert(idx, ins["point"])
		target_tile["rings"][int(ins["ring_index"])] = ring
		_edit_drag_targets.append({
			"tile_id": ins["tile_id"],
			"ring_index": ins["ring_index"],
			"vertex_index": idx,
			"offset_x": ins["offset_x"],
		})

	_edit_drag_active = true
	_edit_hover_handle = {
		"kind": "vertex",
		"ring_index": r_idx,
		"vertex_index": v_idx + 1,
		"pos": mid,
	}
	_annotations.queue_redraw()
	return true


func _update_edit_drag(screen_position: Vector2) -> void:
	if not _edit_drag_active or _edit_drag_targets.is_empty():
		return
	var primary_tile := get_tile(_selected_id)
	if primary_tile.is_empty():
		return
	var new_pos := _screen_to_tile_local(primary_tile, screen_position)
	_edit_snap_point = Vector2.INF
	if _edit_snap_enabled and not Input.is_key_pressed(KEY_CTRL):
		var snapped := _find_snap_target(new_pos)
		if snapped.is_finite():
			new_pos = Vector2(snapped.x, clampf(snapped.y, 0.0, MAP_HEIGHT))
			_edit_snap_point = new_pos
	for t in _edit_drag_targets:
		var tile := get_tile(str(t["tile_id"]))
		if tile.is_empty():
			continue
		var r_idx: int = int(t["ring_index"])
		var v_idx: int = int(t["vertex_index"])
		var ring: PackedVector2Array = tile["rings"][r_idx]
		if v_idx >= 0 and v_idx < ring.size():
			ring[v_idx] = Vector2(new_pos.x + float(t["offset_x"]), new_pos.y)
			tile["rings"][r_idx] = ring
	_annotations.queue_redraw()


func _find_snap_target(query: Vector2) -> Vector2:
	var zoom := _camera.zoom.x
	var vertex_tol := EDIT_SNAP_VERTEX_PX / zoom
	var edge_tol := EDIT_SNAP_EDGE_PX / zoom
	var excluded := {}
	for t in _edit_drag_targets:
		excluded["%s:%d:%d" % [t["tile_id"], int(t["ring_index"]), int(t["vertex_index"])]] = true

	var best_vertex := Vector2.INF
	var best_vertex_dist := vertex_tol
	var best_edge := Vector2.INF
	var best_edge_dist := edge_tol

	for tile in _tiles:
		var tid: String = tile["id"]
		var bounds: Rect2 = tile["bounds"]
		var wrapped_x: float = float(tile["center_x"]) + wrapf(query.x - float(tile["center_x"]), -MAP_WIDTH * 0.5, MAP_WIDTH * 0.5)
		if not bounds.grow(vertex_tol + 2.0).has_point(Vector2(wrapped_x, query.y)):
			continue
		var rings: Array[PackedVector2Array] = tile["rings"]
		for r_idx in rings.size():
			var ring := rings[r_idx]
			var count := ring.size()
			for v_idx in count:
				var key := "%s:%d:%d" % [tid, r_idx, v_idx]
				if excluded.has(key):
					continue
				var q := ring[v_idx]
				var qx := query.x + wrapf(q.x - query.x, -MAP_WIDTH * 0.5, MAP_WIDTH * 0.5)
				var q_local := Vector2(qx, q.y)
				var d := query.distance_to(q_local)
				if d <= best_vertex_dist:
					best_vertex_dist = d
					best_vertex = q_local

			if best_vertex.is_finite():
				continue
			for v_idx in count:
				var next_idx := (v_idx + 1) % count
				if excluded.has("%s:%d:%d" % [tid, r_idx, v_idx]) or excluded.has("%s:%d:%d" % [tid, r_idx, next_idx]):
					continue
				var qa := ring[v_idx]
				var qb := ring[next_idx]
				var qa_x := query.x + wrapf(qa.x - query.x, -MAP_WIDTH * 0.5, MAP_WIDTH * 0.5)
				var qa_local := Vector2(qa_x, qa.y)
				var qb_local := qa_local + Vector2(wrapf(qb.x - qa.x, -MAP_WIDTH * 0.5, MAP_WIDTH * 0.5), qb.y - qa.y)
				var closest := Geometry2D.get_closest_point_to_segment(query, qa_local, qb_local)
				var d := query.distance_to(closest)
				if d <= best_edge_dist:
					best_edge_dist = d
					best_edge = closest

	return best_vertex if best_vertex.is_finite() else best_edge


func _finish_edit_drag() -> void:
	_edit_drag_active = false
	_edit_snap_point = Vector2.INF
	var rebuilt := {}
	for t in _edit_drag_targets:
		var tid: String = str(t["tile_id"])
		if rebuilt.has(tid):
			continue
		rebuilt[tid] = true
		_edit_modified_ids[tid] = true
		var tile := get_tile(tid)
		if not tile.is_empty():
			_rebuild_tile_geometry(tile)
	_edit_drag_targets.clear()
	_edit_dirty = true
	_annotations.queue_redraw()
	_emit_edit_state()


func _try_delete_edit_vertex(screen_position: Vector2) -> bool:
	var handle := _find_edit_handle(screen_position)
	if handle.is_empty() or str(handle.get("kind", "")) != "vertex":
		return false
	var tile := get_tile(_selected_id)
	if tile.is_empty():
		return false
	var r_idx: int = int(handle["ring_index"])
	var v_idx: int = int(handle["vertex_index"])
	var tile_rings: Array[PackedVector2Array] = tile["rings"]
	var primary_ring: PackedVector2Array = tile_rings[r_idx]
	if primary_ring.size() <= 3:
		if tile_rings.size() <= 1:
			return false
		_push_edit_undo([_selected_id])
		tile_rings.remove_at(r_idx)
		_edit_modified_ids[_selected_id] = true
		_rebuild_tile_geometry(tile)
		_edit_dirty = true
		_edit_hover_handle = {}
		_annotations.queue_redraw()
		_emit_edit_state()
		return true

	var ref_point: Vector2 = primary_ring[v_idx]
	var targets := _collect_linked_vertices(ref_point, _selected_id, r_idx, v_idx)
	_apply_edit_vertex_deletions(targets, [])
	return true


func _apply_edit_vertex_deletions(targets: Array[Dictionary], rings_to_remove: Array[int]) -> void:
	var affected_ids: Array[String] = []
	if not rings_to_remove.is_empty():
		affected_ids.append(_selected_id)
	for t in targets:
		affected_ids.append(str(t["tile_id"]))
	if affected_ids.is_empty():
		return
	_push_edit_undo(affected_ids)

	# Sort descending by vertex_index so multiple deletions in one ring stay valid.
	targets.sort_custom(func(a: Dictionary, b: Dictionary) -> bool:
		return int(a["vertex_index"]) > int(b["vertex_index"])
	)
	var rebuilt := {}
	for t in targets:
		var tid: String = str(t["tile_id"])
		var target_tile := get_tile(tid)
		if target_tile.is_empty():
			continue
		var tr_idx: int = int(t["ring_index"])
		var tv_idx: int = int(t["vertex_index"])
		var trings: Array[PackedVector2Array] = target_tile["rings"]
		if tr_idx < 0 or tr_idx >= trings.size():
			continue
		var ring: PackedVector2Array = trings[tr_idx]
		if ring.size() > 3 and tv_idx >= 0 and tv_idx < ring.size():
			ring.remove_at(tv_idx)
			trings[tr_idx] = ring
			rebuilt[tid] = true

	if not rings_to_remove.is_empty():
		var primary_tile := get_tile(_selected_id)
		if not primary_tile.is_empty():
			var prings: Array[PackedVector2Array] = primary_tile["rings"]
			rings_to_remove.sort()
			rings_to_remove.reverse()
			for r_idx in rings_to_remove:
				if prings.size() > 1 and r_idx >= 0 and r_idx < prings.size():
					prings.remove_at(r_idx)
					rebuilt[_selected_id] = true

	for tid in rebuilt:
		_edit_modified_ids[tid] = true
		_rebuild_tile_geometry(get_tile(tid))
	_edit_dirty = true
	_edit_hover_handle = {}
	_annotations.queue_redraw()
	_screen_labels.queue_redraw()
	_emit_edit_state()


func _get_edit_box_screen_rect() -> Rect2:
	var pos := Vector2(minf(_edit_box_start.x, _edit_box_end.x), minf(_edit_box_start.y, _edit_box_end.y))
	var size := (_edit_box_end - _edit_box_start).abs()
	return Rect2(pos, size)


func _vertex_screen_position(point: Vector2) -> Vector2:
	var world_x := _camera.position.x + wrapf(point.x - _camera.position.x, -MAP_WIDTH * 0.5, MAP_WIDTH * 0.5)
	return (Vector2(world_x, point.y) - _camera.position) * _camera.zoom + get_viewport_rect().size * 0.5


func _finish_edit_box_delete() -> void:
	_edit_box_active = false
	var box_rect := _get_edit_box_screen_rect()
	if box_rect.size.x < DRAG_THRESHOLD and box_rect.size.y < DRAG_THRESHOLD:
		_annotations.queue_redraw()
		_screen_labels.queue_redraw()
		return
	var tile := get_tile(_selected_id)
	if tile.is_empty():
		_annotations.queue_redraw()
		_screen_labels.queue_redraw()
		return

	var targets_by_key := {}
	var rings_to_remove: Array[int] = []
	var rings: Array[PackedVector2Array] = tile["rings"]
	for r_idx in rings.size():
		var ring := rings[r_idx]
		var selected_indices: Array[int] = []
		for v_idx in ring.size():
			if box_rect.has_point(_vertex_screen_position(ring[v_idx])):
				selected_indices.append(v_idx)
		if selected_indices.is_empty():
			continue
		var remaining := ring.size() - selected_indices.size()
		if remaining < 3:
			if rings.size() - rings_to_remove.size() > 1:
				rings_to_remove.append(r_idx)
				continue
			selected_indices.resize(maxi(0, ring.size() - 3))
		for v_idx in selected_indices:
			var linked := _collect_linked_vertices(ring[v_idx], _selected_id, r_idx, v_idx)
			for t in linked:
				var key := "%s:%d:%d" % [t["tile_id"], int(t["ring_index"]), int(t["vertex_index"])]
				targets_by_key[key] = t

	if targets_by_key.is_empty() and rings_to_remove.is_empty():
		_annotations.queue_redraw()
		_screen_labels.queue_redraw()
		return

	var targets: Array[Dictionary] = []
	for t: Dictionary in targets_by_key.values():
		targets.append(t)
	_apply_edit_vertex_deletions(targets, rings_to_remove)


func _draw_edit_box_rect() -> void:
	if not _edit_mode or not _edit_box_active:
		return
	var rect := _get_edit_box_screen_rect()
	_screen_labels.draw_rect(rect, EDIT_BOX_FILL, true)
	_screen_labels.draw_rect(rect, EDIT_BOX_BORDER, false, 1.8)


func undo_tile_edit() -> bool:
	if _edit_undo_stack.is_empty():
		return false
	var entry: Dictionary = _edit_undo_stack.pop_back()
	var rings_by_id: Dictionary = entry["rings"]
	for tid in rings_by_id:
		var tile := get_tile(str(tid))
		if tile.is_empty():
			continue
		var restored: Array[PackedVector2Array] = []
		for ring: PackedVector2Array in rings_by_id[tid]:
			restored.append(ring.duplicate())
		tile["rings"] = restored
		_rebuild_tile_geometry(tile)
	_edit_dirty = bool(entry.get("was_dirty", false))
	_edit_modified_ids = entry.get("modified_ids", {}).duplicate()
	_edit_hover_handle = {}
	_annotations.queue_redraw()
	_emit_edit_state()
	return true


func _rebuild_tile_geometry(tile: Dictionary) -> void:
	var map_rings: Array[PackedVector2Array] = tile["rings"]
	var marker: Vector3 = tile["marker"]
	var outlines := map_rings
	if marker.z > 0.0:
		outlines = [_ring_to_map(ISLAND_MARKER.vertices(marker))]
	var visual_rings := outlines if marker.z > 0.0 else map_rings
	var fill_rings: Array[Dictionary] = []
	for ring in visual_rings:
		fill_rings.append_array(_fill_pieces(ring))

	var bounds := Rect2()
	var first := true
	for projected in map_rings:
		for point in projected:
			if first:
				bounds = Rect2(point, Vector2.ZERO)
				first = false
			else:
				bounds = bounds.expand(point)
	tile["bounds"] = bounds
	_overlay.update_tile(str(tile["id"]), fill_rings, outlines)


func _draw_edit_overlay(view: Rect2, copy_from: int, copy_to: int) -> void:
	if not _edit_mode or _selected_id.is_empty():
		return
	var tile := get_tile(_selected_id)
	if tile.is_empty():
		return

	var zoom := _camera.zoom.x
	var edge_width := 2.2 / zoom
	var neighbor_edge_width := 1.5 / zoom
	var vertex_radius := 5.0 / zoom
	var mid_radius := 3.2 / zoom
	var min_edge_len := 12.0 / zoom
	var rings: Array[PackedVector2Array] = tile["rings"]

	for nb_key in _edit_neighbor_ids.keys():
		var nb_tile := get_tile(str(nb_key))
		if nb_tile.is_empty():
			continue
		var nb_rings: Array[PackedVector2Array] = nb_tile["rings"]
		var nb_bounds: Rect2 = nb_tile["bounds"]
		for copy in range(copy_from, copy_to + 1):
			var nb_offset := Vector2(float(copy) * MAP_WIDTH, 0.0)
			var nb_rect := nb_bounds
			nb_rect.position += nb_offset
			if not view.intersects(nb_rect.grow(16.0 / zoom)):
				continue
			for nb_ring in nb_rings:
				var nb_count := nb_ring.size()
				if nb_count < 2:
					continue
				for v_idx in nb_count:
					var a := nb_ring[v_idx] + nb_offset
					var b := nb_ring[(v_idx + 1) % nb_count] + nb_offset
					_annotations.draw_line(a, b, EDIT_NEIGHBOR_EDGE_COLOR, neighbor_edge_width, true)

	for copy in range(copy_from, copy_to + 1):
		var offset := Vector2(float(copy) * MAP_WIDTH, 0.0)
		var tile_rect: Rect2 = tile["bounds"]
		tile_rect.position += offset
		if not view.intersects(tile_rect.grow(32.0 / zoom)):
			continue
		for r_idx in rings.size():
			var ring := rings[r_idx]
			var count := ring.size()
			if count < 2:
				continue
			for v_idx in count:
				var next_idx := (v_idx + 1) % count
				var a := ring[v_idx] + offset
				var b := ring[next_idx] + offset
				_annotations.draw_line(a, b, EDIT_EDGE_COLOR, edge_width, true)
				if a.distance_to(b) >= min_edge_len:
					var mid := (a + b) * 0.5
					if view.has_point(mid):
						var is_mid_hover: bool = (
							str(_edit_hover_handle.get("kind", "")) == "midpoint"
							and int(_edit_hover_handle.get("ring_index", -1)) == r_idx
							and int(_edit_hover_handle.get("vertex_index", -1)) == v_idx
						)
						_annotations.draw_circle(
							mid,
							mid_radius * (1.35 if is_mid_hover else 1.0),
							EDIT_VERTEX_ACTIVE if is_mid_hover else EDIT_MIDPOINT_COLOR
						)
			var box_rect := _get_edit_box_screen_rect() if _edit_box_active else Rect2()
			for v_idx in count:
				var p := ring[v_idx] + offset
				if not view.has_point(p):
					continue
				var in_box: bool = _edit_box_active and box_rect.has_point(_vertex_screen_position(ring[v_idx]))
				var is_v_hover: bool = (
					str(_edit_hover_handle.get("kind", "")) == "vertex"
					and int(_edit_hover_handle.get("ring_index", -1)) == r_idx
					and int(_edit_hover_handle.get("vertex_index", -1)) == v_idx
				)
				var r := vertex_radius * (1.35 if (is_v_hover or in_box) else 1.0)
				var fill_color := EDIT_VERTEX_DELETE if in_box else (EDIT_VERTEX_ACTIVE if is_v_hover else EDIT_VERTEX_COLOR)
				_annotations.draw_circle(p, r, fill_color)
				_annotations.draw_arc(p, r, 0.0, TAU, 16, EDIT_VERTEX_BORDER, 1.4 / zoom, true)
		if _edit_drag_active and _edit_snap_point.is_finite():
			var snap_pos := _edit_snap_point + offset
			if view.has_point(snap_pos):
				_annotations.draw_arc(snap_pos, 9.0 / zoom, 0.0, TAU, 20, EDIT_SNAP_COLOR, 2.0 / zoom, true)


func save_edited_tiles_copy() -> Dictionary:
	var src := FileAccess.open(DATA_PATH, FileAccess.READ)
	if src == null:
		return {"ok": false, "error": "无法读取原始地块数据"}
	var parsed: Variant = JSON.parse_string(src.get_as_text())
	if not (parsed is Dictionary):
		return {"ok": false, "error": "原始地块数据 JSON 解析失败"}

	for item in parsed.get("tiles", []):
		if not (item is Dictionary):
			continue
		var tid := str(item.get("id", ""))
		if not _edit_modified_ids.has(tid):
			continue
		var tile := get_tile(tid)
		if tile.is_empty():
			continue
		var out_polygons := []
		for ring: PackedVector2Array in tile["rings"]:
			var out_ring := []
			var sum_lon := 0.0
			for pt in ring:
				var lon := snappedf(pt.x / MAP_WIDTH * 360.0 - 180.0, 0.0001)
				var lat := snappedf(clampf(90.0 - pt.y / MAP_HEIGHT * 180.0, -90.0, 90.0), 0.0001)
				out_ring.append([lon, lat])
				sum_lon += lon
			if not out_ring.is_empty():
				var avg_lon := sum_lon / float(out_ring.size())
				var shift := 0.0
				if avg_lon > 180.0:
					shift = -360.0
				elif avg_lon < -180.0:
					shift = 360.0
				if shift != 0.0:
					for pt_arr in out_ring:
						pt_arr[0] = snappedf(float(pt_arr[0]) + shift, 0.0001)
			out_polygons.append(out_ring)
		item["polygons"] = out_polygons
		if str(tile.get("kind", "")) == "sea":
			item["outlines"] = out_polygons

	var dt := Time.get_datetime_dict_from_system()
	var stamp := "%04d%02d%02d_%02d%02d%02d" % [
		int(dt["year"]), int(dt["month"]), int(dt["day"]),
		int(dt["hour"]), int(dt["minute"]), int(dt["second"]),
	]
	var copy_path := "res://data/board_tiles.edited_%s.json" % stamp
	var dst := FileAccess.open(copy_path, FileAccess.WRITE)
	if dst == null:
		copy_path = "user://board_tiles.edited_%s.json" % stamp
		dst = FileAccess.open(copy_path, FileAccess.WRITE)
	if dst == null:
		return {"ok": false, "error": "无法写入副本文件"}

	dst.store_string(JSON.stringify(parsed, "  "))
	dst.close()
	_edit_dirty = false
	_emit_edit_state()
	return {
		"ok": true,
		"res_path": copy_path,
		"path": ProjectSettings.globalize_path(copy_path),
		"modified_count": _edit_modified_ids.size(),
	}
