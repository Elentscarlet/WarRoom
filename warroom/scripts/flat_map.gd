extends Node2D

## Horizontally wrapping world board in equirectangular coordinates.

signal tile_selected(info: Dictionary)
signal tile_hovered(info: Dictionary)
signal picked_points_changed(points: Array)
signal country_selected(country_id: String)
signal match_state_updated(state: Dictionary)
signal match_error(message: String)
signal unit_selected(unit: Dictionary)
signal planning_orders_changed(orders: Array)
signal planning_confirmed(oil_bid: int, orders: Array)

const MAX_PLANNING_ORDERS := 9

var selected_country_id := ""
var is_solo_mode := true
var current_round := 1
var current_phase := ""
var match_version := 0
var player_count := 2
var turn_order: Array = []
var pending_turn_order_country := ""
var planning_bids: Dictionary = {}

const DATA_PATH := "res://data/board_tiles.json"
const SCENARIO_PATH := "res://data/eastern_front.json"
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

const LABEL_BASE_PIXELS := 15.0
const LABEL_OUTLINE_PIXELS := 3.0
const TILE_STAT_ICONS := [
	preload("res://assets/resources/sv.png"),
	preload("res://assets/resources/oil.png"),
	preload("res://assets/resources/iron.png"),
	preload("res://assets/resources/osr.png"),
]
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
		"fill": Color(0.28, 0.56, 0.34, 0.16),
		"border": Color(0.55, 0.88, 0.60, 0.85),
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
		"fill": Color(0.49, 0.58, 0.29, 0.17),
		"border": Color(0.75, 0.88, 0.48, 0.85),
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
		"fill": Color(0.72, 0.70, 0.63, 0.13),
		"border": Color(0.88, 0.86, 0.78, 0.78),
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

const INACTIVE_PALETTE := {
	"fill": Color(0.36, 0.36, 0.36, 0.80),
	"border": Color(0.67, 0.67, 0.67, 0.58),
}
const INACTIVE_LABEL_COLOR := Color("b0b0b0")
const UNIT_SYMBOLS := preload("res://scripts/unit_symbols.gd")
const UNIT_CELL_SIZE := 28.0
const UNIT_CELL_GAP := 2.0
const UNIT_CARD_PADDING := 4.0
const UNIT_CARD_HEADER := 19.0
const UNIT_PALETTES := {
	"army": [Color("344638"), Color("a7c28f")],
	"navy": [Color("253f56"), Color("8ec4df")],
	"air_force": [Color("59452d"), Color("e8bd79")],
}

const FLASH_COLOR := Color(1.0, 0.90, 0.55)
const PICKED_POINT_COLOR := Color(1.0, 0.62, 0.26, 0.95)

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
		"labels": true,
	},
	{
		"name": "示意图",
		"path": "res://assets/MapChart_Map.svg",
		"projection": "miller",
		"lat_top": 85.1,
		"lat_bottom": -62.6,
		"labels": false,
	},
]

signal basemap_changed(name: String, labels_visible: bool)

@export_range(0, 1, 1) var start_basemap := 0
@export_range(8, 256, 1) var basemap_strips := 64

var _basemap_index := 0
var _basemap_projection := "linear"
var _basemap_lat_top := 90.0
var _basemap_lat_bottom := -90.0

var _texture: Texture2D
var _tiles: Array[Dictionary] = []
var _tiles_by_id: Dictionary = {}
var _hit_order: Array[Dictionary] = []
var _render_order: Array[Dictionary] = []
var _overlay := OVERLAY_LAYER.new()
var _annotations := Node2D.new()
var _screen_labels := Node2D.new()
var _stat_number_font := FontVariation.new()
var _use_unit_silhouettes := false
var _units_by_tile: Dictionary = {}
var _country_stockpiles: Dictionary = {}
var _game_client := GAME_CLIENT.new()

var _labels_visible := true

var _hovered_id := ""
var _selected_id := ""
var _flash_times: Dictionary = {}
var _picked_points: Array[Vector2] = []
var _selected_unit: Dictionary = {}
var _unit_selection_phase := 0.0
var _drawn_unit_cards: Array[Dictionary] = []
var _planning_orders_by_country: Dictionary = {}
var _planning_confirmed_by_country: Dictionary = {}

var _press_position := Vector2.ZERO
var _press_button: MouseButton = MOUSE_BUTTON_NONE
var _pressing := false
var _dragging := false


