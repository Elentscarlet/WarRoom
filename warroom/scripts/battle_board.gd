extends Control

## Procedural War Room Battle Board overlay with HP damage columns,
## 3-stage d12 combat resolution, Force Advantage, and 10-hit casualty batches.

signal closed
signal conflict_confirmation_changed(tile_id: String, fully_confirmed: bool)
signal resources_deducted(country_id: String, deltas: Dictionary)
signal battle_resolved(tile_id: String, surviving_units: Array)
signal battle_report_logged(report: Dictionary)
signal infrastructure_destroyed(tile_id: String)
signal pending_deployment_destroyed(country_id: String, tile_id: String, troop: String)
signal server_combat_action(action: String, payload: Dictionary)

var multiplayer_mode := false

const UNIT_SYMBOLS := preload("res://scripts/unit_symbols.gd")
const COMBAT := preload("res://scripts/battle_combat.gd")

const PANEL_BG := Color("091725f2")
const PANEL_BORDER := Color("385465")
const TITLE_COLOR := Color("e9d5a8")
const TEXT_COLOR := Color("dce9e9")
const MUTED_COLOR := Color("a4bbc1")

const AXIS_COUNTRIES := ["GER", "ITA", "JPN"]

const LAND_SLOTS := [
	{"row": 10, "troop": "bmr", "stance": "战略轰炸", "air": 1, "surface": 4, "surface_label": "轰炸", "hp": 2, "accent": Color("b94038")},
	{"row": 9, "troop": "bmr", "stance": "空地支援", "air": 1, "surface": 4, "surface_label": "对地", "hp": 2, "accent": Color("b94038")},
	{"row": 8, "troop": "ftr", "stance": "制空", "air": 3, "surface": 0, "surface_label": "对地", "hp": 2, "accent": Color("478a4e")},
	{"row": 7, "troop": "ftr", "stance": "对地", "air": 0, "surface": 3, "surface_label": "对地", "hp": 2, "accent": Color("478a4e")},
	{"row": 5, "troop": "arm", "stance": "防御", "air": 1, "surface": 2, "surface_label": "对地", "hp": 3, "accent": Color("5f7d43")},
	{"row": 4, "troop": "arm", "stance": "进攻", "air": 0, "surface": 4, "surface_label": "对地", "hp": 2, "accent": Color("5f7d43")},
	{"row": 3, "troop": "art", "stance": "防空", "air": 2, "surface": 1, "surface_label": "对地", "hp": 2, "accent": Color("486399")},
	{"row": 2, "troop": "art", "stance": "对地", "air": 0, "surface": 2, "surface_label": "对地", "hp": 2, "accent": Color("486399")},
	{"row": 1, "troop": "inf", "stance": "防御", "air": 0, "surface": 1, "surface_label": "对地", "hp": 2, "accent": Color("9a8238")},
	{"row": 0, "troop": "inf", "stance": "进攻", "air": 0, "surface": 2, "surface_label": "对地", "hp": 1, "accent": Color("9a8238")},
]

const OCEAN_SLOTS := [
	{"row": 11, "troop": "bmr", "stance": "港口轰炸", "air": 1, "surface": 4, "surface_label": "轰炸", "hp": 2, "accent": Color("b94038")},
	{"row": 10, "troop": "bmr", "stance": "对海轰炸", "air": 1, "surface": 3, "surface_label": "对海", "hp": 2, "accent": Color("b94038")},
	{"row": 9, "troop": "ftr", "stance": "制空", "air": 3, "surface": 0, "surface_label": "对海", "hp": 2, "accent": Color("478a4e")},
	{"row": 8, "troop": "ftr", "stance": "对海", "air": 0, "surface": 3, "surface_label": "对海", "hp": 2, "accent": Color("478a4e")},
	{"row": 6, "troop": "BB", "stance": "防空", "air": 2, "surface": 3, "surface_label": "对海", "hp": 3, "accent": Color("9b3e3b")},
	{"row": 5, "troop": "BB", "stance": "进攻", "air": 1, "surface": 4, "surface_label": "对海", "hp": 3, "accent": Color("9b3e3b")},
	{"row": 4, "troop": "CV", "stance": "防空", "air": 2, "surface": 1, "surface_label": "对海", "hp": 3, "accent": Color("3f8166")},
	{"row": 3, "troop": "CV", "stance": "进攻", "air": 1, "surface": 2, "surface_label": "对海", "hp": 3, "accent": Color("3f8166")},
	{"row": 2, "troop": "CR", "stance": "护航", "air": 2, "surface": 2, "surface_label": "对海", "hp": 2, "accent": Color("486399")},
	{"row": 1, "troop": "CR", "stance": "进攻", "air": 1, "surface": 3, "surface_label": "对海", "hp": 2, "accent": Color("486399")},
	{"row": 0, "troop": "SS", "stance": "潜航", "air": 0, "surface": 2, "surface_label": "对海", "hp": 2, "accent": Color("9a8238")},
]

const TROOP_LABELS := {
	"bmr": "轰炸机",
	"ftr": "战斗机",
	"arm": "坦克",
	"art": "炮兵",
	"inf": "步兵",
	"BB": "战列舰",
	"CV": "航母",
	"CR": "巡洋舰",
	"SS": "潜艇",
}

const STAGE_TITLES := {
	"setup": "布阵阶段",
	"air": "第一阶段：空战 (对空)",
	"bombing": "第二阶段：轰炸",
	"surface": "第三阶段：陆战 / 海战",
	"done": "战斗结算完成",
}


class BattleSlotControl extends Control:
	var side := ""
	var troop := ""
	var stance := ""
	var max_hp := 2
	var accent := Color("416073")
	var my_country_id := ""
	var locked := false
	var hit_target_valid := false
	var repair_target_valid := false
	var tokens: Array[Dictionary] = []  # [{"country_id", "unit_id", "troop", "stance", "hp", "max_hp"}]
	var move_handler: Callable
	var click_handler: Callable
	var _hovered := false

	func _ready() -> void:
		mouse_filter = Control.MOUSE_FILTER_STOP
		mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
		mouse_entered.connect(func() -> void:
			_hovered = true
			queue_redraw()
		)
		mouse_exited.connect(func() -> void:
			_hovered = false
			queue_redraw()
		)

	func _has_owned_tokens() -> bool:
		for tok in tokens:
			if str(tok.get("country_id", "")) == my_country_id and int(tok.get("hp", 0)) > 0 and not bool(tok.get("escaped", false)):
				return true
		return false

	func _gui_input(event: InputEvent) -> void:
		if event is InputEventMouseButton:
			var mb := event as InputEventMouseButton
			if mb.button_index == MOUSE_BUTTON_LEFT and mb.pressed and click_handler.is_valid():
				click_handler.call(side, troop, stance)

	func _get_drag_data(_at_position: Vector2) -> Variant:
		if locked or not _has_owned_tokens():
			return null
		var preview := Label.new()
		preview.text = "%s · %s" % [str(TROOP_LABELS.get(troop, troop)), stance]
		preview.add_theme_font_size_override("font_size", 13)
		set_drag_preview(preview)
		return {"type": "battle_token", "side": side, "troop": troop, "from_stance": stance}

	func _can_drop_data(_at_position: Vector2, data: Variant) -> bool:
		if locked:
			return false
		return (
			data is Dictionary
			and str(data.get("type", "")) == "battle_token"
			and str(data.get("side", "")) == side
			and str(data.get("troop", "")) == troop
			and str(data.get("from_stance", "")) != stance
		)

	func _drop_data(_at_position: Vector2, data: Variant) -> void:
		if move_handler.is_valid():
			move_handler.call(side, troop, str(data["from_stance"]), stance)

	func _draw() -> void:
		# Sub-columns: Axis -> [阵亡(0), 受伤(1), 受损(2)?, 完整(max_hp)]; Allies -> mirrored.
		var col_count := max_hp + 1
		var col_w := size.x / float(col_count)
		var hp_order: Array[int] = []
		if side == "axis":
			for hp_val in range(0, max_hp + 1):
				hp_order.append(hp_val)
		else:
			for hp_val in range(max_hp, -1, -1):
				hp_order.append(hp_val)

		var font := ThemeDB.fallback_font
		for c_idx in range(col_count):
			var hp_val: int = hp_order[c_idx]
			var cell_rect := Rect2(float(c_idx) * col_w, 0.0, col_w, size.y)
			var cell_bg: Color
			var label_str: String
			if hp_val == 0:
				cell_bg = Color("2b2f33eb")
				label_str = "阵亡"
			elif hp_val == max_hp:
				cell_bg = Color(accent.r * 0.24, accent.g * 0.24, accent.b * 0.24, 0.92)
				label_str = "%s·%s" % [str(TROOP_LABELS.get(troop, troop)), stance] if c_idx == (col_count - 1 if side == "axis" else 0) else "完整"
			elif hp_val == 1:
				cell_bg = Color(accent.r * 0.16, accent.g * 0.12, accent.b * 0.12, 0.90)
				label_str = "受伤"
			else:
				cell_bg = Color(accent.r * 0.19, accent.g * 0.17, accent.b * 0.12, 0.90)
				label_str = "受损"

			draw_rect(cell_rect, cell_bg, true)
			draw_rect(cell_rect, Color(accent, 0.45), false, 1.0)
			var lbl_col := Color("868e96") if hp_val == 0 else Color("c7d6dc")
			draw_string(font, Vector2(cell_rect.position.x + 5.0, 14.0), label_str, HORIZONTAL_ALIGNMENT_LEFT, col_w - 8.0, 10, lbl_col)

			# Draw tokens matching this hp_val
			var bucket: Array[Dictionary] = []
			for tok in tokens:
				if int(tok.get("hp", max_hp)) == hp_val:
					bucket.append(tok)
			if bucket.is_empty():
				continue
			var chip_size := clampf(size.y - 24.0, 16.0, 24.0)
			var gap := 2.0
			var max_chips := maxi(1, int((col_w - 32.0) / (chip_size + gap)))
			var shown := mini(bucket.size(), max_chips)
			var start_x := cell_rect.position.x + 5.0
			var top_y := 19.0
			for idx in range(shown):
				var tok: Dictionary = bucket[idx]
				var cid := str(tok["country_id"])
				var owned := cid == my_country_id
				var style := UNIT_SYMBOLS.get_faction_style(cid)
				var chip_rect := Rect2(start_x + float(idx) * (chip_size + gap), top_y, chip_size, chip_size)
				var body_col: Color = Color("495057") if hp_val == 0 else style["body"]
				draw_rect(chip_rect, body_col)
				var edge_col := Color("e9d5a8") if (owned and hp_val > 0) else Color(style["edge"], 0.7)
				draw_rect(chip_rect, edge_col, false, 1.4 if owned else 1.0)
				UNIT_SYMBOLS.draw_troop_symbol(self, troop, chip_rect.grow(-3.0), Color("adb5bd") if hp_val == 0 else style["ink"], 1.3)

			var count_text := "×%d" % bucket.size()
			var text_pos := Vector2(start_x + float(shown) * (chip_size + gap) + 3.0, top_y + chip_size * 0.74)
			draw_string(font, text_pos, count_text, HORIZONTAL_ALIGNMENT_LEFT, -1, 11, Color("adb5bd") if hp_val == 0 else Color("f8f9fa"))

		var border_col := Color("51cf66") if repair_target_valid else (Color("ffd43b") if hit_target_valid else (Color("e9d5a8") if _hovered else Color(accent, 0.85)))
		var border_w := 2.4 if (repair_target_valid or hit_target_valid) else (1.8 if _hovered else 1.2)
		draw_rect(Rect2(Vector2.ZERO, size), border_col, false, border_w)


