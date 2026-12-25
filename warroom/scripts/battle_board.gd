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
var solo_hotseat := false

const UNIT_SYMBOLS := preload("res://scripts/unit_symbols.gd")
const COMBAT := preload("res://scripts/battle_combat.gd")
const COMBAT_ICON_PATHS := {
	"air": "res://assets/resources/combat_air.png",
	"sea": "res://assets/resources/combat_sea.png",
	"land": "res://assets/resources/combat_land.png",
	"bomb": "res://assets/resources/combat_bomb.png",
	"oil": "res://assets/resources/oil.png",
	"iron": "res://assets/resources/iron.png",
	"osr": "res://assets/resources/osr.png",
}
var _combat_icon_cache: Dictionary = {}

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


class BattleDiceGem extends Control:
	## Regular decagon wrapping a pentagon; the number sits inside the pentagon.
	signal pressed
	var fill := Color("888888")
	var text := ""
	var fg := Color.WHITE
	var font_size := 18
	var highlighted := false
	var enabled := true
	var clickable := false

	func _ready() -> void:
		if clickable and enabled:
			mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND

	func _gui_input(event: InputEvent) -> void:
		if clickable and enabled and event is InputEventMouseButton:
			var mb := event as InputEventMouseButton
			if mb.pressed and mb.button_index == MOUSE_BUTTON_LEFT:
				pressed.emit()
				accept_event()

	func _poly(c: Vector2, r: float, n: int) -> PackedVector2Array:
		var pts := PackedVector2Array()
		for i in range(n):
			var a := -PI / 2.0 + TAU * float(i) / float(n)
			pts.append(c + Vector2(cos(a), sin(a)) * r)
		return pts

	func _draw() -> void:
		var s := minf(size.x, size.y)
		var c := size * 0.5
		var r := s * 0.5 - 2.0
		var alpha := 1.0 if enabled else 0.5
		var base := Color(fill, alpha)
		var dec := _poly(c, r, 10)
		draw_colored_polygon(dec, Color(fill.darkened(0.55), alpha))
		var outline := dec.duplicate()
		outline.append(dec[0])
		var edge: Color = Color("ffd166") if highlighted else Color(fill.lightened(0.35), alpha)
		draw_polyline(outline, edge, 3.0 if highlighted else 1.5, true)
		draw_colored_polygon(_poly(c, r * 0.88, 5), base)
		var font := get_theme_default_font()
		var ty := c.y + float(font_size) * 0.36 + r * 0.04
		draw_string(font, Vector2(c.x - s * 0.5, ty), text, HORIZONTAL_ALIGNMENT_CENTER, s, font_size, Color(fg, alpha))

class BombTroopIcon extends Control:
	var country_id := ""
	var troop := ""

	func _draw() -> void:
		var style := UNIT_SYMBOLS.get_faction_style(country_id)
		var rect := Rect2(Vector2.ZERO, size)
		draw_rect(rect, style["body"])
		draw_rect(rect, style["edge"], false, 1.2)
		UNIT_SYMBOLS.draw_troop_symbol(self, troop, rect.grow(-3.0), style["ink"], 1.3)


class BattleStatIcon extends Control:
	var kind := "air"
	var tint := Color.WHITE

	func _draw() -> void:
		var s := minf(size.x, size.y)
		var o := (size - Vector2(s, s)) * 0.5
		var c := o + Vector2(s, s) * 0.5
		var u := s / 26.0
		match kind:
			"air":
				# Aircraft seen from above
				draw_colored_polygon(PackedVector2Array([
					c + Vector2(0, -12) * u, c + Vector2(2.2, -4) * u, c + Vector2(12, 3) * u,
					c + Vector2(12, 6) * u, c + Vector2(2.2, 3) * u, c + Vector2(1.6, 9) * u,
					c + Vector2(5, 11) * u, c + Vector2(5, 12.5) * u, c + Vector2(0, 11.5) * u,
					c + Vector2(-5, 12.5) * u, c + Vector2(-5, 11) * u, c + Vector2(-1.6, 9) * u,
					c + Vector2(-2.2, 3) * u, c + Vector2(-12, 6) * u, c + Vector2(-12, 3) * u,
					c + Vector2(-2.2, -4) * u,
				]), tint)
			"bomb":
				# Falling bomb: body, tail fins, fuse
				draw_circle(c + Vector2(0, 3) * u, 7.5 * u, tint)
				draw_colored_polygon(PackedVector2Array([
					c + Vector2(-3, -4) * u, c + Vector2(3, -4) * u, c + Vector2(4, -9) * u, c + Vector2(-4, -9) * u,
				]), tint)
				draw_line(c + Vector2(0, -9) * u, c + Vector2(5, -12) * u, tint, 2.0 * u)
				draw_circle(c + Vector2(6, -12) * u, 1.8 * u, Color("ffd166"))
			_:
				# Target crosshair (ground / sea)
				draw_arc(c, 8.5 * u, 0.0, TAU, 32, tint, 2.0 * u)
				draw_circle(c, 2.2 * u, tint)
				draw_line(c + Vector2(0, -12) * u, c + Vector2(0, -5) * u, tint, 2.0 * u)
				draw_line(c + Vector2(0, 5) * u, c + Vector2(0, 12) * u, tint, 2.0 * u)
				draw_line(c + Vector2(-12, 0) * u, c + Vector2(-5, 0) * u, tint, 2.0 * u)
				draw_line(c + Vector2(5, 0) * u, c + Vector2(12, 0) * u, tint, 2.0 * u)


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
	var _render_sig := ""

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
				label_str = "潜航" if troop == "SS" else "受伤"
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
var _total_power_label: RichTextLabel
var _comp_axis_box: HBoxContainer
var _comp_allies_box: HBoxContainer
var _adv_label: RichTextLabel
var _stage_label: Label
var _hits_box: HBoxContainer
var _dice_scroll: ScrollContainer
var _dice_bar: VBoxContainer
var _repair_box: HBoxContainer
var _sub_retreat_box: HFlowContainer
var _sfx: Node
var _reset_btn: Button
var awaiting_ai_stances := false
var ai_country_name: String = "AI"
var ai_provider_name: String = "DeepSeek"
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
var _pending_deployments: Dictionary = {}
var _repair_mode := false
var _repair_resource := "osr"

var _placements_by_tile: Dictionary = {}  # tile_id -> Array[Dictionary] (all tokens on this tile)
var _confirmed_by_tile: Dictionary = {}
var _participants_by_tile: Dictionary = {}
var _combat_by_tile: Dictionary = {}  # tile_id -> { stage, rolled, pending_hits: {axis:{}, allies:{}}, active_color, adv, log }
var _pending_target_choices: Array[Dictionary] = []  # disambiguate multi-country/unit slot targets
var _pending_stance_acks: int = 0
var _comp_cache: Dictionary = {}
var _dice_bar_sig: String = ""
var _last_emitted_confirmation: Dictionary = {}


func _ready() -> void:
	visible = false
	mouse_filter = Control.MOUSE_FILTER_STOP
	set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)

	var backdrop := ColorRect.new()
	backdrop.color = Color(0.02, 0.05, 0.08, 0.92)
	backdrop.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	add_child(backdrop)

	var outer_margin := MarginContainer.new()
	outer_margin.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	outer_margin.add_theme_constant_override("margin_left", 24)
	outer_margin.add_theme_constant_override("margin_right", 24)
	outer_margin.add_theme_constant_override("margin_top", 16)
	outer_margin.add_theme_constant_override("margin_bottom", 16)
	add_child(outer_margin)

	var panel := PanelContainer.new()
	panel.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	panel.size_flags_vertical = Control.SIZE_EXPAND_FILL
	var style := StyleBoxFlat.new()
	style.bg_color = PANEL_BG
	style.border_color = Color("4b6f86")
	style.set_border_width_all(2)
	style.set_corner_radius_all(10)
	style.shadow_color = Color(0.0, 0.0, 0.0, 0.45)
	style.shadow_size = 12
	style.content_margin_left = 16
	style.content_margin_right = 16
	style.content_margin_top = 12
	style.content_margin_bottom = 12
	panel.add_theme_stylebox_override("panel", style)
	outer_margin.add_child(panel)

	var vbox := VBoxContainer.new()
	vbox.add_theme_constant_override("separation", 8)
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
	cb_box.add_theme_constant_override("separation", 4)
	combat_panel.add_child(cb_box)

	_stage_label = Label.new()
	_stage_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_stage_label.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_stage_label.add_theme_font_size_override("font_size", 18)
	_stage_label.add_theme_color_override("font_color", TITLE_COLOR)
	cb_box.add_child(_stage_label)

	_total_power_label = RichTextLabel.new()
	_total_power_label.bbcode_enabled = true
	_total_power_label.fit_content = true
	_total_power_label.scroll_active = false
	_total_power_label.custom_minimum_size = Vector2(0.0, 38.0)
	_total_power_label.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	cb_box.add_child(_total_power_label)

	# Power composition: troop icons per side, axis | allies
	var comp_row := HBoxContainer.new()
	comp_row.alignment = BoxContainer.ALIGNMENT_CENTER
	comp_row.add_theme_constant_override("separation", 18)
	cb_box.add_child(comp_row)
	_comp_axis_box = HBoxContainer.new()
	_comp_axis_box.alignment = BoxContainer.ALIGNMENT_END
	_comp_axis_box.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_comp_axis_box.add_theme_constant_override("separation", 10)
	comp_row.add_child(_comp_axis_box)
	var comp_vs := Label.new()
	comp_vs.text = "|"
	comp_vs.add_theme_color_override("font_color", Color("5d7384"))
	comp_row.add_child(comp_vs)
	_comp_allies_box = HBoxContainer.new()
	_comp_allies_box.alignment = BoxContainer.ALIGNMENT_BEGIN
	_comp_allies_box.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_comp_allies_box.add_theme_constant_override("separation", 10)
	comp_row.add_child(_comp_allies_box)

	_adv_label = RichTextLabel.new()
	_adv_label.bbcode_enabled = true
	_adv_label.fit_content = true
	_adv_label.scroll_active = false
	_adv_label.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	cb_box.add_child(_adv_label)

	var cb_top := HBoxContainer.new()
	cb_top.add_theme_constant_override("separation", 12)
	cb_box.add_child(cb_top)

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

	_dice_scroll = ScrollContainer.new()
	_dice_scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	_dice_scroll.vertical_scroll_mode = ScrollContainer.SCROLL_MODE_AUTO
	_dice_scroll.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_dice_scroll.visible = false
	cb_box.add_child(_dice_scroll)

	_dice_bar = VBoxContainer.new()
	_dice_bar.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_dice_bar.add_theme_constant_override("separation", 3)
	_dice_scroll.add_child(_dice_bar)

	_hits_box = HBoxContainer.new()
	_hits_box.add_theme_constant_override("separation", 6)
	cb_box.add_child(_hits_box)

	_repair_box = HBoxContainer.new()
	_repair_box.add_theme_constant_override("separation", 6)
	_repair_box.visible = false
	cb_box.add_child(_repair_box)

	_sub_retreat_box = HFlowContainer.new()
	_sub_retreat_box.add_theme_constant_override("h_separation", 6)
	_sub_retreat_box.add_theme_constant_override("v_separation", 4)
	_sub_retreat_box.visible = false
	cb_box.add_child(_sub_retreat_box)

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