func _ready() -> void:
	RenderingServer.set_default_clear_color(Color("0b1622"))
	texture_filter = CanvasItem.TEXTURE_FILTER_LINEAR_WITH_MIPMAPS

	_overlay.z_index = 1
	add_child(_overlay)
	_annotations.z_index = 2
	_annotations.draw.connect(_draw_annotations)
	add_child(_annotations)
	var label_layer := CanvasLayer.new()
	label_layer.layer = 1
	add_child(label_layer)
	label_layer.add_child(_screen_labels)
	_screen_labels.texture_filter = CanvasItem.TEXTURE_FILTER_LINEAR_WITH_MIPMAPS
	_stat_number_font.base_font = ThemeDB.fallback_font
	_stat_number_font.variation_embolden = 0.9
	_screen_labels.draw.connect(_draw_screen_labels)
	_load_tiles(_load_enabled_tile_ids())
	for tile in _render_order:
		var palette := _tile_palette(tile)
		_overlay.add_tile(tile["id"], tile["fills"], tile["outlines"], palette["fill"], palette["border"])
		tile.erase("fills")
		tile.erase("outlines")
	apply_basemap(start_basemap)
	get_viewport().size_changed.connect(_on_viewport_resized)
	_game_client.state_received.connect(_on_match_state_received)
	_game_client.request_failed.connect(_on_match_request_failed)
	add_child(_game_client)


## Switches the basemap between the terrain relief and the MapChart drawing.
func apply_basemap(index: int) -> void:
	_basemap_index = clampi(index, 0, BASEMAP_VARIANTS.size() - 1)
	var variant: Dictionary = BASEMAP_VARIANTS[_basemap_index]

	var path := str(variant["path"])
	var texture := load(path)
	if texture == null:
		push_error("Missing basemap texture: %s" % path)
		return

	_texture = texture
	_basemap_projection = str(variant["projection"])
	_basemap_lat_top = float(variant["lat_top"])
	_basemap_lat_bottom = float(variant["lat_bottom"])
	_labels_visible = bool(variant["labels"])

	_reset_view()
	basemap_changed.emit(get_basemap_name(), _labels_visible)


func cycle_basemap() -> void:
	apply_basemap((_basemap_index + 1) % BASEMAP_VARIANTS.size())


func get_basemap_name() -> String:
	return str(BASEMAP_VARIANTS[_basemap_index]["name"])


func _process(delta: float) -> void:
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


func get_country_stockpile(country_id: String) -> Dictionary:
	return _country_stockpiles.get(country_id, {})


func select_country(country_id: String, focus_tile_id: String) -> bool:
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
	selected_country_id = country_id
	country_selected.emit(country_id)
	_game_client.start_solo_match(country_id)
	return true


const COUNTRY_FOCUS_TILES := {
	"GER": "G1",
	"SOV": "R1",
}

func switch_solo_country(country_id: String) -> bool:
	if not is_solo_mode or selected_country_id.is_empty():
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

	_selected_unit = {}
	_screen_labels.queue_redraw()
	unit_selected.emit(_selected_unit)

	selected_country_id = country_id
	country_selected.emit(country_id)
	planning_orders_changed.emit(get_planning_orders())
	return true


func _on_match_state_received(state: Dictionary) -> void:
	match_version = int(state.get("version", 0))
	current_round = int(state.get("round_number", 1))
	current_phase = str(state.get("phase", ""))
	player_count = int(state.get("player_count", 2))
	var raw_turn_order: Variant = state.get("turn_order", [])
	turn_order = raw_turn_order if raw_turn_order is Array else []
	var pending: Variant = state.get("pending_turn_order_country")
	pending_turn_order_country = str(pending) if pending != null else ""
	var raw_bids: Variant = state.get("planning_bids", {})
	planning_bids = raw_bids if raw_bids is Dictionary else {}
	var countries: Variant = state.get("countries", {})
	if countries is Dictionary:
		for country_id in countries:
			var entry: Variant = countries[country_id]
			if entry is Dictionary and entry.get("stockpile") is Dictionary:
				_country_stockpiles[country_id] = entry["stockpile"]
	match_state_updated.emit(state)


func _on_match_request_failed(message: String) -> void:
	push_error("Match request failed: %s" % message)
	match_error.emit(message)


func zoom_in() -> void:
	_zoom_by(ZOOM_STEP)