var _title_label: Label
var _owner_label: Label
var _power_label: Label
var _stage_label: Label
var _hits_box: HBoxContainer
var _dice_bar: VBoxContainer
var _repair_box: HBoxContainer
var _sfx: Node
var _reset_btn: Button
var _confirm_btn: Button
var _roll_btn: Button
var _rows_box: VBoxContainer
var _slot_controls: Array[BattleSlotControl] = []

var _current_tile_id := ""
var _current_tile_info: Dictionary = {}
var _current_is_sea := false
var _current_units: Array = []
var _my_country_id := ""
var _slot_stats: Dictionary = {}
var _stockpiles: Dictionary = {}
var _repair_mode := false
var _repair_resource := "osr"

var _placements_by_tile: Dictionary = {}  # tile_id -> Array[Dictionary] (all tokens on this tile)
var _confirmed_by_tile: Dictionary = {}
var _participants_by_tile: Dictionary = {}
var _combat_by_tile: Dictionary = {}  # tile_id -> { stage, rolled, pending_hits: {axis:{}, allies:{}}, active_color, adv, log }


func _ready() -> void:
	visible = false
	mouse_filter = Control.MOUSE_FILTER_STOP
	set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)

	var backdrop := ColorRect.new()
	backdrop.color = Color(0.02, 0.05, 0.08, 0.92)
	backdrop.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	add_child(backdrop)

	var center := CenterContainer.new()
	center.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	add_child(center)

	var panel := PanelContainer.new()
	panel.custom_minimum_size = Vector2(1220.0, 740.0)
	var style := StyleBoxFlat.new()
	style.bg_color = PANEL_BG
	style.border_color = Color("4b6f86")
	style.set_border_width_all(2)
	style.set_corner_radius_all(10)
	style.shadow_color = Color(0.0, 0.0, 0.0, 0.45)
	style.shadow_size = 12
	style.content_margin_left = 18
	style.content_margin_right = 18
	style.content_margin_top = 14
	style.content_margin_bottom = 14
	panel.add_theme_stylebox_override("panel", style)
	center.add_child(panel)

	var vbox := VBoxContainer.new()
	vbox.add_theme_constant_override("separation", 10)
	panel.add_child(vbox)

	var top_bar := HBoxContainer.new()
	top_bar.add_theme_constant_override("separation", 10)
	vbox.add_child(top_bar)

	_title_label = Label.new()
	_title_label.add_theme_font_size_override("font_size", 20)
	_title_label.add_theme_color_override("font_color", TITLE_COLOR)
	top_bar.add_child(_title_label)

	_owner_label = Label.new()
	_owner_label.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_owner_label.vertical_alignment = VERTICAL_ALIGNMENT_CENTER
	_owner_label.add_theme_font_size_override("font_size", 12)
	_owner_label.add_theme_color_override("font_color", MUTED_COLOR)
	top_bar.add_child(_owner_label)

	_reset_btn = Button.new()
	_reset_btn.text = "重置己方"
	_reset_btn.custom_minimum_size = Vector2(88.0, 32.0)
	_reset_btn.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	_style_action_button(_reset_btn, Color("1a3042"), Color("48697e"))
	_reset_btn.pressed.connect(_reset_my_placements)
	top_bar.add_child(_reset_btn)

	_confirm_btn = Button.new()
	_confirm_btn.text = "确认"
	_confirm_btn.custom_minimum_size = Vector2(88.0, 32.0)
	_confirm_btn.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	_style_action_button(_confirm_btn, Color("1e4d3a"), Color("40916c"))
	_confirm_btn.pressed.connect(_toggle_confirm)
	top_bar.add_child(_confirm_btn)

	var close_btn := Button.new()
	close_btn.text = "返回地图"
	close_btn.custom_minimum_size = Vector2(88.0, 32.0)
	close_btn.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	_style_action_button(close_btn, Color("1e2c3a"), Color("496173"))
	close_btn.pressed.connect(close_board)
	top_bar.add_child(close_btn)

	# Combat bar: live power, stage, roll button, pending hit pills
	var combat_panel := PanelContainer.new()
	var cp_style := StyleBoxFlat.new()
	cp_style.bg_color = Color("0e1f2f")
	cp_style.border_color = Color("46687d")
	cp_style.set_border_width_all(1)
	cp_style.set_corner_radius_all(6)
	cp_style.content_margin_left = 12
	cp_style.content_margin_right = 12
	cp_style.content_margin_top = 8
	cp_style.content_margin_bottom = 8
	combat_panel.add_theme_stylebox_override("panel", cp_style)
	vbox.add_child(combat_panel)

	var cb_box := VBoxContainer.new()
	cb_box.add_theme_constant_override("separation", 6)
	combat_panel.add_child(cb_box)

	var cb_top := HBoxContainer.new()
	cb_top.add_theme_constant_override("separation", 12)
	cb_box.add_child(cb_top)

	_stage_label = Label.new()
	_stage_label.add_theme_font_size_override("font_size", 13)
	_stage_label.add_theme_color_override("font_color", TITLE_COLOR)
	cb_top.add_child(_stage_label)

	_power_label = Label.new()
	_power_label.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_power_label.add_theme_font_size_override("font_size", 12)
	_power_label.add_theme_color_override("font_color", TEXT_COLOR)
	cb_top.add_child(_power_label)

	_roll_btn = Button.new()
	_roll_btn.text = "掷骰"
	_roll_btn.custom_minimum_size = Vector2(124.0, 30.0)
	_roll_btn.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	_style_action_button(_roll_btn, Color("5a4114"), Color("d4a038"))
	_roll_btn.pressed.connect(_on_roll_or_advance)
	cb_top.add_child(_roll_btn)

	_dice_bar = VBoxContainer.new()
	_dice_bar.add_theme_constant_override("separation", 4)
	_dice_bar.visible = false
	cb_box.add_child(_dice_bar)

	_hits_box = HBoxContainer.new()
	_hits_box.add_theme_constant_override("separation", 6)
	cb_box.add_child(_hits_box)

	_repair_box = HBoxContainer.new()
	_repair_box.add_theme_constant_override("separation", 6)
	_repair_box.visible = false
	cb_box.add_child(_repair_box)

	var hdr := HBoxContainer.new()
	hdr.add_theme_constant_override("separation", 6)
	vbox.add_child(hdr)
	hdr.add_child(_make_hdr_label("序号", 30.0))
	hdr.add_child(_make_hdr_label("轴心国 (阵亡 | 受伤 | 受损 | 完整)", 0.0, true))
	hdr.add_child(_make_hdr_label("对空 / 攻击 / 血量", 148.0))
	hdr.add_child(_make_hdr_label("同盟国 (完整 | 受损 | 受伤 | 阵亡)", 0.0, true))
	hdr.add_child(_make_hdr_label("序号", 30.0))

	var scroll := ScrollContainer.new()
	scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	vbox.add_child(scroll)

	_rows_box = VBoxContainer.new()
	_rows_box.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_rows_box.add_theme_constant_override("separation", 4)
	scroll.add_child(_rows_box)