func set_stockpiles(stockpiles: Dictionary, refresh: bool = true) -> void:
	_stockpiles = stockpiles.duplicate(true)
	if refresh and visible:
		_refresh_all()


func set_pending_deployments(deps: Dictionary, refresh: bool = true) -> void:
	_pending_deployments = deps.duplicate(true)
	if refresh and visible:
		_refresh_all()


func reset_pending_stance_acks() -> void:
	_pending_stance_acks = 0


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
	var confirmed: Array = []
	for cid in participants:
		if bool(conf.get(str(cid), false)):
			confirmed.append(cid)
	var required := _count_distinct_sides(participants)
	return required > 0 and _count_distinct_sides(confirmed) == required


func open_battle(tile_info: Dictionary, is_sea: bool, units: Array, my_country_id: String) -> void:
	_current_tile_id = str(tile_info.get("id", ""))
	_current_tile_info = tile_info.duplicate(true)
	_current_is_sea = is_sea
	_current_units = units.duplicate(true)
	_my_country_id = my_country_id
	_repair_mode = false
	_pending_stance_acks = 0
	_comp_cache.clear()
	_dice_bar_sig = ""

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
	_pending_stance_acks = 0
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


func _get_combat_icon(key: String) -> Texture2D:
	if _combat_icon_cache.has(key):
		return _combat_icon_cache[key] as Texture2D
	var path := str(COMBAT_ICON_PATHS.get(key, ""))
	var tex: Texture2D = null
	if not path.is_empty():
		if ResourceLoader.exists(path):
			tex = ResourceLoader.load(path) as Texture2D
		if tex == null:
			var abs_path := ProjectSettings.globalize_path(path)
			if FileAccess.file_exists(abs_path):
				var img := Image.load_from_file(abs_path)
				if img != null and not img.is_empty():
					tex = ImageTexture.create_from_image(img)
	_combat_icon_cache[key] = tex
	return tex


func _make_stat_badge(tex: Texture2D, val: int, tooltip: String) -> Control:
	var wrap := Control.new()
	wrap.custom_minimum_size = Vector2(60.0, 62.0)
	wrap.tooltip_text = tooltip

	var icon := TextureRect.new()
	icon.texture = tex
	icon.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	icon.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
	icon.set_anchors_preset(Control.PRESET_FULL_RECT)
	icon.modulate = Color(1.0, 1.0, 1.0, 1.0) if val > 0 else Color(1.0, 1.0, 1.0, 0.32)
	wrap.add_child(icon)

	var num := Label.new()
	num.text = str(val)
	num.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	num.vertical_alignment = VERTICAL_ALIGNMENT_CENTER
	num.set_anchors_preset(Control.PRESET_FULL_RECT)
	num.offset_bottom = -8.0
	num.add_theme_font_size_override("font_size", 25)
	num.add_theme_color_override("font_color", Color("fff8e7") if val > 0 else Color("adb5bd"))
	num.add_theme_constant_override("outline_size", 15)
	num.add_theme_color_override("font_outline_color", Color("11161b"))
	wrap.add_child(num)
	return wrap


func _make_stats_cell(sd: Dictionary) -> PanelContainer:
	var box := PanelContainer.new()
	box.custom_minimum_size = Vector2(148.0, 66.0)
	var s := StyleBoxFlat.new()
	s.bg_color = Color("102232")
	s.border_color = sd["accent"]
	s.set_border_width_all(1)
	s.set_corner_radius_all(4)
	s.content_margin_left = 4
	s.content_margin_right = 4
	s.content_margin_top = 2
	s.content_margin_bottom = 2
	box.add_theme_stylebox_override("panel", s)

	var h := HBoxContainer.new()
	h.alignment = BoxContainer.ALIGNMENT_CENTER
	h.add_theme_constant_override("separation", 8)
	box.add_child(h)

	var air_val := int(sd["air"])
	h.add_child(_make_stat_badge(_get_combat_icon("air"), air_val, "对空: %d" % air_val))

	var surf_val := int(sd["surface"])
	var surf_lbl_txt := str(sd["surface_label"])
	var surf_key := "bomb" if surf_lbl_txt.contains("轰炸") else ("sea" if _current_is_sea else "land")
	h.add_child(_make_stat_badge(_get_combat_icon(surf_key), surf_val, "%s: %d" % [surf_lbl_txt, surf_val]))
	return box


func _tokens_by_side() -> Dictionary:
	var out := {"axis": [], "allies": []}
	for tok in _placements_by_tile.get(_current_tile_id, []):
		out[str(tok["side"])].append(tok)
	return out


func _rebuild_composition(box: HBoxContainer, side: String, air: int, bomb: int, srf: int, port_bonus: int) -> void:
	if box == null:
		return
	var cache_key := "%s:%d:%d:%d:%d:%s" % [side, air, bomb, srf, port_bonus, str(_current_is_sea)]
	if str(_comp_cache.get(side, "")) == cache_key:
		return
	_comp_cache[side] = cache_key
	for ch in box.get_children():
		box.remove_child(ch)
		ch.queue_free()
	var tint := Color("ff9f94") if side == "axis" else Color("8ec5ff")
	var srf_name := "对海" if _current_is_sea else "对地"
	var items := [
		["air", "对空", air],
		["bomb", "轰炸", bomb],
		["surface", srf_name, srf],
	]
	for it in items:
		var chip := HBoxContainer.new()
		chip.add_theme_constant_override("separation", 5)
		chip.tooltip_text = "%s战斗力：%d" % [str(it[1]), int(it[2])]
		var icon := BattleStatIcon.new()
		icon.kind = str(it[0])
		icon.tint = tint if int(it[2]) > 0 else Color(tint, 0.35)
		icon.custom_minimum_size = Vector2(26.0, 26.0)
		chip.add_child(icon)
		var lbl := Label.new()
		var txt := "%s %d" % [str(it[1]), int(it[2])]
		if str(it[0]) == "surface" and port_bonus > 0:
			txt += "（含港口+%d）" % port_bonus
		lbl.text = txt
		lbl.add_theme_font_size_override("font_size", 15)
		lbl.add_theme_color_override("font_color", tint if int(it[2]) > 0 else MUTED_COLOR)
		chip.add_child(lbl)
		box.add_child(chip)


func _advantage_bbcode(adv: String, by_side: Dictionary, stage: String) -> String:
	var kinds: Array = COMBAT.SEA_ADV_TROOPS if _current_is_sea else COMBAT.LAND_ADV_TROOPS
	var kind_txt := "战列/航母/巡洋/潜艇" if _current_is_sea else "坦克/炮兵/步兵"
	var ax_n := _adv_kind_count(by_side["axis"], kinds)
	var al_n := _adv_kind_count(by_side["allies"], kinds)
	var title := ""
	var body := ""
	if adv == "axis":
		title = "[color=#ff7b6b][b]轴心优势[/b][/color]"
		body = "轴心兵种种类更多（%s）：轴心 %d 种 > 同盟 %d 种。第三阶段同盟掷出的 [b]黑色/白色[/b] 骰视为落空。" % [kind_txt, ax_n, al_n]
	elif adv == "allies":
		title = "[color=#6bb8ff][b]同盟优势[/b][/color]"
		body = "同盟兵种种类更多（%s）：同盟 %d 种 > 轴心 %d 种。第三阶段轴心掷出的 [b]黑色/白色[/b] 骰视为落空。" % [kind_txt, al_n, ax_n]
	else:
		title = "[color=#c9d4dc][b]兵种均势[/b][/color]"
		body = "双方兵种种类相同（%s）：轴心 %d 种 / 同盟 %d 种，黑/白骰均有效。" % [kind_txt, ax_n, al_n]
	return "[center][font_size=16]%s[/font_size]  [font_size=12][color=#9fb3c2]%s  （仅第三阶段陆战/海战生效）[/color][/font_size][/center]" % [title, body]


func _adv_kind_count(tokens: Array, kinds: Array) -> int:
	var seen := {}
	for tok in tokens:
		if int(tok.get("hp", 0)) <= 0 or bool(tok.get("escaped", false)):
			continue
		var tr := str(tok.get("troop", ""))
		if kinds.has(tr):
			seen[tr] = true
	return seen.size()


func _render_bomb_progress(st_dict: Dictionary, pending: Dictionary) -> void:
	var batch := maxi(1, int(st_dict.get("batch_index", 1)))
	var raw: Dictionary = st_dict.get("raw_rolls", {})
	var total := _dice_total(raw.get(pending["side"], {}))
	if total == 0:
		total = 4
	var remaining: Array = pending.get("dice", [])
	var current := clampi(total - remaining.size() + 1, 1, total)
	var title := Label.new()
	title.text = "第%d批轰炸　 第%d/%d骰" % [batch, current, total]
	title.add_theme_font_size_override("font_size", 14)
	title.add_theme_color_override("font_color", Color("ffd166"))
	title.tooltip_text = str(st_dict.get("note", ""))
	_hits_box.add_child(title)
	var color := str(pending["color"])
	var gem := _make_hit_gem(color, str(COMBAT.COLOR_LABELS[color]))
	gem.highlighted = true
	gem.tooltip_text = "当前为%s骰" % str(COMBAT.COLOR_LABELS[color])
	_hits_box.add_child(gem)