func zoom_out() -> void:
	_zoom_by(1.0 / ZOOM_STEP)


func reset_view() -> void:
	_reset_view()


func set_overlays_visible(visible_flag: bool) -> void:
	_overlay.visible = visible_flag


func set_labels_visible(visible_flag: bool) -> void:
	_labels_visible = visible_flag
	_screen_labels.queue_redraw()


func set_unit_silhouettes(enabled: bool) -> void:
	_use_unit_silhouettes = enabled
	_screen_labels.queue_redraw()


func get_zoom() -> float:
	return _camera.zoom.x


# --- picked coordinates (right click) --------------------------------------

func get_picked_points() -> Array[Vector2]:
	return _picked_points


func clear_picked_points() -> void:
	if _picked_points.is_empty():
		return
	_picked_points.clear()
	picked_points_changed.emit(_picked_points)
	_annotations.queue_redraw()


## JSON-shaped text for the picked points, e.g. [[119.5, 52.8], ...] laid out
## like the coordinate arrays in board_tiles.json.
func get_picked_points_text() -> String:
	return format_picked_points(_picked_points)


static func format_picked_points(points: Array) -> String:
	if points.is_empty():
		return ""

	var lines := PackedStringArray()
	lines.append("[[")
	for index in points.size():
		var point: Vector2 = points[index]
		if index > 0:
			lines.append("\t\t  [")
		lines.append("\t\t\t%s," % format_coordinate(point.x))
		lines.append("\t\t\t%s" % format_coordinate(point.y))
		var closing := "\t\t  ]"
		closing += "]" if index == points.size() - 1 else ","
		lines.append(closing)
	return "\n".join(lines)


static func format_coordinate(value: float) -> String:
	var text := "%.4f" % value
	while text.ends_with("0") and not text.ends_with(".0"):
		text = text.substr(0, text.length() - 1)
	return text


func _add_picked_point(screen_position: Vector2) -> void:
	var lon_lat := map_to_lonlat(to_local(_screen_to_world(screen_position)))
	if not lon_lat.is_finite():
		return
	_picked_points.append(lon_lat)
	picked_points_changed.emit(_picked_points)
	_annotations.queue_redraw()


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------