func _style_action_button(btn: Button, bg: Color, border: Color) -> void:
	for state_name in ["normal", "hover", "pressed", "disabled"]:
		var sb := StyleBoxFlat.new()
		sb.set_corner_radius_all(5)
		sb.set_border_width_all(1)
		sb.content_margin_left = 10
		sb.content_margin_right = 10
		sb.content_margin_top = 4
		sb.content_margin_bottom = 4
		match state_name:
			"normal":
				sb.bg_color = bg
				sb.border_color = border
			"hover":
				sb.bg_color = bg.lightened(0.14)
				sb.border_color = border.lightened(0.2)
			"pressed":
				sb.bg_color = bg.darkened(0.15)
				sb.border_color = border
			"disabled":
				sb.bg_color = Color("162430")
				sb.border_color = Color("2d4252")
		btn.add_theme_stylebox_override(state_name, sb)
	btn.add_theme_font_size_override("font_size", 12)
	btn.add_theme_color_override("font_color", TEXT_COLOR)
	btn.add_theme_color_override("font_disabled_color", Color("6b8290"))


func _make_hdr_label(text_val: String, min_w: float, expand: bool = false) -> Label:
	var l := Label.new()
	l.text = text_val
	l.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	l.add_theme_font_size_override("font_size", 12)
	l.add_theme_color_override("font_color", TITLE_COLOR)
	if expand:
		l.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	else:
		l.custom_minimum_size = Vector2(min_w, 18.0)
	return l


func set_sound_manager(sfx: Node) -> void:
	_sfx = sfx


func _play_sfx(sfx_name: String) -> void:
	if _sfx != null and _sfx.has_method("play"):
		_sfx.play(sfx_name)


func set_my_country(country_id: String) -> void:
	_my_country_id = country_id
	_repair_mode = false
	_update_owner_hint()
	_refresh_all()


func set_stockpiles(stockpiles: Dictionary) -> void:
	_stockpiles = stockpiles.duplicate(true)
	if visible:
		_refresh_all()


func _is_my_locked() -> bool:
	if _current_tile_id.is_empty() or _my_country_id.is_empty():
		return false
	var st := str(_combat_by_tile.get(_current_tile_id, {}).get("stage", "setup"))
	if st != "setup":
		return true
	return bool(_confirmed_by_tile.get(_current_tile_id, {}).get(_my_country_id, false))


func is_tile_fully_confirmed(tile_id: String) -> bool:
	var participants: Variant = _participants_by_tile.get(tile_id, [])
	if not (participants is Array) or participants.is_empty():
		return false
	var conf: Dictionary = _confirmed_by_tile.get(tile_id, {})
	for cid in participants:
		if not bool(conf.get(str(cid), false)):
			return false
	return true


func open_battle(tile_info: Dictionary, is_sea: bool, units: Array, my_country_id: String) -> void:
	_current_tile_id = str(tile_info.get("id", ""))
	_current_tile_info = tile_info.duplicate(true)
	_current_is_sea = is_sea
	_current_units = units.duplicate(true)
	_my_country_id = my_country_id
	_repair_mode = false

	_slot_stats.clear()
	for sd in (OCEAN_SLOTS if is_sea else LAND_SLOTS):
		_slot_stats["%s:%s" % [sd["troop"], sd["stance"]]] = sd

	var tile_name := str(tile_info.get("name_zh", ""))
	if tile_name.is_empty():
		tile_name = str(tile_info.get("name", ""))
	var kind_text := "海战面板" if is_sea else "陆战面板"
	_title_label.text = "%s · %s %s" % [kind_text, _current_tile_id, tile_name]

	if not _placements_by_tile.has(_current_tile_id):
		_init_default_placements()
	if not _combat_by_tile.has(_current_tile_id):
		_combat_by_tile[_current_tile_id] = {
			"stage": "setup",
			"rolled": false,
			"pending_hits": {"axis": {}, "allies": {}},
			"active_color": "",
			"note": "",
		}

	var participants: Array[String] = []
	for u in _current_units:
		if u is Dictionary:
			var cid := str(u.get("country_id", ""))
			if not cid.is_empty() and not participants.has(cid):
				participants.append(cid)
	_participants_by_tile[_current_tile_id] = participants

	_rebuild_rows()
	_refresh_all()
	visible = true
	modulate.a = 0.0
	var tw := create_tween()
	tw.tween_property(self, "modulate:a", 1.0, 0.16).set_trans(Tween.TRANS_SINE).set_ease(Tween.EASE_OUT)
	_play_sfx("battle_start")


func close_board() -> void:
	visible = false
	closed.emit()


func _init_default_placements() -> void:
	var slots_def: Array = OCEAN_SLOTS if _current_is_sea else LAND_SLOTS
	var first_by_troop := {}
	for sd in slots_def:
		var t := str(sd["troop"])
		if not first_by_troop.has(t):
			first_by_troop[t] = sd

	var all_tokens: Array[Dictionary] = []
	for u in _current_units:
		if not (u is Dictionary):
			continue
		var cid := str(u.get("country_id", ""))
		var side := "axis" if AXIS_COUNTRIES.has(cid) else "allies"
		var strength: Variant = u.get("strength", {})
		if not (strength is Dictionary):
			continue
		for troop_key in strength:
			var troop := str(troop_key)
			var cnt := int(strength[troop_key])
			if cnt <= 0 or not first_by_troop.has(troop):
				continue
			var sd: Dictionary = first_by_troop[troop]
			var max_hp := int(sd["hp"])
			for _i in range(cnt):
				all_tokens.append({
					"country_id": cid,
					"unit_id": str(u.get("id", "")),
					"side": side,
					"troop": troop,
					"stance": str(sd["stance"]),
					"hp": max_hp,
					"max_hp": max_hp,
				})
	_placements_by_tile[_current_tile_id] = all_tokens


func _rebuild_rows() -> void:
	for child in _rows_box.get_children():
		_rows_box.remove_child(child)
		child.queue_free()
	_slot_controls.clear()

	var slots_def: Array = OCEAN_SLOTS if _current_is_sea else LAND_SLOTS
	var inserted_cmd := false
	var cmd_threshold := 7 if _current_is_sea else 6

	for sd in slots_def:
		var rnum := int(sd["row"])
		if not inserted_cmd and rnum < cmd_threshold:
			inserted_cmd = true
			_add_command_divider(cmd_threshold)

		var row_box := HBoxContainer.new()
		row_box.add_theme_constant_override("separation", 6)
		row_box.custom_minimum_size = Vector2(0.0, 50.0)
		_rows_box.add_child(row_box)

		var left_idx := _make_hdr_label(str(rnum), 30.0)
		left_idx.vertical_alignment = VERTICAL_ALIGNMENT_CENTER
		row_box.add_child(left_idx)

		row_box.add_child(_make_slot("axis", sd))
		row_box.add_child(_make_stats_cell(sd))
		row_box.add_child(_make_slot("allies", sd))

		var right_idx := _make_hdr_label(str(rnum), 30.0)
		right_idx.vertical_alignment = VERTICAL_ALIGNMENT_CENTER
		row_box.add_child(right_idx)


func _add_command_divider(row_num: int) -> void:
	var bar := PanelContainer.new()
	var s := StyleBoxFlat.new()
	s.bg_color = Color("162a3b")
	s.border_color = Color("547182")
	s.set_border_width_all(1)
	s.content_margin_left = 10
	s.content_margin_right = 10
	s.content_margin_top = 3
	s.content_margin_bottom = 3
	bar.add_theme_stylebox_override("panel", s)
	_rows_box.add_child(bar)

	var h := HBoxContainer.new()
	bar.add_child(h)
	var l_axis := Label.new()
	l_axis.text = "◀ 轴心国指挥部 (AXIS)"
	l_axis.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	l_axis.add_theme_font_size_override("font_size", 11)
	l_axis.add_theme_color_override("font_color", TITLE_COLOR)
	h.add_child(l_axis)

	var l_mid := Label.new()
	l_mid.text = "— 第 %d 格 · 兵种优势区 —" % row_num
	l_mid.add_theme_font_size_override("font_size", 11)
	l_mid.add_theme_color_override("font_color", MUTED_COLOR)
	h.add_child(l_mid)

	var l_allies := Label.new()
	l_allies.text = "同盟国指挥部 (ALLIES) ▶"
	l_allies.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT
	l_allies.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	l_allies.add_theme_font_size_override("font_size", 11)
	l_allies.add_theme_color_override("font_color", TITLE_COLOR)
	h.add_child(l_allies)


func _make_slot(side: String, sd: Dictionary) -> BattleSlotControl:
	var slot := BattleSlotControl.new()
	slot.side = side
	slot.troop = str(sd["troop"])
	slot.stance = str(sd["stance"])
	slot.max_hp = int(sd["hp"])
	slot.accent = sd["accent"]
	slot.my_country_id = _my_country_id
	slot.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	slot.move_handler = Callable(self, &"_on_move_token")
	slot.click_handler = Callable(self, &"_on_click_slot")
	_slot_controls.append(slot)
	return slot


func _make_stats_cell(sd: Dictionary) -> PanelContainer:
	var box := PanelContainer.new()
	box.custom_minimum_size = Vector2(148.0, 0.0)
	var s := StyleBoxFlat.new()
	s.bg_color = Color("102232")
	s.border_color = sd["accent"]
	s.set_border_width_all(1)
	s.set_corner_radius_all(4)
	box.add_theme_stylebox_override("panel", s)

	var h := HBoxContainer.new()
	h.alignment = BoxContainer.ALIGNMENT_CENTER
	h.add_theme_constant_override("separation", 6)
	box.add_child(h)

	var air_lbl := Label.new()
	air_lbl.text = "空%d" % int(sd["air"])
	air_lbl.add_theme_font_size_override("font_size", 11)
	air_lbl.add_theme_color_override("font_color", Color("f8f9fa") if int(sd["air"]) > 0 else Color("5c7382"))
	h.add_child(air_lbl)

	var surf_lbl := Label.new()
	surf_lbl.text = "%s%d" % [str(sd["surface_label"]), int(sd["surface"])]
	surf_lbl.add_theme_font_size_override("font_size", 11)
	var surf_col := Color("f59f00") if int(sd["surface"]) > 0 else Color("5c7382")
	if _current_is_sea and int(sd["surface"]) > 0:
		surf_col = Color("66d9e8")
	surf_lbl.add_theme_color_override("font_color", surf_col)
	h.add_child(surf_lbl)

	var hp_lbl := Label.new()
	hp_lbl.text = "血%d" % int(sd["hp"])
	hp_lbl.add_theme_font_size_override("font_size", 11)
	hp_lbl.add_theme_color_override("font_color", Color("8ce99a"))
	h.add_child(hp_lbl)
	return box