func _bomb_target_button(kind: String, key: String, side: String) -> Button:
	var button := Button.new()
	button.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	_style_action_button(button, Color("19354a"), Color("50748a"))
	if kind == "miss":
		button.text = "确认未命中"
		button.tooltip_text = "当前骰子没有合法目标"
		return button

	# Keep all 13 possible black-die targets within the battle board.
	button.custom_minimum_size = Vector2(60, 54)
	var label := Label.new()
	var icon: Control
	if kind == "deployment":
		var badge := BombTroopIcon.new()
		badge.troop = key
		for cid in _pending_deployments:
			if AXIS_COUNTRIES.has(cid) == (side == "axis"):
				continue
			if int(_pending_deployments[cid].get(_current_tile_id, {}).get(key, 0)) > 0:
				badge.country_id = str(cid)
				break
		badge.size = Vector2(32, 24)
		icon = badge
		label.text = str(TROOP_LABELS.get(key, key))
		button.tooltip_text = "摧毁%s在建%s ×1" % [UNIT_SYMBOLS.COUNTRY_NAMES.get(badge.country_id, ""), label.text]
	else:
		var texture := TextureRect.new()
		texture.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
		texture.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
		texture.texture = _get_combat_icon("bomb" if kind == "infrastructure" else key)
		texture.size = Vector2(28, 28)
		icon = texture
		if kind == "infrastructure":
			label.text = "设施"
			button.tooltip_text = "破坏基础设施，铁路中断、失去港口优势，工业产能减 1"
		else:
			var resources := {"oil": "石油", "iron": "钢铁", "osr": "民用物资"}
			label.text = str(resources[key])
			button.tooltip_text = "扣除敌方%s ×1" % label.text
	icon.position = Vector2((60 - icon.size.x) / 2, (34 - icon.size.y) / 2)
	icon.mouse_filter = Control.MOUSE_FILTER_IGNORE
	button.add_child(icon)
	label.add_theme_font_size_override("font_size", 11)
	label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	label.position = Vector2(0, 32)
	label.size = Vector2(60, 18)
	label.mouse_filter = Control.MOUSE_FILTER_IGNORE
	button.add_child(label)
	return button


func _render_bomb_targets(pending: Dictionary, actor: String) -> void:
	var prompt := Label.new()
	prompt.text = "待分配"
	prompt.add_theme_font_size_override("font_size", 14)
	prompt.add_theme_color_override("font_color", MUTED_COLOR)
	_hits_box.add_child(prompt)
	var buttons: Array[Button] = []
	for option in pending["options"]:
		var target := _bomb_target_button(str(option[0]), str(option[1]), str(pending["side"]))
		buttons.append(target)
		target.pressed.connect(func() -> void:
			for other in buttons:
				other.disabled = true
			server_combat_action.emit("assign_bombing_die", {
				"tile_id": _current_tile_id, "country_id": actor, "color": pending["color"],
				"die_id": pending.get("die_id", ""),
				"target_kind": option[0], "target_key": option[1],
			})
		)
		_hits_box.add_child(target)