func _load_enabled_tile_ids() -> Dictionary:
	var file := FileAccess.open(SCENARIO_PATH, FileAccess.READ)
	if file == null:
		push_error("Failed to open scenario: %s" % SCENARIO_PATH)
		return {}
	var scenario: Variant = JSON.parse_string(file.get_as_text())
	if not scenario is Dictionary or not scenario.get("countries") is Dictionary:
		push_error("Invalid scenario: %s" % SCENARIO_PATH)
		return {}

	var enabled_ids := {}
	for country_id in scenario["countries"]:
		var country: Dictionary = scenario["countries"][country_id]
		_country_stockpiles[country_id] = country["initial_stockpile"]
		for tile_id in country["controlled_tiles"]:
			enabled_ids[tile_id] = true
		for unit in country["units"]:
			var tile_id: String = unit["tile_id"]
			if not _units_by_tile.has(tile_id):
				_units_by_tile[tile_id] = []
			var marker: Dictionary = unit.duplicate()
			marker["country_id"] = country_id
			_units_by_tile[tile_id].append(marker)
	for field in ["neutral_tiles", "sea_tiles"]:
		for tile_id in scenario[field]:
			enabled_ids[tile_id] = true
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
		var map_rings := _read_map_rings(item.get("polygons", []))
		if map_rings.is_empty():
			continue

		var outlines := _read_map_rings(item["outlines"]) if item.has("outlines") else map_rings
		var marker := ISLAND_MARKER.from_tile(item)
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

		var center_raw: Array = item.get("center", [0.0, 0.0])
		var label_raw: Array = item.get("label", center_raw)
		var center := Vector2(float(center_raw[0]), float(center_raw[1]))
		var label := Vector2(float(label_raw[0]), float(label_raw[1]))
		var kind := str(item.get("kind", "land"))
		var id := str(item.get("id", ""))

		var tile := {
			"id": id,
			"scenario_enabled": enabled_ids.is_empty() or enabled_ids.has(id),
			"economy": definitions.get(id, {}),
			"units": _units_by_tile.get(id, []),
			"name": str(item.get("name", "")),
			"name_zh": str(item.get("name_zh", "")),
			"kind": kind,
			"faction": str(item.get("faction", "Neutral")),
			"center": center,
			"label": label,
			"label_scale": float(item.get("label_scale", 1.0)),
			"neighbors": item.get("neighbors", []),
			"marker": marker,
			"rings": map_rings,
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


func _read_map_rings(raw_rings: Array) -> Array[PackedVector2Array]:
	var rings: Array[PackedVector2Array] = []
	for raw_ring in raw_rings:
		var ring := PackedVector2Array()
		for pt in raw_ring:
			ring.append(Vector2(float(pt[0]), float(pt[1])))
		if ring.size() >= 3:
			rings.append(_ring_to_map(ring))
	return rings


## Unwrap a ring across the antimeridian before drawing its repeated copies.
func _ring_to_map(ring: PackedVector2Array) -> PackedVector2Array:
	var projected := PackedVector2Array()
	var previous_x := 0.0
	for index in ring.size():
		var lon := ring[index].x
		var lat := ring[index].y
		var x := (lon + 180.0) / 360.0 * MAP_WIDTH
		if index > 0:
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
	var tile := _tile_under_mouse()
	var id := str(tile.get("id", ""))
	if id == _hovered_id:
		return
	var previous := _hovered_id
	_hovered_id = id
	_refresh_tile_style(previous)
	_refresh_tile_style(id)
	tile_hovered.emit(_tile_info(tile) if not tile.is_empty() else {})


func _tile_info(tile: Dictionary) -> Dictionary:
	if tile.is_empty():
		return {}
	return {
		"id": tile["id"],
		"name": tile["name"],
		"name_zh": tile["name_zh"],
		"kind": tile["kind"],
		"faction": tile["faction"],
		"center": tile["center"],
		"neighbors": tile["neighbors"],
		"units": tile["units"],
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
					_press_position = button.position
					_press_button = button.button_index
					_pressing = true
					_dragging = false
				else:
					if (
						_pressing
						and not _dragging
						and button.button_index == _press_button
						and button.position.distance_to(_press_position) < DRAG_THRESHOLD
					):
						if button.button_index == MOUSE_BUTTON_LEFT:
							_select_at(button.position)
						else:
							_add_picked_point(button.position)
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
		if _pressing and _press_button != MOUSE_BUTTON_NONE:
			if not _dragging and motion.position.distance_to(_press_position) >= DRAG_THRESHOLD:
				_dragging = true
			if _dragging:
				_pan_by(motion.relative)
				get_viewport().set_input_as_handled()
		else:
			_update_hover()

	elif event is InputEventKey:
		var key := event as InputEventKey
		if not key.pressed or key.echo or key.ctrl_pressed or key.alt_pressed or key.meta_pressed:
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


func is_planning_confirmed() -> bool:
	return bool(_planning_confirmed_by_country.get(selected_country_id, false))


func confirm_planning(oil_bid: int) -> void:
	_planning_confirmed_by_country[selected_country_id] = true
	_selected_unit = {}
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
	if not is_solo_mode and pending_turn_order_country != selected_country_id:
		return
	_game_client.pick_turn_order_slot(pending_turn_order_country, slot_index)


func _select_at(screen_position: Vector2) -> void:
	if current_phase == "PLANNING" and not selected_country_id.is_empty() and not is_planning_confirmed():
		var clicked_unit := _get_friendly_unit_at_screen(screen_position)
		if not clicked_unit.is_empty():
			if _is_same_unit(clicked_unit, _selected_unit):
				_selected_unit = {}
			else:
				_selected_unit = clicked_unit.duplicate()
			_screen_labels.queue_redraw()
			unit_selected.emit(_selected_unit)
			return

	var point := to_local(_screen_to_world(screen_position))
	var tile := get_tile_at_map_point(point)
	var id := str(tile.get("id", ""))

	if (
		current_phase == "PLANNING"
		and not is_planning_confirmed()
		and not _selected_unit.is_empty()
		and id != ""
		and id != str(_selected_unit.get("tile_id", ""))
	):
		var orders := get_planning_orders()
		if orders.size() < MAX_PLANNING_ORDERS:
			orders.append({
				"country_id": str(_selected_unit.get("country_id", "")),
				"unit_id": str(_selected_unit.get("id", "")),
				"unit_type": str(_selected_unit.get("unit_type", "")),
				"from_tile_id": str(_selected_unit.get("tile_id", "")),
				"to_tile_id": id,
			})
			planning_orders_changed.emit(orders)
		_selected_unit = {}
		_screen_labels.queue_redraw()
		unit_selected.emit(_selected_unit)

	var previous := _selected_id
	_selected_id = id
	if id != "":
		_flash_times[id] = 0.0
	_refresh_tile_style(previous)
	_refresh_tile_style(id)
	tile_selected.emit(_tile_info(tile))


func _get_friendly_unit_at_screen(screen_position: Vector2) -> Dictionary:
	for index in range(_drawn_unit_cards.size() - 1, -1, -1):
		var card: Dictionary = _drawn_unit_cards[index]
		var unit: Dictionary = card["unit"]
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


func _draw_annotations() -> void:
	var view := _visible_world_rect()
	var copy_from := int(floor(view.position.x / MAP_WIDTH)) - 1
	var copy_to := int(ceil(view.end.x / MAP_WIDTH)) + 1
	_draw_picked_points(view, copy_from, copy_to)


func _draw_basemap(offset: float) -> void:
	if _texture == null:
		return

	if _basemap_projection == "linear":
		var south_offset := TERRAIN_SOUTH_OFFSET_DEGREES / 180.0 * MAP_HEIGHT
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


func _draw_picked_points(view: Rect2, copy_from: int, copy_to: int) -> void:
	if _picked_points.is_empty():
		return

	var zoom := _camera.zoom.x
	var radius := 5.0 / zoom
	var width := 1.4 / zoom
	for point in _picked_points:
		var center := lonlat_to_map(point.x, point.y)
		for copy in range(copy_from, copy_to + 1):
			var position := center + Vector2(float(copy) * MAP_WIDTH, 0.0)
			if not view.has_point(position):
				continue
			_annotations.draw_circle(position, 1.6 / zoom, PICKED_POINT_COLOR)
			_annotations.draw_arc(position, radius, 0.0, TAU, 20, PICKED_POINT_COLOR, width, true)


func _tile_palette(tile: Dictionary) -> Dictionary:
	if not tile["scenario_enabled"]:
		return INACTIVE_PALETTE
	return FACTION_PALETTES.get(tile["faction"], FACTION_PALETTES["Neutral"])


func _refresh_tile_style(id: String) -> void:
	var tile := get_tile(id)
	if tile.is_empty():
		return
	var palette := _tile_palette(tile)
	var fill: Color = palette["fill"]
	var border: Color = palette["border"]

	var hovered := id == _hovered_id
	var selected := id == _selected_id
	var flash := _flash_strength(id)

	if hovered:
		fill.a = maxf(fill.a, minf(fill.a + 0.10, 0.42))
		border = border.lightened(0.15)
	if selected:
		fill.a = maxf(fill.a, minf(fill.a + 0.14, 0.48))
		border = border.lightened(0.30)
	if flash > 0.0:
		var highlight := FLASH_COLOR if tile["scenario_enabled"] else Color("d2d2d2")
		highlight.a = fill.a
		fill = fill.lerp(highlight, flash * 0.85)
		border = border.lerp(Color(highlight, 1.0), flash)

	_overlay.set_tile_style(id, fill, border, BORDER_PIXELS_ACTIVE if hovered or selected else BORDER_PIXELS)


func _draw_screen_labels() -> void:
	_drawn_unit_cards.clear()
	var viewport := get_viewport_rect()
	var cull_rect := viewport.grow(64.0)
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


func _draw_tile_label(tile: Dictionary, center: Vector2) -> void:
	var scale: float = tile["label_scale"]
	var font := ThemeDB.fallback_font
	var font_size := roundi(LABEL_BASE_PIXELS * clampf(scale, 0.42, 1.35))

	var color: Color = LAND_LABEL_COLOR
	match str(tile["kind"]):
		"sea":
			color = SEA_LABEL_COLOR
		"impassable":
			color = IMPASSABLE_LABEL_COLOR
	if not tile["scenario_enabled"]:
		color = INACTIVE_LABEL_COLOR

	var bottom := center.y
	if _labels_visible:
		var economy: Dictionary = tile["economy"]
		if tile["scenario_enabled"] and not economy.is_empty():
			var icon_size := 36.0 if _camera.zoom.x >= 0.4 else 26.0
			var row_top := roundf(center.y - icon_size * 0.5)
			bottom = row_top + _draw_tile_stats(str(tile["id"]), economy, Vector2(center.x, row_top), icon_size)
		else:
			_draw_label_text(font, tile["id"], center, font_size, color, int(LABEL_OUTLINE_PIXELS))
			bottom += roundf(font.get_height(font_size) * 0.5) + 3.0

	var units: Array = tile["units"]
	if not units.is_empty():
		_draw_unit_markers(font, units, Vector2(center.x, bottom))


func _draw_tile_stats(tile_id: String, economy: Dictionary, origin: Vector2, icon_size: float) -> float:
	var production: Dictionary = economy["base_production"]
	var values := [
		str(int(economy["victory_points"])), str(int(production["oil"])),
		str(int(production["iron"])), str(int(production["osr"])),
	]
	var gap := 4.0
	var id_font_size := mini(roundi(icon_size * 0.48), floori(icon_size * 1.35 / maxf(float(tile_id.length()), 1.0)))
	var id_text_width := _stat_number_font.get_string_size(tile_id, HORIZONTAL_ALIGNMENT_LEFT, -1, id_font_size).x
	var id_width := maxf(icon_size, ceilf(id_text_width + 10.0))
	var total_width := id_width + gap + TILE_STAT_ICONS.size() * (icon_size + gap) - gap
	var left := roundf(origin.x - total_width * 0.5)

	var id_rect := Rect2(left, origin.y, id_width, icon_size)
	_screen_labels.draw_rect(id_rect, Color("0b0f14e8"))
	_screen_labels.draw_rect(id_rect, Color("ffffff30"), false, 1.0)
	_draw_label_text(_stat_number_font, tile_id, id_rect.get_center(), id_font_size, Color.WHITE, 0)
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
	return icon_size + 5.0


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


func _draw_unit_markers(font: Font, units: Array, origin: Vector2) -> void:
	if _camera.zoom.x < 0.4:
		_draw_compact_units(font, units, origin)
		return

	var total_width := -4.0
	var sizes: Array[Vector2] = []
	for unit in units:
		var strength: Dictionary = unit["strength"]
		var size := _unit_card_size(unit["unit_type"], strength.size())
		sizes.append(size)
		total_width += size.x + 4.0
	var left := roundf(origin.x - total_width * 0.5)
	for card_index in range(units.size()):
		var unit: Dictionary = units[card_index]
		var kind: String = unit["unit_type"]
		var strength: Dictionary = unit["strength"]
		var columns := clampi(strength.size(), 1, 2)
		var rows := maxi(1, ceili(float(strength.size()) / float(columns)))
		var rect := Rect2(Vector2(left, origin.y), sizes[card_index])
		_drawn_unit_cards.append({
			"unit": unit,
			"polygon": _unit_card_polygon(rect, kind),
		})
		_draw_unit_card_frame(rect, kind, unit["country_id"])
		if _is_same_unit(unit, _selected_unit):
			_draw_selected_unit_highlight(rect, kind)

		var content_height := UNIT_CARD_HEADER + UNIT_CARD_PADDING * 2.0 + _unit_grid_span(rows)
		var top := rect.get_center().y - content_height * 0.5
		if kind == "air_force":
			top -= 8.0
		var center_x := rect.get_center().x
		_draw_label_text(font, unit["id"], Vector2(center_x, top + 9.0), 13, Color.WHITE, 0)
		var divider := Vector2(minf(_unit_grid_span(columns), rect.size.x - 10.0) * 0.5, 0.0)
		var divider_center := Vector2(center_x, top + 18.0)
		_screen_labels.draw_line(divider_center - divider, divider_center + divider, Color("ffffff50"))
		_draw_unit_strength(font, strength, Vector2(center_x, top + UNIT_CARD_HEADER + UNIT_CARD_PADDING))
		left += rect.size.x + 4.0


func _draw_unit_strength(font: Font, strength: Dictionary, origin: Vector2) -> void:
	var columns := clampi(strength.size(), 1, 2)
	var ink := Color("f4f0da")
	var step := UNIT_CELL_SIZE + UNIT_CELL_GAP
	var index := 0
	for troop in strength:
		@warning_ignore("integer_division")
		var row := index / columns
		var row_columns := mini(columns, strength.size() - row * columns)
		var row_left := origin.x - _unit_grid_span(row_columns) * 0.5
		var position := Vector2(row_left + (index % columns) * step, origin.y + row * step).round()
		var cell := Rect2(position, Vector2.ONE * UNIT_CELL_SIZE)
		_screen_labels.draw_rect(cell, Color("00000029"))
		var symbol_position := position + Vector2(
			(UNIT_CELL_SIZE - UNIT_SYMBOLS.SYMBOL_SIZE.x) * 0.5, 1.0
		)
		UNIT_SYMBOLS.draw_symbol(
			_screen_labels, font, troop, symbol_position, ink, _use_unit_silhouettes
		)
		_draw_label_text(
			font, str(int(strength[troop])), Vector2(cell.get_center().x, position.y + 21.0), 11, ink, 0
		)
		index += 1


func _draw_compact_units(font: Font, units: Array, origin: Vector2) -> void:
	var groups := {}
	for unit in units:
		var key := "%s:%s" % [unit["country_id"], unit["unit_type"]]
		if groups.has(key):
			groups[key]["count"] += 1
		else:
			groups[key] = {"type": unit["unit_type"], "country": unit["country_id"], "count": 1}
	var left := roundf(origin.x - (groups.size() * 28.0 - 3.0) * 0.5)
	for group in groups.values():
		var width := 22.0 if group["type"] == "army" else 25.0
		var rect := Rect2(left + (25.0 - width) * 0.5, origin.y, width, 22.0)
		_draw_unit_card_frame(rect, group["type"], group["country"])
		_draw_label_text(font, str(group["count"]), rect.get_center(), 12, Color.WHITE, 0)
		left += 28.0


func _unit_card_size(kind: String, troop_count: int) -> Vector2:
	var columns := clampi(troop_count, 1, 2)
	var rows := maxi(1, ceili(float(troop_count) / float(columns)))
	var width := _unit_grid_span(columns) + UNIT_CARD_PADDING * 2.0
	var height := _unit_grid_span(rows) + UNIT_CARD_PADDING * 2.0 + UNIT_CARD_HEADER
	match kind:
		"navy":
			return Vector2(width + 20.0, height)
		"air_force":
			return Vector2(maxf(65.0, roundf(width * 1.6)), height + 26.0)
		_:
			return Vector2.ONE * maxf(width, height)


func _draw_unit_card_frame(rect: Rect2, kind: String, country_id: String) -> void:
	var points := _unit_card_polygon(rect, kind)
	var palette: Array = UNIT_PALETTES[kind]
	var faction_border := Color("f4a298") if country_id == "SOV" else Color("c2d3e0")
	_screen_labels.draw_colored_polygon(points, palette[0])
	points.append(points[0])
	_screen_labels.draw_polyline(points, faction_border, 1.0, true)
	if rect.size.y > 22.0:
		var inner := PackedVector2Array()
		var center := rect.get_center()
		for point in points:
			inner.append(center + (point - center) * 0.9)
		var tint: Color = palette[1]
		tint.a = 0.62
		_screen_labels.draw_polyline(inner, tint, 1.0, true)


func _draw_selected_unit_highlight(rect: Rect2, kind: String) -> void:
	var fill_poly := _unit_card_polygon(rect, kind)
	_screen_labels.draw_colored_polygon(fill_poly, Color("ffd24c30"))
	var outline_poly := _unit_card_polygon(rect.grow(3.0), kind)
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


func _unit_card_polygon(rect: Rect2, kind: String) -> PackedVector2Array:
	var center := rect.get_center()
	match kind:
		"navy":
			var bevel := minf(rect.size.x * 0.19, 11.0)
			return PackedVector2Array([
				Vector2(rect.position.x + bevel, rect.position.y),
				Vector2(rect.end.x - bevel, rect.position.y), Vector2(rect.end.x, center.y),
				Vector2(rect.end.x - bevel, rect.end.y),
				Vector2(rect.position.x + bevel, rect.end.y), Vector2(rect.position.x, center.y),
			])
		"air_force":
			return PackedVector2Array([
				Vector2(center.x, rect.position.y), Vector2(rect.end.x, center.y),
				Vector2(center.x, rect.end.y), Vector2(rect.position.x, center.y),
			])
		_:
			return PackedVector2Array([
				rect.position, Vector2(rect.end.x, rect.position.y),
				rect.end, Vector2(rect.position.x, rect.end.y),
			])


func _unit_grid_span(cells: int) -> float:
	return cells * UNIT_CELL_SIZE + (cells - 1) * UNIT_CELL_GAP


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