func _tokens_by_side() -> Dictionary:
	var out := {"axis": [], "allies": []}
	for tok in _placements_by_tile.get(_current_tile_id, []):
		out[str(tok["side"])].append(tok)
	return out


func _refresh_all() -> void:
	_update_owner_hint()
	var locked := _is_my_locked()
	var st_dict: Dictionary = _combat_by_tile.get(_current_tile_id, {})
	var stage := str(st_dict.get("stage", "setup"))
	if _confirm_btn != null:
		_confirm_btn.disabled = stage != "setup"
		_confirm_btn.text = "取消确认" if locked else "确认"
	if _reset_btn != null:
		_reset_btn.disabled = locked or stage != "setup"

	var by_side := _tokens_by_side()
	var adv := COMBAT.compute_force_advantage(by_side, _current_is_sea)
	var adv_text := "轴心优势" if adv == "axis" else ("同盟优势" if adv == "allies" else "兵种均势")

	var ax_air := COMBAT.compute_stage_power(by_side["axis"], "air", _slot_stats)
	var ax_bmb := COMBAT.compute_stage_power(by_side["axis"], "bombing", _slot_stats)
	var ax_port := 2 if (_current_is_sea and _has_port_support("axis") and _has_alive_tokens(by_side["axis"])) else 0
	var ax_srf := mini(COMBAT.MAX_DICE_PER_STAGE, COMBAT.compute_stage_power(by_side["axis"], "surface", _slot_stats) + ax_port)
	var al_air := COMBAT.compute_stage_power(by_side["allies"], "air", _slot_stats)
	var al_bmb := COMBAT.compute_stage_power(by_side["allies"], "bombing", _slot_stats)
	var al_port := 2 if (_current_is_sea and _has_port_support("allies") and _has_alive_tokens(by_side["allies"])) else 0
	var al_srf := mini(COMBAT.MAX_DICE_PER_STAGE, COMBAT.compute_stage_power(by_side["allies"], "surface", _slot_stats) + al_port)
	var srf_lbl := "海" if _current_is_sea else "地"
	var ax_p_txt := "(+2港)" if ax_port > 0 else ""
	var al_p_txt := "(+2港)" if al_port > 0 else ""

	_stage_label.text = str(STAGE_TITLES.get(stage, stage))
	_power_label.text = "轴心[空%d/轰%d/%s%d%s]  vs  同盟[空%d/轰%d/%s%d%s]  ·  %s" % [
		ax_air, ax_bmb, srf_lbl, ax_srf, ax_p_txt, al_air, al_bmb, srf_lbl, al_srf, al_p_txt, adv_text
	]

	var my_side := "axis" if AXIS_COUNTRIES.has(_my_country_id) else "allies"
	var pending_hits: Dictionary = st_dict.get("pending_hits", {"axis": {}, "allies": {}})
	var my_hits: Dictionary = pending_hits.get(my_side, {})
	var black_bmb: Dictionary = st_dict.get("pending_black_bombing", {"axis": 0, "allies": 0})
	var my_black_bmb := int(black_bmb.get(my_side, 0))
	var any_black_bmb := int(black_bmb.get("axis", 0)) + int(black_bmb.get("allies", 0)) > 0
	var any_pending := _total_hits(pending_hits.get("axis", {})) + _total_hits(pending_hits.get("allies", {})) > 0 or any_black_bmb

	if _roll_btn != null:
		if stage == "setup":
			_roll_btn.visible = false
		elif stage == "done":
			_roll_btn.visible = true
			_roll_btn.disabled = false
			_roll_btn.text = "整理战场并结算"
		elif not bool(st_dict.get("rolled", false)):
			_roll_btn.visible = true
			_roll_btn.disabled = false
			_roll_btn.text = "掷骰计算"
		elif not any_pending:
			_roll_btn.visible = true
			_roll_btn.disabled = false
			var rem_dice: Dictionary = st_dict.get("remaining_dice", {"axis": 0, "allies": 0})
			var rem_ax_d := int(rem_dice.get("axis", 0))
			var rem_al_d := int(rem_dice.get("allies", 0))
			if rem_ax_d > 0 or rem_al_d > 0:
				_roll_btn.text = "下一批骰子 (剩%d/%d)" % [rem_ax_d, rem_al_d]
			else:
				_roll_btn.text = "下一阶段"
		else:
			_roll_btn.visible = true
			_roll_btn.disabled = true
			_roll_btn.text = "分配伤亡中"

	# Refresh colored dice badges
	_refresh_dice_bar(st_dict)

	# Refresh hit pills
	for ch in _hits_box.get_children():
		_hits_box.remove_child(ch)
		ch.queue_free()

	var active_color := str(st_dict.get("active_color", ""))
	if stage in ["air", "bombing", "surface"] and bool(st_dict.get("rolled", false)):
		var note := str(st_dict.get("note", ""))
		var info_lbl := Label.new()
		info_lbl.text = note if not note.is_empty() else "请选择己方待分配命中颜色，再点击对应兵种格子承受 1 点伤害："
		info_lbl.add_theme_font_size_override("font_size", 11)
		info_lbl.add_theme_color_override("font_color", MUTED_COLOR)
		_hits_box.add_child(info_lbl)

		if _total_hits(my_hits) > 0:
			var shown_batch := 0
			for c in ["yellow", "blue", "green", "red", "black", "white"]:
				var cnt := int(my_hits.get(c, 0))
				if cnt <= 0 or shown_batch >= COMBAT.MAX_CASUALTY_BATCH:
					continue
				var batch_cnt := mini(cnt, COMBAT.MAX_CASUALTY_BATCH - shown_batch)
				shown_batch += batch_cnt
				var btn := Button.new()
				btn.text = "%s ×%d%s" % [str(COMBAT.COLOR_LABELS[c]), batch_cnt, " ✓" if active_color == c else ""]
				btn.custom_minimum_size = Vector2(68.0, 24.0)
				btn.add_theme_font_size_override("font_size", 11)
				var hex_col: Color = COMBAT.COLOR_HEX[c]
				btn.add_theme_color_override("font_color", hex_col if c != "black" else Color("dee2e6"))
				btn.pressed.connect(func() -> void:
					st_dict["active_color"] = c
					_refresh_all()
				)
				_hits_box.add_child(btn)
		elif any_pending:
			if stage == "bombing" and my_black_bmb > 0:
				var b_lbl := Label.new()
				b_lbl.text = "黑骰(%d)选择：" % my_black_bmb
				b_lbl.add_theme_font_size_override("font_size", 11)
				b_lbl.add_theme_color_override("font_color", Color("ffd43b"))
				_hits_box.add_child(b_lbl)

				if not _current_is_sea:
					var infra_btn := Button.new()
					infra_btn.text = "破坏当地设施"
					infra_btn.custom_minimum_size = Vector2(96.0, 24.0)
					infra_btn.add_theme_font_size_override("font_size", 11)
					infra_btn.pressed.connect(func() -> void:
						infrastructure_destroyed.emit(_current_tile_id)
						_emit_report("轰炸黑骰", "破坏 %s 基础设施（铁路与港口不可用）" % _current_tile_id)
						black_bmb[my_side] = maxi(0, my_black_bmb - 1)
						_refresh_all()
					)
					_hits_box.add_child(infra_btn)

				for rk in [["oil", "油"], ["iron", "钢"], ["osr", "民"]]:
					var rkey: String = str(rk[0])
					var rname: String = str(rk[1])
					var rbtn := Button.new()
					rbtn.text = "-1敌%s + 毁1待部署" % rname
					rbtn.custom_minimum_size = Vector2(114.0, 24.0)
					rbtn.add_theme_font_size_override("font_size", 10)
					rbtn.pressed.connect(func() -> void:
						var target_cid := _find_bombing_target_country(my_side)
						if not target_cid.is_empty():
							var sp_t: Dictionary = _stockpiles.get(target_cid, {})
							if int(sp_t.get(rkey, 0)) > 0:
								sp_t[rkey] = int(sp_t.get(rkey, 0)) - 1
								_stockpiles[target_cid] = sp_t
								resources_deducted.emit(target_cid, {rkey: 1})
							pending_deployment_destroyed.emit(target_cid, _current_tile_id, "")
							_emit_report("轰炸黑骰", "削减 %s 1%s 并摧毁 %s 1待部署单位" % [target_cid, rname, _current_tile_id])
						black_bmb[my_side] = maxi(0, my_black_bmb - 1)
						_refresh_all()
					)
					_hits_box.add_child(rbtn)
			else:
				var wait_lbl := Label.new()
				wait_lbl.text = "（己方无待分配，请切换至另一方操作）"
				wait_lbl.add_theme_font_size_override("font_size", 11)
				wait_lbl.add_theme_color_override("font_color", Color("ffd43b"))
				_hits_box.add_child(wait_lbl)

	# Sync slot controls
	_refresh_repair_bar(stage, my_side)
	var all_toks: Array = _placements_by_tile.get(_current_tile_id, [])
	for slot in _slot_controls:
		slot.my_country_id = _my_country_id
		slot.locked = locked
		var typed: Array[Dictionary] = []
		for tok in all_toks:
			if str(tok["side"]) == slot.side and str(tok["troop"]) == slot.troop and str(tok["stance"]) == slot.stance:
				typed.append(tok)
		slot.tokens = typed
		slot.repair_target_valid = (
			_repair_mode
			and slot.side == my_side
			and COMBAT.pick_repairable_token_index(typed, _my_country_id) >= 0
		)
		slot.hit_target_valid = (
			not _repair_mode
			and stage in ["air", "bombing", "surface"]
			and bool(st_dict.get("rolled", false))
			and slot.side == my_side
			and not active_color.is_empty()
			and COMBAT.pick_lowest_hp_token_index(typed, active_color, stage) >= 0
		)
		slot.queue_redraw()

	var should_highlight := false
	if stage == "setup":
		should_highlight = not locked
	elif stage in ["air", "bombing", "surface"]:
		should_highlight = _total_hits(my_hits) > 0
	if not _current_tile_id.is_empty():
		conflict_confirmation_changed.emit(_current_tile_id, not should_highlight)