func _refresh_all() -> void:
	_update_owner_hint()
	var locked := _is_my_locked()
	var st_dict: Dictionary = _combat_by_tile.get(_current_tile_id, {})
	var stage := str(st_dict.get("stage", "setup"))
	var cur_participants: Array = _participants_by_tile.get(_current_tile_id, [])
	var is_participant := solo_hotseat or (not _my_country_id.is_empty() and cur_participants.has(_my_country_id))
	if _confirm_btn != null:
		_confirm_btn.disabled = (stage != "setup") or not is_participant
		_confirm_btn.text = "取消确认" if locked else "确认"
	if _reset_btn != null:
		_reset_btn.disabled = locked or (stage != "setup") or not is_participant

	var by_side := _tokens_by_side()
	var srv_adv: Variant = st_dict.get("surface_advantage", null)
	var adv := str(srv_adv) if (srv_adv != null and not str(srv_adv).is_empty()) else COMBAT.compute_force_advantage(by_side, _current_is_sea)
	var adv_text := "轴心优势" if adv == "axis" else ("同盟优势" if adv == "allies" else "兵种均势")

	var ax_air := COMBAT.compute_stage_power(by_side["axis"], "air", _slot_stats)
	var ax_bmb := COMBAT.compute_stage_power(by_side["axis"], "bombing", _slot_stats)
	var ax_port := 2 if (_current_is_sea and _has_port_support("axis") and _has_alive_navy_tokens(by_side["axis"])) else 0
	var ax_srf := mini(COMBAT.MAX_DICE_PER_STAGE, COMBAT.compute_stage_power(by_side["axis"], "surface", _slot_stats) + ax_port)
	var al_air := COMBAT.compute_stage_power(by_side["allies"], "air", _slot_stats)
	var al_bmb := COMBAT.compute_stage_power(by_side["allies"], "bombing", _slot_stats)
	var al_port := 2 if (_current_is_sea and _has_port_support("allies") and _has_alive_navy_tokens(by_side["allies"])) else 0
	var al_srf := mini(COMBAT.MAX_DICE_PER_STAGE, COMBAT.compute_stage_power(by_side["allies"], "surface", _slot_stats) + al_port)
	var srf_lbl := "海" if _current_is_sea else "地"
	var ax_p_txt := "(+2港)" if ax_port > 0 else ""
	var al_p_txt := "(+2港)" if al_port > 0 else ""

	_stage_label.text = str(STAGE_TITLES.get(stage, stage))
	var locked_tot: Variant = st_dict.get("stage_total_dice", null)
	var rem_d: Dictionary = st_dict.get("remaining_dice", {"axis": 0, "allies": 0})
	if bool(st_dict.get("rolled", false)) and locked_tot is Dictionary:
		var tot_d := locked_tot as Dictionary
		_power_label.text = "本阶段锁定骰数  轴心 %d（剩 %d） / 同盟 %d（剩 %d）" % [
			int(tot_d.get("axis", 0)), int(rem_d.get("axis", 0)),
			int(tot_d.get("allies", 0)), int(rem_d.get("allies", 0))
		]
	else:
		_power_label.text = ""

	_rebuild_composition(_comp_axis_box, "axis", ax_air, ax_bmb, ax_srf, ax_port)
	_rebuild_composition(_comp_allies_box, "allies", al_air, al_bmb, al_srf, al_port)
	if _adv_label != null:
		var next_adv := _advantage_bbcode(adv, by_side, stage)
		if _adv_label.text != next_adv:
			_adv_label.text = next_adv

	if _total_power_label != null:
		var ax_total := ax_air + ax_bmb + ax_srf
		var al_total := al_air + al_bmb + al_srf
		var head := "总战斗力"
		var next_total := "[center][font_size=14][color=#9fb3c2]%s[/color][/font_size]   [font_size=24][color=#ff7b6b][b]轴心 %d[/b][/color]  [color=#8aa0ad]VS[/color]  [color=#6bb8ff][b]同盟 %d[/b][/color][/font_size][/center]" % [head, ax_total, al_total]
		if _total_power_label.text != next_total:
			_total_power_label.text = next_total

	var my_side := "axis" if AXIS_COUNTRIES.has(_my_country_id) else "allies"
	var enemy_side := "allies" if my_side == "axis" else "axis"
	var pending_hits: Dictionary = st_dict.get("pending_hits", {"axis": {}, "allies": {}})
	var attack_hits: Dictionary = pending_hits.get(enemy_side, {})
	var my_hits: Dictionary = pending_hits.get(my_side, {})
	var pending_bomb: Dictionary = st_dict.get("pending_bombing", {})
	var black_bmb: Dictionary = st_dict.get("pending_black_bombing", {"axis": 0, "allies": 0})
	var my_black_bmb := int(black_bmb.get(my_side, 0))
	var any_black_bmb := int(black_bmb.get("axis", 0)) + int(black_bmb.get("allies", 0)) > 0
	var any_pending := _total_hits(pending_hits.get("axis", {})) + _total_hits(pending_hits.get("allies", {})) > 0 or any_black_bmb or not pending_bomb.is_empty()

	if _roll_btn != null:
		if stage == "setup":
			_roll_btn.visible = false
		elif not is_participant:
			_roll_btn.visible = true
			_roll_btn.disabled = true
			_roll_btn.text = "观战中（非参战方）"
		elif stage == "done" and not str(st_dict.get("allocation_actor", "")).is_empty():
			_roll_btn.visible = true
			_roll_btn.disabled = true
			var actor := str(st_dict["allocation_actor"])
			_roll_btn.text = "等待%s分配战果" % UNIT_SYMBOLS.COUNTRY_NAMES.get(actor, actor)
		elif stage == "done":
			_roll_btn.visible = true
			var rep_confs: Array = st_dict.get("repair_confirmations", [])
			if solo_hotseat:
				var rep_cid := _active_repair_country(st_dict)
				var rem_rep := _pending_repair_countries(st_dict)
				_roll_btn.disabled = false
				if rem_rep.size() > 1:
					_roll_btn.text = "确认%s修理/弃修 (%d/%d)" % [rep_cid, rep_confs.size(), rep_confs.size() + rem_rep.size()]
				elif rem_rep.size() == 1:
					_roll_btn.text = "确认%s修理并结算" % rep_cid
				else:
					_roll_btn.text = "整理战场并结算"
			elif multiplayer_mode and rep_confs.has(_my_country_id):
				_roll_btn.disabled = true
				_roll_btn.text = "已确认修理，等待对方"
			else:
				_roll_btn.disabled = false
				_roll_btn.text = "整理战场并结算"
		elif not bool(st_dict.get("rolled", false)):
			# Dice are rolled automatically by the server when a stage starts.
			_roll_btn.visible = true
			_roll_btn.disabled = true
			_roll_btn.text = "自动掷骰中…"
		elif not any_pending:
			_roll_btn.visible = true
			_roll_btn.disabled = false
			var rem_dice: Dictionary = st_dict.get("remaining_dice", {"axis": 0, "allies": 0})
			var rem_ax_d := int(rem_dice.get("axis", 0))
			var rem_al_d := int(rem_dice.get("allies", 0))
			if rem_ax_d > 0 or rem_al_d > 0:
				_roll_btn.disabled = true
				_roll_btn.text = "自动掷下一批 (剩%d/%d)" % [rem_ax_d, rem_al_d]
			else:
				_roll_btn.text = "下一阶段"
		else:
			_roll_btn.visible = true
			_roll_btn.disabled = true
			_roll_btn.text = "等待确认轰炸骰" if stage == "bombing" else "分配伤亡中"

	# Refresh colored dice badges
	_refresh_dice_bar(st_dict)

	# Refresh hit pills
	for ch in _hits_box.get_children():
		_hits_box.remove_child(ch)
		ch.queue_free()

	var active_color := str(st_dict.get("active_color", ""))
	if stage in ["air", "bombing", "surface"] and bool(st_dict.get("rolled", false)):
		var note := str(st_dict.get("note", ""))
		var batch_row := _build_batch_done_row(st_dict) if stage != "bombing" else null
		if not pending_bomb.is_empty():
			_render_bomb_progress(st_dict, pending_bomb)
		elif batch_row != null:
			_hits_box.add_child(batch_row)
		else:
			var info_lbl := Label.new()
			info_lbl.text = note if not note.is_empty() else "请选择待分配敌方命中颜色，再点击敌方对应兵种格子造成 1 点伤害："
			info_lbl.add_theme_font_size_override("font_size", 11)
			info_lbl.add_theme_color_override("font_color", MUTED_COLOR)
			_hits_box.add_child(info_lbl)

		var my_escort_active := _has_active_escort_choice(st_dict, my_side, by_side)
		var enemy_escort_active := _has_active_escort_choice(st_dict, enemy_side, by_side)
		var handled_combat_hits := false
		if my_escort_active:
			handled_combat_hits = true
			var pet: Dictionary = st_dict.get("pending_escort_target", {})
			var escort_c := str(pet.get("color", ""))
			var esc_lbl := Label.new()
			esc_lbl.text = "敌方 %s 命中瞄准 %s %s：点击己方[CR 护航]拦截，或" % [
				str(COMBAT.COLOR_LABELS.get(escort_c, escort_c)),
				str(pet.get("country_id", "")),
				str(pet.get("troop", "")),
			]
			esc_lbl.add_theme_font_size_override("font_size", 11)
			esc_lbl.add_theme_color_override("font_color", Color("ffd43b"))
			_hits_box.add_child(esc_lbl)

			var skip_btn := Button.new()
			skip_btn.text = "不拦截"
			skip_btn.custom_minimum_size = Vector2(72.0, 24.0)
			skip_btn.add_theme_font_size_override("font_size", 11)
			skip_btn.pressed.connect(func() -> void:
				if multiplayer_mode:
					server_combat_action.emit("decline_escort", {
						"tile_id": _current_tile_id,
						"country_id": _my_country_id,
					})
				else:
					_apply_local_decline_escort(st_dict)
			)
			_hits_box.add_child(skip_btn)
		elif _total_hits(attack_hits) > 0:
			handled_combat_hits = true
			if enemy_escort_active:
				if solo_hotseat:
					var pet_e: Dictionary = st_dict.get("pending_escort_target", {})
					var esc_ce := str(pet_e.get("color", ""))
					var esc_elbl := Label.new()
					esc_elbl.text = "单人代操敌方护航(%s瞄准%s %s)：点敌方[CR 护航]拦截，或" % [
						str(COMBAT.COLOR_LABELS.get(esc_ce, esc_ce)),
						str(pet_e.get("country_id", "")),
						str(pet_e.get("troop", "")),
					]
					esc_elbl.add_theme_font_size_override("font_size", 11)
					esc_elbl.add_theme_color_override("font_color", Color("ffd43b"))
					_hits_box.add_child(esc_elbl)
					var skip_ebtn := Button.new()
					skip_ebtn.text = "不拦截"
					skip_ebtn.custom_minimum_size = Vector2(72.0, 24.0)
					skip_ebtn.add_theme_font_size_override("font_size", 11)
					skip_ebtn.pressed.connect(func() -> void:
						server_combat_action.emit("decline_escort", {
							"tile_id": _current_tile_id,
							"country_id": str(pet_e.get("country_id", _first_participant_on_side(enemy_side))),
						})
					)
					_hits_box.add_child(skip_ebtn)
				else:
					var wait_esc_lbl := Label.new()
					wait_esc_lbl.text = "等待敌方决定是否巡洋舰[护航]拦截..."
					wait_esc_lbl.add_theme_font_size_override("font_size", 11)
					wait_esc_lbl.add_theme_color_override("font_color", Color("ffd43b"))
					_hits_box.add_child(wait_esc_lbl)
			else:
				_render_hit_color_buttons(st_dict, attack_hits, active_color)
		elif _total_hits(my_hits) > 0:
			handled_combat_hits = true
			if solo_hotseat:
				var solo_lbl := Label.new()
				solo_lbl.text = "单人代操敌方分配："
				solo_lbl.add_theme_font_size_override("font_size", 11)
				solo_lbl.add_theme_color_override("font_color", Color("ffd43b"))
				_hits_box.add_child(solo_lbl)
				_render_hit_color_buttons(st_dict, my_hits, active_color)
			else:
				var wait_lbl := Label.new()
				wait_lbl.text = "等待敌方分配我方伤亡..."
				wait_lbl.add_theme_font_size_override("font_size", 11)
				wait_lbl.add_theme_color_override("font_color", Color("ffd43b"))
				_hits_box.add_child(wait_lbl)
		if not _pending_target_choices.is_empty():
			var pick_lbl := Label.new()
			pick_lbl.text = " · 选择目标国家:"
			pick_lbl.add_theme_font_size_override("font_size", 11)
			pick_lbl.add_theme_color_override("font_color", Color("ffd43b"))
			_hits_box.add_child(pick_lbl)
			for ch_opt in _pending_target_choices:
				var opt_btn := Button.new()
				var opt_cid: String = str(ch_opt["country_id"])
				var opt_name: String = str(UNIT_SYMBOLS.COUNTRY_NAMES.get(opt_cid, opt_cid))
				opt_btn.text = "%s  血量 %d/%d" % [opt_name, int(ch_opt["hp"]), int(ch_opt["max_hp"])]
				opt_btn.tooltip_text = "该国可被命中的单位：当前血量 %d / 满血 %d" % [int(ch_opt["hp"]), int(ch_opt["max_hp"])]
				opt_btn.custom_minimum_size = Vector2(120.0, 24.0)
				opt_btn.add_theme_font_size_override("font_size", 11)
				opt_btn.pressed.connect(func() -> void:
					_pending_target_choices.clear()
					_commit_hit_on_target(st_dict, ch_opt)
				)
				_hits_box.add_child(opt_btn)
		elif not pending_bomb.is_empty():
			var side := str(pending_bomb["side"])
			if solo_hotseat or (is_participant and side == my_side):
				_render_bomb_targets(pending_bomb, _first_participant_on_side(side) if solo_hotseat else _my_country_id)
			else:
				var waiting := Label.new()
				waiting.text = "等待轰炸方选择目标"
				_hits_box.add_child(waiting)
		elif any_pending and not handled_combat_hits:
			var bmb_side := my_side if my_black_bmb > 0 else (enemy_side if (solo_hotseat and int(black_bmb.get(enemy_side, 0)) > 0) else "")
			var bmb_cnt := int(black_bmb.get(bmb_side, 0)) if not bmb_side.is_empty() else 0
			var bmb_cid := _my_country_id if bmb_side == my_side else _first_participant_on_side(bmb_side)
			if stage == "bombing" and bmb_cnt > 0:
				var b_lbl := Label.new()
				b_lbl.text = "轰炸黑骰(%s×%d)选择：" % [bmb_cid, bmb_cnt]
				b_lbl.add_theme_font_size_override("font_size", 11)
				b_lbl.add_theme_color_override("font_color", Color("ffd43b"))
				_hits_box.add_child(b_lbl)

				if not _current_is_sea:
					var infra_btn := Button.new()
					infra_btn.text = "破坏当地设施"
					infra_btn.custom_minimum_size = Vector2(96.0, 24.0)
					infra_btn.add_theme_font_size_override("font_size", 11)
					infra_btn.pressed.connect(func() -> void:
						if multiplayer_mode:
							server_combat_action.emit("assign_bombing_die", {"color": "black",
								"tile_id": _current_tile_id,
								"country_id": bmb_cid,
								"target_kind": "infrastructure",
								"target_key": "",
							})
							return
						infrastructure_destroyed.emit(_current_tile_id)
						_emit_report("轰炸黑骰", "破坏 %s 基础设施（铁路中断、失去港口优势）" % _current_tile_id)
						black_bmb[bmb_side] = maxi(0, bmb_cnt - 1)
						_refresh_all()
					)
					_hits_box.add_child(infra_btn)

				for rk in [["oil", "油"], ["iron", "钢"], ["osr", "民"]]:
					var rkey: String = str(rk[0])
					var rname: String = str(rk[1])
					var rbtn := Button.new()
					rbtn.text = "-1敌%s" % rname
					rbtn.custom_minimum_size = Vector2(76.0, 24.0)
					rbtn.add_theme_font_size_override("font_size", 10)
					rbtn.pressed.connect(func() -> void:
						if multiplayer_mode:
							server_combat_action.emit("assign_bombing_die", {"color": "black",
								"tile_id": _current_tile_id,
								"country_id": bmb_cid,
								"target_kind": "resource",
								"target_key": rkey,
							})
							return
						var target_cid := _find_bombing_target_country(bmb_side)
						if not target_cid.is_empty():
							var sp_t: Dictionary = _stockpiles.get(target_cid, {})
							if int(sp_t.get(rkey, 0)) > 0:
								sp_t[rkey] = int(sp_t.get(rkey, 0)) - 1
								_stockpiles[target_cid] = sp_t
								resources_deducted.emit(target_cid, {rkey: 1})
							pending_deployment_destroyed.emit(target_cid, _current_tile_id, "")
							_emit_report("轰炸黑骰", "削减 %s 1%s 并摧毁 %s 1待部署单位" % [target_cid, rname, _current_tile_id])
						black_bmb[bmb_side] = maxi(0, bmb_cnt - 1)
						_refresh_all()
					)
					_hits_box.add_child(rbtn)
				if not _current_is_sea and multiplayer_mode:
					var target_side := "allies" if bmb_side == "axis" else "axis"
					var deployable_troops := {}
					for dep_cid_k in _pending_deployments.keys():
						var dcid := str(dep_cid_k)
						var dside := "axis" if AXIS_COUNTRIES.has(dcid) else "allies"
						if dside != target_side:
							continue
						var cid_deps: Variant = _pending_deployments[dep_cid_k]
						if cid_deps is Dictionary and cid_deps.get(_current_tile_id) is Dictionary:
							var tile_deps: Dictionary = cid_deps[_current_tile_id]
							for tk_k in tile_deps.keys():
								if int(tile_deps[tk_k]) > 0:
									deployable_troops[str(tk_k)] = int(deployable_troops.get(str(tk_k), 0)) + int(tile_deps[tk_k])
					for dep_tk in deployable_troops.keys():
						var tk_str := str(dep_tk)
						var dep_btn := Button.new()
						dep_btn.text = "毁1在建%s(%d)" % [str(TROOP_LABELS.get(tk_str, tk_str)), int(deployable_troops[tk_str])]
						dep_btn.custom_minimum_size = Vector2(96.0, 24.0)
						dep_btn.add_theme_font_size_override("font_size", 10)
						dep_btn.pressed.connect(func() -> void:
							server_combat_action.emit("assign_bombing_die", {"color": "black",
								"tile_id": _current_tile_id,
								"country_id": bmb_cid,
								"target_kind": "deployment",
								"target_key": tk_str,
							})
						)
						_hits_box.add_child(dep_btn)
			else:
				var wait_lbl := Label.new()
				wait_lbl.text = "（己方无待分配，请切换至另一方操作）"
				wait_lbl.add_theme_font_size_override("font_size", 11)
				wait_lbl.add_theme_color_override("font_color", Color("ffd43b"))
				_hits_box.add_child(wait_lbl)

	# Sync slot controls
	_refresh_repair_bar(stage, my_side)
	_refresh_sub_retreat_bar(stage)
	var all_toks: Array = _placements_by_tile.get(_current_tile_id, [])
	var hit_target_side: String = ""
	var hit_target_color: String = ""
	var escort_only_highlight: bool = false
	if not _repair_mode and stage in ["air", "bombing", "surface"] and bool(st_dict.get("rolled", false)):
		var pet_v: Variant = st_dict.get("pending_escort_target", null)
		var pet_side: String = str((pet_v as Dictionary).get("side", "")) if (stage == "surface" and pet_v is Dictionary) else ""
		if pet_side == my_side:
			hit_target_side = my_side
			hit_target_color = str((pet_v as Dictionary).get("color", ""))
			escort_only_highlight = true
		elif pet_side == enemy_side:
			if solo_hotseat:
				hit_target_side = enemy_side
				hit_target_color = str((pet_v as Dictionary).get("color", ""))
				escort_only_highlight = true
		elif _total_hits(attack_hits) > 0:
			hit_target_side = enemy_side
			hit_target_color = active_color if int(attack_hits.get(active_color, 0)) > 0 else _first_hit_color(attack_hits)
		elif _total_hits(my_hits) > 0 and solo_hotseat:
			hit_target_side = my_side
			hit_target_color = active_color if int(my_hits.get(active_color, 0)) > 0 else _first_hit_color(my_hits)

	for slot in _slot_controls:
		var next_locked := locked or not is_participant
		var typed: Array[Dictionary] = []
		for tok in all_toks:
			if str(tok["side"]) == slot.side and str(tok["troop"]) == slot.troop and str(tok["stance"]) == slot.stance:
				typed.append(tok)
		var next_repair_valid := (
			_repair_mode
			and slot.side == my_side
			and COMBAT.pick_repairable_token_index(typed, _my_country_id) >= 0
		)
		var slot_can_hit: bool = false
		if not hit_target_side.is_empty() and slot.side == hit_target_side and not hit_target_color.is_empty():
			if escort_only_highlight:
				slot_can_hit = (
					slot.troop == "CR"
					and slot.stance == "护航"
					and COMBAT.pick_lowest_hp_token_index(typed, hit_target_color, stage, true) >= 0
				)
			else:
				slot_can_hit = COMBAT.pick_lowest_hp_token_index(typed, hit_target_color, stage, false) >= 0
		var sig_parts := PackedStringArray()
		for tok in typed:
			sig_parts.append("%s:%d:%d" % [str(tok["country_id"]), int(tok.get("hp", 0)), 1 if bool(tok.get("escaped", false)) else 0])
		var next_sig := "%s|%d|%d|%d|%s" % [
			_my_country_id, int(next_locked), int(next_repair_valid), int(slot_can_hit), ",".join(sig_parts)
		]
		var changed := slot._render_sig != next_sig
		slot._render_sig = next_sig
		slot.my_country_id = _my_country_id
		slot.locked = next_locked
		slot.tokens = typed
		slot.repair_target_valid = next_repair_valid
		slot.hit_target_valid = slot_can_hit
		if changed:
			slot.queue_redraw()

	var should_highlight := false
	if stage == "setup":
		should_highlight = not locked
	elif stage in ["air", "bombing", "surface"]:
		should_highlight = not hit_target_side.is_empty() or not pending_bomb.is_empty()
	if not _current_tile_id.is_empty():
		var next_confirmed_flag := not should_highlight
		if not _last_emitted_confirmation.has(_current_tile_id) or bool(_last_emitted_confirmation[_current_tile_id]) != next_confirmed_flag:
			_last_emitted_confirmation[_current_tile_id] = next_confirmed_flag
			conflict_confirmation_changed.emit(_current_tile_id, next_confirmed_flag)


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
	elif _is_my_locked() and awaiting_ai_stances:
		_owner_label.text = "已确认，等待 %s 分配%s姿态…" % [ai_provider_name, ai_country_name]
	elif _is_my_locked():
		_owner_label.text = "当前操作国家：%s（已确认锁定，等待另一方确认）" % cname
	else:
		_owner_label.text = "当前操作国家：%s（仅可点击/拖拽调配己方兵牌）" % cname