func _total_hits(d: Dictionary) -> int:
	var s := 0
	for v in d.values():
		s += int(v)
	return s


func _update_owner_hint() -> void:
	if _owner_label == null:
		return
	var cname := str(UNIT_SYMBOLS.COUNTRY_NAMES.get(_my_country_id, _my_country_id))
	var stage := str(_combat_by_tile.get(_current_tile_id, {}).get("stage", "setup"))
	if stage != "setup":
		_owner_label.text = "当前操作国家：%s（战斗结算中）" % cname
	elif _is_my_locked():
		_owner_label.text = "当前操作国家：%s（已确认锁定，等待另一方确认）" % cname
	else:
		_owner_label.text = "当前操作国家：%s（仅可点击/拖拽调配己方兵牌）" % cname


func _toggle_confirm() -> void:
	if _current_tile_id.is_empty() or _my_country_id.is_empty():
		return
	if multiplayer_mode:
		server_combat_action.emit("confirm", {
			"tile_id": _current_tile_id,
			"country_id": _my_country_id,
			"confirmed": not _is_my_locked(),
		})
		_play_sfx("confirm")
		return
	if not _confirmed_by_tile.has(_current_tile_id):
		_confirmed_by_tile[_current_tile_id] = {}
	var conf: Dictionary = _confirmed_by_tile[_current_tile_id]
	conf[_my_country_id] = not bool(conf.get(_my_country_id, false))
	var full := is_tile_fully_confirmed(_current_tile_id)
	conflict_confirmation_changed.emit(_current_tile_id, full)
	_play_sfx("confirm")
	if full:
		var st_dict: Dictionary = _combat_by_tile[_current_tile_id]
		if str(st_dict.get("stage", "setup")) == "setup":
			var by_side := _tokens_by_side()
			var has_ax: bool = not (by_side["axis"] as Array).is_empty()
			var has_al: bool = not (by_side["allies"] as Array).is_empty()
			var ax_bmb_setup := COMBAT.compute_stage_power(by_side["axis"], "bombing", _slot_stats)
			var al_bmb_setup := COMBAT.compute_stage_power(by_side["allies"], "bombing", _slot_stats)
			if _current_is_sea and (not has_ax or not has_al):
				st_dict["stage"] = "bombing" if (ax_bmb_setup > 0 or al_bmb_setup > 0) else "done"
				st_dict["rolled"] = false
			elif not _current_is_sea and (not has_ax or not has_al):
				var inv_side := "axis" if has_ax else "allies"
				var has_land_inv := false
				for tok in by_side[inv_side]:
					if str(tok.get("troop", "")) in ["inf", "art", "arm"] and int(tok.get("hp", 0)) > 0:
						has_land_inv = true
						break
				var g_note := ""
				if has_land_inv:
					var g_roll := COMBAT.roll_d12_batch(2)
					var g_hit_troop := ""
					var color_to_troop := {"yellow": "inf", "blue": "art", "green": "arm"}
					var blacks := int(g_roll.get("black", 0))
					for c in ["yellow", "blue", "green"]:
						if int(g_roll.get(c, 0)) + blacks >= 2:
							var tr: String = str(color_to_troop[c])
							for tok in by_side[inv_side]:
								if str(tok.get("troop", "")) == tr and int(tok.get("hp", 0)) > 0:
									g_hit_troop = tr
									tok["hp"] = 0
									break
							if not g_hit_troop.is_empty():
								break
					if g_hit_troop.is_empty() and blacks >= 2:
						for tok in by_side[inv_side]:
							if str(tok.get("troop", "")) in ["inf", "art", "arm"] and int(tok.get("hp", 0)) > 0:
								g_hit_troop = str(tok.get("troop", ""))
								tok["hp"] = 0
								break
					var g_str := _format_roll_summary(g_roll)
					g_note = "驻防部队掷2骰:[%s] → %s" % [
						g_str,
						("击毁1个%s" % str(TROOP_LABELS.get(g_hit_troop, g_hit_troop))) if not g_hit_troop.is_empty() else "未命中",
					]
					st_dict["raw_rolls"] = {"axis": g_roll if inv_side == "allies" else {}, "allies": g_roll if inv_side == "axis" else {}}
					_emit_report("驻防", g_note)
				if ax_bmb_setup > 0 or al_bmb_setup > 0:
					st_dict["stage"] = "bombing"
					st_dict["rolled"] = false
					st_dict["note"] = g_note
				else:
					st_dict["stage"] = "done"
					st_dict["rolled"] = has_land_inv
					st_dict["note"] = g_note if not g_note.is_empty() else "无轰炸或地面交战兵力，战斗结束"
			else:
				st_dict["stage"] = "air"
				st_dict["rolled"] = false
	_refresh_all()


func _on_roll_or_advance() -> void:
	if multiplayer_mode:
		var st_m: Dictionary = _combat_by_tile.get(_current_tile_id, {})
		var stage_m := str(st_m.get("stage", "setup"))
		if stage_m == "setup":
			return
		if stage_m == "done":
			_finalize_battle()
			return
		server_combat_action.emit("roll_or_advance", {"tile_id": _current_tile_id})
		_play_sfx("dice_roll")
		return
	var st_dict: Dictionary = _combat_by_tile.get(_current_tile_id, {})
	var stage := str(st_dict.get("stage", "setup"))
	if stage == "setup":
		return
	if stage == "done":
		_finalize_battle()
		return
	if not bool(st_dict.get("rolled", false)):
		var by_side := _tokens_by_side()
		var ax_pow := COMBAT.compute_stage_power(by_side["axis"], stage, _slot_stats)
		var al_pow := COMBAT.compute_stage_power(by_side["allies"], stage, _slot_stats)
		if stage == "surface" and _current_is_sea:
			if _has_port_support("axis") and _has_alive_tokens(by_side["axis"]):
				ax_pow = mini(COMBAT.MAX_DICE_PER_STAGE, ax_pow + 2)
			if _has_port_support("allies") and _has_alive_tokens(by_side["allies"]):
				al_pow = mini(COMBAT.MAX_DICE_PER_STAGE, al_pow + 2)
		var ax_batch := mini(10, ax_pow)
		var al_batch := mini(10, al_pow)
		st_dict["remaining_dice"] = {"axis": ax_pow - ax_batch, "allies": al_pow - al_batch}
		st_dict["batch_index"] = 1
		_resolve_local_dice_batch(st_dict, stage, by_side, ax_batch, al_batch)
	else:
		var rem_dice: Dictionary = st_dict.get("remaining_dice", {"axis": 0, "allies": 0})
		var rem_ax := maxi(0, int(rem_dice.get("axis", 0)))
		var rem_al := maxi(0, int(rem_dice.get("allies", 0)))
		if rem_ax > 0 or rem_al > 0:
			var by_side := _tokens_by_side()
			var ax_batch := mini(10, rem_ax)
			var al_batch := mini(10, rem_al)
			st_dict["remaining_dice"] = {"axis": rem_ax - ax_batch, "allies": rem_al - al_batch}
			st_dict["batch_index"] = int(st_dict.get("batch_index", 1)) + 1
			_resolve_local_dice_batch(st_dict, stage, by_side, ax_batch, al_batch)
			return

		# Advance to next stage
		_repair_mode = false
		st_dict["rolled"] = false
		st_dict["active_color"] = ""
		st_dict["raw_rolls"] = {}
		st_dict["roll_batches"] = []
		st_dict["remaining_dice"] = {"axis": 0, "allies": 0}
		st_dict["batch_index"] = 0
		st_dict["note"] = ""
		match stage:
			"air":
				var by_side_next := _tokens_by_side()
				var ax_bmb := COMBAT.compute_stage_power(by_side_next["axis"], "bombing", _slot_stats)
				var al_bmb := COMBAT.compute_stage_power(by_side_next["allies"], "bombing", _slot_stats)
				if ax_bmb == 0 and al_bmb == 0:
					st_dict["stage"] = "surface"
					st_dict["note"] = "双方无轰炸兵力，跳过轰炸阶段"
					_emit_report("轰炸", "双方无轰炸兵力，跳过轰炸阶段")
				else:
					st_dict["stage"] = "bombing"
			"bombing":
				var by_side_s := _tokens_by_side()
				if by_side_s["axis"].is_empty() or by_side_s["allies"].is_empty():
					st_dict["stage"] = "done"
				else:
					st_dict["stage"] = "surface"
			"surface":
				st_dict["stage"] = "done"
		_refresh_all()