func _toggle_confirm() -> void:
	if _current_tile_id.is_empty() or _my_country_id.is_empty():
		return
	_pending_stance_acks = 0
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
				st_dict["stage"] = COMBAT.next_combat_stage("setup", by_side, _current_is_sea, _slot_stats)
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
		server_combat_action.emit("roll_or_advance", {
			"tile_id": _current_tile_id,
			"country_id": _my_country_id,
		})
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
			"air", "bombing":
				var by_side_next := _tokens_by_side()
				st_dict["stage"] = COMBAT.next_combat_stage(stage, by_side_next, _current_is_sea, _slot_stats)
			"surface":
				st_dict["stage"] = "done"
		if str(st_dict.get("stage", "")) == "done":
			_apply_local_post_combat_auto_repairs()
		_refresh_all()


func _apply_local_post_combat_auto_repairs() -> void:
	for tok in _placements_by_tile.get(_current_tile_id, []):
		if bool(tok.get("escaped", false)):
			continue
		var hp := int(tok.get("hp", 0))
		var max_hp := int(tok.get("max_hp", 0))
		if hp <= 0 or hp >= max_hp:
			continue
		if hp == 2 and max_hp == 3:
			tok["hp"] = max_hp
			continue
		if _current_is_sea and str(tok.get("troop", "")) in ["BB", "CV", "CR", "SS"]:
			var side := "axis" if AXIS_COUNTRIES.has(str(tok.get("country_id", ""))) else "allies"
			if _has_port_support(side):
				tok["hp"] = max_hp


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
	st_dict["pending_escort_target"] = null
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


func _first_participant_on_side(target_side: String) -> String:
	for p in _participants_by_tile.get(_current_tile_id, []):
		var cid := str(p)
		var pside := "axis" if AXIS_COUNTRIES.has(cid) else "allies"
		if pside == target_side:
			return cid
	for tok in _placements_by_tile.get(_current_tile_id, []):
		if str(tok.get("side", "")) == target_side:
			return str(tok.get("country_id", ""))
	return ""


func _make_hit_gem(color: String, caption: String) -> BattleDiceGem:
	var fill: Color = COMBAT.COLOR_HEX[color]
	var lum := 0.299 * fill.r + 0.587 * fill.g + 0.114 * fill.b
	return _make_gem(caption, fill, Color("1b1e22") if lum > 0.55 else Color.WHITE, 38.0, 17)


func _render_hit_color_buttons(st_dict: Dictionary, hits_dict: Dictionary, active_color: String) -> void:
	var first_color := _first_hit_color(hits_dict)
	if active_color != first_color:
		active_color = first_color
		st_dict["active_color"] = first_color
	var shown_batch := 0
	for c in ["yellow", "blue", "green", "red", "black", "white"]:
		var cnt := int(hits_dict.get(c, 0))
		if cnt <= 0 or shown_batch >= COMBAT.MAX_CASUALTY_BATCH:
			continue
		var batch_cnt := mini(cnt, COMBAT.MAX_CASUALTY_BATCH - shown_batch)
		shown_batch += batch_cnt
		var gem := _make_hit_gem(c, str(batch_cnt))
		gem.clickable = true
		gem.enabled = (c == first_color)
		gem.highlighted = (c == first_color)
		gem.tooltip_text = "%s骰 ×%d" % [str(COMBAT.COLOR_LABELS[c]), batch_cnt]
		if not gem.enabled:
			gem.tooltip_text += "（请先按 黄→蓝→绿→红→黑→白 顺序分配 %s 骰）" % str(COMBAT.COLOR_LABELS[first_color])
		gem.pressed.connect(func() -> void:
			if c != first_color:
				return
			st_dict["active_color"] = c
			_refresh_all()
		)
		_hits_box.add_child(gem)


func _first_hit_color(hits: Dictionary) -> String:
	for c in ["yellow", "blue", "green", "red", "black", "white"]:
		if int(hits.get(c, 0)) > 0:
			return c
	return ""


func _has_active_escort_choice(st_dict: Dictionary, side: String, _by_side: Dictionary) -> bool:
	if str(st_dict.get("stage", "")) != "surface" or not bool(st_dict.get("rolled", false)):
		return false
	var pet: Variant = st_dict.get("pending_escort_target", null)
	if not (pet is Dictionary):
		return false
	return str((pet as Dictionary).get("side", "")) == side


func _has_alive_cr_escort(side_tokens: Array) -> bool:
	for tok in side_tokens:
		if int(tok.get("hp", 0)) > 0 and not bool(tok.get("escaped", false)) and str(tok.get("troop", "")) == "CR" and str(tok.get("stance", "")) == "护航":
			return true
	return false


func _apply_local_decline_escort(st_dict: Dictionary) -> void:
	var pet: Variant = st_dict.get("pending_escort_target", null)
	if not (pet is Dictionary):
		return
	var esc := pet as Dictionary
	var side := str(esc.get("side", ""))
	var color := str(esc.get("color", ""))
	for tok in _placements_by_tile.get(_current_tile_id, []):
		if str(tok["side"]) == side and str(tok["country_id"]) == str(esc.get("country_id", "")) and str(tok.get("unit_id", "")) == str(esc.get("unit_id", "")) and str(tok["troop"]) == str(esc.get("troop", "")) and str(tok["stance"]) == str(esc.get("stance", "")) and int(tok.get("hp", 0)) > 0:
			tok["hp"] = maxi(0, int(tok["hp"]) - 1)
			break
	st_dict["pending_escort_target"] = null
	var hits: Dictionary = st_dict.get("pending_hits", {}).get(side, {})
	hits[color] = int(hits.get(color, 0)) - 1
	if int(hits.get(color, 0)) <= 0:
		hits.erase(color)
	var by_side := _tokens_by_side()
	var auto_res := COMBAT.auto_allocate_unambiguous_hits(hits, by_side[side], str(st_dict.get("stage", "")))
	st_dict["pending_hits"][side] = auto_res["remaining"]
	if st_dict["pending_hits"][side].is_empty():
		COMBAT.flee_damaged_submarines(by_side[side])
	_auto_pick_active_color()
	_refresh_all()