func _resolve_local_dice_batch(st_dict: Dictionary, stage: String, by_side: Dictionary, ax_batch: int, al_batch: int) -> void:
	var adv := COMBAT.compute_force_advantage(by_side, _current_is_sea)
	var ax_raw := COMBAT.roll_d12_batch(ax_batch)
	var al_raw := COMBAT.roll_d12_batch(al_batch)
	var ax_roll_str := _format_roll_summary(ax_raw)
	var al_roll_str := _format_roll_summary(al_raw)
	var b_idx := int(st_dict.get("batch_index", 1))
	var rem: Dictionary = st_dict.get("remaining_dice", {"axis": 0, "allies": 0})
	var rem_ax := int(rem.get("axis", 0))
	var rem_al := int(rem.get("allies", 0))
	var batch_prefix := ("第%d批 " % b_idx) if (b_idx > 1 or rem_ax > 0 or rem_al > 0) else ""
	var batches: Array = st_dict.get("roll_batches", []).duplicate() if st_dict.get("roll_batches") is Array else []
	batches.append({"batch": b_idx, "axis": ax_raw.duplicate(), "allies": al_raw.duplicate()})
	st_dict["roll_batches"] = batches

	if stage == "bombing":
		_play_sfx("bombing")
		var ax_raid := _apply_bombing_raids("axis", ax_raw)
		var al_raid := _apply_bombing_raids("allies", al_raw)
		var white_hits := int(ax_raw.get("white", 0)) + int(al_raw.get("white", 0))
		var infra_txt := ""
		if white_hits > 0 and not _current_is_sea:
			infrastructure_destroyed.emit(_current_tile_id)
			infra_txt = " | 白骰破坏当地基础设施"
		st_dict["rolled"] = true
		st_dict["raw_rolls"] = {"axis": ax_raw, "allies": al_raw}
		st_dict["pending_hits"] = {"axis": {}, "allies": {}}
		st_dict["pending_black_bombing"] = {
			"axis": int(ax_raw.get("black", 0)),
			"allies": int(al_raw.get("black", 0)),
		}
		st_dict["active_color"] = ""
		var b_note := "%s轰炸掷骰 轴心(%d):[%s] 扣同盟[油-%d 钢-%d 物资-%d] | 同盟(%d):[%s] 扣轴心[油-%d 钢-%d 物资-%d]%s" % [
			batch_prefix,
			ax_batch, ax_roll_str, int(ax_raid["oil"]), int(ax_raid["iron"]), int(ax_raid["osr"]),
			al_batch, al_roll_str, int(al_raid["oil"]), int(al_raid["iron"]), int(al_raid["osr"]),
			infra_txt,
		]
		st_dict["note"] = b_note
		_emit_report("轰炸", b_note)
		_refresh_all()
		return

	_play_sfx("dice_roll")
	var ax_miss_bw := (stage == "surface" and adv == "allies")
	var al_miss_bw := (stage == "surface" and adv == "axis")
	var hits_to_allies := COMBAT.filter_allocatable_hits(ax_raw, by_side["allies"], stage, ax_miss_bw)
	var hits_to_axis := COMBAT.filter_allocatable_hits(al_raw, by_side["axis"], stage, al_miss_bw)

	var auto_allies := COMBAT.auto_allocate_unambiguous_hits(hits_to_allies["effective"], by_side["allies"], stage)
	var auto_axis := COMBAT.auto_allocate_unambiguous_hits(hits_to_axis["effective"], by_side["axis"], stage)

	st_dict["rolled"] = true
	st_dict["raw_rolls"] = {"axis": ax_raw, "allies": al_raw}
	st_dict["pending_hits"] = {
		"axis": auto_axis["remaining"],
		"allies": auto_allies["remaining"],
	}
	var fled_al := COMBAT.flee_damaged_submarines(by_side["allies"]) if auto_allies["remaining"].is_empty() else 0
	var fled_ax := COMBAT.flee_damaged_submarines(by_side["axis"]) if auto_axis["remaining"].is_empty() else 0
	var dive_note := ""
	if fled_al + fled_ax > 0:
		dive_note = " | 潜艇下潜撤离×%d" % (fled_al + fled_ax)
	var rem_note := (" | 剩余待投: 轴心%d/同盟%d" % [rem_ax, rem_al]) if (rem_ax > 0 or rem_al > 0) else ""
	var r_note := "%s轴心(%d骰:[%s]→自动%d/待选%d) | 同盟(%d骰:[%s]→自动%d/待选%d)%s%s" % [
		batch_prefix,
		ax_batch, ax_roll_str, int(auto_allies["auto_applied"]), _total_hits(auto_allies["remaining"]),
		al_batch, al_roll_str, int(auto_axis["auto_applied"]), _total_hits(auto_axis["remaining"]),
		dive_note, rem_note,
	]
	st_dict["note"] = r_note
	_emit_report("空战" if stage == "air" else "陆/海战", r_note)
	_auto_pick_active_color()
	_refresh_all()


func _auto_pick_active_color() -> void:
	var st_dict: Dictionary = _combat_by_tile.get(_current_tile_id, {})
	var my_side := "axis" if AXIS_COUNTRIES.has(_my_country_id) else "allies"
	var my_hits: Dictionary = st_dict.get("pending_hits", {}).get(my_side, {})
	for c in ["yellow", "blue", "green", "red", "black", "white"]:
		if int(my_hits.get(c, 0)) > 0:
			st_dict["active_color"] = c
			return
	st_dict["active_color"] = ""


func _reset_my_placements() -> void:
	if _current_tile_id.is_empty() or _my_country_id.is_empty() or _is_my_locked():
		return
	var slots_def: Array = OCEAN_SLOTS if _current_is_sea else LAND_SLOTS
	var first_by_troop := {}
	for sd in slots_def:
		var t := str(sd["troop"])
		if not first_by_troop.has(t):
			first_by_troop[t] = sd
	for tok in _placements_by_tile.get(_current_tile_id, []):
		if str(tok["country_id"]) == _my_country_id:
			var sd: Dictionary = first_by_troop[str(tok["troop"])]
			tok["stance"] = str(sd["stance"])
			tok["max_hp"] = int(sd["hp"])
			tok["hp"] = int(sd["hp"])
	_refresh_all()


func _on_move_token(side: String, troop: String, from_stance: String, to_stance: String) -> void:
	if _is_my_locked():
		return
	if multiplayer_mode:
		var my_side := "axis" if AXIS_COUNTRIES.has(_my_country_id) else "allies"
		if side != my_side:
			return
		server_combat_action.emit("set_stance", {
			"tile_id": _current_tile_id,
			"country_id": _my_country_id,
			"updates": [{
				"troop": troop,
				"from_stance": from_stance,
				"to_stance": to_stance,
				"count": 99 if Input.is_key_pressed(KEY_SHIFT) else 1,
			}],
		})
		return
	var my_side := "axis" if AXIS_COUNTRIES.has(_my_country_id) else "allies"
	if side != my_side:
		return
	var dest_sd: Dictionary = _slot_stats.get("%s:%s" % [troop, to_stance], {})
	var new_hp := int(dest_sd.get("hp", 2))
	var moved_one := false
	for tok in _placements_by_tile.get(_current_tile_id, []):
		if str(tok["country_id"]) == _my_country_id and str(tok["troop"]) == troop and str(tok["stance"]) == from_stance:
			tok["stance"] = to_stance
			tok["max_hp"] = new_hp
			tok["hp"] = new_hp
			moved_one = true
			if not Input.is_key_pressed(KEY_SHIFT):
				break
	if moved_one:
		_refresh_all()