func _auto_pick_active_color() -> void:
	var st_dict: Dictionary = _combat_by_tile.get(_current_tile_id, {})
	var my_side := "axis" if AXIS_COUNTRIES.has(_my_country_id) else "allies"
	var enemy_side := "allies" if my_side == "axis" else "axis"
	var attack_hits: Dictionary = st_dict.get("pending_hits", {}).get(enemy_side, {})
	for c in ["yellow", "blue", "green", "red", "black", "white"]:
		if int(attack_hits.get(c, 0)) > 0:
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
	if multiplayer_mode:
		var updates: Array = []
		var by_tr := {}
		for tok in _placements_by_tile.get(_current_tile_id, []):
			if str(tok["country_id"]) == _my_country_id:
				var tr := str(tok["troop"])
				var def_st := str(first_by_troop[tr]["stance"])
				if str(tok["stance"]) != def_st:
					var k := "%s:%s" % [tr, str(tok["stance"])]
					if not by_tr.has(k):
						by_tr[k] = {"troop": tr, "from_stance": str(tok["stance"]), "to_stance": def_st, "count": 0}
					by_tr[k]["count"] = int(by_tr[k]["count"]) + 1
		for v in by_tr.values():
			updates.append(v)
		if not updates.is_empty():
			# Apply locally for instant feedback; reconcile when server replies.
			for tok in _placements_by_tile.get(_current_tile_id, []):
				if str(tok["country_id"]) == _my_country_id:
					var sd_r: Dictionary = first_by_troop[str(tok["troop"])]
					tok["stance"] = str(sd_r["stance"])
					tok["max_hp"] = int(sd_r["hp"])
					tok["hp"] = int(sd_r["hp"])
			_pending_stance_acks += 1
			_refresh_all()
			server_combat_action.emit("set_stance", {
				"tile_id": _current_tile_id,
				"country_id": _my_country_id,
				"updates": updates,
			})
		return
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
	var my_side := "axis" if AXIS_COUNTRIES.has(_my_country_id) else "allies"
	if side != my_side:
		return
	var move_all := Input.is_key_pressed(KEY_SHIFT)
	var dest_sd: Dictionary = _slot_stats.get("%s:%s" % [troop, to_stance], {})
	var new_hp := int(dest_sd.get("hp", 2))
	var moved_count := 0
	for tok in _placements_by_tile.get(_current_tile_id, []):
		if str(tok["country_id"]) == _my_country_id and str(tok["troop"]) == troop and str(tok["stance"]) == from_stance:
			tok["stance"] = to_stance
			tok["max_hp"] = new_hp
			tok["hp"] = new_hp
			moved_count += 1
			if not move_all:
				break
	if moved_count <= 0:
		return
	_refresh_all()
	if multiplayer_mode:
		_pending_stance_acks += 1
		server_combat_action.emit("set_stance", {
			"tile_id": _current_tile_id,
			"country_id": _my_country_id,
			"updates": [{
				"troop": troop,
				"from_stance": from_stance,
				"to_stance": to_stance,
				"count": 99 if move_all else 1,
			}],
		})