func _on_click_slot(side: String, troop: String, stance: String) -> void:
	var st_dict: Dictionary = _combat_by_tile.get(_current_tile_id, {})
	var stage := str(st_dict.get("stage", "setup"))
	var my_side := "axis" if AXIS_COUNTRIES.has(_my_country_id) else "allies"

	if _repair_mode and side == my_side and stage == "done":
		if multiplayer_mode:
			server_combat_action.emit("repair", {
				"tile_id": _current_tile_id,
				"country_id": _my_country_id,
				"troop": troop,
				"stance": stance,
				"resource": _repair_resource,
			})
			_play_sfx("repair")
			return
		var slot_toks: Array[Dictionary] = []
		for tok in _placements_by_tile.get(_current_tile_id, []):
			if str(tok["side"]) == side and str(tok["troop"]) == troop and str(tok["stance"]) == stance:
				slot_toks.append(tok)
		var rep_idx := COMBAT.pick_repairable_token_index(slot_toks, _my_country_id)
		if rep_idx >= 0:
			var is_free_ship := _current_is_sea and _has_port_support(my_side) and (troop in ["BB", "CV", "CR", "SS"])
			if is_free_ship or _spend_one_resource(_my_country_id, _repair_resource):
				slot_toks[rep_idx]["hp"] = 2
				_play_sfx("repair")
				_refresh_all()
		return

	if stage in ["air", "bombing", "surface"] and bool(st_dict.get("rolled", false)):
		if side != my_side:
			return
		var active_color := str(st_dict.get("active_color", ""))
		var my_hits: Dictionary = st_dict.get("pending_hits", {}).get(my_side, {})
		if active_color.is_empty() or int(my_hits.get(active_color, 0)) <= 0:
			return
		if multiplayer_mode:
			server_combat_action.emit("assign_hit", {
				"tile_id": _current_tile_id,
				"country_id": _my_country_id,
				"color": active_color,
				"troop": troop,
				"stance": stance,
			})
			_play_sfx("hit")
			return
		var slot_tokens: Array[Dictionary] = []
		for tok in _placements_by_tile.get(_current_tile_id, []):
			if str(tok["side"]) == side and str(tok["troop"]) == troop and str(tok["stance"]) == stance:
				slot_tokens.append(tok)
		var by_side := _tokens_by_side()
		var allow_escort := (stage == "surface" and COMBAT.has_escortable_capital(by_side[my_side], active_color))
		var hit_idx := COMBAT.pick_lowest_hp_token_index(slot_tokens, active_color, stage, allow_escort)
		if hit_idx < 0:
			return
		slot_tokens[hit_idx]["hp"] = maxi(0, int(slot_tokens[hit_idx]["hp"]) - 1)
		_play_sfx("hit")
		my_hits[active_color] = int(my_hits[active_color]) - 1
		if int(my_hits[active_color]) <= 0:
			my_hits.erase(active_color)
			_auto_pick_active_color()
		# Auto-allocate any remaining hits that now have only 1 valid slot, and drop hits with no targets
		var auto_res := COMBAT.auto_allocate_unambiguous_hits(my_hits, by_side[my_side], stage)
		st_dict["pending_hits"][my_side] = auto_res["remaining"]
		if st_dict["pending_hits"][my_side].is_empty():
			COMBAT.flee_damaged_submarines(by_side[my_side])
		if not st_dict["pending_hits"][my_side].has(str(st_dict.get("active_color", ""))):
			_auto_pick_active_color()
		_refresh_all()
		return

	if _is_my_locked() or side != my_side:
		return

	# Setup phase: click slot to move 1 owned token from the other stance of same troop
	var other_stance := ""
	for sd in (OCEAN_SLOTS if _current_is_sea else LAND_SLOTS):
		if str(sd["troop"]) == troop and str(sd["stance"]) != stance:
			other_stance = str(sd["stance"])
			break
	if other_stance.is_empty():
		return

	var dest_sd: Dictionary = _slot_stats.get("%s:%s" % [troop, stance], {})
	var other_sd: Dictionary = _slot_stats.get("%s:%s" % [troop, other_stance], {})
	for tok in _placements_by_tile.get(_current_tile_id, []):
		if str(tok["country_id"]) == _my_country_id and str(tok["troop"]) == troop and str(tok["stance"]) == other_stance:
			tok["stance"] = stance
			tok["max_hp"] = int(dest_sd.get("hp", 2))
			tok["hp"] = int(dest_sd.get("hp", 2))
			_refresh_all()
			return
	for tok in _placements_by_tile.get(_current_tile_id, []):
		if str(tok["country_id"]) == _my_country_id and str(tok["troop"]) == troop and str(tok["stance"]) == stance:
			tok["stance"] = other_stance
			tok["max_hp"] = int(other_sd.get("hp", 2))
			tok["hp"] = int(other_sd.get("hp", 2))
			_refresh_all()
			return


func _apply_bombing_raids(attacker_side: String, raw_hits: Dictionary) -> Dictionary:
	var zero := {"oil": 0, "iron": 0, "osr": 0}
	var defender_side := "allies" if attacker_side == "axis" else "axis"
	if _current_is_sea:
		var targets: Array = _current_tile_info.get("port_raid_targets", [])
		var rem_oil := int(raw_hits.get("red", 0))
		var rem_iron := int(raw_hits.get("blue", 0))
		var rem_osr := int(raw_hits.get("yellow", 0))
		var tot := {"oil": 0, "iron": 0, "osr": 0}
		for tg in targets:
			if not (tg is Dictionary):
				continue
			var owner := str(tg.get("owner", ""))
			var owner_side := "axis" if AXIS_COUNTRIES.has(owner) else "allies"
			if owner_side != defender_side or not _stockpiles.has(owner):
				continue
			var sp_t: Dictionary = _stockpiles[owner]
			var tres: Dictionary = tg.get("resources", {})
			var lo := mini(rem_oil, mini(int(tres.get("oil", 0)), int(sp_t.get("oil", 0))))
			var li := mini(rem_iron, mini(int(tres.get("iron", 0)), int(sp_t.get("iron", 0))))
			var ls := mini(rem_osr, mini(int(tres.get("osr", 0)), int(sp_t.get("osr", 0))))
			rem_oil -= lo
			rem_iron -= li
			rem_osr -= ls
			if lo + li + ls > 0:
				sp_t["oil"] = int(sp_t.get("oil", 0)) - lo
				sp_t["iron"] = int(sp_t.get("iron", 0)) - li
				sp_t["osr"] = int(sp_t.get("osr", 0)) - ls
				_stockpiles[owner] = sp_t
				resources_deducted.emit(owner, {"oil": lo, "iron": li, "osr": ls})
				tot["oil"] += lo
				tot["iron"] += li
				tot["osr"] += ls
		return tot
	var economy: Dictionary = _current_tile_info.get("economy", {})
	var tile_prod: Dictionary = economy.get("base_production", {})
	if tile_prod.is_empty():
		return zero

	var target_cid := str(_current_tile_info.get("faction", ""))
	var target_is_def := (
		not target_cid.is_empty()
		and _stockpiles.has(target_cid)
		and (("axis" if AXIS_COUNTRIES.has(target_cid) else "allies") == defender_side)
	)
	if not target_is_def:
		target_cid = ""
		for tok in _placements_by_tile.get(_current_tile_id, []):
			if str(tok.get("side", "")) == defender_side:
				var cid := str(tok.get("country_id", ""))
				if _stockpiles.has(cid):
					target_cid = cid
					break
	if target_cid.is_empty():
		return zero

	var sp: Dictionary = _stockpiles.get(target_cid, {})
	var losses := COMBAT.compute_bombing_resource_losses(raw_hits, tile_prod, sp)
	if int(losses["oil"]) + int(losses["iron"]) + int(losses["osr"]) > 0:
		for res in ["oil", "iron", "osr"]:
			sp[res] = maxi(0, int(sp.get(res, 0)) - int(losses[res]))
		_stockpiles[target_cid] = sp
		resources_deducted.emit(target_cid, losses)
	return losses


func _spend_one_resource(country_id: String, res: String) -> bool:
	var sp: Dictionary = _stockpiles.get(country_id, {})
	if int(sp.get(res, 0)) <= 0:
		return false
	sp[res] = int(sp[res]) - 1
	_stockpiles[country_id] = sp
	resources_deducted.emit(country_id, {res: 1})
	return true


func _refresh_repair_bar(stage: String, my_side: String) -> void:
	if _repair_box == null:
		return
	for ch in _repair_box.get_children():
		_repair_box.remove_child(ch)
		ch.queue_free()

	var has_1hp := false
	var has_free_ship := false
	var port_free := _current_is_sea and _has_port_support(my_side)
	for tok in _placements_by_tile.get(_current_tile_id, []):
		if str(tok.get("country_id", "")) == _my_country_id and int(tok.get("hp", 0)) == 1 and int(tok.get("hp", 0)) < int(tok.get("max_hp", 0)) and not bool(tok.get("escaped", false)):
			has_1hp = true
			if port_free and str(tok.get("troop", "")) in ["BB", "CV", "CR", "SS"]:
				has_free_ship = true
	var sp: Dictionary = _stockpiles.get(_my_country_id, {})
	var total_res := int(sp.get("oil", 0)) + int(sp.get("iron", 0)) + int(sp.get("osr", 0))
	if stage != "done" or not has_1hp or (total_res <= 0 and not has_free_ship):
		_repair_mode = false
		_repair_box.visible = false
		return

	if int(sp.get(_repair_resource, 0)) <= 0:
		for r in ["osr", "iron", "oil"]:
			if int(sp.get(r, 0)) > 0:
				_repair_resource = r
				break

	_repair_box.visible = true
	var lbl := Label.new()
	lbl.text = "未修复的1血受损单位结算时将阵亡 · %s:" % ("港口免费修船" if has_free_ship else "修复(花1资源)")
	lbl.add_theme_font_size_override("font_size", 11)
	lbl.add_theme_color_override("font_color", Color("8ce99a"))
	_repair_box.add_child(lbl)

	var res_names := {"oil": "油", "iron": "钢", "osr": "物资"}
	for r in ["oil", "iron", "osr"]:
		var cnt := int(sp.get(r, 0))
		var rbtn := Button.new()
		rbtn.text = "%s(%d)%s" % [res_names[r], cnt, " ✓" if _repair_resource == r else ""]
		rbtn.disabled = cnt <= 0
		rbtn.custom_minimum_size = Vector2(74.0, 24.0)
		rbtn.add_theme_font_size_override("font_size", 11)
		rbtn.pressed.connect(func() -> void:
			_repair_resource = r
			_refresh_all()
		)
		_repair_box.add_child(rbtn)

	var mode_btn := Button.new()
	mode_btn.text = "修复模式: 开 (点击己方1血格子)" if _repair_mode else "选择此资源修复"
	mode_btn.custom_minimum_size = Vector2(140.0, 24.0)
	mode_btn.add_theme_font_size_override("font_size", 11)
	mode_btn.add_theme_color_override("font_color", Color("51cf66") if _repair_mode else TEXT_COLOR)
	mode_btn.pressed.connect(func() -> void:
		_repair_mode = not _repair_mode
		_refresh_all()
	)
	_repair_box.add_child(mode_btn)


func sync_server_sessions(sessions: Dictionary) -> void:
	for tid_k in sessions.keys():
		var tid := str(tid_k)
		var s: Variant = sessions[tid_k]
		if not (s is Dictionary):
			continue
		var toks_out: Array = []
		for raw_t in s.get("tokens", []):
			if raw_t is Dictionary:
				var td := (raw_t as Dictionary).duplicate(true)
				td["side"] = "axis" if AXIS_COUNTRIES.has(str(td.get("country_id", ""))) else "allies"
				toks_out.append(td)
		_placements_by_tile[tid] = toks_out
		var parts: Array = []
		for p in s.get("participants", []):
			parts.append(str(p))
		_participants_by_tile[tid] = parts
		var conf_map := {}
		for cid in s.get("confirmed_countries", []):
			conf_map[str(cid)] = true
		_confirmed_by_tile[tid] = conf_map
		_combat_by_tile[tid] = {
			"stage": str(s.get("stage", "setup")),
			"rolled": bool(s.get("rolled", false)),
			"raw_rolls": s.get("raw_rolls", {}),
			"pending_hits": s.get("pending_hits", {"axis": {}, "allies": {}}),
			"active_color": "",
			"note": str(s.get("note", "")),
		}
		var prev_tid := _current_tile_id
		_current_tile_id = tid
		_auto_pick_active_color()
		_current_tile_id = prev_tid
		conflict_confirmation_changed.emit(tid, is_tile_fully_confirmed(tid))
	if visible and not _current_tile_id.is_empty():
		_refresh_all()


func _finalize_battle() -> void:
	if _current_tile_id.is_empty():
		return
	if multiplayer_mode:
		var tid_m := _current_tile_id
		server_combat_action.emit("finalize", {"tile_id": tid_m})
		_play_sfx("confirm")
		close_board()
		return
	var grouped := {}
	for u in _current_units:
		if u is Dictionary:
			var cid := str(u.get("country_id", ""))
			var uid := str(u.get("id", ""))
			if not cid.is_empty() and not uid.is_empty():
				grouped["%s:%s" % [cid, uid]] = {
					"country_id": cid,
					"unit_id": uid,
					"strength": {},
				}
	# Un-repaired damaged 1-HP units (hp == 1 and hp < max_hp) count as eliminated.
	# Surviving units return at full HP; HP is not persisted on the big map.
	for tok in _placements_by_tile.get(_current_tile_id, []):
		var tok_hp := int(tok.get("hp", 0))
		var tok_max := int(tok.get("max_hp", 0))
		var tok_escaped := bool(tok.get("escaped", false))
		if not tok_escaped and (tok_hp <= 0 or (tok_hp == 1 and tok_hp < tok_max)):
			continue
		var cid := str(tok.get("country_id", ""))
		var uid := str(tok.get("unit_id", ""))
		var troop := str(tok.get("troop", ""))
		var key := "%s:%s" % [cid, uid]
		if not grouped.has(key):
			grouped[key] = {"country_id": cid, "unit_id": uid, "strength": {}}
		var st_map: Dictionary = grouped[key]["strength"]
		st_map[troop] = int(st_map.get(troop, 0)) + 1

	var surviving_units: Array = []
	for entry in grouped.values():
		surviving_units.append(entry)

	var resolved_tid := _current_tile_id
	_emit_report("结算", "战斗结束并整理战场")
	_placements_by_tile.erase(resolved_tid)
	_combat_by_tile.erase(resolved_tid)
	_confirmed_by_tile.erase(resolved_tid)
	_participants_by_tile.erase(resolved_tid)
	battle_resolved.emit(resolved_tid, surviving_units)
	_play_sfx("confirm")
	close_board()


func _refresh_dice_bar(st_dict: Dictionary) -> void:
	if _dice_bar == null:
		return
	for ch in _dice_bar.get_children():
		_dice_bar.remove_child(ch)
		ch.queue_free()
	if not bool(st_dict.get("rolled", false)):
		_dice_bar.visible = false
		return
	var raw_rolls: Variant = st_dict.get("raw_rolls", {})
	var roll_batches: Variant = st_dict.get("roll_batches", [])
	var batch_list: Array = []
	if roll_batches is Array and not roll_batches.is_empty():
		batch_list = roll_batches
	elif raw_rolls is Dictionary and not raw_rolls.is_empty():
		batch_list = [{"batch": int(st_dict.get("batch_index", 1)), "axis": raw_rolls.get("axis", {}), "allies": raw_rolls.get("allies", {})}]
	if batch_list.is_empty():
		_dice_bar.visible = false
		return
	_dice_bar.visible = true
	var rem_dice: Dictionary = st_dict.get("remaining_dice", {"axis": 0, "allies": 0})
	var rem_ax := int(rem_dice.get("axis", 0))
	var rem_al := int(rem_dice.get("allies", 0))
	var show_batch_tag: bool = batch_list.size() > 1 or rem_ax > 0 or rem_al > 0
	for b_idx_i in range(batch_list.size()):
		var b_entry: Dictionary = batch_list[b_idx_i] if batch_list[b_idx_i] is Dictionary else {}
		var row := HBoxContainer.new()
		row.add_theme_constant_override("separation", 6)
		_dice_bar.add_child(row)
		if show_batch_tag:
			var tag_panel := PanelContainer.new()
			var t_style := StyleBoxFlat.new()
			t_style.bg_color = Color("183044")
			t_style.border_color = Color("4b6f86")
			t_style.set_border_width_all(1)
			t_style.set_corner_radius_all(4)
			t_style.content_margin_left = 6
			t_style.content_margin_right = 6
			t_style.content_margin_top = 1
			t_style.content_margin_bottom = 1
			tag_panel.add_theme_stylebox_override("panel", t_style)
			var tlbl := Label.new()
			tlbl.text = "第%d批" % maxi(1, int(b_entry.get("batch", b_idx_i + 1)))
			tlbl.add_theme_font_size_override("font_size", 11)
			tlbl.add_theme_color_override("font_color", TITLE_COLOR)
			tag_panel.add_child(tlbl)
			row.add_child(tag_panel)
		for side_pair in [["axis", "轴心掷骰:"], ["allies", "同盟掷骰:"]]:
			var skey: String = str(side_pair[0])
			var slbl := Label.new()
			slbl.text = str(side_pair[1])
			slbl.add_theme_font_size_override("font_size", 11)
			slbl.add_theme_color_override("font_color", TITLE_COLOR)
			row.add_child(slbl)
			var rdict: Dictionary = b_entry.get(skey, {}) if b_entry.get(skey) is Dictionary else {}
			var any_dice := false
			for c in ["yellow", "blue", "green", "red", "black", "white"]:
				var cnt := int(rdict.get(c, 0))
				if cnt <= 0:
					continue
				any_dice = true
				var badge := PanelContainer.new()
				var b_style := StyleBoxFlat.new()
				var col: Color = COMBAT.COLOR_HEX[c]
				b_style.bg_color = Color(col.r * 0.25, col.g * 0.25, col.b * 0.25, 0.95)
				b_style.border_color = col if c != "black" else Color("adb5bd")
				b_style.set_border_width_all(1)
				b_style.set_corner_radius_all(4)
				b_style.content_margin_left = 6
				b_style.content_margin_right = 6
				b_style.content_margin_top = 1
				b_style.content_margin_bottom = 1
				badge.add_theme_stylebox_override("panel", b_style)
				var bl := Label.new()
				bl.text = "%s%d" % [str(COMBAT.COLOR_LABELS[c]), cnt]
				bl.add_theme_font_size_override("font_size", 11)
				bl.add_theme_color_override("font_color", col if c != "black" else Color("dee2e6"))
				badge.add_child(bl)
				row.add_child(badge)
			if not any_dice:
				var none_lbl := Label.new()
				none_lbl.text = "无"
				none_lbl.add_theme_font_size_override("font_size", 11)
				none_lbl.add_theme_color_override("font_color", MUTED_COLOR)
				row.add_child(none_lbl)


func _format_roll_summary(raw: Dictionary) -> String:
	var parts := []
	for c in ["yellow", "blue", "green", "red", "black", "white"]:
		var cnt := int(raw.get(c, 0))
		if cnt > 0:
			parts.append("%s%d" % [str(COMBAT.COLOR_LABELS[c]), cnt])
	return " ".join(parts) if not parts.is_empty() else "无"


func _emit_report(stage_name: String, summary: String) -> void:
	battle_report_logged.emit({
		"tile_id": _current_tile_id,
		"stage": stage_name,
		"summary": summary,
	})


func _find_bombing_target_country(attacker_side: String) -> String:
	var defender_side := "allies" if attacker_side == "axis" else "axis"
	var target_cid := str(_current_tile_info.get("faction", ""))
	if not target_cid.is_empty() and _stockpiles.has(target_cid):
		var t_side := "axis" if AXIS_COUNTRIES.has(target_cid) else "allies"
		if t_side == defender_side:
			return target_cid
	for tok in _placements_by_tile.get(_current_tile_id, []):
		if str(tok.get("side", "")) == defender_side:
			var cid := str(tok.get("country_id", ""))
			if _stockpiles.has(cid):
				return cid
	for tg in _current_tile_info.get("port_raid_targets", []):
		if tg is Dictionary:
			var ocid := str(tg.get("owner", ""))
			var o_side := "axis" if AXIS_COUNTRIES.has(ocid) else "allies"
			if o_side == defender_side and _stockpiles.has(ocid):
				return ocid
	return ""


func _has_port_support(side: String) -> bool:
	var ps: Variant = _current_tile_info.get("port_support", {})
	return ps is Dictionary and bool(ps.get(side, false))


func _has_alive_tokens(side_tokens: Array) -> bool:
	for tok in side_tokens:
		if int(tok.get("hp", 0)) > 0:
			return true
	return false