func _on_click_slot(side: String, troop: String, stance: String) -> void:
	var st_dict: Dictionary = _combat_by_tile.get(_current_tile_id, {})
	var stage := str(st_dict.get("stage", "setup"))
	var my_side := "axis" if AXIS_COUNTRIES.has(_my_country_id) else "allies"

	var rep_cid := _active_repair_country(st_dict) if solo_hotseat else _my_country_id
	var rep_side := "axis" if AXIS_COUNTRIES.has(rep_cid) else "allies"
	if _repair_mode and side == rep_side and stage == "done":
		if multiplayer_mode:
			server_combat_action.emit("repair", {
				"tile_id": _current_tile_id,
				"country_id": rep_cid,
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
		var rep_idx := COMBAT.pick_repairable_token_index(slot_toks, rep_cid)
		if rep_idx >= 0:
			var is_free_ship := _current_is_sea and _has_port_support(rep_side) and (troop in ["BB", "CV", "CR", "SS"])
			if is_free_ship or _spend_one_resource(rep_cid, _repair_resource):
				slot_toks[rep_idx]["hp"] = int(slot_toks[rep_idx].get("max_hp", 2))
				_play_sfx("repair")
				_refresh_all()
		return

	if stage in ["air", "bombing", "surface"] and bool(st_dict.get("rolled", false)):
		var enemy_side := "allies" if my_side == "axis" else "axis"
		var by_side_click := _tokens_by_side()
		var escort_active_on_side := _has_active_escort_choice(st_dict, side, by_side_click)
		if escort_active_on_side and (side == my_side or solo_hotseat):
			if not (stage == "surface" and troop == "CR" and stance == "护航"):
				return
			var side_hits: Dictionary = st_dict.get("pending_hits", {}).get(side, {})
			var escort_color := _first_hit_color(side_hits)
			var slot_tokens_def: Array[Dictionary] = []
			for tok in _placements_by_tile.get(_current_tile_id, []):
				if str(tok["side"]) == side and str(tok["troop"]) == troop and str(tok["stance"]) == stance:
					slot_tokens_def.append(tok)
			var hit_idx_def := COMBAT.pick_lowest_hp_token_index(slot_tokens_def, escort_color, stage, true)
			if hit_idx_def < 0:
				return
			var actor_def := _my_country_id if side == my_side else str(slot_tokens_def[hit_idx_def]["country_id"])
			if multiplayer_mode:
				server_combat_action.emit("assign_hit", {
					"tile_id": _current_tile_id,
					"country_id": str(slot_tokens_def[hit_idx_def]["country_id"]),
					"actor_country_id": actor_def,
					"color": escort_color,
					"troop": troop,
					"stance": stance,
				})
				_play_sfx("hit")
				return
			slot_tokens_def[hit_idx_def]["hp"] = maxi(0, int(slot_tokens_def[hit_idx_def]["hp"]) - 1)
			_play_sfx("hit")
			st_dict["pending_escort_target"] = null
			side_hits[escort_color] = int(side_hits[escort_color]) - 1
			if int(side_hits[escort_color]) <= 0:
				side_hits.erase(escort_color)
			var auto_res_def := COMBAT.auto_allocate_unambiguous_hits(side_hits, by_side_click[side], stage)
			st_dict["pending_hits"][side] = auto_res_def["remaining"]
			if st_dict["pending_hits"][side].is_empty():
				COMBAT.flee_damaged_submarines(by_side_click[side])
			_auto_pick_active_color()
			_refresh_all()
			return

		if side == my_side and not solo_hotseat:
			return
		if _has_active_escort_choice(st_dict, side, by_side_click):
			return
		var target_hits: Dictionary = st_dict.get("pending_hits", {}).get(side, {})
		var first_color := _first_hit_color(target_hits)
		if first_color.is_empty() or int(target_hits.get(first_color, 0)) <= 0:
			return
		var active_color := first_color
		st_dict["active_color"] = first_color
		var slot_tokens: Array[Dictionary] = []
		for tok in _placements_by_tile.get(_current_tile_id, []):
			if str(tok["side"]) == side and str(tok["troop"]) == troop and str(tok["stance"]) == stance:
				slot_tokens.append(tok)
		var hit_idx := COMBAT.pick_lowest_hp_token_index(slot_tokens, active_color, stage, false)
		if hit_idx < 0:
			return
		var min_hp := 999
		for t in slot_tokens:
			if COMBAT.can_hit_token(active_color, t, stage, false):
				min_hp = mini(min_hp, int(t.get("hp", 0)))
		var distinct_opts: Array[Dictionary] = []
		var seen_countries: Dictionary = {}
		for t in slot_tokens:
			if int(t.get("hp", 0)) == min_hp and COMBAT.can_hit_token(active_color, t, stage, false):
				var t_cid: String = str(t.get("country_id", ""))
				if not seen_countries.has(t_cid):
					seen_countries[t_cid] = true
					distinct_opts.append({
						"side": side,
						"country_id": t_cid,
						"unit_id": "",
						"troop": troop,
						"stance": stance,
						"color": active_color,
						"hp": int(t.get("hp", 0)),
						"max_hp": int(t.get("max_hp", 0)),
					})
		if distinct_opts.size() > 1:
			_pending_target_choices = distinct_opts
			_refresh_all()
			return
		_pending_target_choices.clear()
		if distinct_opts.size() == 1:
			_commit_hit_on_target(st_dict, distinct_opts[0])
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

	for tok in _placements_by_tile.get(_current_tile_id, []):
		if str(tok["country_id"]) == _my_country_id and str(tok["troop"]) == troop and str(tok["stance"]) == other_stance:
			_on_move_token(side, troop, other_stance, stance)
			return
	for tok in _placements_by_tile.get(_current_tile_id, []):
		if str(tok["country_id"]) == _my_country_id and str(tok["troop"]) == troop and str(tok["stance"]) == stance:
			_on_move_token(side, troop, stance, other_stance)
			return


func _commit_hit_on_target(st_dict: Dictionary, ch_opt: Dictionary) -> void:
	var side := str(ch_opt["side"])
	var target_cid := str(ch_opt["country_id"])
	var target_uid := str(ch_opt["unit_id"])
	var troop := str(ch_opt["troop"])
	var stance := str(ch_opt["stance"])
	var active_color := str(ch_opt["color"])
	if multiplayer_mode:
		var my_side_c := "axis" if AXIS_COUNTRIES.has(_my_country_id) else "allies"
		var actor_cid := _my_country_id if side != my_side_c else _first_participant_on_side("allies" if side == "axis" else "axis")
		server_combat_action.emit("assign_hit", {
			"tile_id": _current_tile_id,
			"country_id": target_cid,
			"actor_country_id": actor_cid,
			"unit_id": target_uid,
			"color": active_color,
			"troop": troop,
			"stance": stance,
		})
		_play_sfx("hit")
		return
	var stage := str(st_dict.get("stage", ""))
	var by_side_click := _tokens_by_side()
	if stage == "surface" and active_color in ["green", "red", "black", "white"] and troop in ["CV", "BB"] and _has_alive_cr_escort(by_side_click[side]):
		st_dict["pending_escort_target"] = {
			"side": side,
			"color": active_color,
			"country_id": target_cid,
			"unit_id": target_uid,
			"troop": troop,
			"stance": stance,
		}
		_refresh_all()
		return
	var attack_hits: Dictionary = st_dict.get("pending_hits", {}).get(side, {})
	for tok in _placements_by_tile.get(_current_tile_id, []):
		if str(tok["side"]) == side and str(tok["country_id"]) == target_cid and str(tok.get("unit_id", "")) == target_uid and str(tok["troop"]) == troop and str(tok["stance"]) == stance and int(tok.get("hp", 0)) == int(ch_opt["hp"]):
			tok["hp"] = maxi(0, int(tok["hp"]) - 1)
			break
	_play_sfx("hit")
	attack_hits[active_color] = int(attack_hits[active_color]) - 1
	if int(attack_hits[active_color]) <= 0:
		attack_hits.erase(active_color)
		_auto_pick_active_color()
	var auto_res := COMBAT.auto_allocate_unambiguous_hits(attack_hits, by_side_click[side], stage)
	st_dict["pending_hits"][side] = auto_res["remaining"]
	if st_dict["pending_hits"][side].is_empty():
		COMBAT.flee_damaged_submarines(by_side_click[side])
	if not st_dict["pending_hits"][side].has(str(st_dict.get("active_color", ""))):
		_auto_pick_active_color()
	_refresh_all()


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


func _pending_repair_countries(st_dict: Dictionary) -> Array[String]:
	var out: Array[String] = []
	if str(st_dict.get("stage", "")) != "done":
		return out
	var rep_confs: Array = st_dict.get("repair_confirmations", [])
	var seen := {}
	for tok in _placements_by_tile.get(_current_tile_id, []):
		var cid := str(tok.get("country_id", ""))
		if cid.is_empty() or seen.has(cid) or rep_confs.has(cid):
			continue
		if bool(tok.get("escaped", false)) or str(tok.get("troop", "")) == "SS":
			continue
		var hp := int(tok.get("hp", 0))
		var max_hp := int(tok.get("max_hp", 0))
		if hp == 1 and hp < max_hp:
			var sp: Dictionary = _stockpiles.get(cid, {})
			if int(sp.get("oil", 0)) + int(sp.get("iron", 0)) + int(sp.get("osr", 0)) > 0:
				seen[cid] = true
				out.append(cid)
	var sub_opts_v: Variant = st_dict.get("escaped_sub_options", {})
	if sub_opts_v is Dictionary:
		var sub_opts_d: Dictionary = sub_opts_v as Dictionary
		for sub_cid_k in sub_opts_d.keys():
			var scid: String = str(sub_cid_k)
			var opt_v: Variant = sub_opts_d[sub_cid_k]
			var opt_can: bool = bool(opt_v.get("can_retreat", true)) if opt_v is Dictionary else false
			if opt_can and not scid.is_empty() and not seen.has(scid) and not rep_confs.has(scid):
				seen[scid] = true
				out.append(scid)
	return out


func _active_repair_country(st_dict: Dictionary) -> String:
	var pend := _pending_repair_countries(st_dict)
	if pend.has(_my_country_id):
		return _my_country_id
	if not pend.is_empty():
		return pend[0]
	return _my_country_id


func _refresh_repair_bar(stage: String, _my_side: String) -> void:
	if _repair_box == null:
		return
	for ch in _repair_box.get_children():
		_repair_box.remove_child(ch)
		ch.queue_free()

	var st_dict: Dictionary = _combat_by_tile.get(_current_tile_id, {})
	var rep_cid := _active_repair_country(st_dict) if solo_hotseat else _my_country_id
	var rep_side := "axis" if AXIS_COUNTRIES.has(rep_cid) else "allies"
	var has_1hp := false
	var has_free_ship := false
	var port_free := _current_is_sea and _has_port_support(rep_side)
	for tok in _placements_by_tile.get(_current_tile_id, []):
		if str(tok.get("country_id", "")) == rep_cid and str(tok.get("troop", "")) != "SS" and int(tok.get("hp", 0)) == 1 and int(tok.get("hp", 0)) < int(tok.get("max_hp", 0)) and not bool(tok.get("escaped", false)):
			has_1hp = true
			if port_free and str(tok.get("troop", "")) in ["BB", "CV", "CR", "SS"]:
				has_free_ship = true
	var sp: Dictionary = _stockpiles.get(rep_cid, {})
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
	lbl.text = "[%s] 未修复的1血受损单位结算时将阵亡 · %s:" % [rep_cid, "港口免费修船" if has_free_ship else "修复(花1资源)"]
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


func _refresh_sub_retreat_bar(stage: String) -> void:
	if _sub_retreat_box == null:
		return
	for ch in _sub_retreat_box.get_children():
		_sub_retreat_box.remove_child(ch)
		ch.queue_free()

	var st_dict: Dictionary = _combat_by_tile.get(_current_tile_id, {})
	if stage != "done" or not _current_is_sea:
		_sub_retreat_box.visible = false
		return
	var opts_v: Variant = st_dict.get("escaped_sub_options", {})
	if not (opts_v is Dictionary) or (opts_v as Dictionary).is_empty():
		_sub_retreat_box.visible = false
		return
	var opts: Dictionary = opts_v as Dictionary
	var sub_cid: String = _active_repair_country(st_dict) if solo_hotseat else _my_country_id
	if not opts.has(sub_cid):
		if solo_hotseat and not opts.is_empty():
			sub_cid = _my_country_id if opts.has(_my_country_id) else str(opts.keys()[0])
		else:
			_sub_retreat_box.visible = false
			return
	var rep_confs: Array = st_dict.get("repair_confirmations", [])
	if multiplayer_mode and not solo_hotseat and rep_confs.has(sub_cid):
		_sub_retreat_box.visible = false
		return

	var info_v: Variant = opts.get(sub_cid, {})
	if not (info_v is Dictionary):
		_sub_retreat_box.visible = false
		return
	var info: Dictionary = info_v as Dictionary
	var cnt: int = int(info.get("count", 0))
	if cnt <= 0:
		_sub_retreat_box.visible = false
		return
	var cname: String = str(UNIT_SYMBOLS.COUNTRY_NAMES.get(sub_cid, sub_cid))
	var can_retreat: bool = bool(info.get("can_retreat", true))
	var valid_tiles_v: Variant = info.get("valid_tiles", [])
	var valid_tiles: Array = valid_tiles_v if valid_tiles_v is Array else []
	if not can_retreat or valid_tiles.is_empty():
		var navy_lim: int = int(info.get("navy_limit", 0))
		_sub_retreat_box.visible = true
		var blocked_lbl := Label.new()
		blocked_lbl.text = "[%s] %d 艘潜艇紧急下潜脱战，但海军指挥兵牌已达上限 (%d/%d)，无法拆出撤离，将留在原编队。" % [cname, cnt, navy_lim, navy_lim]
		blocked_lbl.add_theme_font_size_override("font_size", 11)
		blocked_lbl.add_theme_color_override("font_color", Color("adb5bd"))
		_sub_retreat_box.add_child(blocked_lbl)
		return
	var selected_tile: String = str(info.get("selected_tile", _current_tile_id))

	_sub_retreat_box.visible = true
	var lbl := Label.new()
	lbl.text = "[%s] %d 艘潜艇紧急下潜脱战（可无视压制撤往相邻海域，本轮不再触发新战斗/袭扰）:" % [cname, cnt]
	lbl.add_theme_font_size_override("font_size", 11)
	lbl.add_theme_color_override("font_color", Color("74c0fc"))
	_sub_retreat_box.add_child(lbl)

	var choices: Array[String] = [_current_tile_id]
	for vt in valid_tiles:
		choices.append(str(vt))
	for dest_tid in choices:
		var is_stay: bool = (dest_tid == _current_tile_id)
		var is_sel: bool = (dest_tid == selected_tile)
		var btn := Button.new()
		btn.text = ("留在原地 (%s)" % dest_tid if is_stay else "撤往 %s" % dest_tid) + (" ✓" if is_sel else "")
		btn.custom_minimum_size = Vector2(96.0, 24.0)
		btn.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
		btn.add_theme_font_size_override("font_size", 11)
		btn.add_theme_color_override("font_color", Color("ffd43b") if is_sel else TEXT_COLOR)
		var target_dest: String = dest_tid
		var target_cid: String = sub_cid
		btn.pressed.connect(func() -> void:
			server_combat_action.emit("retreat_sub", {
				"country_id": target_cid,
				"tile_id": _current_tile_id,
				"dest_tile_id": target_dest,
			})
			_play_sfx("ui_click")
		)
		_sub_retreat_box.add_child(btn)


func _apply_single_server_session(tid: String, s: Dictionary, is_incremental: bool = false) -> void:
	var was_full := is_tile_fully_confirmed(tid) if _confirmed_by_tile.has(tid) else false
	var next_stage := str(s.get("stage", "setup"))
	var keep_optimistic_tokens := false
	if tid == _current_tile_id and _pending_stance_acks > 0:
		if next_stage == "setup" and not bool((s.get("confirmed_countries", []) as Array).has(_my_country_id)):
			if is_incremental:
				_pending_stance_acks -= 1
			keep_optimistic_tokens = _pending_stance_acks > 0
		else:
			_pending_stance_acks = 0
	if not keep_optimistic_tokens:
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
		"roll_confirmations": s.get("roll_confirmations", []),
		"stage": str(s.get("stage", "setup")),
		"rolled": bool(s.get("rolled", false)),
		"raw_rolls": s.get("raw_rolls", {}),
		"roll_batches": s.get("roll_batches", []),
		"pending_hits": s.get("pending_hits", {"axis": {}, "allies": {}}),
		"pending_bombing": s.get("pending_bombing", {}),
		"pending_black_bombing": s.get("pending_bombing_black", {"axis": 0, "allies": 0}),
		"pending_escort_target": s.get("pending_escort_target", null),
		"repair_confirmations": s.get("repair_confirmations", []),
		"escaped_sub_options": s.get("escaped_sub_options", {}),
		"allocation_actor": s.get("allocation_actor", ""),
		"remaining_dice": s.get("remaining_dice", {"axis": 0, "allies": 0}),
		"stage_total_dice": s.get("stage_total_dice", null),
		"batch_index": int(s.get("batch_index", 0)),
		"active_batch_side": str(s.get("active_batch_side", "")),
		"surface_advantage": s.get("surface_advantage", null),
		"active_color": "",
		"note": str(s.get("note", "")),
	}
	var prev_tid := _current_tile_id
	_current_tile_id = tid
	_auto_pick_active_color()
	_current_tile_id = prev_tid
	var is_full := is_tile_fully_confirmed(tid)
	if is_full != was_full:
		conflict_confirmation_changed.emit(tid, is_full)


func sync_single_server_session(tid: String, s: Dictionary) -> void:
	_apply_single_server_session(tid, s, true)
	if visible and tid == _current_tile_id:
		_refresh_all()


func sync_server_sessions(sessions: Dictionary) -> void:
	for stale_dict in [_placements_by_tile, _combat_by_tile, _confirmed_by_tile, _participants_by_tile, _last_emitted_confirmation]:
		for old_k in stale_dict.keys():
			if not sessions.has(old_k):
				stale_dict.erase(old_k)
	for tid_k in sessions.keys():
		var tid := str(tid_k)
		var s: Variant = sessions[tid_k]
		if not (s is Dictionary):
			continue
		_apply_single_server_session(tid, s)
	if visible and not _current_tile_id.is_empty():
		if not sessions.has(_current_tile_id):
			close_board()
		else:
			_refresh_all()


func _finalize_battle() -> void:
	if _current_tile_id.is_empty():
		return
	if multiplayer_mode:
		var tid_m := _current_tile_id
		var st_m: Dictionary = _combat_by_tile.get(tid_m, {})
		var fin_cid := _active_repair_country(st_m) if solo_hotseat else _my_country_id
		server_combat_action.emit("finalize", {"tile_id": tid_m, "country_id": fin_cid})
		_play_sfx("confirm")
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
		var cid := str(tok.get("country_id", ""))
		var uid := str(tok.get("unit_id", ""))
		var troop := str(tok.get("troop", ""))
		if tok_hp <= 0 or (not tok_escaped and troop != "SS" and tok_hp == 1 and tok_hp < tok_max):
			continue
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


func _make_gem(text: String, fill: Color, fg: Color, diameter: float = 40.0, font_size: int = 18) -> BattleDiceGem:
	var gem := BattleDiceGem.new()
	gem.text = text
	gem.fill = fill
	gem.fg = fg
	gem.font_size = font_size
	gem.custom_minimum_size = Vector2(diameter, diameter)
	return gem


func _make_num_chip(text: String, bg: Color, fg: Color, font_size: int = 22) -> Control:
	return _make_gem(text, bg, fg, 34.0, 16)

func _dice_total(d: Variant) -> int:
	var total := 0
	if d is Dictionary:
		for v in (d as Dictionary).values():
			total += int(v)
	return total


func _build_batch_done_row(st_dict: Dictionary) -> Control:
	var batches: Variant = st_dict.get("roll_batches", [])
	var last: Dictionary = {}
	if batches is Array and not (batches as Array).is_empty() and (batches as Array).back() is Dictionary:
		last = (batches as Array).back()
	elif st_dict.get("raw_rolls") is Dictionary and not (st_dict.get("raw_rolls") as Dictionary).is_empty():
		last = st_dict.get("raw_rolls")
	else:
		return null
	var b_idx := maxi(1, int(st_dict.get("batch_index", last.get("batch", 1))))
	var pending: Dictionary = st_dict.get("pending_hits", {"axis": {}, "allies": {}})
	var row := HBoxContainer.new()
	row.add_theme_constant_override("separation", 8)
	var title := Label.new()
	title.text = "第%d批掷骰完成" % b_idx
	title.add_theme_font_size_override("font_size", 14)
	title.add_theme_color_override("font_color", Color("ffd166"))
	row.add_child(title)
	var pend_lbl := Label.new()
	pend_lbl.text = "待分配"
	pend_lbl.add_theme_font_size_override("font_size", 14)
	pend_lbl.add_theme_color_override("font_color", MUTED_COLOR)
	row.add_child(pend_lbl)
	var total_pending := _total_hits(pending.get("axis", {})) + _total_hits(pending.get("allies", {}))
	if total_pending <= 0:
		row.add_child(_make_num_chip("0", Color("39434b"), MUTED_COLOR, 16))
	return row


func _refresh_dice_bar(st_dict: Dictionary) -> void:
	if _dice_bar == null:
		return
	if not bool(st_dict.get("rolled", false)):
		if _dice_bar_sig == "hidden":
			return
		_dice_bar_sig = "hidden"
		for ch in _dice_bar.get_children():
			_dice_bar.remove_child(ch)
			ch.queue_free()
		if _dice_scroll != null:
			_dice_scroll.visible = false
			_dice_scroll.custom_minimum_size.y = 0.0
		return
	var raw_rolls: Variant = st_dict.get("raw_rolls", {})
	var roll_batches: Variant = st_dict.get("roll_batches", [])
	var batch_list: Array = []
	if roll_batches is Array and not roll_batches.is_empty():
		batch_list = roll_batches
	elif raw_rolls is Dictionary and not raw_rolls.is_empty():
		batch_list = [{"batch": int(st_dict.get("batch_index", 1)), "axis": raw_rolls.get("axis", {}), "allies": raw_rolls.get("allies", {})}]
	if batch_list.is_empty():
		if _dice_bar_sig == "hidden":
			return
		_dice_bar_sig = "hidden"
		for ch in _dice_bar.get_children():
			_dice_bar.remove_child(ch)
			ch.queue_free()
		if _dice_scroll != null:
			_dice_scroll.visible = false
			_dice_scroll.custom_minimum_size.y = 0.0
		return
	var rem_dice: Dictionary = st_dict.get("remaining_dice", {"axis": 0, "allies": 0})
	var rem_ax := int(rem_dice.get("axis", 0))
	var rem_al := int(rem_dice.get("allies", 0))
	var next_sig := JSON.stringify([batch_list, rem_ax, rem_al])
	if next_sig == _dice_bar_sig:
		if _dice_scroll != null:
			_dice_scroll.visible = true
		return
	_dice_bar_sig = next_sig
	for ch in _dice_bar.get_children():
		_dice_bar.remove_child(ch)
		ch.queue_free()
	if _dice_scroll != null:
		_dice_scroll.visible = true
		_dice_scroll.custom_minimum_size.y = 48.0 if batch_list.size() == 1 else 84.0
		_dice_scroll.scroll_vertical = 0
	var show_batch_tag: bool = batch_list.size() > 1 or rem_ax > 0 or rem_al > 0
	# Render newest batch on top so current dice stay visible while older batches scroll neatly inside the capped box.
	for b_idx_i in range(batch_list.size() - 1, -1, -1):
		var b_entry: Dictionary = batch_list[b_idx_i] if batch_list[b_idx_i] is Dictionary else {}
		var row := HFlowContainer.new()
		row.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		row.add_theme_constant_override("h_separation", 5)
		row.add_theme_constant_override("v_separation", 3)
		var is_latest := b_idx_i == batch_list.size() - 1
		if is_latest:
			var hl := PanelContainer.new()
			hl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
			var hl_style := StyleBoxFlat.new()
			hl_style.bg_color = Color(0.36, 0.26, 0.06, 0.55)
			hl_style.border_color = Color("ffd166")
			hl_style.set_border_width_all(2)
			hl_style.set_corner_radius_all(6)
			hl_style.content_margin_left = 8
			hl_style.content_margin_right = 8
			hl_style.content_margin_top = 3
			hl_style.content_margin_bottom = 3
			hl.add_theme_stylebox_override("panel", hl_style)
			hl.add_child(row)
			_dice_bar.add_child(hl)
			var now_lbl := Label.new()
			now_lbl.text = "▶ 本轮掷骰"
			now_lbl.add_theme_font_size_override("font_size", 12)
			now_lbl.add_theme_color_override("font_color", Color("ffd166"))
			row.add_child(now_lbl)
		else:
			row.modulate = Color(1.0, 1.0, 1.0, 0.55)
			_dice_bar.add_child(row)
		if show_batch_tag:
			var tag_panel := PanelContainer.new()
			var t_style := StyleBoxFlat.new()
			t_style.bg_color = Color("183044")
			t_style.border_color = Color("4b6f86")
			t_style.set_border_width_all(1)
			t_style.set_corner_radius_all(4)
			t_style.content_margin_left = 5
			t_style.content_margin_right = 5
			t_style.content_margin_top = 1
			t_style.content_margin_bottom = 1
			tag_panel.add_theme_stylebox_override("panel", t_style)
			var tlbl := Label.new()
			tlbl.text = "第%d批" % maxi(1, int(b_entry.get("batch", b_idx_i + 1)))
			tlbl.add_theme_font_size_override("font_size", 11)
			tlbl.add_theme_color_override("font_color", TITLE_COLOR)
			tag_panel.add_child(tlbl)
			row.add_child(tag_panel)
		var gem_diam: float = 34.0 if is_latest else 24.0
		var gem_font: int = 16 if is_latest else 12
		for side_pair in [["axis", "轴心:"], ["allies", "同盟:"]]:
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
				var col: Color = COMBAT.COLOR_HEX[c]
				var lum := 0.299 * col.r + 0.587 * col.g + 0.114 * col.b
				var badge := _make_gem(str(cnt), col, Color("1b1e22") if lum > 0.55 else Color("ffffff"), gem_diam, gem_font)
				badge.tooltip_text = "%s骰 ×%d" % [str(COMBAT.COLOR_LABELS[c]), cnt]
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


func _has_alive_navy_tokens(side_tokens: Array) -> bool:
	for tok in side_tokens:
		if int(tok.get("hp", 0)) > 0 and not bool(tok.get("escaped", false)) and str(tok.get("troop", "")) in ["BB", "CV", "CR", "SS"]:
			return true
	return false


func _count_distinct_sides(country_ids: Array) -> int:
	var has_axis := false
	var has_allies := false
	for cid_v in country_ids:
		var cid := str(cid_v)
		if cid.is_empty():
			continue
		if AXIS_COUNTRIES.has(cid):
			has_axis = true
		else:
			has_allies = true
	return (1 if has_axis else 0) + (1 if has_allies else 0)


func _side_confirmed_in(confirmed_ids: Array, side: String) -> bool:
	for cid_v in confirmed_ids:
		var cid := str(cid_v)
		if cid.is_empty():
			continue
		var c_side := "axis" if AXIS_COUNTRIES.has(cid) else "allies"
		if c_side == side:
			return true
	return false
