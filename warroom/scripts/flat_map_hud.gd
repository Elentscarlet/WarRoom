extends CanvasLayer

## Heads-up display for the flat map: tile details, live mouse coordinates and
## view controls.

const PANEL_BACKGROUND := Color("091725e8")
const WINDOW_MODE := preload("res://scripts/window_mode.gd")
const SAVE_MANAGER := preload("res://scripts/save_manager.gd")
const USER_PREFS := preload("res://scripts/user_prefs.gd")
const MATCH_REPORT_DIALOG := preload("res://scripts/match_report_dialog.gd")
const PANEL_BORDER := Color("385465")
const TITLE_COLOR := Color("e9d5a8")
const TEXT_COLOR := Color("dce9e9")
const MUTED_COLOR := Color("a4bbc1")
const COORDINATE_PLACEHOLDER := "坐标 [经度, 纬度]"
const STOCKPILE_ICONS := [
	["oil", "油", preload("res://assets/resources/oil.png")],
	["iron", "钢", preload("res://assets/resources/iron.png")],
	["osr", "民用物资", preload("res://assets/resources/osr.png")],
	["medals", "勋章", preload("res://assets/resources/sv.png")],
	["relief", "救济物资", null],
]
const TURN_ORDER_SLOTS := 7
const PHASE_LABELS := {
	"ECONOMY": "经济",
	"PLANNING": "战略规划",
	"MOVEMENT": "移动",
	"CARRIER_AIRCRAFT": "舰载机",
	"COMBAT": "战斗",
	"REFIT_DEPLOY": "整补与部署",
	"MORALE": "士气",
	"PRODUCTION": "生产",
}
const STATUS_STAGES := [
	["START", "开始状态", Color("f5f5f3")],
	["LABOR AND CIVIL UNREST", "劳工与社会动荡", Color("315984")],
	["DYSFUNCTIONAL INFRASTRUCTURE", "基础设施失灵", Color("f3e7ad")],
	["SUPPLY LINES DISRUPTED", "补给中断", Color("c29a54")],
	["ECONOMIC COLLAPSE", "经济崩溃", Color("963c41")],
	["MASS DESERTIONS", "大规模叛逃", Color("58616a")],
]

const FACTION_LABELS := {
	"USA": "美国",
	"UK": "英联邦",
	"Germany": "德国",
	"Italy": "意大利",
	"USSR": "苏联",
	"Japan": "日本",
	"China": "中国",
	"Neutral": "中立国",
	"Impassable": "不可通行",
	"Sea": "海域",
}

const KIND_LABELS := {
	"land": "陆地领土",
	"island": "岛屿领土",
	"sea": "海上区域",
	"impassable": "不可通行地形",
}

const UNIT_TYPE_SUFFIXES := {
	"air_force": "航空队",
	"army": "师",
	"navy": "舰队",
}
const BATTLE_BOARD := preload("res://scripts/battle_board.gd")
const SOUND_MANAGER := preload("res://scripts/audio/sound_manager.gd")
const UNIT_SYMBOLS := preload("res://scripts/unit_symbols.gd")
const RES_HUD_ICONS := {
	"oil": preload("res://assets/resources/oil.png"),
	"iron": preload("res://assets/resources/iron.png"),
	"osr": preload("res://assets/resources/osr.png"),
}
const COUNTRY_FLAG_TEXTURES := {
	"GER": preload("res://assets/flags/Flag_of_Germany_(1935–1945).svg"),
	"ITA": preload("res://assets/flags/Flag_of_Italy_(1861–1946).svg"),
	"JPN": preload("res://assets/flags/Flag_of_Japan_(1870–1999).svg"),
	"CHN": preload("res://assets/flags/Flag_of_the_Republic_of_China.svg"),
	"SOV": preload("res://assets/flags/Flag_of_the_Soviet_Union_(1936_–_1955).svg"),
	"UK": preload("res://assets/flags/Flag_of_the_United_Kingdom_(3-5).svg"),
	"USA": preload("res://assets/flags/Flag_of_the_United_States_(1912-1959).svg"),
}

var _map: Node2D

var _tile_id_label: Label
var _tile_name_label: Label
var _tile_meta_label: Label
var _tile_neighbors_label: Label
var _tile_units_box: VBoxContainer
var _coordinate_label: Label
var _player_flag_slot: CenterContainer
var _player_resources_box: VBoxContainer
var _player_stockpile: HBoxContainer
var _player_income_row: HBoxContainer
var _stockpile_amounts: Dictionary = {}
var _income_amounts: Dictionary = {}
var _command_tokens_lbl: Label
var _turn_order_title: Label
var _selected_info: Dictionary = {}
var _hovered_info: Dictionary = {}
var _overlays_visible := true
var _labels_visible := true
var _basemap_button: Button
var _labels_button: Button

var _orders_panel: PanelContainer
var _orders_bid_row: HBoxContainer
var _break_pact_button: Button
var _orders_divider: HSeparator
var _orders_title: Label
var _orders_list: VBoxContainer
var _orders_scroll: ScrollContainer
var _orders_row: HBoxContainer
var _production_area: MarginContainer
var _bid_round_label: Label
var _bid_input: LineEdit
var _bid_by_country: Dictionary = {}
var _last_planning_round := 0
var _confirm_planning_button: Button
var _orders_highlight_phase := 0.0
var _orders_highlight_was_active := false
var _orders_highlight_redraw_accum := 0.0
var _switch_country_bar: HBoxContainer
var _turn_order_slots: Array[PanelContainer] = []

var _edit_button: Button
var _edit_panel: PanelContainer
var _edit_tile_label: Label
var _edit_link_button: Button
var _edit_snap_button: Button
var _edit_box_button: Button
var _edit_undo_button: Button
var _edit_save_button: Button
var _edit_status_label: Label
var _status_stage_cells: Array[PanelContainer] = []
var _status_stage_flags: Array[HBoxContainer] = []
var _status_stress_label: Label
var _battle_report_btn: Button
var _battle_report_panel: PanelContainer
var _battle_report_list: VBoxContainer
var _battle_report_tab_current: Button
var _battle_report_tab_history: Button
var _battle_report_tab := "current"
var _all_resources_sig := ""
var _battle_reports_sig := ""
var _round_orders_sig := ""
var _round_orders_btn: Button
var _round_orders_panel: PanelContainer
var _round_orders_title: Label
var _round_orders_list: VBoxContainer
var _round_orders_tab_all: Button
var _round_orders_tab_mine: Button
var _round_orders_filter := "all"
var _all_resources_panel: PanelContainer
var _all_resources_title: Label
var _all_resources_list: VBoxContainer
var _all_resources_toggle_btn: Button
var _all_resources_collapsed := false
var _show_expected_income := false
var _seen_surrender_votes: Dictionary = {}
var _split_dialog: PanelContainer
var _prod_draft_by_country: Dictionary = {}
var _morale_discard_draft: Dictionary = {}
var _edit_mode := false
var _edit_link_neighbors := true
var _edit_snap_enabled := true
var _edit_box_mode := false
var _battle_board: Control
var _country_picker_overlay: Control = null
var _country_picker_start_btn: Button = null
var _country_picker_error_label: Label = null
var _cached_ai_key: String = ""
var _sfx: Node
var _mute_button: Button
var _last_seen_phase := ""
var _last_ai_status := ""
var _ai_usage_button: Button
var _ai_usage_dialog: AcceptDialog
var _last_movement_log_len := -1
var _last_carrier_pending_len := -1
var _last_turn_order_filled := -1
var _last_medals_by_country: Dictionary = {}
var _last_status_by_country: Dictionary = {}
var _game_over_dialog: Control
var _reopen_report_button: Button
var _game_over_dismissed := false
var _last_shown_report_sig := ""
var _game_menu: MenuButton
var _pending_save_context: Dictionary = {}
var _pending_save_kind := ""
var _pending_save_name := ""
var _autosave_round := -1
var _save_toast_panel: PanelContainer
var _save_toast_tween: Tween


class TroopBadgeIcon extends Control:
	var country_id := ""
	var troop := ""

	func _draw() -> void:
		var style := UNIT_SYMBOLS.get_faction_style(country_id)
		var r := Rect2(Vector2.ZERO, size)
		draw_rect(r, style["body"], true)
		draw_rect(r, style["edge"], false, 1.2)
		UNIT_SYMBOLS.draw_troop_symbol(self, troop, r.grow(-3.0), style["ink"], 1.3)


class OrderRow extends PanelContainer:
	var order_index := -1
	var display_text := ""
	var reorder_handler: Callable
	var drag_enabled := true

	func _get_drag_data(_at_position: Vector2) -> Variant:
		if not drag_enabled:
			return null
		var preview := Label.new()
		preview.text = display_text
		preview.add_theme_font_size_override("font_size", 13)
		set_drag_preview(preview)
		return {"type": "planning_order", "index": order_index}

	func _can_drop_data(_at_position: Vector2, data: Variant) -> bool:
		return drag_enabled and data is Dictionary and data.get("type") == "planning_order" and int(data.get("index", -1)) != order_index

	func _drop_data(_at_position: Vector2, data: Variant) -> void:
		if reorder_handler.is_valid():
			reorder_handler.call(int(data["index"]), order_index)


func _ready() -> void:
	_map = get_parent() as Node2D
	if _map != null:
		_map.tile_hovered.connect(on_tile_hovered)
		_map.tile_selected.connect(on_tile_selected)
		_map.basemap_changed.connect(_on_basemap_changed)
		_map.country_selected.connect(_on_country_selected)
		_map.match_state_updated.connect(_on_match_state_updated)
		if _map.has_signal("combat_session_updated"):
			_map.combat_session_updated.connect(_on_combat_session_updated)
		if _map.has_signal("production_assignment_updated"):
			_map.production_assignment_updated.connect(_refresh_orders_list)
		if _map.has_signal("units_updated"):
			_map.units_updated.connect(func() -> void:
				_refresh_stockpile(_map.selected_country_id)
				_refresh_orders_list()
				_refresh_tile_info()
			)
		_map.match_error.connect(_on_match_error)
		_map.planning_orders_changed.connect(_on_planning_orders_changed)
		_map.conflict_tile_selected.connect(_on_conflict_tile_selected)
		_map.edit_state_changed.connect(_on_edit_state_changed)
		_map.unit_split_requested.connect(_show_split_unit_dialog)
		_map.refit_selection_changed.connect(func(_u: Array) -> void: _refresh_orders_list())
		_map.unit_selected.connect(_on_unit_selected_sfx)
		if _map.has_signal("save_exported"):
			_map.save_exported.connect(_on_save_exported)
		if _map.has_signal("pin_leave_choice_requested"):
			_map.pin_leave_choice_requested.connect(_show_pin_leave_dialog)
		if _map.has_signal("route_choice_requested"):
			_map.route_choice_requested.connect(_show_route_choice_dialog)

	var screen := VBoxContainer.new()
	screen.mouse_filter = Control.MOUSE_FILTER_IGNORE
	screen.theme = _make_theme()
	screen.add_theme_constant_override("separation", 0)
	add_child(screen)
	screen.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	_add_top_strip(screen)
	var body := HBoxContainer.new()
	body.mouse_filter = Control.MOUSE_FILTER_IGNORE
	body.size_flags_vertical = Control.SIZE_EXPAND_FILL
	screen.add_child(body)
	var left := VBoxContainer.new()
	left.mouse_filter = Control.MOUSE_FILTER_IGNORE
	left.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	left.add_theme_constant_override("separation", 0)
	body.add_child(left)
	_add_all_resources_panel(left)
	_production_area = MarginContainer.new()
	_production_area.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_production_area.add_theme_constant_override("margin_top", 12)
	_production_area.add_theme_constant_override("margin_right", 22)
	_production_area.add_theme_constant_override("margin_bottom", 22)
	_production_area.hide()
	body.add_child(_production_area)

	var margins := MarginContainer.new()
	margins.mouse_filter = Control.MOUSE_FILTER_IGNORE
	margins.size_flags_vertical = Control.SIZE_EXPAND_FILL
	margins.add_theme_constant_override("margin_top", 12)
	for side in ["left", "right", "bottom"]:
		margins.add_theme_constant_override("margin_" + side, 22)
	left.add_child(margins)

	var layout := VBoxContainer.new()
	layout.mouse_filter = Control.MOUSE_FILTER_IGNORE
	margins.add_child(layout)

	var spacer := Control.new()
	spacer.mouse_filter = Control.MOUSE_FILTER_IGNORE
	spacer.size_flags_vertical = Control.SIZE_EXPAND_FILL
	layout.add_child(spacer)

	var picked_row := HBoxContainer.new()
	picked_row.mouse_filter = Control.MOUSE_FILTER_IGNORE
	picked_row.alignment = BoxContainer.ALIGNMENT_END
	layout.add_child(picked_row)

	_add_orders_panel(picked_row)

	var picked_spacer := Control.new()
	picked_spacer.mouse_filter = Control.MOUSE_FILTER_IGNORE
	picked_spacer.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	picked_row.add_child(picked_spacer)
	_add_edit_panel(picked_row)

	var bottom_row := HBoxContainer.new()
	bottom_row.mouse_filter = Control.MOUSE_FILTER_IGNORE
	bottom_row.alignment = BoxContainer.ALIGNMENT_END
	layout.add_child(bottom_row)
	_add_tile_info(bottom_row)

	var bottom_spacer := Control.new()
	bottom_spacer.mouse_filter = Control.MOUSE_FILTER_IGNORE
	bottom_spacer.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	bottom_row.add_child(bottom_spacer)

	_add_controls(bottom_row)
	_refresh_tile_info()
	_battle_board = BATTLE_BOARD.new()
	_sfx = SOUND_MANAGER.new()
	add_child(_sfx)
	if _battle_board.has_method("set_sound_manager"):
		_battle_board.set_sound_manager(_sfx)
	_battle_board.closed.connect(func() -> void:
		if _map != null and _map.has_method("set_battle_overlay_active"):
			_map.set_battle_overlay_active(false)
	)
	_battle_board.conflict_confirmation_changed.connect(func(tile_id: String, fully_confirmed: bool) -> void:
		if _map != null and _map.has_method("set_conflict_tile_confirmed"):
			_map.set_conflict_tile_confirmed(tile_id, fully_confirmed)
	)
	_battle_board.resources_deducted.connect(func(country_id: String, deltas: Dictionary) -> void:
		if _map != null and _map.has_method("deduct_country_resources"):
			_map.deduct_country_resources(country_id, deltas)
	)
	_battle_board.infrastructure_destroyed.connect(func(tile_id: String) -> void:
		if _map != null and _map.has_method("destroy_tile_infrastructure"):
			_map.destroy_tile_infrastructure(tile_id)
	)
	_battle_board.pending_deployment_destroyed.connect(func(country_id: String, tile_id: String, troop: String) -> void:
		if _map != null and _map.has_method("destroy_pending_deployment"):
			_map.destroy_pending_deployment(country_id, tile_id, troop)
	)
	_battle_board.battle_resolved.connect(func(tile_id: String, surviving_units: Array) -> void:
		if _map != null and _map.has_method("resolve_tile_battle"):
			_map.resolve_tile_battle(tile_id, surviving_units)
	)
	_battle_board.battle_report_logged.connect(func(report: Dictionary) -> void:
		if _map != null and _map.has_method("append_battle_report"):
			_map.append_battle_report(report)
	)
	_battle_board.server_combat_action.connect(func(action: String, payload: Dictionary) -> void:
		if _map == null:
			return
		match action:
			"set_stance":
				_map.combat_set_stance(str(payload["country_id"]), str(payload["tile_id"]), payload["updates"])
			"confirm":
				_map.combat_confirm(str(payload["country_id"]), str(payload["tile_id"]), bool(payload["confirmed"]))
			"roll_or_advance":
				_map.combat_roll_or_advance(str(payload["tile_id"]), str(payload.get("country_id", "")))
			"assign_hit":
				_map.combat_assign_hit(str(payload["country_id"]), str(payload["tile_id"]), str(payload["color"]), str(payload["troop"]), str(payload["stance"]), str(payload.get("actor_country_id", "")), str(payload.get("unit_id", "")))
			"decline_escort":
				_map.combat_decline_escort(str(payload["country_id"]), str(payload["tile_id"]))
			"assign_bombing_die":
				_map.combat_assign_bombing_die(str(payload["country_id"]), str(payload["tile_id"]), str(payload["target_kind"]), str(payload["target_key"]), str(payload["color"]), str(payload.get("die_id", "")))
			"repair":
				_map.combat_repair_unit(str(payload["country_id"]), str(payload["tile_id"]), str(payload["troop"]), str(payload["stance"]), str(payload["resource"]))
			"retreat_sub":
				_map.combat_retreat_sub(str(payload["country_id"]), str(payload["tile_id"]), str(payload["dest_tile_id"]))
			"finalize":
				_map.combat_finalize(str(payload["tile_id"]), str(payload.get("country_id", "")))
	)
	add_child(_battle_board)
	_build_battle_report_panel(screen.theme)
	_build_round_orders_panel(screen.theme)
	_build_game_over_banner(screen.theme)
	if _map != null:
		_battle_board.multiplayer_mode = true
		_battle_board.solo_hotseat = _map.is_solo_mode and not _map.solo_ai
	var tree := get_tree()
	var is_mp: bool = (_map != null and bool(_map.is_multiplayer_match))
	var is_solo_save: bool = (_map != null and bool(_map.is_loading_solo_save)) or (tree != null and tree.has_meta("solo_save_data"))
	if is_mp:
		if _map != null and not str(_map.selected_country_id).is_empty():
			_on_country_selected(str(_map.selected_country_id))
			_on_match_state_updated({"round_number": _map.current_round, "phase": _map.current_phase})
	elif not is_solo_save:
		_show_country_picker(screen.theme)


func _show_country_picker(picker_theme: Theme) -> void:
	_close_country_picker()
	var overlay := ColorRect.new()
	overlay.name = "CountryPicker"
	overlay.color = Color("091725a8")
	overlay.theme = picker_theme
	add_child(overlay)
	overlay.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	_country_picker_overlay = overlay

	var center := CenterContainer.new()
	overlay.add_child(center)
	center.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)

	var panel := PanelContainer.new()
	panel.custom_minimum_size = Vector2(460.0, 0.0)
	panel.add_theme_stylebox_override("panel", _box(PANEL_BACKGROUND, PANEL_BORDER, 24.0, 20.0))
	center.add_child(panel)

	var layout := VBoxContainer.new()
	layout.add_theme_constant_override("separation", 14)
	panel.add_child(layout)

	var sc_id: String = str(_map.get_selected_scenario_id()) if _map != null and _map.has_method("get_selected_scenario_id") else "eastern_front"
	var supports_ai: bool = (sc_id == "eastern_front")
	var choices: Array = [["德国", "GER", "G1"], ["苏联", "SOV", "R1"]]
	if sc_id == "global_war":
		choices = [["德国", "GER", "G1"], ["意大利", "ITA", "T1"], ["日本", "JPN", "J1"], ["苏联", "SOV", "R1"], ["英国", "UK", "B1"], ["美国", "USA", "U1"], ["中国", "CHN", "C1"]]
	elif sc_id == "war_in_europe":
		choices = [["德国", "GER", "G1"], ["意大利", "ITA", "T1"], ["苏联", "SOV", "R1"], ["英国", "UK", "B1"], ["美国", "USA", "U1"]]
	elif sc_id == "war_in_the_pacific":
		choices = [["日本", "JPN", "J1"], ["中国", "CHN", "C1"], ["英国", "UK", "B18"], ["美国", "USA", "U3"]]

	var title := _label("对局设置" if supports_ai else "选择初始国家", 23, TITLE_COLOR)
	title.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	layout.add_child(title)

	var step1_lbl := _label("1. 选择国家" if supports_ai else "点选要操控的国家：", 13, MUTED_COLOR)
	layout.add_child(step1_lbl)

	var grid_center := CenterContainer.new()
	layout.add_child(grid_center)
	var options := GridContainer.new()
	options.columns = mini(4, choices.size())
	options.add_theme_constant_override("h_separation", 12)
	options.add_theme_constant_override("v_separation", 12)
	grid_center.add_child(options)

	var solo_srv: Dictionary = USER_PREFS.get_solo_server()
	var saved_key: String = _cached_ai_key if not _cached_ai_key.is_empty() else USER_PREFS.get_ai_key()
	var default_mode := "manual"
	if supports_ai:
		var has_remote_or_key := (not str(solo_srv.get("host", "")).strip_edges().is_empty()) or (not saved_key.is_empty())
		default_mode = "online_ai" if has_remote_or_key else "rl"

	var state := {
		"country_id": str(choices[0][1]),
		"country_name": str(choices[0][0]),
		"tile_id": str(choices[0][2]),
		"mode": default_mode,
	}

	var country_cards: Dictionary = {}
	var mode_buttons: Dictionary = {}
	var ui_refs: Dictionary = {}
	var key_input: LineEdit = null
	var remember_check: CheckBox = null

	var make_mode_style := func(selected: bool) -> StyleBoxFlat:
		var s := StyleBoxFlat.new()
		s.bg_color = Color("1b3b54") if selected else Color("0e1e2e")
		s.border_color = Color("ffd43b") if selected else Color("415d70")
		s.set_border_width_all(2 if selected else 1)
		s.set_corner_radius_all(6)
		s.content_margin_left = 12.0
		s.content_margin_right = 12.0
		s.content_margin_top = 8.0
		s.content_margin_bottom = 8.0
		return s

	var refresh_picker_ui := func() -> void:
		for cid_k in country_cards.keys():
			var card: Dictionary = country_cards[cid_k]
			var is_sel: bool = str(cid_k) == str(state["country_id"])
			var btn: Button = card["button"]
			var badge: Control = card["badge"]
			btn.add_theme_stylebox_override("normal", card["sb_selected"] if is_sel else card["sb_normal"])
			btn.add_theme_stylebox_override("focus", card["sb_selected"] if is_sel else card["sb_hover"])
			badge.visible = is_sel
		for mkey in mode_buttons.keys():
			var mbtn: Button = mode_buttons[mkey]
			var is_msel: bool = str(mkey) == str(state["mode"])
			var st_box: StyleBoxFlat = make_mode_style.call(is_msel)
			mbtn.add_theme_stylebox_override("normal", st_box)
			mbtn.add_theme_stylebox_override("hover", st_box)
			mbtn.add_theme_stylebox_override("pressed", st_box)
			mbtn.add_theme_stylebox_override("focus", st_box)
			mbtn.add_theme_color_override("font_color", Color("fff3bf") if is_msel else TEXT_COLOR)
		var ks_v: Variant = ui_refs.get("key_section", null)
		if ks_v is Control:
			(ks_v as Control).visible = (str(state["mode"]) in ["online_ai", "gemini_ai"])
		var mh_v: Variant = ui_refs.get("mode_hint_lbl", null)
		if mh_v is Label:
			var mh_lbl: Label = mh_v as Label
			var cname: String = str(state["country_name"])
			if not supports_ai:
				mh_lbl.text = "已选 %s · 单人手动/热座模式，点击「开始游戏」进入战场" % cname
			else:
				var opp: String = "苏联" if str(state["country_id"]) == "GER" else "德国"
				match str(state["mode"]):
					"rl":
						mh_lbl.text = "你指挥 %s，对手 %s 由强化学习 AI 托管（V3.3，支持竞价推演、移动搜索和战斗分伤）" % [cname, opp]
					"online_ai":
						mh_lbl.text = "你指挥 %s，对手 %s 由 DeepSeek 在线 AI 托管（规划/生产各1次，每处交战另计1次）" % [cname, opp]
					"gemini_ai":
						mh_lbl.text = "你指挥 %s，对手 %s 由 Gemini CLI 在线 AI 托管（受服务端限流保护，超限自动降级离线 AI）" % [cname, opp]
					_:
						mh_lbl.text = "双人手动模式：开局视角定位 %s，可自由切换操控双方" % cname

	for ch in choices:
		var cid: String = str(ch[1])
		var cname: String = str(ch[0])
		var tid: String = str(ch[2])
		var card := _add_country_button(options, cname, cid, tid, func() -> void:
			state["country_id"] = cid
			state["country_name"] = cname
			state["tile_id"] = tid
			if _country_picker_error_label != null:
				_country_picker_error_label.visible = false
			refresh_picker_ui.call()
		)
		country_cards[cid] = card

	if supports_ai:
		var step2_lbl := _label("2. 选择对手模式", 13, MUTED_COLOR)
		layout.add_child(step2_lbl)

		var mode_row := HBoxContainer.new()
		mode_row.add_theme_constant_override("separation", 10)
		layout.add_child(mode_row)
		for mdef in [
			["rl", "强化学习 AI", "东线 V3.3，支持竞价推演、移动搜索和战斗分伤，免费本地运行"],
			["online_ai", "DeepSeek AI", "DeepSeek 大模型托管对手（需配置服务端或填写访问密钥）"],
			["gemini_ai", "Gemini AI", "Gemini CLI 托管对手（服务端需启用 [gemini_cli] 并登录）"],
			["manual", "双人手动", "本地热座模式，不启用 AI，手动操控双方"],
		]:
			var mkey: String = str(mdef[0])
			var mbtn := Button.new()
			mbtn.text = str(mdef[1])
			mbtn.tooltip_text = str(mdef[2])
			mbtn.size_flags_horizontal = Control.SIZE_EXPAND_FILL
			mbtn.custom_minimum_size = Vector2(96.0, 40.0)
			mbtn.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
			mbtn.add_theme_font_size_override("font_size", 14)
			mbtn.pressed.connect(func() -> void:
				state["mode"] = mkey
				if _country_picker_error_label != null:
					_country_picker_error_label.visible = false
				refresh_picker_ui.call()
			)
			mode_row.add_child(mbtn)
			mode_buttons[mkey] = mbtn

		var key_section := VBoxContainer.new()
		key_section.add_theme_constant_override("separation", 6)
		layout.add_child(key_section)
		ui_refs["key_section"] = key_section
		var key_row := HBoxContainer.new()
		key_row.add_theme_constant_override("separation", 8)
		key_section.add_child(key_row)
		key_input = LineEdit.new()
		key_input.placeholder_text = "AI 访问密钥（WR-XXXX-XXXX-XXXX，本机未启用可留空）"
		key_input.text = saved_key
		key_input.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		key_row.add_child(key_input)
		remember_check = CheckBox.new()
		remember_check.text = "记住密钥"
		remember_check.button_pressed = USER_PREFS.is_remember_ai_key()
		remember_check.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
		key_row.add_child(remember_check)

	var mode_hint_lbl := _label("", 12, MUTED_COLOR)
	mode_hint_lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	mode_hint_lbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	layout.add_child(mode_hint_lbl)
	ui_refs["mode_hint_lbl"] = mode_hint_lbl

	_country_picker_error_label = _label("", 12, Color("ff8787"))
	_country_picker_error_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_country_picker_error_label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_country_picker_error_label.visible = false
	layout.add_child(_country_picker_error_label)

	var action_row := HBoxContainer.new()
	action_row.add_theme_constant_override("separation", 10)
	layout.add_child(action_row)

	var back_btn := Button.new()
	back_btn.text = "返回主菜单"
	back_btn.custom_minimum_size = Vector2(112.0, 44.0)
	back_btn.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	back_btn.add_theme_font_size_override("font_size", 14)
	back_btn.pressed.connect(func() -> void:
		_close_country_picker()
		_on_return_to_main_menu()
	)
	action_row.add_child(back_btn)

	var start_btn := Button.new()
	start_btn.text = "开始游戏"
	start_btn.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	start_btn.custom_minimum_size = Vector2(180.0, 44.0)
	start_btn.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	start_btn.add_theme_font_size_override("font_size", 16)
	var sb_start := StyleBoxFlat.new()
	sb_start.bg_color = Color("1f563d")
	sb_start.border_color = Color("40916c")
	sb_start.set_border_width_all(2)
	sb_start.set_corner_radius_all(6)
	var sb_start_hover: StyleBoxFlat = sb_start.duplicate() as StyleBoxFlat
	sb_start_hover.bg_color = Color("286b4c")
	sb_start_hover.border_color = Color("69db7c")
	start_btn.add_theme_stylebox_override("normal", sb_start)
	start_btn.add_theme_stylebox_override("hover", sb_start_hover)
	start_btn.add_theme_stylebox_override("pressed", sb_start)
	start_btn.add_theme_stylebox_override("focus", sb_start_hover)
	start_btn.add_theme_color_override("font_color", Color("f4fbf7"))
	_country_picker_start_btn = start_btn
	action_row.add_child(start_btn)

	var do_start := func() -> void:
		if _map == null:
			return
		var cid: String = str(state["country_id"])
		var focus_tid: String = str(state["tile_id"])
		var mode: String = str(state["mode"])
		if _country_picker_error_label != null:
			_country_picker_error_label.visible = false
		if mode in ["online_ai", "gemini_ai"]:
			var entered_key: String = key_input.text.strip_edges() if key_input != null else ""
			var remember: bool = remember_check.button_pressed if remember_check != null else true
			_cached_ai_key = entered_key
			USER_PREFS.set_ai_key(entered_key, remember)
			start_btn.disabled = true
			start_btn.text = "正在连接并校验…"
			var req_prov: String = "gemini_cli" if mode == "gemini_ai" else "deepseek"
			if not _map.select_country(cid, focus_tid, true, true, entered_key, req_prov):
				start_btn.disabled = false
				start_btn.text = "开始游戏"
		elif mode == "rl":
			start_btn.disabled = true
			start_btn.text = "正在启动对局…"
			if not _map.select_country(cid, focus_tid, true, false, "", "rl"):
				start_btn.disabled = false
				start_btn.text = "开始游戏"
		else:
			start_btn.disabled = true
			start_btn.text = "正在启动对局…"
			if not _map.select_country(cid, focus_tid, false, false, "", ""):
				start_btn.disabled = false
				start_btn.text = "开始游戏"

	start_btn.pressed.connect(do_start)
	if key_input != null:
		key_input.text_submitted.connect(func(_t: String) -> void: do_start.call())

	refresh_picker_ui.call()
	start_btn.grab_focus()


func _close_country_picker() -> void:
	if _country_picker_overlay != null and is_instance_valid(_country_picker_overlay):
		_country_picker_overlay.hide()
		_country_picker_overlay.queue_free()
	_country_picker_overlay = null
	_country_picker_start_btn = null
	_country_picker_error_label = null


func _add_country_button(
		parent: Container, title: String, country_id: String, _tile_id: String, on_selected: Callable
) -> Dictionary:
	var allied: bool = country_id in ["UK", "USA", "SOV", "CHN"]
	var accent: Color = Color("74c0fc") if allied else Color("ff8787")
	var button := Button.new()
	button.name = country_id
	button.tooltip_text = "点击选择 %s" % title
	button.accessibility_name = title
	button.clip_contents = true
	button.custom_minimum_size = Vector2(176.0, 118.0)
	button.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	var sb_normal := StyleBoxFlat.new()
	sb_normal.bg_color = Color("0e1e2e")
	sb_normal.border_color = Color("4a6b7f")
	sb_normal.set_border_width_all(2)
	sb_normal.set_corner_radius_all(6)
	sb_normal.set_content_margin_all(0)
	var sb_hover: StyleBoxFlat = sb_normal.duplicate() as StyleBoxFlat
	sb_hover.border_color = Color("a9c7d9")
	var sb_selected: StyleBoxFlat = sb_normal.duplicate() as StyleBoxFlat
	sb_selected.border_color = Color("ffd43b")
	sb_selected.set_border_width_all(3)
	button.add_theme_stylebox_override("normal", sb_normal)
	button.add_theme_stylebox_override("hover", sb_hover)
	button.add_theme_stylebox_override("pressed", sb_selected)
	button.add_theme_stylebox_override("focus", sb_hover)
	button.pressed.connect(on_selected)
	button.mouse_entered.connect(func() -> void:
		button.pivot_offset = button.size * 0.5
		create_tween().tween_property(button, "scale", Vector2.ONE * 1.04, 0.10)
	)
	button.mouse_exited.connect(func() -> void:
		create_tween().tween_property(button, "scale", Vector2.ONE, 0.10)
	)
	parent.add_child(button)

	if COUNTRY_FLAG_TEXTURES.has(country_id):
		var flag := TextureRect.new()
		flag.texture = COUNTRY_FLAG_TEXTURES[country_id] as Texture2D
		flag.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
		flag.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_COVERED
		flag.texture_filter = CanvasItem.TEXTURE_FILTER_LINEAR_WITH_MIPMAPS
		flag.mouse_filter = Control.MOUSE_FILTER_IGNORE
		button.add_child(flag)
		flag.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
		flag.offset_left = 2.0
		flag.offset_top = 2.0
		flag.offset_right = -2.0
		flag.offset_bottom = -2.0

	var badge := PanelContainer.new()
	badge.mouse_filter = Control.MOUSE_FILTER_IGNORE
	badge.visible = false
	var badge_sb := StyleBoxFlat.new()
	badge_sb.bg_color = Color("d9a326f0")
	badge_sb.set_corner_radius_all(4)
	badge_sb.content_margin_left = 6.0
	badge_sb.content_margin_right = 6.0
	badge_sb.content_margin_top = 2.0
	badge_sb.content_margin_bottom = 2.0
	badge.add_theme_stylebox_override("panel", badge_sb)
	var badge_lbl := _label("✓ 已选", 11, Color("111820"))
	badge_lbl.mouse_filter = Control.MOUSE_FILTER_IGNORE
	badge.add_child(badge_lbl)
	button.add_child(badge)
	badge.set_anchors_preset(Control.PRESET_TOP_RIGHT)
	badge.grow_horizontal = Control.GROW_DIRECTION_BEGIN
	badge.offset_left = -56.0
	badge.offset_right = -6.0
	badge.offset_top = 6.0
	badge.offset_bottom = 26.0

	var bar := ColorRect.new()
	bar.color = Color("081420d2")
	bar.mouse_filter = Control.MOUSE_FILTER_IGNORE
	button.add_child(bar)
	bar.set_anchors_and_offsets_preset(Control.PRESET_BOTTOM_WIDE)
	bar.offset_left = 2.0
	bar.offset_right = -2.0
	bar.offset_top = -32.0
	bar.offset_bottom = -2.0
	var caption := _label(title, 17, TEXT_COLOR)
	caption.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	caption.vertical_alignment = VERTICAL_ALIGNMENT_CENTER
	caption.mouse_filter = Control.MOUSE_FILTER_IGNORE
	bar.add_child(caption)
	caption.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	var tag := PanelContainer.new()
	tag.mouse_filter = Control.MOUSE_FILTER_IGNORE
	tag.add_theme_stylebox_override("panel", _box(Color("081420d2"), accent, 6.0, 1.0))
	var tag_lbl := _label("同盟国" if allied else "轴心国", 11, accent)
	tag_lbl.mouse_filter = Control.MOUSE_FILTER_IGNORE
	tag.add_child(tag_lbl)
	button.add_child(tag)
	tag.position = Vector2(7.0, 7.0)
	return {
		"button": button,
		"badge": badge,
		"sb_normal": sb_normal,
		"sb_hover": sb_hover,
		"sb_selected": sb_selected,
	}


func _make_country_flag(country_id: String, flag_size: Vector2) -> Control:
	if COUNTRY_FLAG_TEXTURES.has(country_id):
		var tex_rect := TextureRect.new()
		tex_rect.texture = COUNTRY_FLAG_TEXTURES[country_id]
		tex_rect.custom_minimum_size = flag_size
		tex_rect.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
		tex_rect.stretch_mode = TextureRect.STRETCH_SCALE
		tex_rect.texture_filter = CanvasItem.TEXTURE_FILTER_LINEAR_WITH_MIPMAPS
		tex_rect.mouse_filter = Control.MOUSE_FILTER_IGNORE
		return tex_rect

	var flag := ColorRect.new()
	flag.custom_minimum_size = flag_size
	flag.mouse_filter = Control.MOUSE_FILTER_IGNORE
	flag.color = Color("495057")
	return flag


func _on_country_selected(country_id: String) -> void:
	if _map == null or int(_map.match_version) > 0:
		var existing_picker := get_node_or_null("CountryPicker")
		if existing_picker != null:
			existing_picker.hide()
			existing_picker.queue_free()
	for child in _player_flag_slot.get_children():
		_player_flag_slot.remove_child(child)
		child.queue_free()
	var flag := _make_country_flag(country_id, Vector2(54.0, 30.0))
	flag.name = "PlayerFlag"
	_player_flag_slot.add_child(flag)
	var frame := Panel.new()
	frame.mouse_filter = Control.MOUSE_FILTER_IGNORE
	var frame_style := StyleBoxFlat.new()
	frame_style.draw_center = false
	frame_style.border_color = Color("c9d5d9")
	frame_style.set_border_width_all(1)
	frame.add_theme_stylebox_override("panel", frame_style)
	flag.add_child(frame)
	frame.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	_refresh_stockpile(country_id)
	_refresh_all_country_resources()
	_refresh_status_bar(country_id)
	_refresh_turn_order_slots()
	if _player_resources_box != null:
		_player_resources_box.show()
	_player_stockpile.show()
	if _player_income_row != null:
		_player_income_row.show()
	if _bid_input != null:
		_bid_input.text = str(_bid_by_country.get(country_id, "0"))
	_refresh_orders_list()
	_refresh_round_orders()
	if _battle_board != null and _battle_board.has_method("set_my_country"):
		_battle_board.set_my_country(country_id)
	if _switch_country_bar != null and _map != null:
		_refresh_switch_country_bar(country_id)
	if _edit_button != null and _map != null:
		_edit_button.visible = not _map.is_multiplayer_match
	_refresh_save_menu_state()
	if _turn_order_title != null and _map != null and _map.current_phase == "":
		_turn_order_title.text = "第 1 轮 · 经济结算中..."


func _refresh_switch_country_bar(active_country_id: String) -> void:
	if _switch_country_bar == null or _map == null:
		return
	for ch in _switch_country_bar.get_children():
		_switch_country_bar.remove_child(ch)
		ch.queue_free()

	var available: Array[String] = []
	if _map.solo_ai:
		_switch_country_bar.hide()
		return
	if bool(_map.is_multiplayer_match):
		for owned_v in _map.owned_country_ids:
			available.append(str(owned_v))
		if available.size() <= 1:
			_switch_country_bar.hide()
			return
	elif bool(_map.is_solo_mode):
		var sc_id_sw: String = str(_map.get_selected_scenario_id()) if _map.has_method("get_selected_scenario_id") else "eastern_front"
		if sc_id_sw == "global_war":
			available = ["GER", "ITA", "JPN", "SOV", "UK", "USA", "CHN"]
		elif sc_id_sw == "war_in_europe":
			available = ["GER", "ITA", "SOV", "UK", "USA"]
		elif sc_id_sw == "war_in_the_pacific":
			available = ["JPN", "CHN", "UK", "USA"]
		else:
			available = ["GER", "SOV"]
	else:
		_switch_country_bar.hide()
		return

	_switch_country_bar.show()
	for cid in available:
		var is_cur: bool = (cid == active_country_id)
		var btn := Button.new()
		btn.text = ""
		btn.clip_contents = true
		btn.custom_minimum_size = Vector2(34.0, 22.0)
		btn.size_flags_vertical = Control.SIZE_SHRINK_CENTER
		btn.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
		btn.tooltip_text = "切换至 %s" % str(UNIT_SYMBOLS.COUNTRY_NAMES.get(cid, cid))

		var sb := StyleBoxFlat.new()
		sb.bg_color = Color("0e1e2e")
		sb.border_color = Color("ffd43b") if is_cur else Color("4a6b7f")
		sb.set_border_width_all(2 if is_cur else 1)
		sb.set_corner_radius_all(3)
		sb.set_content_margin_all(0)
		btn.add_theme_stylebox_override("normal", sb)
		var hover_sb: StyleBoxFlat = sb.duplicate() as StyleBoxFlat
		hover_sb.border_color = Color("ffd43b")
		btn.add_theme_stylebox_override("hover", hover_sb)
		btn.add_theme_stylebox_override("pressed", hover_sb)

		var flag := _make_country_flag(cid, Vector2(30.0, 18.0))
		flag.mouse_filter = Control.MOUSE_FILTER_IGNORE
		flag.modulate = Color.WHITE if is_cur else Color(0.76, 0.78, 0.82, 0.82)
		btn.add_child(flag)
		flag.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
		var inset_px: float = 2.0 if is_cur else 1.0
		flag.offset_left = inset_px
		flag.offset_top = inset_px
		flag.offset_right = -inset_px
		flag.offset_bottom = -inset_px

		var target_cid: String = cid
		btn.pressed.connect(func() -> void:
			if _map != null and target_cid != str(_map.selected_country_id):
				_map.switch_solo_country(target_cid)
		)
		_switch_country_bar.add_child(btn)


func _on_combat_session_updated(tile_id: String, session: Dictionary) -> void:
	if _battle_board != null and _battle_board.has_method("sync_single_server_session"):
		_battle_board.sync_single_server_session(tile_id, session)
	elif _battle_board != null and _battle_board.has_method("sync_server_sessions") and _map != null:
		_battle_board.sync_server_sessions(_map.combat_sessions)


func _update_ai_usage(state: Dictionary, status: String) -> void:
	if _ai_usage_button == null:
		return
	var usage: Dictionary = state.get("deepseek_usage", {})
	_ai_usage_button.visible = not usage.is_empty()
	if usage.is_empty():
		return
	var provider: String = str(state.get("ai_provider", "deepseek"))
	var is_gemini: bool = (provider == "gemini_cli")
	var prov_name: String = "Gemini" if is_gemini else "DeepSeek"
	var limit: Variant = usage.get("budget_yuan")
	var budget := "未设置" if limit == null else "¥%.2f" % float(limit)
	var cost := "¥%.5f" % float(usage.get("cost_yuan", 0))
	var max_reqs: Variant = usage.get("max_requests")
	var reasons := {
		"missing_key": "请检查 server/deepseek.ini 中的 api_key", "local_only": "仅支持本机单人连接",
		"disabled": "服务端未启用 %s 引擎（请在 server/deepseek.ini 启用）" % prov_name,
		"authentication": "密钥或登录态验证失败", "balance": "账户余额不足", "rate_limit": "触发限流保护（RPM/日上限）",
		"balance_query": "未能获取人民币余额",
		"timeout": "请求超时", "network": "网络连接失败", "provider": "服务异常",
		"output_limit": "模型输出达到上限，已切换离线策略",
		"invalid_reply": "回复未通过校验", "stale": "局面已变化", "restored": "跳过读档前已请求的决策",
		"unavailable": "暂时不可用", "budget": "本局剩余预算/次数已达上限", "bad_config": "请检查 server/deepseek.ini 配置",
	}
	var mode := "待命" if status == "ready" else "决策中" if status == "thinking" else "已采用"
	if reasons.has(status):
		mode = "离线"
	var unknown := int(usage.get("unknown", 0))
	var synced := bool(usage.get("balance_synced", false))
	var balance := "尚未查询" if usage.get("balance_yuan") == null else "¥%.5f" % float(usage.get("balance_yuan", 0))
	var ai_cid: String = str(state.get("ai_country_id", "GER" if str(state.get("selected_country_id", "GER")) == "SOV" else "SOV"))
	var ai_name: String = str(UNIT_SYMBOLS.COUNTRY_NAMES.get(ai_cid, ai_cid))
	if is_gemini:
		var req_cap_str := "/ %d次" % int(max_reqs) if max_reqs != null else "次"
		_ai_usage_button.text = "%s Gemini · %s  |  本局 %d%s" % [ai_name, mode, int(usage.get("requests", 0)), req_cap_str]
	else:
		_ai_usage_button.text = "%s AI · %s  |  本局 %s%s / %s" % [ai_name, mode, cost, "" if synced else "（待同步）", budget]
	var detail := "%s · %s · %s" % [ai_name, prov_name, mode]
	if reasons.has(status):
		detail += "（%s）" % reasons[status]
	if is_gemini:
		detail += "\n\n引擎：Gemini CLI（无头沙盒模式）"
		if max_reqs != null:
			detail += "\n单局次数上限：%d 次" % int(max_reqs)
	else:
		detail += "\n\nDeepSeek 账户余额 %s%s" % [balance, "" if synced else "（待同步）"]
		detail += "\n本局余额减少 %s    单局预算 %s" % [cost, budget]
	detail += "\n请求 %d 次    限流/预算拦截 %d 次    累计等待 %.2f 秒" % [int(usage.get("requests", 0)), int(usage.get("blocked", 0)), float(usage.get("ms", 0)) / 1000.0]
	detail += "\n\n输入 %d Token（缓存命中 %d，未命中 %d）" % [int(usage.get("hit", 0)) + int(usage.get("miss", 0)), int(usage.get("hit", 0)), int(usage.get("miss", 0))]
	detail += "\n输出 %d Token（含推理 %d）" % [int(usage.get("output", 0)), int(usage.get("reasoning", 0))]
	detail += "\n缺少 Token 统计的请求 %d 次" % unknown
	if not is_gemini:
		detail += "\n\n余额为整个账户共享，其他密钥的消费也会影响差值。"
		detail += "\n达到预算后停止新请求，最后一次扣费可能超出预算。"
	_ai_usage_dialog.dialog_text = detail
	if status != _last_ai_status and reasons.has(status):
		_show_save_toast("%s · %s，已使用离线 AI" % [prov_name, reasons[status]], true)


func _on_match_state_updated(state: Dictionary) -> void:
	_close_country_picker()
	var ai_status := str(state.get("deepseek_status", ""))
	var ai_provider := str(state.get("ai_provider", "deepseek"))
	var prov_name: String = "Gemini" if ai_provider == "gemini_cli" else "DeepSeek"
	var ai_cid: String = str(state.get("ai_country_id", "GER" if str(state.get("selected_country_id", "GER")) == "SOV" else "SOV"))
	var ai_name: String = str(UNIT_SYMBOLS.COUNTRY_NAMES.get(ai_cid, ai_cid))
	var rl_versions := {"rl_v31": "强化学习 V3.1", "rl_v32": "强化学习 V3.2", "rl_v33": "强化学习 V3.3"}
	if rl_versions.has(ai_provider):
		ai_status = str(state.get("rl_status", "ready"))
		prov_name = str(rl_versions[ai_provider])
	_update_ai_usage(state, ai_status)
	if ai_status != _last_ai_status:
		_last_ai_status = ai_status
		if ai_status == "applied":
			_show_save_toast("%s已采用 %s 方案" % [ai_name, prov_name], false)
		elif rl_versions.has(ai_provider) and ai_status == "fallback":
			_show_save_toast("%s 模型不可用，本局已切换到内置决策树兜底" % prov_name, true)
	var new_phase := str(state.get("phase", ""))
	var new_round := int(state.get("round_number", 1))
	var drafts: Dictionary = state.get("local_drafts", {})
	if new_phase == "PLANNING" and (_last_planning_round != new_round or _last_seen_phase != "PLANNING"):
		_last_planning_round = new_round
		_bid_by_country.clear()
		if drafts.get("bids") is Dictionary:
			_bid_by_country.merge(drafts["bids"], true)
		for cid in state.get("planning_bids", {}):
			_bid_by_country[cid] = str(int(state["planning_bids"][cid]))
		if _bid_input != null and _map != null:
			_bid_input.text = str(int(_bid_by_country.get(_map.selected_country_id, 0)))
	if state.get("ownership_changed", false) and new_phase == "PLANNING":
		for cid in state.get("planning_bids", {}):
			_bid_by_country[cid] = str(int(state["planning_bids"][cid]))
		_bid_input.text = str(_bid_by_country.get(_map.selected_country_id, "0"))
	if new_phase == "PRODUCTION" and (_last_seen_phase.is_empty() or state.get("ownership_changed", false)):
		var production: Dictionary = {}
		if drafts.get("production") is Dictionary:
			production.merge(drafts["production"])
		for cid in state.get("production_orders", {}):
			if _map.phase_confirmations.has(cid) or not production.has(cid):
				production[cid] = state["production_orders"][cid]
		for cid in production:
			var saved: Variant = production[cid]
			if not saved is Dictionary or not saved.get("units") is Dictionary or not saved.get("relief_payment") is Dictionary:
				continue
			var draft := _get_prod_draft(str(cid))
			for field in ["units", "relief_payment"]:
				for key in draft[field]:
					draft[field][key] = int(saved[field].get(key, 0))
			draft["relief_count"] = int(saved.get("relief_count", 0))
	if not _last_seen_phase.is_empty() and new_phase != _last_seen_phase and _sfx != null:
		_sfx.play("phase_next")
	_last_seen_phase = new_phase
	if _autosave_round < 0:
		_autosave_round = new_round
	elif new_round > _autosave_round:
		_autosave_round = new_round
		if _map != null and _can_save_now() and str(_map.game_winner).is_empty():
			var auto_sc: String = str(state.get("scenario_id", ""))
			var auto_sc_zh: String = str(SAVE_MANAGER.SCENARIO_LABELS.get(auto_sc, auto_sc))
			_request_save("auto", "[自动] %s 第%d轮" % [auto_sc_zh, new_round])
	_emit_state_diff_sfx(state)
	if _map != null and not _map.selected_country_id.is_empty():
		_refresh_stockpile(_map.selected_country_id)
		_refresh_status_bar(_map.selected_country_id)
	_refresh_all_country_resources()
	_refresh_battle_reports()
	_refresh_round_orders()
	if _edit_button != null and _map != null:
		_edit_button.visible = not _map.is_multiplayer_match
	_refresh_save_menu_state()
	if _battle_board != null and _map != null:
		_battle_board.awaiting_ai_stances = ai_status == "thinking" and new_phase == "COMBAT"
		_battle_board.ai_country_name = ai_name
		_battle_board.ai_provider_name = prov_name
		if _battle_board.has_method("set_pending_deployments"):
			_battle_board.set_pending_deployments(_map.pending_deployments, false)
		if _battle_board.visible and _map.has_method("get_all_country_stockpiles"):
			_battle_board.set_stockpiles(_map.get_all_country_stockpiles(), false)
		if _battle_board.has_method("sync_server_sessions"):
			_battle_board.sync_server_sessions(_map.combat_sessions)
	_refresh_game_over_banner()
	if _turn_order_title != null:
		var round_number := int(state.get("round_number", 1))
		var phase_key := str(state.get("phase", ""))
		var phase_label := str(PHASE_LABELS.get(phase_key, phase_key))
		if _map != null and not _map.game_winner.is_empty():
			var win_zh := "轴心国胜利" if _map.game_winner == "axis" else ("同盟国胜利" if _map.game_winner == "allies" else "平局")
			_turn_order_title.text = "对局结束 · %s" % win_zh
		elif ai_status == "thinking":
			_turn_order_title.text = "第 %d 轮 · %s正在通过 %s 决策…" % [round_number, ai_name, prov_name]
		elif _map != null and not _map.pending_turn_order_country.is_empty():
			var country_id: String = _map.pending_turn_order_country
			var country_name := str(UNIT_SYMBOLS.COUNTRY_NAMES.get(country_id, country_id))
			var bid := int(_map.planning_bids.get(country_id, 0))
			_turn_order_title.text = "请 %s 点击上方空位选择顺位 (出价 %d 油)" % [country_name, bid]
		elif phase_key == "MOVEMENT" and _map != null and not _map.active_movement_country.is_empty():
			var mv_cid: String = _map.active_movement_country
			var mv_name := str(UNIT_SYMBOLS.COUNTRY_NAMES.get(mv_cid, mv_cid))
			_turn_order_title.text = "第 %d 轮 · 移动（当前：%s）" % [round_number, mv_name]
		else:
			_turn_order_title.text = "第 %d 轮 · %s" % [round_number, phase_label] if phase_label != "" else "TURN ORDER"
	_refresh_turn_order_slots()
	if str(state.get("phase", "")) != "PRODUCTION" and not _prod_draft_by_country.is_empty():
		_prod_draft_by_country.clear()
	if _orders_panel != null:
		var phase_str := str(state.get("phase", ""))
		_set_production_layout(phase_str == "PRODUCTION" and _map.game_winner.is_empty())
		_orders_panel.visible = _map.game_winner.is_empty() and phase_str in ["PLANNING", "MOVEMENT", "CARRIER_AIRCRAFT", "COMBAT", "REFIT_DEPLOY", "MORALE", "PRODUCTION"]
		if _bid_round_label != null:
			_bid_round_label.text = "战略出价：轮次 #%d |" % int(state.get("round_number", 1))
		_refresh_orders_list()
	if not _map.game_winner.is_empty():
		for key in ["SurrenderVote", "NeutralPicker", "TerritoryPicker", "RaidPicker", "BreakPactConfirm", "RejoinPicker"]:
			_close_choice(key)
		if _battle_board.visible:
			_battle_board.close_board()
		if _game_over_dialog != null and _game_over_dialog.visible:
			_game_over_dialog.move_to_front()
		if _reopen_report_button != null and _reopen_report_button.visible:
			_reopen_report_button.move_to_front()
		return
	if _map.is_multiplayer_match:
		if state.get("choose_country_on_join", false) or has_node("RejoinPicker"):
			_show_rejoin_picker()
	_sync_territory_picker()
	_sync_surrender_vote()


func _surrender_side(cid: String) -> String:
	return "axis" if cid in ["GER", "ITA", "JPN"] else "allies"


func _sync_surrender_vote() -> void:
	var current := get_node_or_null("SurrenderVote")
	if current != null:
		var cid := str(current.get_meta("country"))
		var vote: Dictionary = _map.surrender_votes.get(_surrender_side(cid), {})
		if vote == current.get_meta("vote"):
			return
		_close_choice("SurrenderVote")
		if not vote.is_empty():
			_show_surrender_vote(cid)
			return
	for side in _seen_surrender_votes.keys():
		if not _map.surrender_votes.has(side):
			_seen_surrender_votes.erase(side)
			_show_save_toast("投降表决已取消，对局继续。", false)
	for cid in _map.owned_country_ids:
		var side := _surrender_side(cid)
		var vote: Dictionary = _map.surrender_votes.get(side, {})
		if not vote.is_empty() and _seen_surrender_votes.get(side) != vote.id:
			_show_surrender_vote(cid)
			return


func _show_surrender_vote(cid: String) -> void:
	if cid.is_empty() or not _map.game_winner.is_empty():
		return
	_close_choice("SurrenderVote")
	var side := _surrender_side(cid)
	var faction := "轴心国" if side == "axis" else "同盟国"
	var vote: Dictionary = _map.surrender_votes.get(side, {})
	var vote_id := str(vote.get("id", ""))
	var box := _choice_panel("SurrenderVote", faction + " · 投降表决")
	var overlay := get_node("SurrenderVote")
	overlay.set_meta("country", cid)
	overlay.set_meta("vote", vote)
	box.add_child(_label("全体同阵营玩家同意后立即结束对局，对方获胜。", 13, TEXT_COLOR))
	if vote.is_empty():
		box.add_child(_label("发起即视为同意。若本方只有你一名玩家，将立即投降。", 12, Color("ffad80")))
	else:
		_seen_surrender_votes[side] = vote_id
		var status := _label("%s 发起 · %d/%d 人同意\n等待玩家：%s" % [
			vote.initiator, int(vote.count), int(vote.total), "、".join(vote.waiting)], 13, TITLE_COLOR)
		status.custom_minimum_size.x = 360
		status.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
		box.add_child(status)
	var actions := HBoxContainer.new()
	box.add_child(actions)
	_add_button(actions, "取消" if vote.is_empty() else "稍后", "可从菜单重新打开", _close_choice.bind("SurrenderVote"), 82, 13)
	if not vote.is_empty():
		_add_button(actions, "撤回同意" if vote.approved else "拒绝", "取消本次表决", _map.vote_surrender.bind(cid, vote_id, false), 100, 13)
	if not vote.get("approved", false):
		_add_button(actions, "确认发起投降" if vote.is_empty() else "同意投降", "同意本阵营投降", _map.vote_surrender.bind(cid, vote_id, true), 114, 13)


func _choice_panel(key: String, heading: String) -> VBoxContainer:
	var overlay := ColorRect.new()
	overlay.name = key
	overlay.color = Color("060e16cc")
	add_child(overlay)
	overlay.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	var center := CenterContainer.new()
	overlay.add_child(center)
	center.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	var panel := PanelContainer.new()
	panel.custom_minimum_size.x = 324
	panel.add_theme_stylebox_override("panel", _box(PANEL_BACKGROUND, PANEL_BORDER, 20.0, 16.0))
	center.add_child(panel)
	var box := VBoxContainer.new()
	box.add_theme_constant_override("separation", 8)
	panel.add_child(box)
	box.add_child(_label(heading, 17, TITLE_COLOR))
	return box


func _close_choice(key: String) -> void:
	var overlay := get_node_or_null(key)
	if overlay != null:
		remove_child(overlay)
		overlay.queue_free()


func _show_rejoin_picker() -> void:
	_close_choice("RejoinPicker")
	var box := _choice_panel("RejoinPicker", "选择要控制的国家")
	box.add_child(_label("在线玩家控制的国家不可接管", 12, MUTED_COLOR))
	for raw in _map.available_countries:
		var cid := str(raw)
		var btn := Button.new()
		btn.text = "%s  ·  %s" % [UNIT_SYMBOLS.COUNTRY_NAMES.get(cid, cid), "切换" if _map.owned_country_ids.has(cid) else "接管"]
		btn.custom_minimum_size.y = 36
		btn.pressed.connect(func() -> void:
			_close_choice("RejoinPicker")
			_map.claim_active_country(cid)
			_sync_territory_picker()
		)
		box.add_child(btn)
	var back := Button.new()
	back.text = "暂时观战" if _map.owned_country_ids.is_empty() else "继续当前国家"
	back.pressed.connect(func() -> void:
		_close_choice("RejoinPicker")
		_sync_territory_picker()
	)
	box.add_child(back)


func _sync_neutral_picker() -> void:
	if _map == null or _map.neutral_choice.is_empty() or has_node("RejoinPicker"):
		_close_choice("NeutralPicker")
		return
	var pending: Dictionary = _map.neutral_choice
	var actor := str(pending["actor"])
	var tile_id := str(pending["tile_id"])
	var can_choose: bool = bool(_map.is_solo_mode and not _map.solo_ai) or bool(_map.owned_country_ids.has(actor))
	var decision := [tile_id, actor, pending["options"], can_choose]
	var existing := get_node_or_null("NeutralPicker")
	if existing != null and existing.get_meta("decision") == decision:
		return
	_close_choice("NeutralPicker")
	var actor_name := str(UNIT_SYMBOLS.COUNTRY_NAMES.get(actor, actor))
	var box := _choice_panel("NeutralPicker", "%s · 首次入侵，入侵国压力 +1" % tile_id)
	get_node("NeutralPicker").set_meta("decision", decision)
	if not can_choose:
		box.add_child(_label("等待%s玩家指定防守指挥国" % actor_name, 14, TITLE_COLOR))
		return
	box.add_child(_label("由%s玩家选择指挥国，推荐最近陆军所属国，同距按顺位。" % actor_name, 13, TITLE_COLOR))
	for raw in pending["options"]:
		var cid := str(raw)
		var btn := Button.new()
		btn.text = str(UNIT_SYMBOLS.COUNTRY_NAMES.get(cid, cid)) + ("（推荐）" if cid == actor else "")
		btn.custom_minimum_size.y = 36
		btn.pressed.connect(func() -> void: _map.choose_neutral_defender(cid))
		box.add_child(btn)


func _sync_territory_picker() -> void:
	_sync_neutral_picker()
	if _map == null or has_node("RejoinPicker"):
		_close_choice("TerritoryPicker")
		return
	for tid in _map.combat_sessions:
		var session: Dictionary = _map.combat_sessions[tid]
		var actor := str(session.get("allocation_actor", ""))
		if actor.is_empty() or not ((_map.is_solo_mode and not _map.solo_ai) or _map.owned_country_ids.has(actor)):
			continue
		var existing := get_node_or_null("TerritoryPicker")
		if existing != null and existing.get_meta("decision") == [tid, actor]:
			return
		_close_choice("TerritoryPicker")
		var box := _choice_panel("TerritoryPicker", "%s · 战后分配" % tid)
		get_node("TerritoryPicker").set_meta("decision", [tid, actor])
		box.add_child(_label("由胜方顺位最前的%s玩家决定" % UNIT_SYMBOLS.COUNTRY_NAMES.get(actor, actor), 13, TITLE_COLOR))
		var controller := _allocation_option(box, "领土归属", session["controller_candidates"])
		var medal_picks: Array[OptionButton] = []
		var count := int(session["medal_count"])
		if count > 0:
			box.add_child(_label("勋章可授予全灭的参战国，也可集中授予一国。", 12, MUTED_COLOR))
			for i in count:
				medal_picks.append(_allocation_option(box, "勋章 %d / %d" % [i + 1, count], session["medal_candidates"]))
		else:
			box.add_child(_label("本次占领不授予勋章。", 12, MUTED_COLOR))
		var submit := Button.new()
		submit.text = "确认分配"
		submit.custom_minimum_size.y = 38
		box.add_child(submit)
		var refresh := func(_index: int) -> void:
			submit.disabled = controller.selected < 0 or medal_picks.any(func(p): return p.selected < 0)
		controller.item_selected.connect(refresh)
		for pick in medal_picks:
			pick.item_selected.connect(refresh)
		refresh.call(-1)
		submit.pressed.connect(func() -> void:
			var medals := medal_picks.map(func(p): return p.get_selected_metadata())
			_map.combat_finalize(str(tid), actor, str(controller.get_selected_metadata()), medals)
		)
		return
	_close_choice("TerritoryPicker")


func _allocation_option(box: VBoxContainer, title: String, options: Array) -> OptionButton:
	var row := HBoxContainer.new()
	box.add_child(row)
	var caption := _label(title, 13, TEXT_COLOR)
	caption.custom_minimum_size.x = 96
	row.add_child(caption)
	var pick := OptionButton.new()
	pick.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	row.add_child(pick)
	for cid in options:
		pick.add_item(str(UNIT_SYMBOLS.COUNTRY_NAMES.get(cid, cid)))
		pick.set_item_metadata(pick.item_count - 1, cid)
	pick.disabled = options.size() == 1
	if not pick.disabled:
		pick.select(-1)
		pick.text = "请选择国家"
	return pick


func _on_planning_orders_changed(_orders: Array) -> void:
	if _sfx != null:
		_sfx.play("plan_draw")
	_refresh_orders_list()
	_refresh_round_orders()


func _on_unit_selected_sfx(unit: Dictionary) -> void:
	if _map != null and str(_map.current_phase) == "PLANNING":
		_refresh_orders_list()
	if _sfx == null or unit.is_empty():
		return
	match str(unit.get("unit_type", "")):
		"navy":
			_sfx.play("unit_select_navy")
		"air_force":
			_sfx.play("unit_select_air")
		_:
			_sfx.play("unit_select_army")


func _set_production_layout(production: bool) -> void:
	if _production_area.visible == production:
		return
	_production_area.visible = production
	_orders_panel.reparent(_production_area if production else _orders_row, false)
	if not production:
		_orders_row.move_child(_orders_panel, 0)
	_orders_panel.size_flags_vertical = Control.SIZE_SHRINK_BEGIN if production else Control.SIZE_SHRINK_END
	_orders_scroll.custom_minimum_size.y = 0
	_orders_scroll.vertical_scroll_mode = ScrollContainer.SCROLL_MODE_AUTO if production else ScrollContainer.SCROLL_MODE_DISABLED
	_orders_scroll.scroll_vertical = 0


func _fit_production_orders() -> void:
	if not _production_area.visible or not _orders_panel.visible:
		return
	var margins := _production_area.get_theme_constant("margin_top") + _production_area.get_theme_constant("margin_bottom")
	var header := _orders_panel.get_combined_minimum_size().y - _orders_scroll.get_combined_minimum_size().y
	var available := maxf(0, get_viewport().get_visible_rect().size.y - _production_area.global_position.y - margins - header)
	_orders_scroll.custom_minimum_size.y = minf(available, _orders_list.get_combined_minimum_size().y)


func _add_orders_panel(parent: HBoxContainer) -> void:
	_orders_row = parent
	_orders_panel = PanelContainer.new()
	_orders_panel.name = "PlanningOrdersPanel"
	_orders_panel.mouse_filter = Control.MOUSE_FILTER_PASS
	_orders_panel.size_flags_vertical = Control.SIZE_SHRINK_END
	_orders_panel.custom_minimum_size = Vector2(260.0, 0.0)
	_orders_panel.add_theme_stylebox_override("panel", _box(PANEL_BACKGROUND, PANEL_BORDER, 12.0, 10.0))
	_orders_panel.draw.connect(_draw_orders_panel_highlight)
	_orders_panel.hide()
	parent.add_child(_orders_panel)

	var container := VBoxContainer.new()
	container.mouse_filter = Control.MOUSE_FILTER_IGNORE
	container.add_theme_constant_override("separation", 6)
	_orders_panel.add_child(container)

	_orders_bid_row = HBoxContainer.new()
	_orders_bid_row.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_orders_bid_row.add_theme_constant_override("separation", 6)
	container.add_child(_orders_bid_row)

	_bid_round_label = _label("战略出价：轮次 #1 |", 13, TITLE_COLOR)
	_bid_round_label.vertical_alignment = VERTICAL_ALIGNMENT_CENTER
	_orders_bid_row.add_child(_bid_round_label)

	var bid_spacer := Control.new()
	bid_spacer.mouse_filter = Control.MOUSE_FILTER_IGNORE
	bid_spacer.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_orders_bid_row.add_child(bid_spacer)

	var oil_icon := TextureRect.new()
	oil_icon.texture = STOCKPILE_ICONS[0][2]
	oil_icon.texture_filter = CanvasItem.TEXTURE_FILTER_LINEAR_WITH_MIPMAPS
	oil_icon.custom_minimum_size = Vector2(26.0, 26.0)
	oil_icon.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	oil_icon.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	oil_icon.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
	oil_icon.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_orders_bid_row.add_child(oil_icon)

	_bid_input = LineEdit.new()
	_bid_input.name = "OilBidInput"
	_bid_input.text = "0"
	_bid_input.placeholder_text = "0"
	_bid_input.alignment = HORIZONTAL_ALIGNMENT_CENTER
	_bid_input.custom_minimum_size = Vector2(54.0, 26.0)
	_bid_input.virtual_keyboard_type = LineEdit.KEYBOARD_TYPE_NUMBER
	_bid_input.add_theme_font_size_override("font_size", 13)
	_bid_input.add_theme_color_override("font_color", TEXT_COLOR)
	_bid_input.add_theme_stylebox_override("normal", _box(Color("142838"), Color("416073"), 6.0, 2.0))
	_bid_input.add_theme_stylebox_override("focus", _box(Color("193246"), Color("e9d5a8"), 6.0, 2.0))
	_bid_input.text_changed.connect(func(new_text: String) -> void:
		var digits := ""
		for ch in new_text:
			if ch >= "0" and ch <= "9":
				digits += ch
		if digits != new_text:
			var caret := _bid_input.caret_column
			_bid_input.text = digits
			_bid_input.caret_column = mini(caret, digits.length())
		if _map != null and not _map.selected_country_id.is_empty():
			_bid_by_country[_map.selected_country_id] = _bid_input.text
	)
	_orders_bid_row.add_child(_bid_input)

	_break_pact_button = Button.new()
	_break_pact_button.name = "BreakPact"
	_break_pact_button.text = "撕毁日苏条约"
	_break_pact_button.tooltip_text = "立即增加 6 点压力，本轮占领对方领土不获勋章"
	_break_pact_button.add_theme_font_size_override("font_size", 13)
	_break_pact_button.add_theme_color_override("font_color", Color("ffad80"))
	_break_pact_button.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	_break_pact_button.hide()
	_break_pact_button.pressed.connect(_show_break_pact_confirm)
	container.add_child(_break_pact_button)

	_orders_divider = HSeparator.new()
	_orders_divider.mouse_filter = Control.MOUSE_FILTER_IGNORE
	var divider_style := StyleBoxLine.new()
	divider_style.color = PANEL_BORDER
	_orders_divider.add_theme_stylebox_override("separator", divider_style)
	container.add_child(_orders_divider)

	var orders_header := HBoxContainer.new()
	orders_header.mouse_filter = Control.MOUSE_FILTER_IGNORE
	orders_header.add_theme_constant_override("separation", 6)
	container.add_child(orders_header)

	_orders_title = _label("战略指令 (0/9)", 13, TITLE_COLOR)
	_orders_title.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_orders_title.vertical_alignment = VERTICAL_ALIGNMENT_CENTER
	orders_header.add_child(_orders_title)

	_confirm_planning_button = Button.new()
	_confirm_planning_button.name = "ConfirmPlanningButton"
	_confirm_planning_button.text = "确定"
	_confirm_planning_button.tooltip_text = "确认战略出价与指令"
	_confirm_planning_button.custom_minimum_size = Vector2(54.0, 26.0)
	_confirm_planning_button.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	_confirm_planning_button.add_theme_font_size_override("font_size", 13)
	_confirm_planning_button.pressed.connect(func() -> void:
		if _map == null:
			return
		if _sfx != null:
			_sfx.play("confirm")
		if str(_map.current_phase) == "CARRIER_AIRCRAFT":
			_map.finish_carrier_phase()
			return
		if str(_map.current_phase) == "COMBAT":
			_map.finish_combat_phase()
			return
		if str(_map.current_phase) == "REFIT_DEPLOY":
			_map.finish_refit_phase()
			return
		if str(_map.current_phase) == "MORALE":
			if _map.morale_resolving_penalties:
				_map.finish_morale_penalties()
			else:
				_map.resolve_morale()
			return
		if str(_map.current_phase) == "PRODUCTION":
			var cid := str(_map.selected_country_id)
			if _map.production_assigning:
				_map.finish_production_assignment()
				return
			if _map.phase_confirmations.has(cid):
				_map.cancel_production()
			else:
				var draft: Dictionary = _get_prod_draft(cid)
				_map.submit_production(draft["units"], int(draft["relief_count"]), draft["relief_payment"])
			return
		if str(_map.current_phase) == "MOVEMENT":
			_map.execute_next_movement_order()
			return
		if _map.is_planning_confirmed():
			_map.cancel_planning_confirmation()
		else:
			var bid := int(_bid_input.text) if not _bid_input.text.is_empty() else 0
			_map.confirm_planning(bid)
		_refresh_orders_list()
		_refresh_all_country_resources()
	)
	orders_header.add_child(_confirm_planning_button)

	_orders_scroll = ScrollContainer.new()
	_orders_scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	_orders_scroll.vertical_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	_orders_scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_orders_scroll.follow_focus = true
	container.add_child(_orders_scroll)
	_orders_list = VBoxContainer.new()
	_orders_list.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_orders_list.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_orders_list.add_theme_constant_override("separation", 4)
	_orders_scroll.add_child(_orders_list)
	_production_area.resized.connect(_fit_production_orders)
	get_viewport().size_changed.connect(_fit_production_orders)
	_orders_list.minimum_size_changed.connect(_fit_production_orders)
	_orders_panel.minimum_size_changed.connect(_fit_production_orders)


func _render_merge_selection_controls(hint_text: String) -> void:
	var multi_sel: Array[Dictionary] = _map.get_refit_selected_units()
	if multi_sel.size() >= 2:
		var first_u: Dictionary = multi_sel[0]
		var f_tid := str(first_u.get("tile_id", ""))
		var f_type := str(first_u.get("unit_type", ""))
		var can_merge := true
		var sum_str := 0
		var ids := []
		for su in multi_sel:
			if str(su.get("tile_id", "")) != f_tid or str(su.get("unit_type", "")) != f_type:
				can_merge = false
			for v in su.get("strength", {}).values():
				sum_str += int(v)
			ids.append("#" + str(su.get("id", "")))
		if can_merge and sum_str <= 8:
			var merge_sel_btn := Button.new()
			merge_sel_btn.text = "合并已选 %d 支 (%s, 合计%d)" % [multi_sel.size(), ",".join(ids), sum_str]
			merge_sel_btn.custom_minimum_size = Vector2(0.0, 26.0)
			merge_sel_btn.add_theme_font_size_override("font_size", 11)
			merge_sel_btn.pressed.connect(func() -> void:
				var target_id := str(multi_sel[0].get("id", ""))
				for idx in range(1, multi_sel.size()):
					_map.merge_units(str(multi_sel[idx].get("id", "")), target_id)
				_map.clear_refit_selection()
			)
			_orders_list.add_child(merge_sel_btn)
		else:
			_orders_list.add_child(_label("已选 %d 支无法合并（需同地块、同兵种且合计≤8）" % multi_sel.size(), 11, Color("ff8787")))
	_orders_list.add_child(_label(hint_text, 11, MUTED_COLOR))


func _render_air_undo(country_id: String, carrier: bool) -> void:
	for action in _map.air_actions:
		if action.country_id != country_id:
			continue
		var uid := str(action.unit_id)
		var unit: Dictionary = _map.find_unit(country_id, uid)
		var button := Button.new()
		var origin := ("舰队 " + str(action.origin)) if carrier else ("空军 " + uid + " · " + str(action.origin))
		button.text = "%s  %s → %s" % ["撤回派遣" if carrier else "撤回着陆", origin, unit.get("tile_id", "")]
		button.add_theme_font_size_override("font_size", 12)
		button.pressed.connect(_map.undo_air_action.bind(uid))
		_orders_list.add_child(button)


func _show_break_pact_confirm() -> void:
	if not _map.can_break_pact() or has_node("BreakPactConfirm"):
		return
	var cid := str(_map.selected_country_id)
	var country := str(UNIT_SYMBOLS.COUNTRY_NAMES[cid])
	var box := _choice_panel("BreakPactConfirm", "%s确认撕毁日苏条约？" % country)
	get_node("BreakPactConfirm").set_meta("country_id", cid)
	box.add_child(_label("日本和苏联将立即进入敌对状态，此操作无法撤回。", 13, TEXT_COLOR))
	box.add_child(_label("%s立即增加 6 点压力，\n本轮占领对方领土不获得勋章。" % country, 13, Color("ffad80")))
	var actions := HBoxContainer.new()
	box.add_child(actions)
	_add_button(actions, "取消", "", _close_choice.bind("BreakPactConfirm"), 100, 13)
	_add_button(actions, "确认撕毁", "", func() -> void:
		_close_choice("BreakPactConfirm")
		_map.break_soviet_japanese_pact(cid)
	, 100, 13)


func _show_raid_picker(raid: Dictionary) -> void:
	_close_choice("RaidPicker")
	var sea := str(raid["sea_tile_id"])
	var box := _choice_panel("RaidPicker", "%s · 分配袭击目标" % sea)
	get_node("RaidPicker").set_meta("raid", raid)
	box.add_child(_label("每支指挥部选择一个目标，攻击同一船队的骰子合并投掷。", 13, TEXT_COLOR))
	var labels := {}
	for target in raid["targets"]:
		var owner := str(target["owner"])
		var res: Dictionary = target["resources"]
		labels[target["id"]] = "%s · %s  油%d 钢%d 民%d" % [
			target["label"], UNIT_SYMBOLS.COUNTRY_NAMES.get(owner, owner),
			res["oil"], res["iron"], res["osr"]]
	var scroll := ScrollContainer.new()
	scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	scroll.custom_minimum_size = Vector2(480, minf(340, 46 * raid["commands"].size()))
	box.add_child(scroll)
	var rows := VBoxContainer.new()
	rows.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	scroll.add_child(rows)
	var picks := {}
	for command in raid["commands"]:
		var row := HBoxContainer.new()
		rows.add_child(row)
		var fighter := int(command["carrier_fighter"])
		var kind := "舰队" if command["unit_type"] == "navy" else "空军"
		if fighter > 0:
			kind = "舰载机 #%d" % fighter
		var title := _label("%s%s %s · %d骰" % [
			command["country_id"], command["unit_id"], kind, command["dice_count"]], 13, TEXT_COLOR)
		title.custom_minimum_size.x = 174
		row.add_child(title)
		var pick := OptionButton.new()
		pick.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		pick.custom_minimum_size.y = 36
		pick.add_theme_font_size_override("font_size", 13)
		row.add_child(pick)
		for key in command["target_ids"]:
			pick.add_item(labels[key])
			pick.set_item_metadata(pick.item_count - 1, key)
		pick.disabled = pick.item_count == 1
		pick.select(picks.size() % pick.item_count)
		picks[command["id"]] = pick
	var actions := HBoxContainer.new()
	box.add_child(actions)
	var cancel := Button.new()
	cancel.text = "取消"
	cancel.pressed.connect(func() -> void: _close_choice("RaidPicker"))
	actions.add_child(cancel)
	var confirm := Button.new()
	confirm.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	confirm.text = "确认分配并投骰"
	confirm.pressed.connect(func() -> void:
		var assignments := {}
		for key in picks:
			var option: OptionButton = picks[key]
			assignments[key] = option.get_item_metadata(option.selected)
		_close_choice("RaidPicker")
		_map.execute_sea_raid(sea, assignments)
	)
	actions.add_child(confirm)


func _refresh_orders_list() -> void:
	if _orders_list == null or _map == null:
		return
	var raid_picker := get_node_or_null("RaidPicker")
	if raid_picker != null and not _map.pending_sea_raids.has(raid_picker.get_meta("raid")):
		_close_choice("RaidPicker")
	_break_pact_button.visible = _map.can_break_pact()
	var dialog := get_node_or_null("BreakPactConfirm")
	if dialog != null and (not _break_pact_button.visible or dialog.get_meta("country_id") != _map.selected_country_id):
		_close_choice("BreakPactConfirm")
	for child in _orders_list.get_children():
		_orders_list.remove_child(child)
		child.queue_free()

	var is_carrier: bool = str(_map.current_phase) == "CARRIER_AIRCRAFT"
	var is_movement: bool = str(_map.current_phase) == "MOVEMENT"
	var is_combat: bool = str(_map.current_phase) == "COMBAT"
	var is_refit: bool = str(_map.current_phase) == "REFIT_DEPLOY"
	var is_morale: bool = str(_map.current_phase) == "MORALE"
	var is_production: bool = str(_map.current_phase) == "PRODUCTION"
	var confirmed: bool = _map.is_planning_confirmed()
	if _orders_bid_row != null:
		_orders_bid_row.visible = (not is_movement) and (not is_carrier) and (not is_combat) and (not is_refit) and (not is_morale) and (not is_production)
	if _orders_divider != null:
		_orders_divider.visible = (not is_movement) and (not is_carrier) and (not is_combat) and (not is_refit) and (not is_morale) and (not is_production)

	if is_production:
		_render_production_panel()
		return

	if is_morale:
		var my_cid := str(_map.selected_country_id)
		if _map.morale_resolving_penalties:
			_render_morale_penalties_panel(my_cid)
			return
		var m_info: Dictionary = _map.get_country_morale(my_cid)
		var my_stress := int(m_info.get("stress", 0))
		var my_limit := int(m_info.get("pressure_limit", 6))
		var my_medals := int(m_info.get("medals", 0))
		var my_status := str(m_info.get("status", "start"))
		_orders_title.text = "阶段 7：士气"
		_orders_title.add_theme_color_override("font_color", TITLE_COLOR)
		_orders_title.modulate = Color.WHITE
		_orders_list.modulate = Color.WHITE
		if _confirm_planning_button != null:
			_confirm_planning_button.disabled = false
			_apply_phase_confirm_button("结算士气", "所有玩家确认后执行压力阈值结算并进入下一阶段")
		_orders_list.add_child(_label("本轮阵亡与失地压力已计入 · 当前压力 %d/%d · 勋章 %d" % [my_stress, my_limit, my_medals], 12, TEXT_COLOR))
		var medal_row := HBoxContainer.new()
		medal_row.add_theme_constant_override("separation", 6)
		_orders_list.add_child(medal_row)
		var btn_stress := Button.new()
		btn_stress.text = "1勋章减1压力"
		btn_stress.disabled = (my_medals < 1 or my_stress < 1)
		btn_stress.add_theme_font_size_override("font_size", 11)
		btn_stress.pressed.connect(func() -> void: _map.spend_medal_reduce_stress(1))
		medal_row.add_child(btn_stress)
		var btn_stage := Button.new()
		var already_reduced: bool = bool(_map.morale_status_reduced_countries.has(my_cid))
		btn_stage.text = "本轮已降级" if already_reduced else ("%d勋章降1等级" % my_limit)
		btn_stage.disabled = (already_reduced or my_medals < my_limit or my_status == "start")
		btn_stage.add_theme_font_size_override("font_size", 11)
		btn_stage.pressed.connect(func() -> void: _map.spend_medals_reduce_status())
		medal_row.add_child(btn_stage)
		return

	if is_combat:
		_orders_title.text = "阶段 5：战斗结算"
		_orders_title.add_theme_color_override("font_color", TITLE_COLOR)
		_orders_title.modulate = Color.WHITE
		_orders_list.modulate = Color.WHITE
		var raids: Array = _map.pending_sea_raids
		var c_raids: Array = _map.completed_sea_raids
		if _confirm_planning_button != null:
			_confirm_planning_button.disabled = not raids.is_empty()
			_apply_phase_confirm_button("进入整补", "所有袭击与未翻面冲突结算完成后进入阶段 6：整补与部署")
		var tip := _label("点击地图冲突标记完成战斗结算，全部结算后点击“进入整补”。", 12, MUTED_COLOR)
		tip.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
		_orders_list.add_child(tip)
		if not raids.is_empty() or not c_raids.is_empty():
			_orders_list.add_child(_label("港口 / 护航舰队袭击：", 12, Color("ffd43b")))
			for r in raids:
				if not (r is Dictionary):
					continue
				var my_cid_r := str(_map.selected_country_id)
				var s_tid := str(r.get("sea_tile_id", ""))
				var d_cnt := int(r.get("dice_count", 0))
				var tgts: Array = r.get("targets", [])
				var raiders: Array = r.get("raider_countries", [])
				var target_cids: Array = r.get("target_countries", [])
				if not my_cid_r.is_empty() and not raiders.is_empty() and not raiders.has(my_cid_r) and not target_cids.has(my_cid_r):
					continue
				var is_attacker := raiders.has(my_cid_r) if not raiders.is_empty() else (str(r.get("viewer_role", "")) == "attacker")
				var t_names := []
				for tg in tgts:
					if tg is Dictionary:
						t_names.append(str(tg.get("label", "")))
				var rrow := HBoxContainer.new()
				rrow.add_theme_constant_override("separation", 6)
				_orders_list.add_child(rrow)
				var prefix_tag := "[袭击]" if is_attacker else "[被袭]"
				var lbl_col := Color("ff8787") if is_attacker else Color("74c0fc")
				var rlbl := _label("%s %s (%d骰 → %s)" % [prefix_tag, s_tid, d_cnt, ",".join(t_names)], 11, lbl_col)
				rlbl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
				rlbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
				rrow.add_child(rlbl)
				if is_attacker:
					var rbtn := Button.new()
					var choose_targets: bool = tgts.size() > 1 and not r.get("commands", []).is_empty()
					rbtn.text = "分配目标" if choose_targets else "发起袭击"
					rbtn.custom_minimum_size = Vector2(68.0, 22.0)
					rbtn.add_theme_font_size_override("font_size", 11)
					rbtn.add_theme_color_override("font_color", Color("ffd43b"))
					rbtn.pressed.connect(func() -> void:
						if _sfx != null:
							_sfx.play("sub_attack")
						if choose_targets:
							_show_raid_picker(r)
						else:
							_map.execute_sea_raid(s_tid)
					)
					rrow.add_child(rbtn)
				else:
					var wlbl := _label("等待袭击", 11, Color("ffa94d"))
					wlbl.custom_minimum_size = Vector2(68.0, 22.0)
					wlbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
					rrow.add_child(wlbl)
			for cr in c_raids:
				if not (cr is Dictionary):
					continue
				var my_cid_c := str(_map.selected_country_id)
				var s_tid_c := str(cr.get("sea_tile_id", ""))
				var d_cnt_c := int(cr.get("dice_count", 0))
				var tgts_c: Array = cr.get("targets", [])
				var raiders_c: Array = cr.get("raider_countries", [])
				var target_cids_c: Array = cr.get("target_countries", [])
				if not my_cid_c.is_empty() and not raiders_c.is_empty() and not raiders_c.has(my_cid_c) and not target_cids_c.has(my_cid_c):
					continue
				var is_att_c := raiders_c.has(my_cid_c) if not raiders_c.is_empty() else (str(cr.get("viewer_role", "")) == "attacker")
				var t_names_c := []
				for tg in tgts_c:
					if tg is Dictionary:
						t_names_c.append(str(tg.get("label", "")))
				var crow := HBoxContainer.new()
				crow.add_theme_constant_override("separation", 4)
				_orders_list.add_child(crow)
				var ctag := "✓[已袭]" if is_att_c else "✓[被袭]"
				var clbl := _label("%s %s (%d骰 → %s)" % [ctag, s_tid_c, d_cnt_c, ",".join(t_names_c)], 11, Color("a4bbc1"))
				clbl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
				clbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
				crow.add_child(clbl)
				var tot_loss: Dictionary = cr.get("total_losses", {})
				var any_loss := false
				for rk in ["oil", "iron", "osr"]:
					var lval := int(tot_loss.get(rk, 0))
					if lval > 0:
						any_loss = true
						var ltxt := _label("-%d" % lval, 11, Color("ff8787"))
						crow.add_child(ltxt)
						var icon_rect := TextureRect.new()
						icon_rect.texture = RES_HUD_ICONS[rk]
						icon_rect.custom_minimum_size = Vector2(16.0, 16.0)
						icon_rect.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
						icon_rect.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
						crow.add_child(icon_rect)
				if not any_loss:
					crow.add_child(_label("无损失", 11, MUTED_COLOR))
		return

	if is_refit:
		var my_cid := str(_map.selected_country_id)
		var pending_air := []
		for entry in _map.refit_pending_air:
			if entry is Dictionary and str(entry.get("country_id", "")) == my_cid:
				pending_air.append("%s(%s)" % [str(entry.get("unit_id", "")), str(entry.get("tile_id", ""))])
		_orders_title.text = "阶段 6：整补与部署"
		_orders_title.add_theme_color_override("font_color", TITLE_COLOR)
		_orders_title.modulate = Color.WHITE
		_orders_list.modulate = Color.WHITE
		var deps_c: Dictionary = _map.pending_deployments.get(my_cid, {})
		var has_pending_deps := false
		for t_deps in deps_c.values():
			if t_deps is Dictionary:
				for v in t_deps.values():
					if int(v) > 0:
						has_pending_deps = true
						break
		if _confirm_planning_button != null:
			_confirm_planning_button.disabled = (not pending_air.is_empty()) or has_pending_deps
			_apply_phase_confirm_button("完成整补", "空军着陆并部署所有待部署单位且全员确认后进入下一阶段")

		var air_lbl := _label("1. 空军着陆（距离≤2）：%s" % ("待着陆 " + ", ".join(pending_air) if not pending_air.is_empty() else "已完成"), 12, Color("ffd43b") if not pending_air.is_empty() else Color("8ce99a"))
		air_lbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
		_orders_list.add_child(air_lbl)
		_render_air_undo(my_cid, false)

		_render_refit_deployments(my_cid, deps_c)

		var sel_tile: Dictionary = _map.get_selected_tile()
		var sel_tid := str(sel_tile.get("id", ""))
		var reorg_lbl := _label("3. 重整部队（上限8 · Ctrl+左键/框选合并 · 右键兵牌拆分）%s" % ("" if sel_tid.is_empty() else " · " + sel_tid), 11, TITLE_COLOR)
		reorg_lbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
		_orders_list.add_child(reorg_lbl)

		_render_merge_selection_controls("提示：按住Ctrl+左键多选或Ctrl+框选部队合并；右键点击己方兵牌拆分")
		return

	if is_carrier:
		var pending: Array = _map.carrier_pending_fleets
		var my_cid: String = str(_map.selected_country_id)
		var my_fleets: Array[String] = []
		for entry in pending:
			if entry is Dictionary and str(entry.get("country_id", "")) == my_cid:
				my_fleets.append(str(entry.get("unit_id", "")))
		_orders_title.text = "舰载机派遣 (%d 支可用)" % my_fleets.size()
		_orders_title.add_theme_color_override("font_color", TITLE_COLOR)
		_orders_title.modulate = Color.WHITE
		_orders_list.modulate = Color.WHITE
		if _confirm_planning_button != null:
			_confirm_planning_button.disabled = false
			_apply_phase_confirm_button("完成", "所有玩家确认后结束舰载机阶段并放置冲突标记")
		_render_air_undo(my_cid, true)
		var tip := _label("点击下方可用舰队快速定位，再点击相邻一格地块生成舰载机", 12, MUTED_COLOR)
		tip.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
		_orders_list.add_child(tip)
		if not my_fleets.is_empty():
			var cname: String = str(UNIT_SYMBOLS.COUNTRY_NAMES.get(my_cid, my_cid))
			for uid in my_fleets:
				var u_info: Dictionary = _map.find_unit(my_cid, uid) if _map.has_method("find_unit") else {}
				var tid: String = str(u_info.get("tile_id", ""))
				var strength_v: Variant = u_info.get("strength", {})
				var cv_cnt: int = int((strength_v as Dictionary).get("CV", 0)) if strength_v is Dictionary else 0
				var btn_text: String = "%s TF-%s 舰队" % [cname, uid]
				if not tid.is_empty():
					btn_text += " · %s" % tid
				if cv_cnt > 0:
					btn_text += " (%d航母)" % cv_cnt
				var fleet_btn := Button.new()
				fleet_btn.text = btn_text
				fleet_btn.alignment = HORIZONTAL_ALIGNMENT_LEFT
				fleet_btn.custom_minimum_size = Vector2(0.0, 28.0)
				fleet_btn.size_flags_horizontal = Control.SIZE_EXPAND_FILL
				fleet_btn.add_theme_font_size_override("font_size", 12)
				fleet_btn.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
				fleet_btn.tooltip_text = "点击跳转镜头并选中该舰队"
				var target_uid: String = uid
				fleet_btn.pressed.connect(func() -> void:
					if _map != null and _map.has_method("focus_and_select_unit"):
						_map.focus_and_select_unit(my_cid, target_uid)
				)
				_orders_list.add_child(fleet_btn)
		return

	var orders: Array = _map.get_orders_for_display()
	var states: Array = _map.get_movement_order_states() if is_movement else []
	var next_pending := -1
	for idx in range(states.size()):
		if str(states[idx]) == "pending":
			next_pending = idx
			break

	if is_movement:
		var my_cid := str(_map.selected_country_id)
		var active_cid := str(_map.active_movement_country)
		var is_my_turn: bool = (not active_cid.is_empty()) and (my_cid == active_cid)
		var my_cname := str(UNIT_SYMBOLS.COUNTRY_NAMES.get(my_cid, my_cid))
		var active_cname := str(UNIT_SYMBOLS.COUNTRY_NAMES.get(active_cid, active_cid))
		if is_my_turn:
			_orders_title.text = "%s · 移动指令 (%d)" % [my_cname, orders.size()]
			_orders_title.add_theme_color_override("font_color", TITLE_COLOR)
		else:
			_orders_title.text = "%s 移动中 · 等待" % active_cname
			_orders_title.add_theme_color_override("font_color", MUTED_COLOR)
		_orders_title.modulate = Color.WHITE
		_orders_list.modulate = Color.WHITE if is_my_turn else Color(0.75, 0.78, 0.82, 0.72)
		if _confirm_planning_button != null:
			_confirm_planning_button.disabled = (next_pending < 0) or not is_my_turn
			_confirm_planning_button.text = "执行"
			_confirm_planning_button.tooltip_text = "按顺序执行下一条待移动指令" if is_my_turn else "请等待或切换至当前回合国家"
	else:
		if _bid_input != null:
			_bid_input.editable = not confirmed
			_bid_input.modulate = Color(1.0, 1.0, 1.0, 0.45) if confirmed else Color.WHITE
		if _bid_round_label != null:
			_bid_round_label.modulate = Color(1.0, 1.0, 1.0, 0.55) if confirmed else Color.WHITE
		if _confirm_planning_button != null:
			var picking_started: bool = not _map.pending_turn_order_country.is_empty()
			_confirm_planning_button.disabled = picking_started
			_confirm_planning_button.text = "取消" if confirmed else "确定"
			_confirm_planning_button.tooltip_text = "取消确认，恢复编辑" if confirmed else "确认战略出价与指令"
		_orders_title.modulate = Color(1.0, 1.0, 1.0, 0.55) if confirmed else Color.WHITE
		_orders_list.modulate = Color(1.0, 1.0, 1.0, 0.45) if confirmed else Color.WHITE
		_orders_title.text = "战略指令 (%d/%d)" % [orders.size(), _map.get_max_planning_orders()]
		if not confirmed and _map.pending_turn_order_country.is_empty():
			_render_merge_selection_controls("提示：Ctrl+左键/框选部队合并 · 右键己方兵牌拆分")
			var sel_u: Dictionary = _map.get_selected_unit() if _map.has_method("get_selected_unit") else {}
			var sel_type: String = str(sel_u.get("unit_type", ""))
			if not sel_u.is_empty() and sel_type in ["air_force", "navy"] and orders.size() < _map.get_max_planning_orders():
				var sel_uid: String = str(sel_u.get("id", ""))
				var sel_tid: String = str(sel_u.get("tile_id", ""))
				var stay_btn := Button.new()
				stay_btn.disabled = _map.has_planning_order(sel_uid)
				stay_btn.text = "%s%s 走原地（%s → %s）" % [
					sel_uid,
					str(UNIT_TYPE_SUFFIXES.get(sel_type, "")),
					sel_tid,
					sel_tid,
				]
				stay_btn.tooltip_text = "空军原地出击不受压制；海军执行时将选择往返中转海域（也可直接点击当前地块）"
				stay_btn.custom_minimum_size = Vector2(0.0, 28.0)
				stay_btn.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
				stay_btn.add_theme_font_size_override("font_size", 12)
				stay_btn.add_theme_color_override("font_color", TITLE_COLOR)
				stay_btn.pressed.connect(func() -> void:
					_map.issue_stay_in_place_order()
				)
				_orders_list.add_child(stay_btn)

	for index in range(orders.size()):
		var order: Dictionary = orders[index]
		var unit_name := "%s%s" % [
			order.get("unit_id", ""),
			UNIT_TYPE_SUFFIXES.get(str(order.get("unit_type", "")), ""),
		]
		var from_tid_ord: String = str(order.get("from_tile_id", ""))
		var to_tid_ord: String = str(order.get("to_tile_id", ""))
		var summary := "%s -> %s (原地)" % [unit_name, to_tid_ord] if (not from_tid_ord.is_empty() and from_tid_ord == to_tid_ord) else "%s -> %s" % [unit_name, to_tid_ord]
		var status := str(states[index]) if (is_movement and index < states.size()) else "pending"
		var precheck_warn := ""
		if not is_movement and _map != null and _map.has_method("precheck_planning_order"):
			precheck_warn = str(_map.precheck_planning_order(order, index, orders))
		var has_warn := not precheck_warn.is_empty()

		var row := OrderRow.new()
		row.order_index = index
		row.display_text = summary
		row.drag_enabled = (not is_movement) and (not confirmed)
		row.reorder_handler = func(from_idx: int, to_idx: int) -> void:
			_map.reorder_planning_order(from_idx, to_idx)
		row.mouse_filter = Control.MOUSE_FILTER_STOP
		row.mouse_default_cursor_shape = Control.CURSOR_DRAG if row.drag_enabled else Control.CURSOR_ARROW
		var border_col := Color("ff6b6b") if has_warn else (Color("e9d5a8") if (is_movement and index == next_pending) else Color("416073"))
		var bg_col := Color("2b151c") if has_warn else Color("142838")
		row.add_theme_stylebox_override("panel", _box(bg_col, border_col, 8.0, 4.0))
		if not is_movement and not confirmed:
			row.mouse_filter = Control.MOUSE_FILTER_STOP
			row.tooltip_text = ("预检警告：%s\n右键点击取消该命令" % precheck_warn) if has_warn else "右键点击取消该命令"
			var rm_idx := index
			row.gui_input.connect(func(ev: InputEvent) -> void:
				if ev is InputEventMouseButton:
					var mb := ev as InputEventMouseButton
					if mb.button_index == MOUSE_BUTTON_RIGHT and mb.pressed:
						_map.remove_planning_order(rm_idx)
						get_viewport().set_input_as_handled()
			)
		elif has_warn:
			row.tooltip_text = "预检警告：%s" % precheck_warn
		_orders_list.add_child(row)

		var row_vbox := VBoxContainer.new()
		row_vbox.mouse_filter = Control.MOUSE_FILTER_IGNORE
		row_vbox.add_theme_constant_override("separation", 2)
		row.add_child(row_vbox)

		var hbox := HBoxContainer.new()
		hbox.mouse_filter = Control.MOUSE_FILTER_IGNORE
		hbox.add_theme_constant_override("separation", 6)
		row_vbox.add_child(hbox)

		var index_label := _label("%d." % (index + 1), 12, Color("ff8787") if has_warn else MUTED_COLOR)
		hbox.add_child(index_label)

		if is_movement and status in ["invalid", "skipped"]:
			var strike := RichTextLabel.new()
			strike.bbcode_enabled = true
			strike.fit_content = true
			strike.scroll_active = false
			strike.mouse_filter = Control.MOUSE_FILTER_IGNORE
			strike.size_flags_horizontal = Control.SIZE_EXPAND_FILL
			strike.add_theme_font_size_override("normal_font_size", 13)
			var strike_col := Color("ff8787") if status == "invalid" else Color("868e96")
			strike.add_theme_color_override("default_color", strike_col)
			strike.text = "[s]%s[/s]" % summary
			hbox.add_child(strike)
		else:
			var text_col := Color("ff8787") if has_warn else (Color("8ce99a") if (is_movement and status == "moved") else TEXT_COLOR)
			var prefix := "⚠ " if has_warn else ("✓ " if (is_movement and status == "moved") else "")
			var text_label := _label(prefix + summary, 13, text_col)
			text_label.size_flags_horizontal = Control.SIZE_EXPAND_FILL
			hbox.add_child(text_label)

		if is_movement and status == "pending":
			var can_act_row: bool = (not str(_map.active_movement_country).is_empty()) and (str(_map.selected_country_id) == str(_map.active_movement_country))
			var exec_btn := Button.new()
			exec_btn.text = "执行"
			exec_btn.disabled = not can_act_row
			var pin_v: Variant = _map.movement_pin_info.get(str(index), null) if _map != null else null
			var pin_tip: String = ""
			if pin_v is Dictionary:
				var pin_d: Dictionary = pin_v as Dictionary
				var ml: int = int(pin_d.get("must_leave", 0))
				if ml > 0:
					if bool(pin_d.get("no_command_token", false)):
						pin_tip = "（被压制需留守 %d 单位，但该军种兵牌已满，执行将被取消）" % ml
					else:
						pin_tip = "（被压制，需留守 %d 单位）" % ml
			exec_btn.tooltip_text = ("优先执行此指令" + pin_tip) if can_act_row else "等待对应回合玩家"
			exec_btn.custom_minimum_size = Vector2(40.0, 22.0)
			exec_btn.mouse_default_cursor_shape = Control.CURSOR_ARROW if exec_btn.disabled else Control.CURSOR_POINTING_HAND
			exec_btn.add_theme_font_size_override("font_size", 11)
			exec_btn.add_theme_color_override("font_color", Color("8ce99a"))
			exec_btn.pressed.connect(func() -> void:
				_map.execute_movement_order(index)
			)
			hbox.add_child(exec_btn)

		var remove_btn := Button.new()
		remove_btn.text = "×"
		if is_movement:
			var can_skip: bool = (status == "pending") and (not str(_map.active_movement_country).is_empty()) and (str(_map.selected_country_id) == str(_map.active_movement_country))
			remove_btn.visible = (status == "pending")
			remove_btn.disabled = not can_skip
			remove_btn.tooltip_text = "主动不执行此指令" if can_skip else "等待对应回合玩家"
			remove_btn.add_theme_color_override("font_color", Color("ff6b6b"))
			remove_btn.add_theme_color_override("font_hover_color", Color("ff8787"))
		else:
			remove_btn.disabled = confirmed
			remove_btn.tooltip_text = "取消指令"
		remove_btn.custom_minimum_size = Vector2(22.0, 22.0)
		remove_btn.mouse_default_cursor_shape = Control.CURSOR_ARROW if remove_btn.disabled else Control.CURSOR_POINTING_HAND
		remove_btn.add_theme_font_size_override("font_size", 13)
		remove_btn.pressed.connect(func() -> void:
			if is_movement:
				_map.skip_movement_order(index)
			else:
				_map.remove_planning_order(index)
		)
		hbox.add_child(remove_btn)
		if has_warn:
			var warn_lbl := _label(precheck_warn, 11, Color("ff8787"))
			warn_lbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
			row_vbox.add_child(warn_lbl)


func _on_match_error(message: String) -> void:
	if _battle_board != null and _battle_board.has_method("reset_pending_stance_acks"):
		_battle_board.reset_pending_stance_acks()
		if _battle_board.visible and _map != null:
			if _battle_board.has_method("sync_server_sessions"):
				_battle_board.sync_server_sessions(_map.combat_sessions)
			if _map.has_method("request_state_sync"):
				_map.request_state_sync()
	if _map != null and _map.is_solo_mode and int(_map.match_version) == 0 and (_country_picker_overlay == null or not is_instance_valid(_country_picker_overlay)):
		_show_country_picker(_make_theme())
	if not _pending_save_context.is_empty() or _map.is_loading_solo_save or (_country_picker_overlay != null and is_instance_valid(_country_picker_overlay)):
		_pending_save_context.clear()
		if _country_picker_start_btn != null and is_instance_valid(_country_picker_start_btn):
			_country_picker_start_btn.disabled = false
			_country_picker_start_btn.text = "开始游戏"
		if _country_picker_error_label != null and is_instance_valid(_country_picker_error_label):
			_country_picker_error_label.text = message
			_country_picker_error_label.visible = true
		_show_save_toast(message, true)
	elif _map.current_phase == "PLANNING" and _map.pending_turn_order_country.is_empty():
		_show_save_toast(message, true)
	if _turn_order_title != null:
		_turn_order_title.text = message


func _on_conflict_tile_selected(tile_id: String) -> void:
	if _map == null or _battle_board == null or not _map.has_method("get_battle_participants"):
		return
	var info: Dictionary = _map.get_battle_participants(tile_id)
	if info.is_empty():
		return
	if _map.has_method("get_all_country_stockpiles"):
		_battle_board.set_stockpiles(_map.get_all_country_stockpiles(), false)
	if _battle_board.has_method("set_pending_deployments"):
		_battle_board.set_pending_deployments(_map.pending_deployments, false)
	_battle_board.multiplayer_mode = true
	_battle_board.solo_hotseat = _map.is_solo_mode and not _map.solo_ai
	if _map.has_method("set_battle_overlay_active"):
		_map.set_battle_overlay_active(true)
	_map.combat_open_session(tile_id)
	_battle_board.open_battle(info["tile"], bool(info["is_sea"]), info["units"], str(_map.selected_country_id))


func _add_all_resources_panel(parent: VBoxContainer) -> void:
	_all_resources_panel = PanelContainer.new()
	_all_resources_panel.size_flags_horizontal = Control.SIZE_SHRINK_BEGIN
	_all_resources_panel.name = "AllCountriesResourcesPanel"
	_all_resources_panel.mouse_filter = Control.MOUSE_FILTER_STOP
	_all_resources_panel.custom_minimum_size = Vector2(268.0, 0.0)
	_all_resources_panel.add_theme_stylebox_override("panel", _box(PANEL_BACKGROUND, PANEL_BORDER, 10.0, 8.0))
	_all_resources_panel.visible = false
	parent.add_child(_all_resources_panel)

	var vbox := VBoxContainer.new()
	vbox.mouse_filter = Control.MOUSE_FILTER_IGNORE
	vbox.add_theme_constant_override("separation", 4)
	_all_resources_panel.add_child(vbox)

	var hdr := HBoxContainer.new()
	hdr.mouse_filter = Control.MOUSE_FILTER_IGNORE
	hdr.add_theme_constant_override("separation", 6)
	vbox.add_child(hdr)

	_all_resources_title = _label("各国资源", 12, TITLE_COLOR)
	_all_resources_title.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	hdr.add_child(_all_resources_title)

	var income_toggle := Button.new()
	income_toggle.name = "ToggleIncome"
	income_toggle.text = "预期收入"
	income_toggle.tooltip_text = "切换各国库存与下一轮预期收入"
	income_toggle.add_theme_font_size_override("font_size", 11)
	income_toggle.pressed.connect(func() -> void:
		_show_expected_income = not _show_expected_income
		income_toggle.text = "当前库存" if _show_expected_income else "预期收入"
		_refresh_all_country_resources()
	)
	hdr.add_child(income_toggle)

	_all_resources_toggle_btn = Button.new()
	_all_resources_toggle_btn.text = "收起"
	_all_resources_toggle_btn.custom_minimum_size = Vector2(44.0, 20.0)
	_all_resources_toggle_btn.add_theme_font_size_override("font_size", 11)
	_all_resources_toggle_btn.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	_all_resources_toggle_btn.pressed.connect(func() -> void:
		_all_resources_collapsed = not _all_resources_collapsed
		if _all_resources_list != null:
			_all_resources_list.visible = not _all_resources_collapsed
		_all_resources_toggle_btn.text = "展开" if _all_resources_collapsed else "收起"
	)
	hdr.add_child(_all_resources_toggle_btn)

	_all_resources_list = VBoxContainer.new()
	_all_resources_list.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_all_resources_list.add_theme_constant_override("separation", 3)
	vbox.add_child(_all_resources_list)


func _get_country_phase_status(cid: String) -> Dictionary:
	if _map == null:
		return {"show": false, "done": false, "active": false, "badge": "", "tip": ""}
	var phase: String = str(_map.current_phase)
	match phase:
		"PLANNING":
			var pending_pick: String = str(_map.pending_turn_order_country)
			if pending_pick.is_empty():
				var done: bool = _map.has_method("is_country_planning_confirmed") and bool(_map.is_country_planning_confirmed(cid))
				return {
					"show": true,
					"done": done,
					"active": false,
					"badge": "✓" if done else "待",
					"tip": "已完成战略规划" if done else "未完成战略规划",
				}
			var picked: bool = (_map.turn_order as Array).has(cid)
			var is_picking: bool = (cid == pending_pick)
			return {
				"show": true,
				"done": picked,
				"active": is_picking,
				"badge": "✓" if picked else ("选" if is_picking else "待"),
				"tip": "已选定行动顺位" if picked else ("正在选择顺位" if is_picking else "等待选择顺位"),
			}
		"MOVEMENT":
			var is_acting: bool = str(_map.active_movement_country) == cid
			var done_mv: bool = _map.completed_movement_countries.has(cid)
			return {
				"show": true,
				"done": done_mv,
				"active": is_acting,
				"badge": "✓" if done_mv else ("动" if is_acting else "待"),
				"tip": "本轮移动指令已全部完成" if done_mv else ("当前正在执行移动" if is_acting else "尚有待执行移动指令"),
			}
		"CARRIER_AIRCRAFT", "COMBAT", "REFIT_DEPLOY", "MORALE", "PRODUCTION":
			var phase_name: String = str(PHASE_LABELS.get(phase, phase))
			var confs: Array = _map.phase_confirmations
			var done_p: bool = confs.has(cid)
			return {
				"show": true,
				"done": done_p,
				"active": false,
				"badge": "✓" if done_p else "待",
				"tip": "已完成%s阶段" % phase_name if done_p else "未完成%s阶段" % phase_name,
			}
		_:
			return {"show": false, "done": false, "active": false, "badge": "", "tip": ""}


func _refresh_all_country_resources() -> void:
	if _map == null or _all_resources_panel == null or _all_resources_list == null:
		return
	if not _map.has_method("get_all_country_stockpiles"):
		return
	var all_sp: Dictionary = _map.get_all_country_stockpiles()
	if all_sp.is_empty():
		_all_resources_panel.visible = false
		_all_resources_sig = ""
		return
	_all_resources_panel.visible = true

	var preferred_order: Array[String] = ["GER", "ITA", "JPN", "SOV", "UK", "USA", "CHN"]
	var ordered_cids: Array[String] = []
	for cid in preferred_order:
		if all_sp.has(cid):
			ordered_cids.append(cid)
	for k in all_sp.keys():
		var ks: String = str(k)
		if not ordered_cids.has(ks):
			ordered_cids.append(ks)

	var status_by_cid: Dictionary = {}
	var show_status: bool = false
	var done_count: int = 0
	for cid in ordered_cids:
		var st_info: Dictionary = _get_country_phase_status(cid)
		status_by_cid[cid] = st_info
		if bool(st_info.get("show", false)):
			show_status = true
			if bool(st_info.get("done", false)):
				done_count += 1

	var sel_cid: String = str(_map.selected_country_id)
	var phase_key: String = str(_map.current_phase)
	var sig_rows: Array = [phase_key, sel_cid, _show_expected_income, show_status, done_count]
	for cid in ordered_cids:
		var sp_sig: Variant = _map.get_country_income(cid) if _show_expected_income else all_sp.get(cid, {})
		var m_sig: Dictionary = _map.get_country_morale(cid)
		sig_rows.append([
			cid,
			sp_sig,
			int(m_sig.get("medals", 0)),
			str(_map.country_player_names.get(cid, "")),
			status_by_cid.get(cid, {}),
		])
	var next_res_sig := JSON.stringify(sig_rows)
	if next_res_sig == _all_resources_sig:
		return
	_all_resources_sig = next_res_sig

	for ch in _all_resources_list.get_children():
		_all_resources_list.remove_child(ch)
		ch.queue_free()

	if _all_resources_title != null:
		var phase_lbl: String = str(PHASE_LABELS.get(phase_key, phase_key))
		var title := "预期收入" if _show_expected_income else "各国资源"
		_all_resources_title.text = title + (" · %s %d/%d" % [phase_lbl, done_count, ordered_cids.size()] if show_status else "")

	for cid in ordered_cids:
		var sp_v: Variant = _map.get_country_income(cid) if _show_expected_income else all_sp.get(cid, {})
		var sp: Dictionary = sp_v if sp_v is Dictionary else {}
		var morale: Dictionary = _map.get_country_morale(cid)
		var oil_v: int = int(sp.get("oil", 0))
		var iron_v: int = int(sp.get("iron", 0))
		var osr_v: int = int(sp.get("osr", 0))
		var medal_v: int = int(morale.get("medals", 0))
		var st_info: Dictionary = status_by_cid.get(cid, {})
		var st_done: bool = bool(st_info.get("done", false))
		var st_active: bool = bool(st_info.get("active", false))

		var is_sel: bool = (cid == sel_cid)
		var row_panel := PanelContainer.new()
		row_panel.mouse_filter = Control.MOUSE_FILTER_IGNORE
		var bg_c: Color = Color("1b354b") if is_sel else Color("0f2030b8")
		var bd_c: Color = Color("e9d5a8") if is_sel else (Color("74c0fc") if st_active else (Color("51cf66") if st_done else Color("2c4557")))
		row_panel.add_theme_stylebox_override("panel", _box(bg_c, bd_c, 6.0, 3.0))
		_all_resources_list.add_child(row_panel)

		var row := HBoxContainer.new()
		row.mouse_filter = Control.MOUSE_FILTER_IGNORE
		row.add_theme_constant_override("separation", 6)
		row_panel.add_child(row)

		var flag := _make_country_flag(cid, Vector2(20.0, 12.0))
		flag.size_flags_vertical = Control.SIZE_SHRINK_CENTER
		row.add_child(flag)

		var cname: String = str(UNIT_SYMBOLS.COUNTRY_NAMES.get(cid, cid))
		var name_lbl := _label(cname, 11, TITLE_COLOR if is_sel else TEXT_COLOR)
		name_lbl.custom_minimum_size = Vector2(40.0, 0.0)
		row.add_child(name_lbl)
		if _map.country_player_names.has(cid):
			var player_name := str(_map.country_player_names[cid])
			var player_lbl := _label(player_name.replace("\n", " ").replace("\r", " "), 11, MUTED_COLOR)
			player_lbl.custom_minimum_size.x = 76.0
			player_lbl.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
			player_lbl.mouse_filter = Control.MOUSE_FILTER_PASS
			player_lbl.tooltip_text = player_name
			row.add_child(player_lbl)

		var stat_items: Array = [
			[STOCKPILE_ICONS[0][2], oil_v, Color("ff8787")],
			[STOCKPILE_ICONS[1][2], iron_v, Color("74c0fc")],
			[STOCKPILE_ICONS[2][2], osr_v, Color("ffd43b")],
		]
		if not _show_expected_income:
			stat_items.append([STOCKPILE_ICONS[3][2], medal_v, Color("e9d5a8")])
		for item in stat_items:
			var pair := HBoxContainer.new()
			pair.mouse_filter = Control.MOUSE_FILTER_IGNORE
			pair.add_theme_constant_override("separation", 2)
			pair.custom_minimum_size = Vector2(36.0, 0.0)
			row.add_child(pair)

			var icon := TextureRect.new()
			icon.texture = item[0] as Texture2D
			icon.custom_minimum_size = Vector2(13.0, 13.0)
			icon.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
			icon.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
			icon.size_flags_vertical = Control.SIZE_SHRINK_CENTER
			icon.mouse_filter = Control.MOUSE_FILTER_IGNORE
			pair.add_child(icon)

			var val_lbl := _label(str(int(item[1])), 11, item[2] as Color)
			pair.add_child(val_lbl)

		if show_status:
			var badge_txt: String = str(st_info.get("badge", ""))
			var badge_col: Color = Color("8ce99a") if st_done else (Color("74c0fc") if st_active else Color("ffd43b"))
			var st_lbl := _label(badge_txt, 11, badge_col)
			st_lbl.custom_minimum_size = Vector2(18.0, 0.0)
			st_lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
			st_lbl.mouse_filter = Control.MOUSE_FILTER_PASS
			st_lbl.tooltip_text = "%s：%s" % [cname, str(st_info.get("tip", ""))]
			row.add_child(st_lbl)


func _refresh_stockpile(country_id: String) -> void:
	var stockpile: Dictionary = _map.get_country_stockpile(country_id)
	var morale: Dictionary = _map.get_country_morale(country_id)
	for resource_id in _stockpile_amounts:
		var amount: Label = _stockpile_amounts[resource_id]
		var val := int(morale.get("medals", 0)) if resource_id == "medals" else (
			int(morale.get("relief", stockpile.get("relief", 0))) if resource_id == "relief" else int(stockpile.get(resource_id, 0))
		)
		amount.text = "%d" % val
		amount.add_theme_font_size_override("font_size", mini(19, floori(44.0 / amount.text.length())))
	var income: Dictionary = _map.get_country_income(country_id) if _map.has_method("get_country_income") else {}
	for rkey in _income_amounts:
		var inc_lbl: Label = _income_amounts[rkey]
		var inc_val: int = int(income.get(rkey, 0))
		inc_lbl.text = "+%d" % inc_val
		inc_lbl.add_theme_color_override("font_color", Color("8ce99a") if inc_val > 0 else MUTED_COLOR)
	if _command_tokens_lbl != null and _map.has_method("get_command_tokens"):
		var ct: Dictionary = _map.get_command_tokens(country_id)
		if ct.is_empty():
			_command_tokens_lbl.text = ""
		else:
			var a_info: Variant = ct.get("army", {})
			var f_info: Variant = ct.get("air_force", {})
			var n_info: Variant = ct.get("navy", {})
			var a_u: int = int(a_info.get("used", 0)) if a_info is Dictionary else 0
			var a_l: int = int(a_info.get("limit", 0)) if a_info is Dictionary else 0
			var f_u: int = int(f_info.get("used", 0)) if f_info is Dictionary else 0
			var f_l: int = int(f_info.get("limit", 0)) if f_info is Dictionary else 0
			var n_u: int = int(n_info.get("used", 0)) if n_info is Dictionary else 0
			var n_l: int = int(n_info.get("limit", 0)) if n_info is Dictionary else 0
			_command_tokens_lbl.text = "｜ 兵牌 陆%d/%d 空%d/%d 海%d/%d" % [a_u, a_l, f_u, f_l, n_u, n_l]
			var any_full: bool = (a_l > 0 and a_u >= a_l) or (f_l > 0 and f_u >= f_l) or (n_l > 0 and n_u >= n_l)
			_command_tokens_lbl.add_theme_color_override("font_color", Color("ffd43b") if any_full else MUTED_COLOR)
			_command_tokens_lbl.tooltip_text = "指挥兵牌（已用/上限）：陆军 %d/%d（余%d），空军 %d/%d（余%d），海军 %d/%d（余%d）。达上限后无法新建或拆分同军种部队。" % [
				a_u, a_l, maxi(0, a_l - a_u),
				f_u, f_l, maxi(0, f_l - f_u),
				n_u, n_l, maxi(0, n_l - n_u),
			]


func _refresh_turn_order_slots() -> void:
	if _map == null or _turn_order_slots.is_empty():
		return
	var enabled_count: int = _map.player_count
	var slots_data: Array = _map.turn_order
	var pending_country: String = _map.pending_turn_order_country
	for index in range(_turn_order_slots.size()):
		var slot := _turn_order_slots[index]
		for child in slot.get_children():
			slot.remove_child(child)
			child.queue_free()

		var enabled := index < enabled_count
		if not enabled:
			slot.mouse_filter = Control.MOUSE_FILTER_IGNORE
			slot.mouse_default_cursor_shape = Control.CURSOR_ARROW
			slot.add_theme_stylebox_override("panel", _box(Color("0b1520"), Color("223442"), 0.0, 0.0))
			continue

		var occupant: Variant = slots_data[index] if index < slots_data.size() else null
		var can_pick: bool = (
			not pending_country.is_empty()
			and occupant == null
			and pending_country == _map.selected_country_id
		)
		slot.mouse_filter = Control.MOUSE_FILTER_STOP if can_pick else Control.MOUSE_FILTER_IGNORE
		slot.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND if can_pick else Control.CURSOR_ARROW
		var border_color := Color("e9d5a8") if can_pick else Color("547182")
		slot.add_theme_stylebox_override("panel", _box(Color("142838"), border_color, 2.0, 2.0))
		if occupant is String and not occupant.is_empty():
			var flag := _make_country_flag(occupant, Vector2(36.0, 24.0))
			flag.size_flags_horizontal = Control.SIZE_SHRINK_CENTER
			flag.size_flags_vertical = Control.SIZE_SHRINK_CENTER
			slot.add_child(flag)


func _add_stockpile(parent: HBoxContainer) -> void:
	_player_resources_box = VBoxContainer.new()
	_player_resources_box.name = "PlayerResourcesBox"
	_player_resources_box.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_player_resources_box.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	_player_resources_box.add_theme_constant_override("separation", 3)
	_player_resources_box.hide()
	parent.add_child(_player_resources_box)

	_player_stockpile = HBoxContainer.new()
	_player_stockpile.name = "PlayerStockpile"
	_player_stockpile.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_player_stockpile.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	_player_stockpile.add_theme_constant_override("separation", 9)
	_player_stockpile.hide()
	_player_resources_box.add_child(_player_stockpile)

	var number_font := FontVariation.new()
	number_font.base_font = ThemeDB.fallback_font
	number_font.variation_embolden = 0.9
	for resource in STOCKPILE_ICONS:
		var entry := HBoxContainer.new()
		entry.name = resource[0]
		entry.mouse_filter = Control.MOUSE_FILTER_PASS
		entry.tooltip_text = resource[1]
		_player_stockpile.add_child(entry)

		var icon := TextureRect.new()
		var tex: Texture2D = resource[2] as Texture2D
		if tex == null and str(resource[0]) == "relief":
			if ResourceLoader.exists("res://assets/resources/relief.png"):
				tex = load("res://assets/resources/relief.png") as Texture2D
			if tex == null:
				var abs_path := ProjectSettings.globalize_path("res://assets/resources/relief.png")
				var img := Image.load_from_file(abs_path)
				if img != null and not img.is_empty():
					tex = ImageTexture.create_from_image(img)
		icon.texture = tex
		icon.texture_filter = CanvasItem.TEXTURE_FILTER_LINEAR_WITH_MIPMAPS
		icon.custom_minimum_size = Vector2(34.0, 34.0)
		icon.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
		icon.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
		icon.mouse_filter = Control.MOUSE_FILTER_IGNORE
		entry.add_child(icon)

		var amount := _label("0", 19, Color.WHITE)
		amount.accessibility_name = resource[1]
		amount.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
		amount.vertical_alignment = VERTICAL_ALIGNMENT_CENTER
		amount.add_theme_font_override("font", number_font)
		amount.add_theme_color_override("font_outline_color", Color("07111e"))
		amount.add_theme_constant_override("outline_size", 4)
		icon.add_child(amount)
		amount.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
		_stockpile_amounts[resource[0]] = amount

	_player_income_row = HBoxContainer.new()
	_player_income_row.name = "PlayerExpectedIncome"
	_player_income_row.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_player_income_row.add_theme_constant_override("separation", 8)
	_player_income_row.hide()
	_player_resources_box.add_child(_player_income_row)

	var inc_title := _label("预计收入", 11, MUTED_COLOR)
	inc_title.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	_player_income_row.add_child(inc_title)

	for inc_def in [["oil", "预计石油收入"], ["iron", "预计钢铁收入"], ["osr", "预计民用物资收入"]]:
		var rk: String = str(inc_def[0])
		var tip: String = str(inc_def[1])
		var item := HBoxContainer.new()
		item.mouse_filter = Control.MOUSE_FILTER_PASS
		item.tooltip_text = tip
		item.add_theme_constant_override("separation", 3)
		_player_income_row.add_child(item)

		var ico := TextureRect.new()
		ico.texture = RES_HUD_ICONS.get(rk) as Texture2D
		ico.texture_filter = CanvasItem.TEXTURE_FILTER_LINEAR_WITH_MIPMAPS
		ico.custom_minimum_size = Vector2(14.0, 14.0)
		ico.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
		ico.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
		ico.size_flags_vertical = Control.SIZE_SHRINK_CENTER
		ico.mouse_filter = Control.MOUSE_FILTER_IGNORE
		item.add_child(ico)

		var val_lbl := _label("+0", 12, MUTED_COLOR)
		val_lbl.size_flags_vertical = Control.SIZE_SHRINK_CENTER
		item.add_child(val_lbl)
		_income_amounts[rk] = val_lbl

	_command_tokens_lbl = _label("", 11, MUTED_COLOR)
	_command_tokens_lbl.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	_command_tokens_lbl.mouse_filter = Control.MOUSE_FILTER_PASS
	_player_income_row.add_child(_command_tokens_lbl)


func _process(delta: float) -> void:
	_update_coordinates()
	if _orders_panel != null:
		var active_hl := _is_orders_action_incomplete()
		if active_hl:
			_orders_highlight_phase = fmod(_orders_highlight_phase + delta * 2.8, TAU)
			if not _orders_highlight_was_active:
				_orders_highlight_was_active = true
				_orders_highlight_redraw_accum = 0.0
				_orders_panel.queue_redraw()
			else:
				_orders_highlight_redraw_accum += delta
				if _orders_highlight_redraw_accum >= 0.04:
					_orders_highlight_redraw_accum = 0.0
					_orders_panel.queue_redraw()
		elif _orders_highlight_was_active:
			_orders_highlight_was_active = false
			_orders_highlight_redraw_accum = 0.0
			_orders_panel.queue_redraw()


func _is_orders_action_incomplete() -> bool:
	if _orders_panel == null or not _orders_panel.visible or _map == null:
		return false
	var my_cid := str(_map.selected_country_id)
	if my_cid.is_empty():
		return false
	var phase := str(_map.current_phase)
	match phase:
		"PLANNING":
			if not _map.pending_turn_order_country.is_empty():
				return str(_map.pending_turn_order_country) == my_cid
			return not _map.is_planning_confirmed()
		"MOVEMENT":
			return str(_map.active_movement_country) == my_cid
		"CARRIER_AIRCRAFT", "COMBAT", "REFIT_DEPLOY", "MORALE", "PRODUCTION":
			return not _map.phase_confirmations.has(my_cid)
	return false


func _draw_orders_panel_highlight() -> void:
	if not _is_orders_action_incomplete():
		return
	var sz := _orders_panel.size
	if sz.x < 16.0 or sz.y < 16.0:
		return
	var inset := 1.5
	var x0 := inset
	var y0 := inset
	var x1 := sz.x - inset
	var y1 := sz.y - inset
	var r := minf(12.0, minf(x1 - x0, y1 - y0) * 0.5)
	var pts := PackedVector2Array()
	var arc_steps := 6
	var corners := [
		[Vector2(x1 - r, y0 + r), -PI * 0.5, 0.0],
		[Vector2(x1 - r, y1 - r), 0.0, PI * 0.5],
		[Vector2(x0 + r, y1 - r), PI * 0.5, PI],
		[Vector2(x0 + r, y0 + r), PI, PI * 1.5],
	]
	for c in corners:
		var center: Vector2 = c[0]
		var a0: float = c[1]
		var a1: float = c[2]
		for i in range(arc_steps + 1):
			var ang := lerpf(a0, a1, float(i) / float(arc_steps))
			pts.append(center + Vector2(cos(ang), sin(ang)) * r)
	pts.append(pts[0])

	var dash_len := 12.0
	var gap_len := 8.0
	var cycle := dash_len + gap_len
	var dist_acc := 0.0
	var breath := 0.5 + 0.5 * sin(_orders_highlight_phase)
	var glow_col := Color(1.0, 0.83, 0.23, lerpf(0.08, 0.42, breath))
	var dash_col := Color(1.0, 0.83, 0.23, lerpf(0.45, 1.0, breath))
	var glow_w := lerpf(3.2, 6.2, breath)
	for i in range(pts.size() - 1):
		var a := pts[i]
		var b := pts[i + 1]
		var seg_len := a.distance_to(b)
		if seg_len <= 0.001:
			continue
		var dir := (b - a) / seg_len
		var pos := 0.0
		while pos < seg_len:
			var cycle_pos := fposmod(dist_acc + pos, cycle)
			if cycle_pos < dash_len:
				var take := minf(dash_len - cycle_pos, seg_len - pos)
				var p0 := a + dir * pos
				var p1 := a + dir * (pos + take)
				_orders_panel.draw_line(p0, p1, glow_col, glow_w, true)
				_orders_panel.draw_line(p0, p1, dash_col, 2.2, true)
				pos += take
			else:
				var skip := minf(cycle - cycle_pos, seg_len - pos)
				pos += skip
		dist_acc += seg_len


func _update_coordinates() -> void:
	var text := COORDINATE_PLACEHOLDER
	if _map != null and _map.has_method("get_coordinate_under_mouse"):
		var lon_lat: Vector2 = _map.get_coordinate_under_mouse()
		if lon_lat.is_finite():
			text = "坐标 [%.4f, %.4f]" % [lon_lat.x, lon_lat.y]
	if _coordinate_label.text != text:
		_coordinate_label.text = text


func on_tile_selected(info: Dictionary) -> void:
	_selected_info = info
	if not info.is_empty() and _sfx != null:
		_sfx.play("tile_select")
	_refresh_tile_info()
	if _map != null and str(_map.current_phase) == "REFIT_DEPLOY":
		_refresh_orders_list()


func on_tile_hovered(info: Dictionary) -> void:
	_hovered_info = info
	_refresh_tile_info()


func _refresh_tile_info() -> void:
	var active := _hovered_info if not _hovered_info.is_empty() else _selected_info
	var neighbors := PackedStringArray(active.get("neighbors", []))
	_tile_neighbors_label.visible = not neighbors.is_empty()
	_tile_neighbors_label.text = "相邻地块  " + ", ".join(neighbors)
	var by_country: Dictionary = {}
	var country_order: Array[String] = []
	for unit_v in active.get("units", []):
		if not (unit_v is Dictionary):
			continue
		var unit: Dictionary = unit_v
		if bool(unit.get("is_pending_production", false)):
			continue
		var cid: String = str(unit.get("country_id", ""))
		if cid.is_empty():
			continue
		var st_v: Variant = unit.get("strength", {})
		if not (st_v is Dictionary):
			continue
		var st_dict: Dictionary = st_v
		if not by_country.has(cid):
			by_country[cid] = {}
			country_order.append(cid)
		var agg: Dictionary = by_country[cid]
		for troop_k in st_dict.keys():
			var tr: String = str(troop_k)
			var cnt: int = int(st_dict.get(troop_k, 0))
			if cnt > 0:
				agg[tr] = int(agg.get(tr, 0)) + cnt

	if _tile_units_box != null:
		for ch in _tile_units_box.get_children():
			_tile_units_box.remove_child(ch)
			ch.queue_free()
		var troop_order: Array[String] = ["inf", "art", "arm", "ftr", "bmr", "BB", "CV", "CR", "SS"]
		var has_units_rows: bool = false
		for cid in country_order:
			var agg: Dictionary = by_country[cid]
			var ordered_troops: Array[String] = []
			for tr in troop_order:
				if int(agg.get(tr, 0)) > 0:
					ordered_troops.append(tr)
			for k in agg.keys():
				var ks: String = str(k)
				if not ordered_troops.has(ks) and int(agg.get(ks, 0)) > 0:
					ordered_troops.append(ks)
			if ordered_troops.is_empty():
				continue
			has_units_rows = true
			var row := HFlowContainer.new()
			row.mouse_filter = Control.MOUSE_FILTER_IGNORE
			row.add_theme_constant_override("h_separation", 6)
			row.add_theme_constant_override("v_separation", 3)
			_tile_units_box.add_child(row)

			var flag := _make_country_flag(cid, Vector2(20.0, 12.0))
			flag.size_flags_vertical = Control.SIZE_SHRINK_CENTER
			flag.tooltip_text = str(UNIT_SYMBOLS.COUNTRY_NAMES.get(cid, cid))
			row.add_child(flag)

			for tr in ordered_troops:
				var cnt: int = int(agg.get(tr, 0))
				var chip := HBoxContainer.new()
				chip.mouse_filter = Control.MOUSE_FILTER_IGNORE
				chip.add_theme_constant_override("separation", 2)
				row.add_child(chip)

				var badge := TroopBadgeIcon.new()
				badge.country_id = cid
				badge.troop = tr
				badge.custom_minimum_size = Vector2(20.0, 16.0)
				badge.size_flags_vertical = Control.SIZE_SHRINK_CENTER
				badge.tooltip_text = "%s %s ×%d" % [
					str(UNIT_SYMBOLS.COUNTRY_NAMES.get(cid, cid)),
					str(UNIT_SYMBOLS.TROOP_NAMES.get(tr, tr)),
					cnt,
				]
				chip.add_child(badge)

				var cnt_lbl := _label("×%d" % cnt, 11, TEXT_COLOR)
				cnt_lbl.size_flags_vertical = Control.SIZE_SHRINK_CENTER
				chip.add_child(cnt_lbl)
		_tile_units_box.visible = has_units_rows
	if active.is_empty():
		_tile_id_label.text = "WARROOM 地图"
		_tile_name_label.text = "点击或悬停地块查看"
		_tile_meta_label.text = "共 191 个战略地块与海域"
		return

	var id := str(active.get("id", ""))
	var name_zh := str(active.get("name_zh", ""))
	var name_en := str(active.get("name", ""))
	var faction := str(active.get("faction", ""))
	var kind := str(active.get("kind", ""))

	_tile_id_label.text = id
	_tile_name_label.text = "%s (%s)" % [name_zh, name_en] if name_en != "" and name_en != name_zh else name_zh
	var faction_zh := str(FACTION_LABELS.get(faction, faction))
	var kind_zh := str(KIND_LABELS.get(kind, kind))
	var prefix := "已选中" if _hovered_info.is_empty() or active == _selected_info else "预览"
	var status_parts: Array[String] = ["%s · %s · %s" % [prefix, faction_zh, kind_zh]]
	var bombs := int(active.get("bomb_tokens", 0))
	if bombs > 0:
		status_parts.append("轰炸-%d" % bombs)
	if bool(active.get("railway_disabled", false)):
		status_parts.append("铁路中断")
	if bool(active.get("port_disabled", false)):
		status_parts.append("无港口优势")
	_tile_meta_label.text = " · ".join(status_parts)


func _add_top_strip(parent: VBoxContainer) -> void:
	var panel := PanelContainer.new()
	panel.name = "TopStrip"
	panel.mouse_filter = Control.MOUSE_FILTER_PASS
	var strip_style := _box(PANEL_BACKGROUND, PANEL_BORDER, 10.0, 8.0)
	strip_style.set_corner_radius_all(0)
	panel.add_theme_stylebox_override("panel", strip_style)
	parent.add_child(panel)

	var lines := VBoxContainer.new()
	lines.mouse_filter = Control.MOUSE_FILTER_IGNORE
	lines.add_theme_constant_override("separation", 7)
	panel.add_child(lines)

	var order_row := HBoxContainer.new()
	order_row.mouse_filter = Control.MOUSE_FILTER_IGNORE
	lines.add_child(order_row)

	var player := HBoxContainer.new()
	player.mouse_filter = Control.MOUSE_FILTER_IGNORE
	player.custom_minimum_size.x = 240.0
	player.add_theme_constant_override("separation", 7)
	order_row.add_child(player)

	_player_flag_slot = CenterContainer.new()
	_player_flag_slot.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_player_flag_slot.custom_minimum_size.x = 66.0
	player.add_child(_player_flag_slot)

	_add_stockpile(player)

	var order := VBoxContainer.new()
	order.name = "TurnOrder"
	order.mouse_filter = Control.MOUSE_FILTER_IGNORE
	order.add_theme_constant_override("separation", 3)
	order.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	order_row.add_child(order)

	var settings_area := HBoxContainer.new()
	settings_area.mouse_filter = Control.MOUSE_FILTER_IGNORE
	settings_area.custom_minimum_size.x = player.custom_minimum_size.x
	settings_area.alignment = BoxContainer.ALIGNMENT_END
	settings_area.add_theme_constant_override("separation", 8)
	order_row.add_child(settings_area)

	_switch_country_bar = HBoxContainer.new()
	_switch_country_bar.name = "SwitchCountryBar"
	_switch_country_bar.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_switch_country_bar.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	_switch_country_bar.add_theme_constant_override("separation", 4)
	_switch_country_bar.hide()
	settings_area.add_child(_switch_country_bar)

	var silhouette_btn := Button.new()
	silhouette_btn.name = "SilhouetteModeButton"
	silhouette_btn.text = "剪影" if UNIT_SYMBOLS.use_silhouette_mode else "符号"
	silhouette_btn.tooltip_text = "切换兵牌显示模式：剪影 / 北约符号"
	silhouette_btn.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	silhouette_btn.custom_minimum_size = Vector2(52.0, 28.0)
	silhouette_btn.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	silhouette_btn.add_theme_font_size_override("font_size", 13)
	silhouette_btn.pressed.connect(func() -> void: _toggle_silhouette_mode(silhouette_btn))
	settings_area.add_child(silhouette_btn)

	var settings := MenuButton.new()
	settings.name = "UnitDisplaySettings"
	settings.text = "显示"
	settings.tooltip_text = "兵牌显示方式（自动 / 部队 / 堆叠）"
	settings.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	settings.custom_minimum_size.x = _player_flag_slot.custom_minimum_size.x
	settings.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	settings_area.add_child(settings)

	var display_modes := settings.get_popup()
	var mode_entries := [
		["自动（远部队 / 近堆叠）", "auto"],
		["部队兵牌", "formation"],
		["堆叠兵牌", "stacked"],
	]
	for idx in range(mode_entries.size()):
		display_modes.add_radio_check_item(mode_entries[idx][0], idx)
		display_modes.set_item_metadata(idx, mode_entries[idx][1])
	display_modes.set_item_checked(0, true)
	display_modes.id_pressed.connect(func(id: int) -> void:
		for idx in range(display_modes.item_count):
			display_modes.set_item_checked(idx, idx == id)
		_map.set_unit_display_mode(str(display_modes.get_item_metadata(id)))
	)

	_game_menu = MenuButton.new()
	_game_menu.name = "GameMenu"
	_game_menu.text = "菜单 ☰"
	_game_menu.tooltip_text = "存档 / 返回主界面"
	_game_menu.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	_game_menu.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	settings_area.add_child(_game_menu)
	var game_popup: PopupMenu = _game_menu.get_popup()
	game_popup.add_item("存档…", 0)
	game_popup.add_item("快速存档  (F5)", 1)
	if _map != null and _map.is_multiplayer_match:
		game_popup.add_item("选择或接管国家…", 3)
	game_popup.add_check_item("全屏  (F11)", 4)
	if Engine.is_embedded_in_editor() or get_window().is_embedded():
		game_popup.set_item_disabled(game_popup.get_item_index(4), true)
		game_popup.set_item_text(game_popup.get_item_index(4), "全屏（请在独立窗口运行）")
	game_popup.about_to_popup.connect(func() -> void:
		game_popup.set_item_checked(game_popup.get_item_index(4), WINDOW_MODE.is_fullscreen(get_window()))
	)
	game_popup.add_separator()
	game_popup.add_item("投降…", 5)
	game_popup.add_item("返回主界面", 2)
	game_popup.id_pressed.connect(func(id: int) -> void:
		match id:
			0:
				_show_save_game_dialog()
			1:
				_quick_save()
			2:
				_show_return_menu_confirm()
			3:
				_show_rejoin_picker()
			4:
				WINDOW_MODE.toggle(get_window())
			5:
				_show_surrender_vote(str(_map.selected_country_id))
	)
	_refresh_save_menu_state()

	var slots := HBoxContainer.new()
	slots.name = "Slots"
	slots.mouse_filter = Control.MOUSE_FILTER_IGNORE
	slots.alignment = BoxContainer.ALIGNMENT_CENTER
	slots.add_theme_constant_override("separation", 7)
	order.add_child(slots)

	_turn_order_slots.clear()
	var slot_style := _box(Color("142838"), Color("547182"), 0.0, 0.0)
	for slot_index in range(TURN_ORDER_SLOTS):
		var slot := PanelContainer.new()
		slot.name = "Slot%d" % (slot_index + 1)
		slot.mouse_filter = Control.MOUSE_FILTER_IGNORE
		slot.custom_minimum_size = Vector2(42.0, 30.0)
		slot.add_theme_stylebox_override("panel", slot_style)
		slot.gui_input.connect(func(event: InputEvent) -> void:
			if event is InputEventMouseButton:
				var mb := event as InputEventMouseButton
				if mb.button_index == MOUSE_BUTTON_LEFT and mb.pressed and _map != null:
					_map.pick_turn_order_slot(slot_index)
		)
		slots.add_child(slot)
		_turn_order_slots.append(slot)

	_turn_order_title = _label("TURN ORDER", 14, TITLE_COLOR)
	_turn_order_title.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	order.add_child(_turn_order_title)

	_status_stress_label = _label("压力 0/6", 12, TITLE_COLOR)
	_status_stress_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	order.add_child(_status_stress_label)

	var quick_btns := HBoxContainer.new()
	quick_btns.alignment = BoxContainer.ALIGNMENT_CENTER
	quick_btns.add_theme_constant_override("separation", 6)
	order.add_child(quick_btns)

	_round_orders_btn = Button.new()
	_round_orders_btn.text = "指令 (0)"
	_round_orders_btn.tooltip_text = "回看本轮已完成移动的国家指令与竞价"
	_round_orders_btn.custom_minimum_size = Vector2(78.0, 24.0)
	_round_orders_btn.add_theme_font_size_override("font_size", 11)
	_round_orders_btn.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	_round_orders_btn.pressed.connect(func() -> void:
		if _round_orders_panel != null:
			_round_orders_panel.visible = not _round_orders_panel.visible
			if _round_orders_panel.visible:
				if _battle_report_panel != null:
					_battle_report_panel.visible = false
				if _sfx != null:
					_sfx.play("ui_open")
				_animate_popup_in(_round_orders_panel)
			elif _sfx != null:
				_sfx.play("ui_close")
			_refresh_round_orders()
	)
	quick_btns.add_child(_round_orders_btn)

	_battle_report_btn = Button.new()
	_battle_report_btn.text = "战报 (0)"
	_battle_report_btn.custom_minimum_size = Vector2(78.0, 24.0)
	_battle_report_btn.add_theme_font_size_override("font_size", 11)
	_battle_report_btn.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	_battle_report_btn.pressed.connect(func() -> void:
		if _battle_report_panel != null:
			_battle_report_panel.visible = not _battle_report_panel.visible
			if _battle_report_panel.visible:
				if _round_orders_panel != null:
					_round_orders_panel.visible = false
				if _sfx != null:
					_sfx.play("ui_open")
				_animate_popup_in(_battle_report_panel)
			elif _sfx != null:
				_sfx.play("ui_close")
			_refresh_battle_reports()
	)
	quick_btns.add_child(_battle_report_btn)

	_ai_usage_dialog = AcceptDialog.new()
	_ai_usage_dialog.title = "本局 AI 用量"
	add_child(_ai_usage_dialog)
	_ai_usage_button = Button.new()
	_ai_usage_button.name = "AIUsage"
	_ai_usage_button.hide()
	_ai_usage_button.tooltip_text = "点击查看 Token、费用和预算明细"
	_ai_usage_button.add_theme_font_size_override("font_size", 12)
	_ai_usage_button.pressed.connect(func() -> void: _ai_usage_dialog.popup_centered())
	order.add_child(_ai_usage_button)

	var details := VBoxContainer.new()
	details.mouse_filter = Control.MOUSE_FILTER_IGNORE
	details.add_theme_constant_override("separation", 7)
	details.hide()
	lines.add_child(details)
	panel.mouse_entered.connect(details.show)
	panel.mouse_exited.connect(details.hide)

	var divider := HSeparator.new()
	divider.mouse_filter = Control.MOUSE_FILTER_IGNORE
	var divider_style := StyleBoxLine.new()
	divider_style.color = PANEL_BORDER
	divider.add_theme_stylebox_override("separator", divider_style)
	details.add_child(divider)

	var stages := HBoxContainer.new()
	stages.name = "Stages"
	stages.mouse_filter = Control.MOUSE_FILTER_IGNORE
	stages.add_theme_constant_override("separation", 5)
	details.add_child(stages)

	_status_stage_cells.clear()
	_status_stage_flags.clear()
	for index in range(STATUS_STAGES.size()):
		if index > 0:
			var arrow := _label("›", 18, MUTED_COLOR)
			arrow.vertical_alignment = VERTICAL_ALIGNMENT_CENTER
			stages.add_child(arrow)

		var cell := PanelContainer.new()
		var background: Color = STATUS_STAGES[index][2]
		var text_color := Color("16232e") if background.get_luminance() > 0.26 else Color("ffffff")
		cell.name = "Stage%d" % (index + 1)
		cell.mouse_filter = Control.MOUSE_FILTER_IGNORE
		cell.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		cell.add_theme_stylebox_override("panel", _box(background, PANEL_BORDER, 6.0, 5.0))
		stages.add_child(cell)
		_status_stage_cells.append(cell)

		var headings := VBoxContainer.new()
		headings.mouse_filter = Control.MOUSE_FILTER_IGNORE
		headings.add_theme_constant_override("separation", 2)
		cell.add_child(headings)

		var english := _label(STATUS_STAGES[index][0], 13, text_color)
		english.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
		english.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
		english.vertical_alignment = VERTICAL_ALIGNMENT_CENTER
		english.size_flags_vertical = Control.SIZE_EXPAND_FILL
		headings.add_child(english)

		var chinese := _label(STATUS_STAGES[index][1], 13, text_color)
		chinese.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
		chinese.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
		headings.add_child(chinese)

		var flags_row := HBoxContainer.new()
		flags_row.mouse_filter = Control.MOUSE_FILTER_IGNORE
		flags_row.alignment = BoxContainer.ALIGNMENT_CENTER
		flags_row.add_theme_constant_override("separation", 3)
		headings.add_child(flags_row)
		_status_stage_flags.append(flags_row)


func _apply_phase_confirm_button(base_label: String, tooltip: String) -> void:
	if _confirm_planning_button == null or _map == null:
		return
	var confs: Array = _map.phase_confirmations
	var my_cid := str(_map.selected_country_id)
	var total_players := maxi(1, int(_map.player_count))
	var is_confirmed := confs.has(my_cid)
	if is_confirmed:
		_confirm_planning_button.text = "取消确认 (%d/%d)" % [confs.size(), total_players]
	else:
		_confirm_planning_button.text = "%s (%d/%d)" % [base_label, confs.size(), total_players]
	_confirm_planning_button.tooltip_text = tooltip


func _refresh_status_bar(country_id: String) -> void:
	if _map == null or country_id.is_empty():
		return
	var morale: Dictionary = _map.get_country_morale(country_id)
	var st := str(morale.get("status", "start"))
	var stress := int(morale.get("stress", 0))
	var limit := int(morale.get("pressure_limit", 6))
	if _status_stress_label != null:
		_status_stress_label.text = "压力 %d/%d" % [stress, limit]
	var status_keys := [
		"start",
		"labor_and_civil_unrest",
		"dysfunctional_infrastructure",
		"supply_lines_disrupted",
		"economic_collapse",
		"mass_desertions",
	]
	var all_morales: Dictionary = _map.get_all_country_morales() if _map.has_method("get_all_country_morales") else {}
	for idx in range(mini(_status_stage_cells.size(), status_keys.size())):
		var cell := _status_stage_cells[idx]
		var bg: Color = STATUS_STAGES[idx][2]
		var s_key: String = str(status_keys[idx])
		var is_active: bool = s_key == st
		var border := Color("ffd43b") if is_active else PANEL_BORDER
		var box := _box(bg, border, 6.0, 5.0)
		if is_active:
			box.set_border_width_all(3)
		cell.add_theme_stylebox_override("panel", box)
		if idx < _status_stage_flags.size():
			var frow := _status_stage_flags[idx]
			for ch in frow.get_children():
				frow.remove_child(ch)
				ch.queue_free()
			for cid in all_morales:
				var cm: Dictionary = all_morales[cid]
				if str(cm.get("status", "start")) == s_key:
					frow.add_child(_make_country_flag(str(cid), Vector2(22.0, 13.0)))


func _build_battle_report_panel(panel_theme: Theme) -> void:
	_battle_report_panel = PanelContainer.new()
	_battle_report_panel.visible = false
	_battle_report_panel.theme = panel_theme
	_battle_report_panel.mouse_filter = Control.MOUSE_FILTER_STOP
	_battle_report_panel.set_anchors_preset(Control.PRESET_CENTER_TOP)
	_battle_report_panel.offset_left = -360.0
	_battle_report_panel.offset_right = 360.0
	_battle_report_panel.offset_top = 86.0
	_battle_report_panel.offset_bottom = 440.0
	_battle_report_panel.custom_minimum_size = Vector2(720.0, 354.0)
	_battle_report_panel.add_theme_stylebox_override("panel", _box(PANEL_BACKGROUND, PANEL_BORDER, 12.0, 10.0))
	add_child(_battle_report_panel)

	var vbox := VBoxContainer.new()
	vbox.add_theme_constant_override("separation", 8)
	_battle_report_panel.add_child(vbox)

	var hdr := HBoxContainer.new()
	hdr.add_theme_constant_override("separation", 8)
	vbox.add_child(hdr)
	var ttl := _label("全图冲突战报", 14, TITLE_COLOR)
	ttl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	hdr.add_child(ttl)

	_battle_report_tab_current = Button.new()
	_battle_report_tab_current.text = "当前战报 (0)"
	_battle_report_tab_current.custom_minimum_size = Vector2(108.0, 26.0)
	_battle_report_tab_current.add_theme_font_size_override("font_size", 12)
	_battle_report_tab_current.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	_battle_report_tab_current.pressed.connect(func() -> void:
		_battle_report_tab = "current"
		_refresh_battle_reports()
	)
	hdr.add_child(_battle_report_tab_current)

	_battle_report_tab_history = Button.new()
	_battle_report_tab_history.text = "历史战报 (0)"
	_battle_report_tab_history.custom_minimum_size = Vector2(108.0, 26.0)
	_battle_report_tab_history.add_theme_font_size_override("font_size", 12)
	_battle_report_tab_history.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	_battle_report_tab_history.pressed.connect(func() -> void:
		_battle_report_tab = "history"
		_refresh_battle_reports()
	)
	hdr.add_child(_battle_report_tab_history)

	var cls := Button.new()
	cls.text = "关闭"
	cls.custom_minimum_size = Vector2(54.0, 26.0)
	cls.add_theme_font_size_override("font_size", 12)
	cls.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	cls.pressed.connect(func() -> void: _battle_report_panel.visible = false)
	hdr.add_child(cls)

	var scroll := ScrollContainer.new()
	scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	vbox.add_child(scroll)

	_battle_report_list = VBoxContainer.new()
	_battle_report_list.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_battle_report_list.add_theme_constant_override("separation", 6)
	scroll.add_child(_battle_report_list)


func _build_round_orders_panel(panel_theme: Theme) -> void:
	_round_orders_panel = PanelContainer.new()
	_round_orders_panel.visible = false
	_round_orders_panel.theme = panel_theme
	_round_orders_panel.mouse_filter = Control.MOUSE_FILTER_STOP
	_round_orders_panel.set_anchors_preset(Control.PRESET_CENTER_TOP)
	_round_orders_panel.offset_left = -360.0
	_round_orders_panel.offset_right = 360.0
	_round_orders_panel.offset_top = 86.0
	_round_orders_panel.offset_bottom = 470.0
	_round_orders_panel.custom_minimum_size = Vector2(720.0, 384.0)
	_round_orders_panel.add_theme_stylebox_override("panel", _box(PANEL_BACKGROUND, PANEL_BORDER, 12.0, 10.0))
	add_child(_round_orders_panel)

	var vbox := VBoxContainer.new()
	vbox.add_theme_constant_override("separation", 8)
	_round_orders_panel.add_child(vbox)

	var hdr := HBoxContainer.new()
	hdr.add_theme_constant_override("separation", 8)
	vbox.add_child(hdr)
	_round_orders_title = _label("本轮指令回看", 14, TITLE_COLOR)
	_round_orders_title.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	hdr.add_child(_round_orders_title)

	_round_orders_tab_all = Button.new()
	_round_orders_tab_all.text = "全部国家"
	_round_orders_tab_all.custom_minimum_size = Vector2(84.0, 26.0)
	_round_orders_tab_all.add_theme_font_size_override("font_size", 12)
	_round_orders_tab_all.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	_round_orders_tab_all.pressed.connect(func() -> void:
		_round_orders_filter = "all"
		_refresh_round_orders()
	)
	hdr.add_child(_round_orders_tab_all)

	_round_orders_tab_mine = Button.new()
	_round_orders_tab_mine.text = "仅看本国"
	_round_orders_tab_mine.custom_minimum_size = Vector2(84.0, 26.0)
	_round_orders_tab_mine.add_theme_font_size_override("font_size", 12)
	_round_orders_tab_mine.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	_round_orders_tab_mine.pressed.connect(func() -> void:
		_round_orders_filter = "mine"
		_refresh_round_orders()
	)
	hdr.add_child(_round_orders_tab_mine)

	var cls := Button.new()
	cls.text = "关闭"
	cls.custom_minimum_size = Vector2(54.0, 26.0)
	cls.add_theme_font_size_override("font_size", 12)
	cls.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	cls.pressed.connect(func() -> void: _round_orders_panel.visible = false)
	hdr.add_child(cls)

	var scroll := ScrollContainer.new()
	scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	vbox.add_child(scroll)

	_round_orders_list = VBoxContainer.new()
	_round_orders_list.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_round_orders_list.add_theme_constant_override("separation", 8)
	scroll.add_child(_round_orders_list)


func _format_tile_short(tid: String) -> String:
	if tid.is_empty():
		return ""
	if _map != null:
		var tinfo: Dictionary = _map.get_tile(tid)
		var zh: String = str(tinfo.get("name_zh", ""))
		if not zh.is_empty():
			return "%s %s" % [tid, zh]
	return tid


func _orders_for_review(cid: String) -> Array:
	if _map == null or not _map.completed_movement_countries.has(cid):
		return []
	var orders: Variant = _map.server_planning_orders.get(cid, [])
	return orders if orders is Array else []


func _find_movement_log_entry(cid: String, order_index: int) -> Dictionary:
	if _map == null or str(_map.current_phase) == "PLANNING":
		return {}
	for item in _map.movement_log:
		if item is Dictionary:
			var d: Dictionary = item as Dictionary
			if str(d.get("country_id", "")) == cid and int(d.get("order_index", -1)) == order_index:
				return d
	return {}


func _refresh_round_orders() -> void:
	if _map == null:
		return
	var cur_round: int = maxi(1, int(_map.current_round))
	var phase_key: String = str(_map.current_phase)
	var phase_zh: String = str(PHASE_LABELS.get(phase_key, phase_key))
	var countries: Array = _map.completed_movement_countries
	var total_visible_orders: int = 0
	for cid in countries:
		total_visible_orders += _orders_for_review(cid).size()

	if _round_orders_btn != null:
		_round_orders_btn.text = "指令 (%d)" % total_visible_orders
		_round_orders_btn.tooltip_text = "第 %d 轮（%s）· 各国完成移动后公开指令" % [cur_round, phase_zh]
	if _round_orders_title != null:
		_round_orders_title.text = "第 %d 轮 · 本轮指令（%s）" % [cur_round, phase_zh]
	if _round_orders_tab_all != null:
		_round_orders_tab_all.modulate = Color(1.0, 1.0, 1.0) if _round_orders_filter == "all" else Color(0.72, 0.78, 0.82)
	if _round_orders_tab_mine != null:
		_round_orders_tab_mine.modulate = Color(1.0, 1.0, 1.0) if _round_orders_filter == "mine" else Color(0.72, 0.78, 0.82)

	if _round_orders_list == null or _round_orders_panel == null or not _round_orders_panel.visible:
		return
	var sel_cid: String = str(_map.selected_country_id)
	var ro_sig_data: Array = [
		cur_round, phase_key, _round_orders_filter, sel_cid,
		_map.owned_country_ids, _map.turn_order, _map.planning_bids,
		_map.movement_order_states, _map.movement_log, _map.active_movement_country,
	]
	for cid in countries:
		ro_sig_data.append([cid, _orders_for_review(cid)])
	var next_ro_sig := JSON.stringify(ro_sig_data)
	if next_ro_sig == _round_orders_sig:
		return
	_round_orders_sig = next_ro_sig
	for ch in _round_orders_list.get_children():
		_round_orders_list.remove_child(ch)
		ch.queue_free()

	var assigned_order: Array[String] = []
	for slot in _map.turn_order:
		if slot != null and not str(slot).is_empty():
			var scid: String = str(slot)
			assigned_order.append("%d.%s" % [assigned_order.size() + 1, str(UNIT_SYMBOLS.COUNTRY_NAMES.get(scid, scid))])
	if not assigned_order.is_empty():
		var order_lbl := _label("本轮行动顺位：%s（点击任意指令可定位目标地块）" % " → ".join(assigned_order), 12, MUTED_COLOR)
		order_lbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
		_round_orders_list.add_child(order_lbl)
	else:
		_round_orders_list.add_child(_label("点击任意指令可定位目标地块", 12, MUTED_COLOR))

	var shown_count: int = 0
	for cid in countries:
		if _round_orders_filter == "mine":
			var is_mine: bool = (cid == sel_cid) or _map.owned_country_ids.has(cid)
			if not is_mine:
				continue
		shown_count += 1
		var card := PanelContainer.new()
		card.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		var is_selected_country: bool = (cid == sel_cid)
		card.add_theme_stylebox_override(
			"panel",
			_box(Color("112334"), Color("5a849c") if is_selected_country else Color("385465"), 10.0, 8.0)
		)
		_round_orders_list.add_child(card)

		var cv := VBoxContainer.new()
		cv.add_theme_constant_override("separation", 5)
		card.add_child(cv)

		var chdr := HBoxContainer.new()
		chdr.add_theme_constant_override("separation", 8)
		cv.add_child(chdr)
		chdr.add_child(_make_country_flag(cid, Vector2(24.0, 15.0)))
		var cname: String = str(UNIT_SYMBOLS.COUNTRY_NAMES.get(cid, cid))
		var role_tag: String = ""
		if _map.country_player_names.has(cid):
			role_tag = " · %s" % str(_map.country_player_names[cid])
		elif _map.solo_ai and not _map.owned_country_ids.has(cid):
			role_tag = " · AI"
		var name_lbl := _label(cname + role_tag, 13, TITLE_COLOR)
		name_lbl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		chdr.add_child(name_lbl)

		var turn_pos: int = _map.turn_order.find(cid)
		if turn_pos >= 0:
			chdr.add_child(_label("第%d顺位" % (turn_pos + 1), 11, Color("74c0fc")))

		if _map.planning_bids.has(cid):
			var bid_val: int = int(_map.planning_bids[cid])
			chdr.add_child(_label("石油竞价: %d" % bid_val, 11, Color("ffd43b")))

		var orders: Array = _orders_for_review(cid)
		chdr.add_child(_label("共 %d 条" % orders.size(), 11, MUTED_COLOR))
		if orders.is_empty():
			cv.add_child(_label("本轮无移动指令。", 12, MUTED_COLOR))
			continue

		var raw_states: Variant = _map.movement_order_states.get(cid, [])
		var states: Array = raw_states if raw_states is Array else []
		for idx in range(orders.size()):
			var ord_v: Variant = orders[idx]
			if not (ord_v is Dictionary):
				continue
			var ord: Dictionary = ord_v as Dictionary
			var uid: String = str(ord.get("unit_id", ""))
			var utype: String = str(ord.get("unit_type", ""))
			if utype.is_empty():
				var uinfo: Dictionary = _map.find_unit(cid, uid)
				utype = str(uinfo.get("unit_type", ""))
			var unit_label: String = "%s%s" % [uid, str(UNIT_TYPE_SUFFIXES.get(utype, ""))]
			var log_entry: Dictionary = _find_movement_log_entry(cid, idx)
			var from_tid: String = str(ord.get("from_tile_id", ""))
			if from_tid.is_empty():
				from_tid = str(log_entry.get("from_tile_id", ""))
			var to_tid: String = str(ord.get("to_tile_id", ""))
			var from_text: String = _format_tile_short(from_tid)
			var to_text: String = _format_tile_short(to_tid)
			var route_text: String = "%s → %s" % [from_text, to_text] if not from_text.is_empty() else "→ %s" % to_text

			var status_text: String = ""
			var status_col: Color = MUTED_COLOR
			var status_tip: String = ""
			var focus_target: String = to_tid
			if phase_key != "PLANNING":
				var log_status: String = str(log_entry.get("status", ""))
				var mv_state: String = str(states[idx]) if idx < states.size() else ""
				if log_status == "moved":
					status_text = "✓ 铁路机动" if str(log_entry.get("mode", "")) == "rail" else "✓ 已执行"
					status_col = Color("8ce99a")
				elif log_status == "pinned_stopped":
					var stop_tid: String = str(log_entry.get("to_tile_id", ""))
					status_text = "⚡ 受阻停于 %s" % stop_tid if not stop_tid.is_empty() else "⚡ 途中受阻"
					status_col = Color("ffd43b")
					if not stop_tid.is_empty():
						focus_target = stop_tid
				elif log_status == "skipped" or mv_state == "skipped":
					status_text = "⏭ 已跳过"
					status_col = Color("868e96")
				elif log_status == "invalid" or mv_state == "invalid":
					status_text = "✗ 未执行/无效"
					status_col = Color("ff8787")
					status_tip = str(log_entry.get("reason", ""))
				elif mv_state == "moved":
					status_text = "✓ 已执行"
					status_col = Color("8ce99a")
				elif mv_state == "pending":
					status_text = "待执行"
					status_col = MUTED_COLOR

			var row_btn := Button.new()
			row_btn.size_flags_horizontal = Control.SIZE_EXPAND_FILL
			row_btn.alignment = HORIZONTAL_ALIGNMENT_LEFT
			row_btn.clip_text = true
			row_btn.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
			row_btn.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
			row_btn.custom_minimum_size = Vector2(0.0, 28.0)
			row_btn.add_theme_stylebox_override("normal", _box(Color("142838"), Color("2f4b5e"), 8.0, 4.0))
			row_btn.add_theme_stylebox_override("hover", _box(Color("1c374c"), Color("5a849c"), 8.0, 4.0))
			row_btn.add_theme_stylebox_override("pressed", _box(Color("1c374c"), TITLE_COLOR, 8.0, 4.0))
			var line_text: String = "%d. %s  %s" % [idx + 1, unit_label, route_text]
			if not status_text.is_empty():
				line_text += "   [%s]" % status_text
			row_btn.text = line_text
			row_btn.add_theme_font_size_override("font_size", 12)
			row_btn.add_theme_color_override("font_color", status_col if not status_text.is_empty() and status_col != MUTED_COLOR else TEXT_COLOR)
			row_btn.tooltip_text = ("%s\n原因：%s\n点击定位到 %s" % [line_text, status_tip, focus_target]) if not status_tip.is_empty() else ("%s\n点击定位到 %s" % [line_text, focus_target])
			var target_tid: String = focus_target
			row_btn.pressed.connect(func() -> void:
				if _map != null and not target_tid.is_empty():
					_map.focus_tile(target_tid)
			)
			cv.add_child(row_btn)

	if shown_count == 0:
		_round_orders_list.add_child(_label("各国完成本轮移动后，指令将在这里公开。", 12, MUTED_COLOR))


func _format_report_troop_map(troop_map: Dictionary) -> String:
	var order := ["inf", "art", "arm", "ftr", "bmr", "BB", "CV", "CR", "SS"]
	var parts: Array[String] = []
	var seen: Dictionary = {}
	for tr in order:
		var cnt := int(troop_map.get(tr, 0))
		if cnt > 0:
			parts.append("%s×%d" % [str(UNIT_SYMBOLS.TROOP_NAMES.get(tr, tr)), cnt])
			seen[tr] = true
	for k in troop_map:
		var ks := str(k)
		if seen.has(ks):
			continue
		var cnt := int(troop_map[k])
		if cnt > 0:
			parts.append("%s×%d" % [str(UNIT_SYMBOLS.TROOP_NAMES.get(ks, ks)), cnt])
	return " ".join(parts)


func _make_report_troop_cell(
		cid: String,
		umap: Dictionary,
		count_color: Color,
		empty_text: String,
		empty_color: Color
) -> Control:
	var flow := HFlowContainer.new()
	flow.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	flow.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	flow.add_theme_constant_override("h_separation", 6)
	flow.add_theme_constant_override("v_separation", 3)

	var order: Array[String] = ["inf", "art", "arm", "ftr", "bmr", "BB", "CV", "CR", "SS"]
	var ordered_troops: Array[String] = []
	for tr in order:
		if int(umap.get(tr, 0)) > 0:
			ordered_troops.append(tr)
	for k in umap.keys():
		var ks: String = str(k)
		if not ordered_troops.has(ks) and int(umap.get(ks, 0)) > 0:
			ordered_troops.append(ks)

	if ordered_troops.is_empty():
		var empty_lbl := _label(empty_text, 11, empty_color)
		empty_lbl.size_flags_vertical = Control.SIZE_SHRINK_CENTER
		flow.add_child(empty_lbl)
		return flow

	for tr in ordered_troops:
		var cnt: int = int(umap.get(tr, 0))
		var chip := HBoxContainer.new()
		chip.add_theme_constant_override("separation", 2)
		flow.add_child(chip)

		var badge := TroopBadgeIcon.new()
		badge.country_id = cid
		badge.troop = tr
		badge.custom_minimum_size = Vector2(20.0, 16.0)
		badge.size_flags_vertical = Control.SIZE_SHRINK_CENTER
		badge.tooltip_text = "%s %s ×%d" % [
			str(UNIT_SYMBOLS.COUNTRY_NAMES.get(cid, cid)),
			str(UNIT_SYMBOLS.TROOP_NAMES.get(tr, tr)),
			cnt,
		]
		chip.add_child(badge)

		var cnt_lbl := _label("×%d" % cnt, 11, count_color)
		cnt_lbl.size_flags_vertical = Control.SIZE_SHRINK_CENTER
		chip.add_child(cnt_lbl)
	return flow


const UNIT_RESOURCE_COSTS := {
	"inf": {"oil": 0, "iron": 0, "osr": 2},
	"art": {"oil": 0, "iron": 2, "osr": 1},
	"arm": {"oil": 1, "iron": 2, "osr": 1},
	"ftr": {"oil": 2, "iron": 1, "osr": 1},
	"bmr": {"oil": 2, "iron": 2, "osr": 1},
	"SS": {"oil": 1, "iron": 2, "osr": 1},
	"CR": {"oil": 2, "iron": 3, "osr": 2},
	"CV": {"oil": 4, "iron": 3, "osr": 3},
	"BB": {"oil": 3, "iron": 4, "osr": 3},
}


func _compute_troop_resource_cost(umap: Dictionary) -> Dictionary:
	var oil := 0
	var iron := 0
	var osr := 0
	for k in umap.keys():
		var cnt := int(umap.get(k, 0))
		if cnt <= 0:
			continue
		var c_def: Variant = UNIT_RESOURCE_COSTS.get(str(k), null)
		if c_def is Dictionary:
			oil += int(c_def["oil"]) * cnt
			iron += int(c_def["iron"]) * cnt
			osr += int(c_def["osr"]) * cnt
	return {"oil": oil, "iron": iron, "osr": osr, "total": oil + iron + osr}


func _make_resource_cost_row(cost: Dictionary, prefix: String = "≈", icon_sz: float = 15.0, font_sz: int = 11, tint: Color = Color("ffd778")) -> HBoxContainer:
	var row := HBoxContainer.new()
	row.add_theme_constant_override("separation", 5)
	var total := int(cost.get("total", int(cost.get("oil", 0)) + int(cost.get("iron", 0)) + int(cost.get("osr", 0))))
	if total <= 0:
		return row
	if not prefix.is_empty():
		var p_lbl := _label(prefix, font_sz, MUTED_COLOR)
		p_lbl.size_flags_vertical = Control.SIZE_SHRINK_CENTER
		row.add_child(p_lbl)
	var names := {"oil": "石油", "iron": "钢铁", "osr": "民用物资"}
	var colors := {"oil": Color("ff8787"), "iron": Color("74c0fc"), "osr": Color("ffd43b")}
	for key in ["oil", "iron", "osr"]:
		var val := int(cost.get(key, 0))
		if val <= 0:
			continue
		var chip := HBoxContainer.new()
		chip.add_theme_constant_override("separation", 2)
		var icon := TextureRect.new()
		icon.texture = RES_HUD_ICONS[key]
		icon.texture_filter = CanvasItem.TEXTURE_FILTER_LINEAR_WITH_MIPMAPS
		icon.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
		icon.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
		icon.custom_minimum_size = Vector2(icon_sz, icon_sz)
		icon.size_flags_vertical = Control.SIZE_SHRINK_CENTER
		icon.tooltip_text = "等价%s %d" % [names[key], val]
		icon.mouse_filter = Control.MOUSE_FILTER_PASS
		chip.add_child(icon)
		var val_lbl := _label(str(val), font_sz, colors.get(key, tint))
		val_lbl.size_flags_vertical = Control.SIZE_SHRINK_CENTER
		chip.add_child(val_lbl)
		row.add_child(chip)
	var tot_lbl := _label("共%d" % total, maxi(10, font_sz - 1), MUTED_COLOR)
	tot_lbl.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	tot_lbl.tooltip_text = "按单位造价折算总资源：%d" % total
	tot_lbl.mouse_filter = Control.MOUSE_FILTER_PASS
	row.add_child(tot_lbl)
	return row


func _make_report_casualty_cell(cid: String, umap: Dictionary, count_color: Color, empty_text: String, empty_color: Color) -> Control:
	var cost := _compute_troop_resource_cost(umap)
	var troops_node := _make_report_troop_cell(cid, umap, count_color, empty_text, empty_color)
	if int(cost["total"]) <= 0:
		return troops_node
	var box := VBoxContainer.new()
	box.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	box.add_theme_constant_override("separation", 2)
	box.add_child(troops_node)
	box.add_child(_make_resource_cost_row(cost, "等价", 14.0, 11))
	return box


func _compute_remaining_units_fallback(part_map: Dictionary, cas_map: Dictionary) -> Dictionary:
	var out: Dictionary = {}
	for k in part_map.keys():
		var ks: String = str(k)
		var rem: int = maxi(0, int(part_map.get(k, 0)) - int(cas_map.get(ks, 0)))
		if rem > 0:
			out[ks] = rem
	return out


func _make_report_resource_losses(amounts: Dictionary, tint: Color) -> Control:
	var flow := HFlowContainer.new()
	flow.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	flow.add_theme_constant_override("h_separation", 10)
	var names := {"oil": "石油", "iron": "钢铁", "osr": "民用物资"}
	for key in names:
		var loss := int(amounts.get(key, 0))
		if loss <= 0:
			continue
		var chip := HBoxContainer.new()
		chip.add_theme_constant_override("separation", 3)
		var icon := TextureRect.new()
		icon.texture = RES_HUD_ICONS[key]
		icon.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
		icon.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
		icon.custom_minimum_size = Vector2(20, 20)
		icon.tooltip_text = "%s −%d" % [names[key], loss]
		icon.mouse_filter = Control.MOUSE_FILTER_PASS
		chip.add_child(icon)
		chip.add_child(_label("−%d" % loss, 12, tint))
		flow.add_child(chip)
	return flow


func _add_bombing_losses(box: VBoxContainer, rep: Dictionary) -> void:
	var resources: Dictionary = rep.get("bomb_resource_losses", {})
	var destroyed: Dictionary = rep.get("bomb_casualties", {})
	var excess: Dictionary = rep.get("bomb_excess_casualties", {})
	if resources.is_empty() and destroyed.is_empty() and excess.is_empty():
		return
	box.add_child(HSeparator.new())
	box.add_child(_label("战略轰炸", 12, TITLE_COLOR))
	var grid := GridContainer.new()
	grid.columns = 3
	grid.add_theme_constant_override("h_separation", 12)
	grid.add_theme_constant_override("v_separation", 5)
	box.add_child(grid)
	var affected := resources.keys()
	for cid in destroyed.keys() + excess.keys():
		if not affected.has(cid):
			affected.append(cid)
	for cid in affected:
		var lines := [
			["资源损失", resources.get(cid, {}), Color("ffd778")],
			["在建单位被炸毁", destroyed.get(cid, {}), Color("ff8787")],
			["产能下降后超额销毁", excess.get(cid, {}), Color("ffa96b")],
		]
		for i in lines.size():
			var line: Array = lines[i]
			var amounts: Dictionary = line[1]
			if not amounts.values().any(func(n): return int(n) > 0):
				continue
			var country := HBoxContainer.new()
			country.size_flags_vertical = Control.SIZE_SHRINK_CENTER
			country.add_child(_make_country_flag(cid, Vector2(24, 15)))
			country.add_child(_label(str(UNIT_SYMBOLS.COUNTRY_NAMES.get(cid, cid)), 12, TEXT_COLOR))
			grid.add_child(country)
			grid.add_child(_label(line[0], 12, line[2]))
			if i == 0:
				grid.add_child(_make_report_resource_losses(amounts, line[2]))
			else:
				grid.add_child(_make_report_casualty_cell(cid, amounts, line[2], "", MUTED_COLOR))


func _make_battle_report_card(rep: Dictionary) -> PanelContainer:
	var card := PanelContainer.new()
	card.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	card.add_theme_stylebox_override("panel", _box(Color("112334"), Color("385465"), 10.0, 7.0))

	var box := VBoxContainer.new()
	box.add_theme_constant_override("separation", 6)
	card.add_child(box)

	var tid := str(rep.get("tile_id", ""))
	var tile_label := tid
	if _map != null and not tid.is_empty():
		var tinfo: Dictionary = _map.get_tile(tid)
		var zh := str(tinfo.get("name_zh", ""))
		if not zh.is_empty():
			tile_label = "%s %s" % [tid, zh]

	var stage := str(rep.get("stage", "结算"))
	var participants: Array = rep.get("participants", [])

	var top_row := HBoxContainer.new()
	top_row.add_theme_constant_override("separation", 8)
	box.add_child(top_row)

	var title_lbl := _label("地块：%s" % tile_label, 12, TITLE_COLOR)
	title_lbl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	top_row.add_child(title_lbl)

	var stage_lbl := _label("[%s]" % stage, 11, MUTED_COLOR)
	top_row.add_child(stage_lbl)
	if rep.get("captured_by") != null:
		var owner := str(rep["captured_by"])
		box.add_child(_label("战后控制国  %s" % UNIT_SYMBOLS.COUNTRY_NAMES.get(owner, owner), 12, TITLE_COLOR))
	var awards: Dictionary = rep.get("medals_awarded", {})
	if not awards.is_empty():
		var names: Array[String] = []
		for cid in awards:
			names.append("%s ×%d" % [UNIT_SYMBOLS.COUNTRY_NAMES.get(cid, cid), int(awards[cid])])
		box.add_child(_label("勋章  " + "、".join(names), 12, TITLE_COLOR))

	var part_units: Variant = rep.get("participating_units", null)
	var cas_units: Variant = rep.get("combat_casualties", rep.get("casualties", null))
	var rem_units: Variant = rep.get("remaining_units", null)
	if part_units is Dictionary and not part_units.is_empty():
		var part_dict: Dictionary = part_units
		var cas_dict: Dictionary = cas_units if cas_units is Dictionary else {}
		var has_rem_dict: bool = rem_units is Dictionary
		var rem_dict: Dictionary = rem_units if has_rem_dict else {}

		var grid := GridContainer.new()
		grid.columns = 4
		grid.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		grid.add_theme_constant_override("h_separation", 10)
		grid.add_theme_constant_override("v_separation", 5)
		box.add_child(grid)

		var hdr_country := _label("国家", 11, MUTED_COLOR)
		hdr_country.custom_minimum_size = Vector2(44.0, 0.0)
		hdr_country.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
		grid.add_child(hdr_country)

		for col_title: String in ["参战", "战斗伤亡" if rep.has("combat_casualties") else "伤亡", "剩余"]:
			var hdr_col := _label(col_title, 11, MUTED_COLOR)
			hdr_col.size_flags_horizontal = Control.SIZE_EXPAND_FILL
			grid.add_child(hdr_col)

		var row_cids: Array[String] = []
		for cid_v in participants:
			var cs: String = str(cid_v)
			if not row_cids.has(cs):
				row_cids.append(cs)
		for cid_k in part_dict.keys():
			var cs: String = str(cid_k)
			if not row_cids.has(cs):
				row_cids.append(cs)

		for cid in row_cids:
			var flag_wrap := CenterContainer.new()
			flag_wrap.custom_minimum_size = Vector2(44.0, 18.0)
			var flag := _make_country_flag(cid, Vector2(24.0, 15.0))
			flag.tooltip_text = str(UNIT_SYMBOLS.COUNTRY_NAMES.get(cid, cid))
			flag_wrap.add_child(flag)
			grid.add_child(flag_wrap)

			var p_v: Variant = part_dict.get(cid, {})
			var p_map: Dictionary = p_v if p_v is Dictionary else {}
			var c_v: Variant = cas_dict.get(cid, {})
			var c_map: Dictionary = c_v if c_v is Dictionary else {}
			var r_map: Dictionary
			if has_rem_dict:
				var r_v: Variant = rem_dict.get(cid, {})
				r_map = r_v if r_v is Dictionary else {}
			else:
				r_map = _compute_remaining_units_fallback(p_map, c_map)

			grid.add_child(_make_report_troop_cell(cid, p_map, TEXT_COLOR, "无", MUTED_COLOR))
			grid.add_child(_make_report_casualty_cell(cid, c_map, Color("ff8787"), "无伤亡", Color("8ce99a")))
			grid.add_child(_make_report_troop_cell(cid, r_map, Color("8ce99a"), "全灭", Color("ff8787")))
	elif not rep.has("bomb_excess_casualties"):
		var sum_lbl := _label(str(rep.get("summary", "")), 12, TEXT_COLOR)
		sum_lbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
		box.add_child(sum_lbl)

	_add_bombing_losses(box, rep)
	return card


func _round_casualty_label(round_number: int, reports: Array) -> Control:
	var axis := 0
	var allies := 0
	var totals: Dictionary = _map.casualty_totals.get(str(round_number), {})
	if not totals.is_empty():
		axis = int(totals["axis"])
		allies = int(totals["allies"])

	# Per-country, per-troop breakdown. The current round uses the live round
	# tally (includes losses outside battles); archived rounds fall back to reports.
	var by_country: Dictionary = {}
	if round_number == maxi(1, int(_map.current_round)) and not _map.round_casualties.is_empty():
		for cid in _map.round_casualties:
			if _map.round_casualties[cid] is Dictionary:
				by_country[str(cid)] = (_map.round_casualties[cid] as Dictionary).duplicate()
	else:
		for report in reports:
			var rl: Variant = report.get("casualties")
			if not rl is Dictionary:
				continue
			for cid in rl:
				if not rl[cid] is Dictionary:
					continue
				var acc: Dictionary = by_country.get(str(cid), {})
				for tr in rl[cid]:
					acc[tr] = int(acc.get(tr, 0)) + int(rl[cid][tr])
				by_country[str(cid)] = acc

	# Older saves only have the individual reports.
	if totals.is_empty():
		for cid in by_country:
			var sub := 0
			for amount in (by_country[cid] as Dictionary).values():
				sub += int(amount)
			if cid in ["GER", "ITA", "JPN"]:
				axis += sub
			elif cid in ["SOV", "USA", "UK", "CHN"]:
				allies += sub

	var box := VBoxContainer.new()
	box.add_theme_constant_override("separation", 5)

	var side_costs := {
		"axis": {"oil": 0, "iron": 0, "osr": 0, "total": 0},
		"allies": {"oil": 0, "iron": 0, "osr": 0, "total": 0},
	}
	for cid in by_country:
		var c_cost := _compute_troop_resource_cost(by_country[cid] as Dictionary)
		var skey := "axis" if cid in ["GER", "ITA", "JPN"] else ("allies" if cid in ["SOV", "USA", "UK", "CHN"] else "")
		if not skey.is_empty():
			for rk in ["oil", "iron", "osr", "total"]:
				side_costs[skey][rk] = int(side_costs[skey][rk]) + int(c_cost[rk])

	var summary_row := HFlowContainer.new()
	summary_row.add_theme_constant_override("h_separation", 12)
	summary_row.add_theme_constant_override("v_separation", 4)
	var summary := _label("本轮总伤亡", 14, TITLE_COLOR)
	summary.tooltip_text = "包含战斗伤亡、轰炸摧毁和超额销毁等单位损失，等价资源按各兵种造价折算"
	summary.mouse_filter = Control.MOUSE_FILTER_PASS
	summary_row.add_child(summary)

	for s_info in [["轴心国", axis, side_costs["axis"], Color("ff8787")], ["同盟国", allies, side_costs["allies"], Color("74c0fc")]]:
		var s_grp := HBoxContainer.new()
		s_grp.add_theme_constant_override("separation", 6)
		var s_lbl := _label("%s %d" % [s_info[0], int(s_info[1])], 13, s_info[3])
		s_lbl.size_flags_vertical = Control.SIZE_SHRINK_CENTER
		s_grp.add_child(s_lbl)
		if int((s_info[2] as Dictionary)["total"]) > 0:
			s_grp.add_child(_make_resource_cost_row(s_info[2], "≈", 15.0, 11))
		summary_row.add_child(s_grp)
	box.add_child(summary_row)

	for side in [["轴心国", ["GER", "ITA", "JPN"], Color("ff8787")], ["同盟国", ["SOV", "USA", "UK", "CHN"], Color("74c0fc")]]:
		for cid in side[1]:
			var c_map: Dictionary = by_country.get(cid, {})
			var c_sum := 0
			for amount in c_map.values():
				c_sum += int(amount)
			if c_sum <= 0:
				continue
			var c_cost := _compute_troop_resource_cost(c_map)
			var c_row := HBoxContainer.new()
			c_row.add_theme_constant_override("separation", 8)
			var flag := _make_country_flag(cid, Vector2(22.0, 14.0))
			flag.size_flags_vertical = Control.SIZE_SHRINK_CENTER
			c_row.add_child(flag)
			var name_lbl := _label("%s %d" % [str(UNIT_SYMBOLS.COUNTRY_NAMES.get(cid, cid)), c_sum], 12, side[2])
			name_lbl.custom_minimum_size = Vector2(58.0, 0.0)
			name_lbl.size_flags_vertical = Control.SIZE_SHRINK_CENTER
			c_row.add_child(name_lbl)
			c_row.add_child(_make_report_troop_cell(cid, c_map, side[2], "", MUTED_COLOR))
			if int(c_cost["total"]) > 0:
				var cost_row := _make_resource_cost_row(c_cost, "等价", 14.0, 11)
				cost_row.size_flags_vertical = Control.SIZE_SHRINK_CENTER
				c_row.add_child(cost_row)
			box.add_child(c_row)
	return box


func _refresh_battle_reports() -> void:
	if _map == null:
		return
	var reports: Array = _map.battle_reports
	var cur_round: int = maxi(1, int(_map.current_round))
	var current_reports: Array[Dictionary] = []
	var history_by_round: Dictionary = {}
	var history_total := 0

	for rep_v in reports:
		if not (rep_v is Dictionary):
			continue
		var rep: Dictionary = rep_v
		var rep_round := int(rep.get("round", cur_round))
		if rep_round >= cur_round:
			current_reports.append(rep)
		else:
			if not history_by_round.has(rep_round):
				history_by_round[rep_round] = []
			history_by_round[rep_round].append(rep)
			history_total += 1

	# Stranded aircraft and unguarded transports can be lost outside a battle.
	for key in _map.casualty_totals:
		var number := int(key)
		var totals: Dictionary = _map.casualty_totals[key]
		if number < cur_round and not history_by_round.has(number) and (int(totals.axis) + int(totals.allies) > 0):
			history_by_round[number] = []

	if _battle_report_btn != null:
		_battle_report_btn.text = "战报 (%d)" % current_reports.size()
		_battle_report_btn.tooltip_text = "当前第 %d 轮：%d 条 ｜ 历史归档：%d 条" % [cur_round, current_reports.size(), history_total]
	if _battle_report_tab_current != null:
		_battle_report_tab_current.text = "当前战报 (%d)" % current_reports.size()
		_battle_report_tab_current.modulate = Color(1.0, 1.0, 1.0) if _battle_report_tab == "current" else Color(0.72, 0.78, 0.82)
	if _battle_report_tab_history != null:
		_battle_report_tab_history.text = "历史战报 (%d)" % history_total
		_battle_report_tab_history.modulate = Color(1.0, 1.0, 1.0) if _battle_report_tab == "history" else Color(0.72, 0.78, 0.82)

	if _battle_report_list == null or _battle_report_panel == null or not _battle_report_panel.visible:
		return
	var next_br_sig := JSON.stringify([cur_round, _battle_report_tab, reports, _map.casualty_totals, _map.round_casualties])
	if next_br_sig == _battle_reports_sig:
		return
	_battle_reports_sig = next_br_sig
	for ch in _battle_report_list.get_children():
		_battle_report_list.remove_child(ch)
		ch.queue_free()

	if _battle_report_tab == "current":
		var round_hdr := _label("第 %d 轮 · 当前战报" % cur_round, 12, MUTED_COLOR)
		_battle_report_list.add_child(round_hdr)
		_battle_report_list.add_child(_round_casualty_label(cur_round, current_reports))
		if current_reports.is_empty():
			_battle_report_list.add_child(_label("本轮暂无冲突战报", 12, MUTED_COLOR))
			return
		for idx in range(current_reports.size() - 1, -1, -1):
			_battle_report_list.add_child(_make_battle_report_card(current_reports[idx]))
	else:
		if history_by_round.is_empty():
			_battle_report_list.add_child(_label("暂无历史归档战报（每进入新一大轮自动归档）", 12, MUTED_COLOR))
			return
		var rounds: Array = history_by_round.keys()
		rounds.sort()
		rounds.reverse()
		for r_val in rounds:
			var r_num := int(r_val)
			var r_list: Array = history_by_round[r_val]
			var arch_hdr := _label("── 第 %d 轮归档 (%d 条) ──" % [r_num, r_list.size()], 12, TITLE_COLOR)
			_battle_report_list.add_child(arch_hdr)
			_battle_report_list.add_child(_round_casualty_label(r_num, r_list))
			for idx in range(r_list.size() - 1, -1, -1):
				_battle_report_list.add_child(_make_battle_report_card(r_list[idx]))


func _show_split_unit_dialog(unit: Dictionary) -> void:
	if _map == null or unit.is_empty():
		return
	if _split_dialog != null and is_instance_valid(_split_dialog):
		_split_dialog.queue_free()
	var uid := str(unit.get("id", ""))
	var raw_str: Dictionary = unit.get("strength", {})
	var left_str := {}
	var right_str := {}
	var total := 0
	for tk in raw_str:
		var c := int(raw_str[tk])
		if c > 0:
			left_str[str(tk)] = c
			right_str[str(tk)] = 0
			total += c
	if total < 2:
		return

	_split_dialog = PanelContainer.new()
	_split_dialog.set_anchors_preset(Control.PRESET_CENTER)
	_split_dialog.offset_left = -220.0
	_split_dialog.offset_right = 220.0
	_split_dialog.offset_top = -140.0
	_split_dialog.offset_bottom = 140.0
	_split_dialog.add_theme_stylebox_override("panel", _box(PANEL_BACKGROUND, Color("e9d5a8"), 14.0, 12.0))
	add_child(_split_dialog)
	if _sfx != null:
		_sfx.play("ui_open")
	_animate_popup_in(_split_dialog)

	var vbox := VBoxContainer.new()
	vbox.add_theme_constant_override("separation", 8)
	_split_dialog.add_child(vbox)

	var cid_split: String = str(unit.get("country_id", ""))
	var utype_split: String = str(unit.get("unit_type", ""))
	var is_carrier_split: bool = bool(unit.get("is_carrier_air", false))
	var split_token_avail := 1
	var split_token_limit := 0
	if not is_carrier_split and _map.has_method("get_command_tokens"):
		var ct_map: Dictionary = _map.get_command_tokens(cid_split)
		var ct_entry: Variant = ct_map.get(utype_split, null)
		if ct_entry is Dictionary:
			split_token_avail = int(ct_entry.get("available", 1))
			split_token_limit = int(ct_entry.get("limit", 0))

	vbox.add_child(_label("拆分部队 #%s（总兵力 %d）" % [uid, total], 14, TITLE_COLOR))
	if split_token_avail <= 0:
		vbox.add_child(_label("该军种指挥兵牌已达上限（%d/%d），无法拆分；请先合并同类部队腾出兵牌。" % [split_token_limit, split_token_limit], 11, Color("ff8787")))

	var cols := HBoxContainer.new()
	cols.add_theme_constant_override("separation", 12)
	cols.size_flags_vertical = Control.SIZE_EXPAND_FILL
	vbox.add_child(cols)

	var left_box := VBoxContainer.new()
	left_box.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	cols.add_child(left_box)
	var right_box := VBoxContainer.new()
	right_box.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	cols.add_child(right_box)

	var btn_row := HBoxContainer.new()
	btn_row.alignment = BoxContainer.ALIGNMENT_END
	btn_row.add_theme_constant_override("separation", 8)
	vbox.add_child(btn_row)

	var ok_btn := Button.new()
	ok_btn.text = "确认拆分"
	var cancel_btn := Button.new()
	cancel_btn.text = "取消"
	cancel_btn.pressed.connect(func() -> void:
		if _split_dialog != null:
			_split_dialog.queue_free()
			_split_dialog = null
	)
	ok_btn.pressed.connect(func() -> void:
		_map.split_unit(uid, right_str)
		if _split_dialog != null:
			_split_dialog.queue_free()
			_split_dialog = null
	)
	btn_row.add_child(cancel_btn)
	btn_row.add_child(ok_btn)

	var rebuild_cols := [Callable()]
	rebuild_cols[0] = func() -> void:
		for ch in left_box.get_children():
			left_box.remove_child(ch)
			ch.queue_free()
		for ch in right_box.get_children():
			right_box.remove_child(ch)
			ch.queue_free()
		var l_sum := 0
		var r_sum := 0
		for tk in left_str:
			l_sum += int(left_str[tk])
			r_sum += int(right_str[tk])
		left_box.add_child(_label("现有番号 #%s (%d)" % [uid, l_sum], 12, TITLE_COLOR))
		right_box.add_child(_label("新番号 (%d)" % r_sum, 12, Color("8ce99a")))
		var troop_zh := {"inf": "步兵", "art": "炮兵", "arm": "坦克", "ftr": "战斗机", "bmr": "轰炸机", "SS": "潜艇", "CR": "巡洋舰", "CV": "航母", "BB": "战列舰"}
		var cid := str(unit.get("country_id", ""))
		for tk in left_str:
			var lc := int(left_str[tk])
			var rc := int(right_str[tk])
			var t_name := str(troop_zh.get(str(tk), str(tk)))

			var lrow := HBoxContainer.new()
			lrow.add_theme_constant_override("separation", 5)
			left_box.add_child(lrow)
			var l_icon := TroopBadgeIcon.new()
			l_icon.country_id = cid
			l_icon.troop = str(tk)
			l_icon.custom_minimum_size = Vector2(22.0, 22.0)
			lrow.add_child(l_icon)
			var ll := _label("%s: %d" % [t_name, lc], 12, TEXT_COLOR)
			ll.size_flags_horizontal = Control.SIZE_EXPAND_FILL
			lrow.add_child(ll)
			var to_r := Button.new()
			to_r.text = "▶"
			to_r.disabled = (lc <= 0 or l_sum <= 1)
			to_r.pressed.connect(func() -> void:
				left_str[tk] = lc - 1
				right_str[tk] = rc + 1
				rebuild_cols[0].call()
			)
			lrow.add_child(to_r)

			var rrow := HBoxContainer.new()
			rrow.add_theme_constant_override("separation", 5)
			right_box.add_child(rrow)
			var to_l := Button.new()
			to_l.text = "◀"
			to_l.disabled = (rc <= 0)
			to_l.pressed.connect(func() -> void:
				right_str[tk] = rc - 1
				left_str[tk] = lc + 1
				rebuild_cols[0].call()
			)
			rrow.add_child(to_l)
			var r_icon := TroopBadgeIcon.new()
			r_icon.country_id = cid
			r_icon.troop = str(tk)
			r_icon.custom_minimum_size = Vector2(22.0, 22.0)
			rrow.add_child(r_icon)
			var rl := _label("%s: %d" % [t_name, rc], 12, TEXT_COLOR)
			rl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
			rrow.add_child(rl)
		ok_btn.disabled = (split_token_avail <= 0 or l_sum < 1 or r_sum < 1 or l_sum > 8 or r_sum > 8)
	rebuild_cols[0].call()


func _add_tile_info(parent: HBoxContainer) -> void:
	var panel := PanelContainer.new()
	panel.mouse_filter = Control.MOUSE_FILTER_PASS
	panel.size_flags_vertical = Control.SIZE_SHRINK_END
	panel.custom_minimum_size = Vector2(280.0, 176.0)
	panel.add_theme_stylebox_override("panel", _box(PANEL_BACKGROUND, PANEL_BORDER, 14.0, 10.0))
	parent.add_child(panel)

	var outer := VBoxContainer.new()
	outer.mouse_filter = Control.MOUSE_FILTER_IGNORE
	outer.add_theme_constant_override("separation", 4)
	panel.add_child(outer)

	var scroll := ScrollContainer.new()
	scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	scroll.vertical_scroll_mode = ScrollContainer.SCROLL_MODE_AUTO
	outer.add_child(scroll)

	var lines := VBoxContainer.new()
	lines.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	lines.mouse_filter = Control.MOUSE_FILTER_IGNORE
	lines.add_theme_constant_override("separation", 2)
	scroll.add_child(lines)

	_tile_id_label = _label("", 18, TITLE_COLOR)
	_tile_name_label = _label("", 14, TEXT_COLOR)
	_tile_meta_label = _label("", 12, MUTED_COLOR)
	_tile_neighbors_label = _label("", 12, MUTED_COLOR)
	_tile_neighbors_label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_tile_units_box = VBoxContainer.new()
	_tile_units_box.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_tile_units_box.add_theme_constant_override("separation", 4)
	_tile_units_box.visible = false
	_coordinate_label = _label(COORDINATE_PLACEHOLDER, 13, TEXT_COLOR)
	lines.add_child(_tile_id_label)
	lines.add_child(_tile_name_label)
	lines.add_child(_tile_meta_label)
	lines.add_child(_tile_neighbors_label)
	lines.add_child(_tile_units_box)
	outer.add_child(_coordinate_label)


func _add_controls(parent: HBoxContainer) -> void:
	var panel := PanelContainer.new()
	panel.mouse_filter = Control.MOUSE_FILTER_IGNORE
	panel.size_flags_horizontal = Control.SIZE_SHRINK_END
	panel.size_flags_vertical = Control.SIZE_SHRINK_END
	panel.add_theme_stylebox_override("panel", _box(PANEL_BACKGROUND, PANEL_BORDER, 10.0, 8.0))
	parent.add_child(panel)

	var layout := VBoxContainer.new()
	layout.mouse_filter = Control.MOUSE_FILTER_IGNORE
	layout.add_theme_constant_override("separation", 6)
	panel.add_child(layout)

	var hint := _label("拖动平移 · 滚轮缩放 · 左键选区", 13, MUTED_COLOR)
	hint.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	layout.add_child(hint)

	var buttons := HBoxContainer.new()
	buttons.mouse_filter = Control.MOUSE_FILTER_IGNORE
	buttons.add_theme_constant_override("separation", 5)
	layout.add_child(buttons)
	_add_button(buttons, "+", "放大", Callable(self, &"_on_zoom_in"), 36.0, 21)
	_add_button(buttons, "−", "缩小", Callable(self, &"_on_zoom_out"), 36.0, 21)
	_add_button(buttons, "重置", "重置视角", Callable(self, &"_on_reset"), 54.0, 14)
	_basemap_button = _add_button(buttons, "地形图", "切换底图：地形图 / 省界图", Callable(self, &"_on_cycle_basemap"), 76.0, 14)
	_labels_button = _add_toggle_button(buttons, "编号", "显示/隐藏地块编号", _toggle_labels, 54.0)
	_edit_button = _add_toggle_button(buttons, "编辑", "开启/关闭地块边界拖拽编辑（临时功能）", _toggle_edit_mode, 54.0)
	if _map != null and _map.is_multiplayer_match:
		_edit_button.hide()

	var audio_row := HBoxContainer.new()
	audio_row.mouse_filter = Control.MOUSE_FILTER_IGNORE
	audio_row.add_theme_constant_override("separation", 6)
	layout.add_child(audio_row)
	_mute_button = Button.new()
	_mute_button.text = "音效: 开"
	_mute_button.custom_minimum_size = Vector2(72.0, 24.0)
	_mute_button.add_theme_font_size_override("font_size", 11)
	_mute_button.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	_mute_button.pressed.connect(func() -> void:
		if _sfx == null:
			return
		var next_muted := not bool(_sfx.get("muted"))
		_sfx.set_muted(next_muted)
		_mute_button.text = "音效: 关" if next_muted else "音效: 开"
		if not next_muted:
			_sfx.play("ui_click")
	)
	audio_row.add_child(_mute_button)
	var vol_slider := HSlider.new()
	vol_slider.min_value = 0.0
	vol_slider.max_value = 1.0
	vol_slider.step = 0.05
	vol_slider.value = 0.5
	vol_slider.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	vol_slider.custom_minimum_size = Vector2(110.0, 20.0)
	vol_slider.tooltip_text = "调节音效音量"
	vol_slider.value_changed.connect(func(v: float) -> void:
		if _sfx != null:
			_sfx.set_volume_linear(v)
	)
	audio_row.add_child(vol_slider)


func _on_zoom_in() -> void:
	if _sfx != null:
		_sfx.play("ui_click")
	if _map != null:
		_map.zoom_in()


func _on_zoom_out() -> void:
	if _sfx != null:
		_sfx.play("ui_click")
	if _map != null:
		_map.zoom_out()


func _on_reset() -> void:
	if _sfx != null:
		_sfx.play("ui_click")
	if _map != null:
		_map.reset_view()


func _show_return_menu_confirm() -> void:
	var existing := get_node_or_null("ReturnMainMenuConfirm")
	if existing != null:
		existing.queue_free()
		return
	if _sfx != null:
		_sfx.play("ui_open")

	var overlay := ColorRect.new()
	overlay.name = "ReturnMainMenuConfirm"
	overlay.color = Color("06101aa8")
	overlay.mouse_filter = Control.MOUSE_FILTER_STOP
	add_child(overlay)
	overlay.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)

	var center := CenterContainer.new()
	overlay.add_child(center)
	center.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)

	var panel := PanelContainer.new()
	panel.custom_minimum_size = Vector2(360.0, 0.0)
	panel.add_theme_stylebox_override("panel", _box(Color("0b1926f5"), Color("e9d5a8"), 22.0, 18.0))
	center.add_child(panel)

	var vbox := VBoxContainer.new()
	vbox.add_theme_constant_override("separation", 14)
	panel.add_child(vbox)

	var title := _label("返回主界面", 18, TITLE_COLOR)
	title.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	vbox.add_child(title)

	var is_mp: bool = _map != null and bool(_map.is_multiplayer_match)
	var body_text: String = "确定要离开当前对局并返回主界面吗？\n（多人联机连接将会断开）" if is_mp else "确定要退出当前对局并返回主界面吗？"
	var desc := _label(body_text, 13, TEXT_COLOR)
	desc.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	desc.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	vbox.add_child(desc)

	var btn_row := HBoxContainer.new()
	btn_row.alignment = BoxContainer.ALIGNMENT_CENTER
	btn_row.add_theme_constant_override("separation", 14)
	vbox.add_child(btn_row)

	var cancel_btn := Button.new()
	cancel_btn.text = "取消"
	cancel_btn.custom_minimum_size = Vector2(110.0, 34.0)
	cancel_btn.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	cancel_btn.pressed.connect(func() -> void:
		if _sfx != null:
			_sfx.play("ui_close")
		overlay.queue_free()
	)
	btn_row.add_child(cancel_btn)

	var confirm_btn := Button.new()
	confirm_btn.text = "确认返回"
	confirm_btn.custom_minimum_size = Vector2(110.0, 34.0)
	confirm_btn.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	confirm_btn.add_theme_color_override("font_color", Color("ff8787"))
	confirm_btn.pressed.connect(func() -> void:
		overlay.queue_free()
		_on_return_to_main_menu()
	)
	btn_row.add_child(confirm_btn)
	_animate_popup_in(panel)


func _show_pin_leave_dialog(order_index: int, pin_info: Dictionary) -> void:
	if _map == null:
		return
	var existing := get_node_or_null("PinLeaveDialog")
	if existing != null:
		existing.queue_free()
	if _sfx != null:
		_sfx.play("ui_open")

	var cid: String = str(_map.selected_country_id)
	var uid: String = str(pin_info.get("unit_id", ""))
	var from_tid: String = str(pin_info.get("tile_id", ""))
	var to_tid: String = str(pin_info.get("to_tile_id", ""))
	var must_leave: int = int(pin_info.get("must_leave", 1))
	var str_v: Variant = pin_info.get("strength", {})
	var avail_map: Dictionary = str_v if str_v is Dictionary else {}

	var overlay := ColorRect.new()
	overlay.name = "PinLeaveDialog"
	overlay.color = Color("060e16b0")
	overlay.theme = _make_theme()
	overlay.mouse_filter = Control.MOUSE_FILTER_STOP
	add_child(overlay)
	overlay.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)

	var center := CenterContainer.new()
	overlay.add_child(center)
	center.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)

	var panel := PanelContainer.new()
	panel.custom_minimum_size = Vector2(390.0, 0.0)
	panel.add_theme_stylebox_override("panel", _box(Color("0b1926f5"), Color("e9d5a8"), 20.0, 16.0))
	center.add_child(panel)

	var vbox := VBoxContainer.new()
	vbox.add_theme_constant_override("separation", 12)
	panel.add_child(vbox)

	var title := _label("单位被压制 · 选择留守兵力", 17, TITLE_COLOR)
	title.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	vbox.add_child(title)

	var desc := _label(
		"部队 #%s（%s → %s）被敌军压制，必须留下正好 %d 个单位留守原地，其余单位继续移动。" % [uid, from_tid, to_tid, must_leave],
		12,
		MUTED_COLOR
	)
	desc.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	desc.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	vbox.add_child(desc)

	var order: Array[String] = ["inf", "art", "arm", "SS", "CR", "CV", "BB", "ftr", "bmr"]
	var troops: Array[String] = []
	for tr in order:
		if int(avail_map.get(tr, 0)) > 0:
			troops.append(tr)
	for k in avail_map.keys():
		var ks: String = str(k)
		if not troops.has(ks) and int(avail_map.get(ks, 0)) > 0:
			troops.append(ks)

	var chosen: Dictionary = {}
	for tr in troops:
		chosen[tr] = 0

	var rows_box := VBoxContainer.new()
	rows_box.add_theme_constant_override("separation", 6)
	vbox.add_child(rows_box)

	var count_lbl := _label("已选留守：0 / %d" % must_leave, 13, Color("ffd43b"))
	count_lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	vbox.add_child(count_lbl)

	var btn_row := HBoxContainer.new()
	btn_row.alignment = BoxContainer.ALIGNMENT_CENTER
	btn_row.add_theme_constant_override("separation", 14)
	vbox.add_child(btn_row)

	var cancel_btn := Button.new()
	cancel_btn.text = "取消"
	cancel_btn.custom_minimum_size = Vector2(110.0, 34.0)
	cancel_btn.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	cancel_btn.pressed.connect(func() -> void:
		if _sfx != null:
			_sfx.play("ui_close")
		overlay.queue_free()
	)
	btn_row.add_child(cancel_btn)

	var confirm_btn := Button.new()
	confirm_btn.text = "确认留守并移动"
	confirm_btn.custom_minimum_size = Vector2(140.0, 34.0)
	confirm_btn.disabled = true
	confirm_btn.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	confirm_btn.add_theme_color_override("font_color", Color("8ce99a"))
	confirm_btn.pressed.connect(func() -> void:
		var req: Dictionary = {}
		for k in chosen.keys():
			var v: int = int(chosen[k])
			if v > 0:
				req[str(k)] = v
		overlay.queue_free()
		if pin_info.has("previous_choices"):
			var choices: Dictionary = pin_info["previous_choices"].duplicate(true)
			choices[from_tid] = req
			var raw_path: Variant = pin_info.get("path", [])
			var chosen_path: Array = raw_path if raw_path is Array else []
			_map.resume_pinned_order(cid, order_index, int(pin_info["version"]), choices, chosen_path)
		else:
			_map.execute_movement_order(order_index, req)
	)
	btn_row.add_child(confirm_btn)

	var val_labels: Dictionary = {}
	var minus_btns: Dictionary = {}
	var plus_btns: Dictionary = {}

	var refresh_state := func() -> void:
		var total_sel := 0
		for tr in troops:
			total_sel += int(chosen[tr])
		count_lbl.text = "已选留守：%d / %d" % [total_sel, must_leave]
		count_lbl.add_theme_color_override("font_color", Color("8ce99a") if total_sel == must_leave else Color("ffd43b"))
		confirm_btn.disabled = (total_sel != must_leave)
		for tr in troops:
			var cur: int = int(chosen[tr])
			var mx: int = int(avail_map.get(tr, 0))
			(val_labels[tr] as Label).text = "%d" % cur
			(minus_btns[tr] as Button).disabled = (cur <= 0)
			(plus_btns[tr] as Button).disabled = (cur >= mx or total_sel >= must_leave)

	for tr in troops:
		var avail: int = int(avail_map.get(tr, 0))
		var row := HBoxContainer.new()
		row.add_theme_constant_override("separation", 8)
		rows_box.add_child(row)

		var badge := TroopBadgeIcon.new()
		badge.country_id = cid
		badge.troop = tr
		badge.custom_minimum_size = Vector2(26.0, 20.0)
		badge.size_flags_vertical = Control.SIZE_SHRINK_CENTER
		row.add_child(badge)

		var tr_name := _label("%s（共 %d）" % [str(UNIT_SYMBOLS.TROOP_NAMES.get(tr, tr)), avail], 13, TEXT_COLOR)
		tr_name.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		row.add_child(tr_name)

		var m_btn := Button.new()
		m_btn.text = "-"
		m_btn.custom_minimum_size = Vector2(28.0, 26.0)
		m_btn.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
		var tr_key: String = tr
		m_btn.pressed.connect(func() -> void:
			chosen[tr_key] = maxi(0, int(chosen[tr_key]) - 1)
			refresh_state.call()
		)
		row.add_child(m_btn)
		minus_btns[tr] = m_btn

		var v_lbl := _label("0", 14, TITLE_COLOR)
		v_lbl.custom_minimum_size = Vector2(28.0, 0.0)
		v_lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
		row.add_child(v_lbl)
		val_labels[tr] = v_lbl

		var p_btn := Button.new()
		p_btn.text = "+"
		p_btn.custom_minimum_size = Vector2(28.0, 26.0)
		p_btn.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
		p_btn.pressed.connect(func() -> void:
			chosen[tr_key] = mini(avail, int(chosen[tr_key]) + 1)
			refresh_state.call()
		)
		row.add_child(p_btn)
		plus_btns[tr] = p_btn

	refresh_state.call()
	_animate_popup_in(panel)


func _show_route_choice_dialog(order_index: int, route_info: Dictionary) -> void:
	if _map == null:
		return
	var existing := get_node_or_null("RouteChoiceOverlay")
	if existing != null:
		existing.queue_free()

	var cid: String = str(route_info.get("country_id", _map.selected_country_id))
	var uid: String = str(route_info.get("unit_id", ""))
	var from_tid: String = str(route_info.get("tile_id", ""))
	var to_tid: String = str(route_info.get("to_tile_id", from_tid))
	var version: int = int(route_info.get("version", _map.match_version))
	var raw_opts: Variant = route_info.get("options", [])
	var opts: Array = raw_opts if raw_opts is Array else []
	if opts.is_empty():
		return

	var overlay := ColorRect.new()
	overlay.name = "RouteChoiceOverlay"
	overlay.color = Color(0.0, 0.0, 0.0, 0.56)
	overlay.theme = _make_theme()
	overlay.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	overlay.mouse_filter = Control.MOUSE_FILTER_STOP
	add_child(overlay)

	var center := CenterContainer.new()
	center.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	overlay.add_child(center)

	var panel := PanelContainer.new()
	panel.custom_minimum_size = Vector2(400.0, 0.0)
	panel.add_theme_stylebox_override("panel", _box(Color("0b1926fa"), TITLE_COLOR, 18.0, 14.0))
	center.add_child(panel)

	var vbox := VBoxContainer.new()
	vbox.add_theme_constant_override("separation", 10)
	panel.add_child(vbox)

	var title := _label("选择海军往返路径", 18, TITLE_COLOR)
	title.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	vbox.add_child(title)

	var desc := _label(
		"海军 #%s 执行原地往返（%s → 中转海域 → %s）。海军途径海域可能触发敌舰压制，请选择本次航线：" % [uid, from_tid, to_tid],
		12,
		MUTED_COLOR
	)
	desc.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	desc.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	vbox.add_child(desc)

	var list_box := VBoxContainer.new()
	list_box.add_theme_constant_override("separation", 6)
	vbox.add_child(list_box)

	for opt_v in opts:
		if not (opt_v is Dictionary):
			continue
		var opt: Dictionary = opt_v as Dictionary
		var raw_p: Variant = opt.get("path", [])
		if not (raw_p is Array) or (raw_p as Array).size() < 3:
			continue
		var path_arr: Array = raw_p as Array
		var mid_tid: String = str(opt.get("mid_tile_id", path_arr[1]))
		var enemy_ships: int = int(opt.get("enemy_ships", 0))
		var route_str: String = "%s → %s → %s" % [str(path_arr[0]), mid_tid, str(path_arr[2])]
		var note_str: String = "（敌舰 %d，可能被压制）" % enemy_ships if enemy_ships > 0 else "（无敌舰）"
		var btn := Button.new()
		btn.text = "%s  %s" % [route_str, note_str]
		btn.custom_minimum_size = Vector2(0.0, 36.0)
		btn.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
		btn.add_theme_font_size_override("font_size", 13)
		btn.add_theme_color_override("font_color", Color("ffd43b") if enemy_ships > 0 else Color("8ce99a"))
		var chosen_path: Array = path_arr.duplicate()
		btn.pressed.connect(func() -> void:
			overlay.queue_free()
			_map.resume_routed_order(cid, order_index, version, chosen_path)
		)
		list_box.add_child(btn)

	var cancel_row := HBoxContainer.new()
	cancel_row.alignment = BoxContainer.ALIGNMENT_CENTER
	vbox.add_child(cancel_row)
	var cancel_btn := Button.new()
	cancel_btn.text = "取消"
	cancel_btn.custom_minimum_size = Vector2(120.0, 32.0)
	cancel_btn.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	cancel_btn.pressed.connect(func() -> void:
		if _sfx != null:
			_sfx.play("ui_close")
		overlay.queue_free()
	)
	cancel_row.add_child(cancel_btn)
	_animate_popup_in(panel)


func _show_save_game_dialog() -> void:
	if _map == null:
		return
	if not _pending_save_context.is_empty():
		_show_save_toast("正在保存上一份存档，请稍候", false)
		return
	if bool(_map.is_multiplayer_match) and not bool(_map.is_room_host):
		_show_save_toast("多人模式下仅房主可以存档", true)
		return
	if get_node_or_null("SaveGameDialog") != null:
		return
	if _sfx != null:
		_sfx.play("ui_open")

	var overlay := ColorRect.new()
	overlay.name = "SaveGameDialog"
	overlay.color = Color("060e16b0")
	overlay.theme = _make_theme()
	overlay.mouse_filter = Control.MOUSE_FILTER_STOP
	add_child(overlay)
	overlay.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)

	var center := CenterContainer.new()
	overlay.add_child(center)
	center.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)

	var panel := PanelContainer.new()
	panel.custom_minimum_size = Vector2(400.0, 0.0)
	panel.add_theme_stylebox_override("panel", _box(Color("0b1926f5"), Color("e9d5a8"), 22.0, 18.0))
	center.add_child(panel)

	var vbox := VBoxContainer.new()
	vbox.add_theme_constant_override("separation", 12)
	panel.add_child(vbox)

	var title := _label("保存对局存档", 18, TITLE_COLOR)
	title.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	vbox.add_child(title)

	var sc_id: String = str(_map.get_selected_scenario_id()) if _map.has_method("get_selected_scenario_id") else "eastern_front"
	var default_name: String = SAVE_MANAGER.default_save_name(sc_id, int(_map.current_round), str(_map.current_phase))
	var mode_hint: String = "多人存档（可在多人模式中通过存档重新开房）" if bool(_map.is_multiplayer_match) else "单人存档（单人/多人模式均可加载）"
	var desc := _label(mode_hint, 12, MUTED_COLOR)
	desc.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	vbox.add_child(desc)

	var name_input := LineEdit.new()
	name_input.text = default_name
	name_input.placeholder_text = "输入存档名称"
	name_input.custom_minimum_size = Vector2(0.0, 34.0)
	vbox.add_child(name_input)

	var btn_row := HBoxContainer.new()
	btn_row.alignment = BoxContainer.ALIGNMENT_CENTER
	btn_row.add_theme_constant_override("separation", 14)
	vbox.add_child(btn_row)

	var cancel_btn := Button.new()
	cancel_btn.text = "取消"
	cancel_btn.custom_minimum_size = Vector2(110.0, 34.0)
	cancel_btn.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	cancel_btn.pressed.connect(func() -> void:
		if _sfx != null:
			_sfx.play("ui_close")
		overlay.queue_free()
	)
	btn_row.add_child(cancel_btn)

	var confirm_btn := Button.new()
	confirm_btn.text = "保存存档"
	confirm_btn.custom_minimum_size = Vector2(110.0, 34.0)
	confirm_btn.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	confirm_btn.add_theme_color_override("font_color", Color("8ce99a"))
	confirm_btn.pressed.connect(func() -> void:
		var chosen_name: String = name_input.text.strip_edges()
		if chosen_name.is_empty():
			chosen_name = default_name
		overlay.queue_free()
		_request_save("manual", chosen_name)
	)
	btn_row.add_child(confirm_btn)
	_animate_popup_in(panel)
	name_input.grab_focus()
	name_input.select_all()


func _can_save_now() -> bool:
	if _map == null:
		return false
	return (not bool(_map.is_multiplayer_match)) or bool(_map.is_room_host)


func _refresh_save_menu_state() -> void:
	if _game_menu == null:
		return
	var ok: bool = _can_save_now()
	var popup: PopupMenu = _game_menu.get_popup()
	var cid := str(_map.selected_country_id) if _map != null else ""
	var vote_idx := popup.get_item_index(5)
	popup.set_item_disabled(vote_idx, cid.is_empty() or not _map.game_winner.is_empty())
	var vote: Dictionary = _map.surrender_votes.get(_surrender_side(cid), {}) if not cid.is_empty() else {}
	popup.set_item_text(vote_idx, "投降…" if vote.is_empty() else "投降表决 (%d/%d)…" % [int(vote.count), int(vote.total)])
	for item_id: int in [0, 1]:
		var idx: int = popup.get_item_index(item_id)
		if idx >= 0:
			popup.set_item_disabled(idx, not ok)
	_game_menu.tooltip_text = "存档 / 返回主界面" if ok else "多人模式下仅房主可存档"


func _build_save_context() -> Dictionary:
	var ctx: Dictionary = {"selected_country_id": _map.selected_country_id}
	if _map.is_solo_mode:
		if _map.current_phase == "PLANNING":
			ctx["local_drafts"] = {"orders": _map.get_planning_drafts(), "bids": _bid_by_country.duplicate(true)}
		elif _map.current_phase == "PRODUCTION":
			ctx["local_drafts"] = {"production": _prod_draft_by_country.duplicate(true)}
	return ctx


func _request_save(kind: String, save_name: String) -> void:
	if _map == null or not _can_save_now():
		if kind != "auto":
			_show_save_toast("多人模式下仅房主可以存档", true)
		return
	if not _pending_save_context.is_empty():
		if kind != "auto":
			_show_save_toast("正在保存上一份存档，请稍候", false)
		return
	_pending_save_context = _build_save_context()
	_pending_save_kind = kind
	_pending_save_name = save_name
	_map.request_save_game(save_name)


func _quick_save() -> void:
	var sc_id: String = str(_map.get_selected_scenario_id()) if _map != null and _map.has_method("get_selected_scenario_id") else ""
	var sc_zh: String = str(SAVE_MANAGER.SCENARIO_LABELS.get(sc_id, sc_id))
	_request_save("quick", "快速存档 · %s" % sc_zh)


func _input(event: InputEvent) -> void:
	WINDOW_MODE.handle_input(get_window(), event)


func _unhandled_key_input(event: InputEvent) -> void:
	var key_event := event as InputEventKey
	if key_event != null and key_event.pressed and not key_event.echo and key_event.keycode == KEY_F5:
		_quick_save()
		get_viewport().set_input_as_handled()


func _on_save_exported(save_data: Dictionary) -> void:
	save_data.merge(_pending_save_context, true)
	var kind: String = _pending_save_kind
	var req_name: String = _pending_save_name
	_pending_save_context = {}
	_pending_save_kind = ""
	_pending_save_name = ""
	var res: Dictionary = SAVE_MANAGER.save_to_file(save_data, req_name, kind)
	if bool(res.get("ok", false)):
		var saved_name: String = str(res.get("name", ""))
		if kind == "auto":
			SAVE_MANAGER.prune_autosaves(str(save_data.get("match_id", "")), 3)
			_show_save_toast("已自动存档：%s" % saved_name, false)
		else:
			_show_save_toast("存档已保存：%s" % saved_name, false)
		if _sfx != null:
			_sfx.play("ui_open")
	else:
		_show_save_toast(str(res.get("error", "保存存档失败")), true)


func _show_save_toast(msg: String, is_error: bool) -> void:
	if _save_toast_tween != null:
		_save_toast_tween.kill()
		_save_toast_tween = null
	if _save_toast_panel != null and is_instance_valid(_save_toast_panel):
		_save_toast_panel.queue_free()
	var toast := PanelContainer.new()
	toast.mouse_filter = Control.MOUSE_FILTER_IGNORE
	toast.theme = _make_theme()
	var border_col: Color = Color("ff8787") if is_error else Color("51cf66")
	toast.add_theme_stylebox_override("panel", _box(Color("0b1926f0"), border_col, 18.0, 10.0))
	var icon_text: String = "✗  " if is_error else "✓  "
	var lbl := _label(icon_text + msg, 14, Color("ffa8a8") if is_error else Color("8ce99a"))
	lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	toast.add_child(lbl)
	add_child(toast)
	toast.set_anchors_and_offsets_preset(Control.PRESET_CENTER_BOTTOM)
	toast.grow_horizontal = Control.GROW_DIRECTION_BOTH
	toast.grow_vertical = Control.GROW_DIRECTION_BEGIN
	toast.offset_top = -96.0
	toast.offset_bottom = -96.0
	toast.modulate.a = 0.0
	_save_toast_panel = toast
	var tw := create_tween()
	_save_toast_tween = tw
	tw.tween_property(toast, "modulate:a", 1.0, 0.18).set_trans(Tween.TRANS_SINE).set_ease(Tween.EASE_OUT)
	tw.tween_interval(2.6)
	tw.tween_property(toast, "modulate:a", 0.0, 0.4)
	tw.tween_callback(toast.queue_free)


func _on_return_to_main_menu() -> void:
	if _map != null and _map.has_method("disconnect_match_client"):
		_map.disconnect_match_client()
	var tree := get_tree()
	if tree == null:
		return
	if tree.has_meta("multiplayer_client"):
		var client: Variant = tree.get_meta("multiplayer_client")
		tree.remove_meta("multiplayer_client")
		if client is Node and is_instance_valid(client):
			if client.has_method("disconnect_from_server"):
				client.call("disconnect_from_server")
			client.queue_free()
	for meta_key in ["multiplayer_player_id", "multiplayer_initial_state", "match_launch_mode"]:
		if tree.has_meta(meta_key):
			tree.remove_meta(meta_key)
	tree.change_scene_to_file("res://scenes/main_menu.tscn")


func _on_cycle_basemap() -> void:
	if _sfx != null:
		_sfx.play("ui_click")
	if _map != null and _map.has_method("cycle_basemap"):
		_map.cycle_basemap()


func _emit_state_diff_sfx(state: Dictionary) -> void:
	if _sfx == null:
		return
	var mv_log: Variant = state.get("movement_log", [])
	if mv_log is Array:
		if _last_movement_log_len >= 0 and mv_log.size() > _last_movement_log_len:
			var last_entry: Variant = mv_log[mv_log.size() - 1]
			if last_entry is Dictionary and last_entry.has("neutral_defender"):
				var invader := str(last_entry["country_id"])
				var defender := str(last_entry["neutral_defender"])
				_show_save_toast("%s 首次入侵 %s，压力 +1。防军由%s指挥。" % [
					UNIT_SYMBOLS.COUNTRY_NAMES.get(invader, invader), last_entry["to_tile_id"],
					UNIT_SYMBOLS.COUNTRY_NAMES.get(defender, defender)], false)
			if last_entry is Dictionary and str(last_entry.get("status", "")) == "skipped":
				_sfx.play("skip_order")
			else:
				_sfx.play("move_unit")
		_last_movement_log_len = mv_log.size()

	var carrier_list: Variant = state.get("carrier_pending_fleets", [])
	if carrier_list is Array:
		if _last_carrier_pending_len >= 0 and str(state.get("phase", "")) == "CARRIER_AIRCRAFT" and carrier_list.size() < _last_carrier_pending_len:
			_sfx.play("carrier_air")
		_last_carrier_pending_len = carrier_list.size()

	var to_list: Variant = state.get("turn_order", [])
	if to_list is Array:
		var filled := 0
		for item in to_list:
			if item != null:
				filled += 1
		if _last_turn_order_filled >= 0 and filled > _last_turn_order_filled:
			_sfx.play("confirm")
		_last_turn_order_filled = filled

	var countries: Variant = state.get("countries", {})
	if countries is Dictionary:
		for cid in countries:
			var entry: Variant = countries[cid]
			if not (entry is Dictionary):
				continue
			var m_val := int(entry.get("medals", 0))
			if _last_medals_by_country.has(cid) and m_val > int(_last_medals_by_country[cid]):
				_sfx.play("capture")
			_last_medals_by_country[cid] = m_val

			var st_val := str(entry.get("status", "start"))
			if _last_status_by_country.has(cid) and st_val != str(_last_status_by_country[cid]) and st_val != "start":
				_sfx.play("morale_alert")
			_last_status_by_country[cid] = st_val


func _on_basemap_changed(basemap_name: String, labels_visible: bool) -> void:
	if _basemap_button != null:
		_basemap_button.text = basemap_name
	_labels_visible = labels_visible
	if _labels_button != null:
		_labels_button.text = "编号" if _labels_visible else "编号✕"


func _toggle_overlays(button: Button) -> void:
	_overlays_visible = not _overlays_visible
	button.text = "区划" if _overlays_visible else "区划✕"
	if _map != null:
		_map.set_overlays_visible(_overlays_visible)


func _toggle_labels(button: Button) -> void:
	_labels_visible = not _labels_visible
	button.text = "编号" if _labels_visible else "编号✕"
	if _map != null:
		_map.set_labels_visible(_labels_visible)


func _toggle_silhouette_mode(button: Button) -> void:
	UNIT_SYMBOLS.use_silhouette_mode = not UNIT_SYMBOLS.use_silhouette_mode
	button.text = "剪影" if UNIT_SYMBOLS.use_silhouette_mode else "符号"
	if _sfx != null:
		_sfx.play("ui_click")
	if _map != null and _map.has_method("redraw_screen_labels"):
		_map.redraw_screen_labels()
	_refresh_battle_reports()
	_refresh_orders_list()
	_refresh_tile_info()
	if _battle_board != null and _battle_board.visible and _battle_board.has_method("_refresh_all"):
		_battle_board._refresh_all()


func _add_edit_panel(parent: HBoxContainer) -> void:
	_edit_panel = PanelContainer.new()
	_edit_panel.mouse_filter = Control.MOUSE_FILTER_STOP
	_edit_panel.size_flags_vertical = Control.SIZE_SHRINK_END
	_edit_panel.custom_minimum_size = Vector2(360.0, 0.0)
	_edit_panel.add_theme_stylebox_override("panel", _box(PANEL_BACKGROUND, PANEL_BORDER, 12.0, 8.0))
	_edit_panel.visible = false
	parent.add_child(_edit_panel)

	var lines := VBoxContainer.new()
	lines.mouse_filter = Control.MOUSE_FILTER_IGNORE
	lines.add_theme_constant_override("separation", 6)
	_edit_panel.add_child(lines)

	var title := _label("地块划分编辑（临时功能）", 13, TITLE_COLOR)
	lines.add_child(title)

	_edit_tile_label = _label("点击地图选择要编辑的地块", 12, TEXT_COLOR)
	lines.add_child(_edit_tile_label)

	var hint := _label("青色=当前地块 · 琥珀色=相邻地块 · 拖顶点移动 · 拖边中点加点 · 右键删点 · Ctrl+Z 撤销", 11, MUTED_COLOR)
	hint.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	lines.add_child(hint)

	var toggles := HBoxContainer.new()
	toggles.add_theme_constant_override("separation", 6)
	lines.add_child(toggles)
	_edit_link_button = _add_toggle_button(toggles, "联动邻点: 开", "拖拽或删除时同步相邻地块的重合顶点（按住Shift可临时断开）", _toggle_edit_link, 112.0)
	_edit_snap_button = _add_toggle_button(toggles, "自动吸附: 开", "拖拽顶点时自动吸附到其他地块的顶点或边界（按住Ctrl可临时关闭）", _toggle_edit_snap, 112.0)
	_edit_box_button = _add_toggle_button(toggles, "框选删点: 关", "开启后左键框选批量删除当前地块的顶点（也可按住Alt直接框选）", _toggle_edit_box, 112.0)

	var buttons := HBoxContainer.new()
	buttons.add_theme_constant_override("separation", 6)
	lines.add_child(buttons)

	_edit_undo_button = _add_button(buttons, "撤销", "撤销上一步修改 (Ctrl+Z)", Callable(self, &"_on_edit_undo"), 90.0, 13)
	_edit_undo_button.disabled = true
	_edit_save_button = _add_button(buttons, "保存副本", "将修改后的地块划分保存为带时间戳的 JSON 副本", Callable(self, &"_on_edit_save_copy"), 120.0, 13)

	_edit_status_label = _label("", 11, MUTED_COLOR)
	_edit_status_label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_edit_status_label.visible = false
	lines.add_child(_edit_status_label)


func _toggle_edit_mode(button: Button) -> void:
	_edit_mode = not _edit_mode
	button.text = "编辑✓" if _edit_mode else "编辑"
	if _map != null and _map.has_method("set_edit_mode"):
		_map.set_edit_mode(_edit_mode)
	if _edit_panel != null:
		_edit_panel.visible = _edit_mode


func _toggle_edit_link(button: Button) -> void:
	_edit_link_neighbors = not _edit_link_neighbors
	button.text = "联动邻点: 开" if _edit_link_neighbors else "联动邻点: 关"
	if _map != null and _map.has_method("set_edit_link_neighbors"):
		_map.set_edit_link_neighbors(_edit_link_neighbors)


func _toggle_edit_snap(button: Button) -> void:
	_edit_snap_enabled = not _edit_snap_enabled
	button.text = "自动吸附: 开" if _edit_snap_enabled else "自动吸附: 关"
	if _map != null and _map.has_method("set_edit_snap_enabled"):
		_map.set_edit_snap_enabled(_edit_snap_enabled)


func _toggle_edit_box(button: Button) -> void:
	_edit_box_mode = not _edit_box_mode
	button.text = "框选删点: 开" if _edit_box_mode else "框选删点: 关"
	if _map != null and _map.has_method("set_edit_box_mode"):
		_map.set_edit_box_mode(_edit_box_mode)


func _on_edit_undo() -> void:
	if _map != null and _map.has_method("undo_tile_edit"):
		_map.undo_tile_edit()


func _on_edit_save_copy() -> void:
	if _map == null or not _map.has_method("save_edited_tiles_copy"):
		return
	var result: Dictionary = _map.save_edited_tiles_copy()
	if _edit_status_label != null:
		_edit_status_label.visible = true
		if bool(result.get("ok", false)):
			var path_str := str(result.get("path", result.get("res_path", "")))
			var count := int(result.get("modified_count", 0))
			_edit_status_label.add_theme_color_override("font_color", Color("8ce99a"))
			_edit_status_label.text = "已保存副本（修改 %d 个地块）：\n%s" % [count, path_str]
		else:
			_edit_status_label.add_theme_color_override("font_color", Color("ff8787"))
			_edit_status_label.text = "保存失败：%s" % str(result.get("error", "未知错误"))


func _on_edit_state_changed(enabled: bool, undo_count: int, dirty: bool, selected_tile: Dictionary) -> void:
	_edit_mode = enabled
	if _edit_button != null:
		_edit_button.text = "编辑✓" if enabled else "编辑"
	if _edit_panel != null:
		_edit_panel.visible = enabled
	if _edit_tile_label != null:
		if selected_tile.is_empty():
			_edit_tile_label.text = "点击地图选择要编辑的地块"
		else:
			var tid := str(selected_tile.get("id", ""))
			var tname := str(selected_tile.get("name_zh", ""))
			if tname.is_empty():
				tname = str(selected_tile.get("name", ""))
			var nb_list: Array = selected_tile.get("neighbors", [])
			_edit_tile_label.text = "当前地块: %s %s%s（相邻 %d 个）" % [tid, tname, " *" if dirty else "", nb_list.size()]
	if _edit_undo_button != null:
		_edit_undo_button.disabled = undo_count <= 0
		_edit_undo_button.text = "撤销 (%d)" % undo_count if undo_count > 0 else "撤销"


func _add_button(
		parent: HBoxContainer, title: String, tip: String, action: Callable,
		width: float, font_size: int
) -> Button:
	var button := Button.new()
	button.text = title
	button.tooltip_text = tip
	button.custom_minimum_size = Vector2(width, 36.0)
	button.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	button.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	button.add_theme_font_size_override("font_size", font_size)
	button.pressed.connect(action)
	parent.add_child(button)
	return button


func _add_toggle_button(
		parent: HBoxContainer, title: String, tip: String, handler: Callable, width: float
) -> Button:
	var button := Button.new()
	button.text = title
	button.tooltip_text = tip
	button.custom_minimum_size = Vector2(width, 36.0)
	button.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	button.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	button.add_theme_font_size_override("font_size", 14)
	button.pressed.connect(func() -> void: handler.call(button))
	parent.add_child(button)
	return button


func _label(title: String, font_size: int, color: Color) -> Label:
	var label := Label.new()
	label.text = title
	label.mouse_filter = Control.MOUSE_FILTER_IGNORE
	label.add_theme_font_size_override("font_size", font_size)
	label.add_theme_color_override("font_color", color)
	return label


func _make_theme() -> Theme:
	var theme := Theme.new()
	theme.set_color("font_color", "Button", TEXT_COLOR)
	theme.set_color("font_hover_color", "Button", TITLE_COLOR)
	theme.set_color("font_pressed_color", "Button", TITLE_COLOR)
	theme.set_color("font_disabled_color", "Button", Color("5f7480"))
	theme.set_stylebox("normal", "Button", _box(Color("142838"), Color("354f5d")))
	theme.set_stylebox("hover", "Button", _box(Color("1e414a"), Color("6d9d99")))
	theme.set_stylebox("pressed", "Button", _box(Color("1e3b48"), Color("9eaf92")))
	theme.set_stylebox("disabled", "Button", _box(Color("0b1722"), Color("233440")))
	theme.set_stylebox("focus", "Button", _box(Color.TRANSPARENT, Color("a4c5b0")))
	var sb_track := _box(Color("08131d"), Color("233947"), 2.0, 2.0)
	var sb_grab := _box(Color("385465"), Color("6d9d99"), 2.0, 2.0)
	theme.set_stylebox("scroll", "VScrollBar", sb_track)
	theme.set_stylebox("grabber", "VScrollBar", sb_grab)
	theme.set_stylebox("grabber_highlight", "VScrollBar", _box(Color("4f7488"), Color("9eaf92"), 2.0, 2.0))
	return theme


func _animate_popup_in(ctrl: Control) -> void:
	if ctrl == null:
		return
	ctrl.modulate.a = 0.0
	var tw := create_tween()
	tw.tween_property(ctrl, "modulate:a", 1.0, 0.16).set_trans(Tween.TRANS_SINE).set_ease(Tween.EASE_OUT)


func _box(fill: Color, border: Color, horizontal: float = 7.0, vertical: float = 3.0) -> StyleBoxFlat:
	var box := StyleBoxFlat.new()
	box.bg_color = fill
	box.border_color = border
	box.set_border_width_all(1)
	box.set_corner_radius_all(5)
	box.content_margin_left = horizontal
	box.content_margin_right = horizontal
	box.content_margin_top = vertical
	box.content_margin_bottom = vertical
	return box


func _get_prod_draft(cid: String) -> Dictionary:
	if not _prod_draft_by_country.has(cid):
		_prod_draft_by_country[cid] = {
			"units": {
				"inf": 0, "art": 0, "arm": 0, "ftr": 0, "bmr": 0,
				"SS": 0, "CR": 0, "CV": 0, "BB": 0,
			},
			"relief_count": 0,
			"relief_payment": {"oil": 0, "iron": 0, "osr": 0},
		}
	return _prod_draft_by_country[cid]


func _make_table_cell(child: Control, bg: Color, min_w: float = 0.0) -> PanelContainer:
	var cell := PanelContainer.new()
	if min_w > 0.0:
		cell.custom_minimum_size = Vector2(min_w, 24.0)
	else:
		cell.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	cell.add_theme_stylebox_override("panel", _box(bg, PANEL_BORDER, 5.0, 2.0))
	cell.add_child(child)
	return cell


func _render_refit_deployments(my_cid: String, deps_c: Dictionary) -> void:
	var has_any := false
	for t_deps in deps_c.values():
		if t_deps is Dictionary:
			for v in t_deps.values():
				if int(v) > 0:
					has_any = true
					break
	if not has_any:
		_orders_list.add_child(_label("2. 部署单位：无待部署单位", 12, Color("8ce99a")))
		return

	_orders_list.add_child(_label("2. 部署单位（新建番号或加入已有部队，上限8）：", 11, Color("ffd43b")))
	var show_token_hint := false
	var cmd_tokens_map: Dictionary = _map.get_command_tokens(my_cid) if _map.has_method("get_command_tokens") else {}
	var troop_names := {"inf": "步兵", "art": "炮兵", "arm": "坦克", "ftr": "战斗机", "bmr": "轰炸机", "SS": "潜艇", "CR": "巡洋", "CV": "航母", "BB": "战列"}
	for tid_key in deps_c:
		var tid: String = str(tid_key)
		var t_deps: Variant = deps_c[tid_key]
		if not (t_deps is Dictionary):
			continue
		var excess := int(_map.deployment_excess.get(my_cid, {}).get(tid, 0))
		if excess > 0:
			_orders_list.add_child(_label("%s 产能受损，请销毁 %d 个超额单位（计入伤亡）" % [tid, excess], 11, Color("ff8787")))
		var tile: Dictionary = _map.get_tile(tid)
		var existing_units: Array[Dictionary] = []
		for u in tile.get("units", []):
			if u is Dictionary and str(u.get("country_id", "")) == my_cid:
				existing_units.append(u)
		var port_seas: Array[String] = []
		if tile.get("kind") == "sea":
			port_seas.append(tid)
		elif _map.has_method("get_port_sea_tiles"):
			port_seas.assign(_map.get_port_sea_tiles(tid))
		var existing_sea_units: Array[Dictionary] = []
		for sid in port_seas:
			var sea_tile: Dictionary = _map.get_tile(sid)
			for u in sea_tile.get("units", []):
				if u is Dictionary and str(u.get("country_id", "")) == my_cid and str(u.get("unit_type", "")) == "navy":
					existing_sea_units.append(u)
		for troop_k in t_deps:
			var tk: String = str(troop_k)
			var cnt := int(t_deps[troop_k])
			if cnt <= 0:
				continue
			var req_utype := "army" if tk in ["inf", "art", "arm"] else ("navy" if tk in ["BB", "CV", "CR", "SS"] else "air_force")
			var row := HBoxContainer.new()
			row.add_theme_constant_override("separation", 4)
			_orders_list.add_child(row)
			var loc_suffix: String = ("→%s" % port_seas[0]) if (req_utype == "navy" and not port_seas.is_empty()) else ""
			var lbl := _label("%s%s · %s ×%d" % [tid, loc_suffix, str(troop_names.get(tk, tk)), cnt], 11, TEXT_COLOR)
			lbl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
			row.add_child(lbl)

			if excess > 0:
				var scrap := Button.new()
				scrap.text = "销毁 1 个"
				scrap.add_theme_font_size_override("font_size", 11)
				scrap.pressed.connect(func() -> void:
					scrap.disabled = true
					_map.destroy_pending_deployment(my_cid, tid, tk)
				)
				row.add_child(scrap)
				continue
			var ct_info: Variant = cmd_tokens_map.get(req_utype, null)
			var ct_avail: int = int(ct_info.get("available", 1)) if ct_info is Dictionary else 1
			var ct_lim: int = int(ct_info.get("limit", 0)) if ct_info is Dictionary else 0

			var new_btn := Button.new()
			var batch := mini(cnt, 8)
			new_btn.text = "建新(%d)" % batch if ct_avail > 0 else "无兵牌"
			new_btn.disabled = (ct_avail <= 0)
			new_btn.custom_minimum_size = Vector2(56.0, 20.0)
			new_btn.add_theme_font_size_override("font_size", 10)
			if ct_avail <= 0:
				new_btn.tooltip_text = "该军种指挥兵牌已达上限（%d/%d），请先并入已有编队或合并其他编队腾牌" % [ct_lim, ct_lim]
			elif req_utype == "navy" and not port_seas.is_empty():
				new_btn.tooltip_text = "在港口相邻海域 %s 新建海军编队" % port_seas[0]
			new_btn.pressed.connect(func() -> void:
				_map.deploy_create_unit(tid, {tk: batch})
			)
			row.add_child(new_btn)

			var candidate_units: Array[Dictionary] = existing_sea_units if req_utype == "navy" else existing_units
			var has_add_target := false
			for eu in candidate_units:
				if str(eu.get("unit_type", "")) != req_utype:
					continue
				var euid := str(eu.get("id", ""))
				if euid.is_empty() or eu.get("is_pending_production", false) or eu.get("is_carrier_air", false):
					continue
				var eu_total := 0
				for v in eu.get("strength", {}).values():
					eu_total += int(v)
				if eu_total > 0 and eu_total < 8:
					has_add_target = true
					var add_btn := Button.new()
					add_btn.text = "入#%s" % euid
					add_btn.custom_minimum_size = Vector2(48.0, 20.0)
					add_btn.add_theme_font_size_override("font_size", 10)
					if req_utype == "navy":
						add_btn.tooltip_text = "并入相邻海域 %s 的 TF-%s 舰队" % [str(eu.get("tile_id", "")), euid]
					add_btn.pressed.connect(func() -> void:
						_map.deploy_add_to_unit(tid, euid, {tk: 1})
					)
					row.add_child(add_btn)
					break
			if ct_avail <= 0 and not has_add_target:
				show_token_hint = true
				var scrap_ct := Button.new()
				scrap_ct.text = "销毁1(无牌)"
				scrap_ct.custom_minimum_size = Vector2(68.0, 20.0)
				scrap_ct.add_theme_font_size_override("font_size", 10)
				scrap_ct.tooltip_text = "无可用指挥兵牌且无空位编队：按规则销毁 1 个单位（不计入伤亡表）"
				scrap_ct.pressed.connect(func() -> void:
					scrap_ct.disabled = true
					_map.destroy_pending_deployment(my_cid, tid, tk)
				)
				row.add_child(scrap_ct)
	if show_token_hint:
		var hint := _label("无兵牌且没有空位时，可先合并同一地块的同军种部队腾出兵牌。仍无法部署时，自选销毁多余单位，不计伤亡。", 11, Color("ffd43b"))
		hint.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
		_orders_list.add_child(hint)


func _render_production_panel() -> void:
	var cid := str(_map.selected_country_id)
	if _map.production_assigning:
		_render_production_assignment_panel(cid)
		return
	var draft: Dictionary = _get_prod_draft(cid)
	var units_map: Dictionary = draft["units"]
	var r_cnt := int(draft["relief_count"])
	var r_pay: Dictionary = draft["relief_payment"]
	var is_locked: bool = _map.phase_confirmations.has(cid)

	_orders_title.text = "阶段 8：生产表"
	_orders_title.add_theme_color_override("font_color", TITLE_COLOR)
	_orders_title.modulate = Color.WHITE
	_orders_list.modulate = Color.WHITE

	var grid := GridContainer.new()
	grid.columns = 5
	grid.add_theme_constant_override("h_separation", 2)
	grid.add_theme_constant_override("v_separation", 2)
	_orders_list.add_child(grid)

	var hdr_bg := Color("142838")
	var row_bg_a := Color("0d1c29")
	var row_bg_b := Color("102232")
	for h in [["单位", 78.0], ["数量", 74.0]]:
		var hl := _label(str(h[0]), 11, TITLE_COLOR)
		hl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
		grid.add_child(_make_table_cell(hl, hdr_bg, float(h[1])))
	for r_hdr in [["oil", "油"], ["iron", "钢"], ["osr", "民用物资"]]:
		var rk: String = str(r_hdr[0])
		var r_wrap := CenterContainer.new()
		r_wrap.tooltip_text = str(r_hdr[1])
		var r_ico := TextureRect.new()
		r_ico.texture = RES_HUD_ICONS.get(rk) as Texture2D
		r_ico.texture_filter = CanvasItem.TEXTURE_FILTER_LINEAR_WITH_MIPMAPS
		r_ico.custom_minimum_size = Vector2(16.0, 16.0)
		r_ico.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
		r_ico.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
		r_ico.mouse_filter = Control.MOUSE_FILTER_IGNORE
		r_wrap.add_child(r_ico)
		grid.add_child(_make_table_cell(r_wrap, hdr_bg, 44.0))

	var defs := [
		["inf", "步兵", 0, 0, 2],
		["art", "炮兵", 0, 2, 1],
		["arm", "坦克", 1, 2, 1],
		["ftr", "战斗机", 2, 1, 1],
		["bmr", "轰炸机", 2, 2, 1],
		["SS", "潜艇", 1, 2, 1],
		["CR", "巡洋舰", 2, 3, 2],
		["CV", "航母", 4, 3, 3],
		["BB", "战列舰", 3, 4, 3],
	]

	var need_oil := int(r_pay.get("oil", 0))
	var need_iron := int(r_pay.get("iron", 0))
	var need_osr := int(r_pay.get("osr", 0))
	for i in range(defs.size()):
		var d: Array = defs[i]
		var rbg: Color = row_bg_a if (i % 2 == 0) else row_bg_b
		var tid: String = str(d[0])
		var cnt := int(units_map.get(tid, 0))
		need_oil += int(d[2]) * cnt
		need_iron += int(d[3]) * cnt
		need_osr += int(d[4]) * cnt

		var name_lbl := _label(str(d[1]), 11, TEXT_COLOR)
		grid.add_child(_make_table_cell(name_lbl, rbg, 78.0))

		var qty_box := HBoxContainer.new()
		qty_box.alignment = BoxContainer.ALIGNMENT_CENTER
		qty_box.add_theme_constant_override("separation", 2)
		var minus_btn := Button.new()
		minus_btn.text = "-"
		minus_btn.custom_minimum_size = Vector2(20.0, 18.0)
		minus_btn.disabled = is_locked or cnt <= 0
		minus_btn.pressed.connect(func() -> void:
			units_map[tid] = maxi(0, cnt - 1)
			_refresh_orders_list()
		)
		qty_box.add_child(minus_btn)
		var cnt_lbl := _label(str(cnt), 11, TITLE_COLOR)
		cnt_lbl.custom_minimum_size = Vector2(18.0, 0.0)
		cnt_lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
		qty_box.add_child(cnt_lbl)
		var plus_btn := Button.new()
		plus_btn.text = "+"
		plus_btn.custom_minimum_size = Vector2(20.0, 18.0)
		plus_btn.disabled = is_locked
		plus_btn.pressed.connect(func() -> void:
			units_map[tid] = cnt + 1
			_refresh_orders_list()
		)
		qty_box.add_child(plus_btn)
		grid.add_child(_make_table_cell(qty_box, rbg, 74.0))

		for col_idx in [2, 3, 4]:
			var v := int(d[col_idx])
			var clbl := _label(str(v) if v > 0 else "-", 11, TEXT_COLOR if v > 0 else MUTED_COLOR)
			clbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
			grid.add_child(_make_table_cell(clbl, rbg, 44.0))

	# Relief goods row in table (5 any resources -> self-allocated in 油/钢/民 columns)
	var rel_bg := Color("122826")
	grid.add_child(_make_table_cell(_label("救济(5任意)", 11, Color("8ce99a")), rel_bg, 78.0))
	var r_qty := HBoxContainer.new()
	r_qty.alignment = BoxContainer.ALIGNMENT_CENTER
	r_qty.add_theme_constant_override("separation", 2)
	var r_minus := Button.new()
	r_minus.text = "-"
	r_minus.custom_minimum_size = Vector2(20.0, 18.0)
	r_minus.disabled = is_locked or r_cnt <= 0
	r_minus.pressed.connect(func() -> void:
		draft["relief_count"] = maxi(0, r_cnt - 1)
		_refresh_orders_list()
	)
	r_qty.add_child(r_minus)
	var r_cnt_lbl := _label(str(r_cnt), 11, TITLE_COLOR)
	r_cnt_lbl.custom_minimum_size = Vector2(18.0, 0.0)
	r_cnt_lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	r_qty.add_child(r_cnt_lbl)
	var r_plus := Button.new()
	r_plus.text = "+"
	r_plus.custom_minimum_size = Vector2(20.0, 18.0)
	r_plus.disabled = is_locked
	r_plus.pressed.connect(func() -> void:
		draft["relief_count"] = r_cnt + 1
		_refresh_orders_list()
	)
	r_qty.add_child(r_plus)
	grid.add_child(_make_table_cell(r_qty, rel_bg, 74.0))

	for rkey in ["oil", "iron", "osr"]:
		var rk_str: String = str(rkey)
		var rv := int(r_pay.get(rk_str, 0))
		var pbox := HBoxContainer.new()
		pbox.alignment = BoxContainer.ALIGNMENT_CENTER
		pbox.add_theme_constant_override("separation", 1)
		var pm := Button.new()
		pm.text = "-"
		pm.custom_minimum_size = Vector2(14.0, 18.0)
		pm.disabled = is_locked or r_cnt <= 0 or rv <= 0
		pm.pressed.connect(func() -> void:
			r_pay[rk_str] = maxi(0, rv - 1)
			_refresh_orders_list()
		)
		pbox.add_child(pm)
		var pl := _label(str(rv), 10, TEXT_COLOR)
		pl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
		pbox.add_child(pl)
		var pp := Button.new()
		pp.text = "+"
		pp.custom_minimum_size = Vector2(14.0, 18.0)
		pp.disabled = is_locked or r_cnt <= 0
		pp.pressed.connect(func() -> void:
			r_pay[rk_str] = rv + 1
			_refresh_orders_list()
		)
		pbox.add_child(pp)
		grid.add_child(_make_table_cell(pbox, rel_bg, 44.0))

	# Totals row in table
	var sp: Dictionary = _map.get_country_stockpile(cid)
	var sp_oil: int = int(sp.get("oil", 0))
	var sp_iron: int = int(sp.get("iron", 0))
	var sp_osr: int = int(sp.get("osr", 0))
	var pay_sum := int(r_pay.get("oil", 0)) + int(r_pay.get("iron", 0)) + int(r_pay.get("osr", 0))
	var pay_req := r_cnt * 5
	var afford := need_oil <= sp_oil and need_iron <= sp_iron and need_osr <= sp_osr
	var pay_ok := (pay_sum == pay_req)

	grid.add_child(_make_table_cell(_label("合计消耗", 11, TITLE_COLOR), hdr_bg, 78.0))
	var status_lbl := _label("%d/%d" % [pay_sum, pay_req] if r_cnt > 0 else ("可支付" if afford else "不足"), 10, Color("8ce99a") if (afford and pay_ok) else Color("ff8787"))
	status_lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	grid.add_child(_make_table_cell(status_lbl, hdr_bg, 74.0))
	for tot_pair in [[need_oil, sp_oil], [need_iron, sp_iron], [need_osr, sp_osr]]:
		var n_v: int = int(tot_pair[0])
		var s_v: int = int(tot_pair[1])
		var tl := _label(str(n_v), 11, Color("8ce99a") if n_v <= s_v else Color("ff8787"))
		tl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
		grid.add_child(_make_table_cell(tl, hdr_bg, 44.0))

	# Expected remaining row below totals
	var rem_bg := Color("0f2030")
	grid.add_child(_make_table_cell(_label("预计剩余", 11, MUTED_COLOR), rem_bg, 78.0))
	var rem_hint := _label("现有-消耗", 10, MUTED_COLOR)
	rem_hint.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	grid.add_child(_make_table_cell(rem_hint, rem_bg, 74.0))
	for rem_val: int in [sp_oil - need_oil, sp_iron - need_iron, sp_osr - need_osr]:
		var rl := _label(str(rem_val), 11, Color("8ce99a") if rem_val > 0 else (TEXT_COLOR if rem_val == 0 else Color("ff8787")))
		rl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
		grid.add_child(_make_table_cell(rl, rem_bg, 44.0))

	if _confirm_planning_button != null:
		_confirm_planning_button.disabled = (not is_locked) and (not afford or not pay_ok)
		_apply_phase_confirm_button("确认生产", "所有玩家确认后扣除资源并进入下一轮")

	# Neutral trade section (once per round before confirming production)
	if not is_locked and _map.neutral_trade_enabled:
		var traded: bool = _map.round_traded_countries.has(cid)
		if cid == "CHN":
			_orders_list.add_child(_label("中立国贸易：中国不可进行贸易", 11, MUTED_COLOR))
		elif traded:
			_orders_list.add_child(_label("中立国贸易：本轮已完成 1 次贸易", 11, Color("8ce99a")))
		else:
			var t_opts: Array = _map.available_trades.get(cid, [])
			if not t_opts.is_empty():
				var hdr_row := HBoxContainer.new()
				hdr_row.add_theme_constant_override("separation", 3)
				_orders_list.add_child(hdr_row)
				hdr_row.add_child(_label("中立国贸易 (每轮1次):", 11, TITLE_COLOR))
				for rate_pair in [["osr", 5], ["iron", 3], ["oil", 2]]:
					var r_k: String = rate_pair[0]
					var r_v: int = rate_pair[1]
					var sep_txt := " " if r_k == "osr" else "="
					hdr_row.add_child(_label("%s%d" % [sep_txt, r_v], 10, MUTED_COLOR))
					var r_ico := TextureRect.new()
					r_ico.texture = RES_HUD_ICONS.get(r_k)
					r_ico.custom_minimum_size = Vector2(12.0, 12.0)
					r_ico.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
					r_ico.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
					hdr_row.add_child(r_ico)
				var r_names := {"oil": "油", "iron": "钢", "osr": "民"}
				var r_blocks := {"oil": 2, "iron": 3, "osr": 5}
				for opt in t_opts:
					if not (opt is Dictionary):
						continue
					var n_tid := str(opt.get("tile_id", ""))
					var recv_r := str(opt.get("trade_resource", ""))
					var recv_amt := int(opt.get("receive_amount", 0))
					var t_tile: Dictionary = _map.get_tile(n_tid)
					var n_name := str(t_tile.get("name_zh", n_tid))
					var trow := HBoxContainer.new()
					trow.add_theme_constant_override("separation", 4)
					trow.alignment = BoxContainer.ALIGNMENT_CENTER
					_orders_list.add_child(trow)
					var tlbl := _label("%s %s +%d" % [n_tid, n_name, recv_amt], 10, TEXT_COLOR)
					trow.add_child(tlbl)
					var recv_ico := TextureRect.new()
					recv_ico.texture = RES_HUD_ICONS.get(recv_r)
					recv_ico.custom_minimum_size = Vector2(14.0, 14.0)
					recv_ico.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
					recv_ico.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
					recv_ico.tooltip_text = "获得 %d %s" % [recv_amt, str(r_names.get(recv_r, recv_r))]
					trow.add_child(recv_ico)
					var spacer := Control.new()
					spacer.size_flags_horizontal = Control.SIZE_EXPAND_FILL
					trow.add_child(spacer)
					for g_r in ["oil", "iron", "osr"]:
						if g_r == recv_r:
							continue
						var g_str: String = str(g_r)
						var g_amt := int(r_blocks[g_str])
						var tbtn := Button.new()
						tbtn.text = "%d" % g_amt
						tbtn.icon = RES_HUD_ICONS.get(g_str)
						tbtn.expand_icon = true
						tbtn.icon_alignment = HORIZONTAL_ALIGNMENT_RIGHT
						tbtn.custom_minimum_size = Vector2(44.0, 22.0)
						tbtn.add_theme_font_size_override("font_size", 10)
						tbtn.tooltip_text = "支付 %d %s 换取 %d %s" % [g_amt, str(r_names[g_str]), recv_amt, str(r_names.get(recv_r, recv_r))]
						tbtn.disabled = int(sp.get(g_str, 0)) < g_amt
						tbtn.pressed.connect(func() -> void:
							_map.execute_trade(n_tid, g_str)
						)
						trow.add_child(tbtn)


func _render_production_assignment_panel(cid: String) -> void:
	_orders_title.text = "阶段 8：分配生产单位到地块"
	_orders_title.add_theme_color_override("font_color", TITLE_COLOR)
	_orders_title.modulate = Color.WHITE
	_orders_list.modulate = Color.WHITE

	var pool_c: Dictionary = _map.production_pool.get(cid, {})
	var remaining := 0
	for v in pool_c.values():
		remaining += int(v)

	if remaining > 0 and (str(_map.selected_production_troop).is_empty() or int(pool_c.get(_map.selected_production_troop, 0)) <= 0):
		for tk in pool_c:
			if int(pool_c[tk]) > 0:
				_map.selected_production_troop = str(tk)
				break

	var troop_names := {"inf": "步兵", "art": "炮兵", "arm": "坦克", "ftr": "战斗机", "bmr": "轰炸机", "SS": "潜艇", "CR": "巡洋", "CV": "航母", "BB": "战列"}
	var pool_row := HFlowContainer.new()
	pool_row.add_theme_constant_override("h_separation", 4)
	pool_row.add_theme_constant_override("v_separation", 4)
	_orders_list.add_child(pool_row)
	if remaining == 0:
		pool_row.add_child(_label("本国待分配单位：已全部放置", 11, Color("8ce99a")))
	else:
		pool_row.add_child(_label("待分配:", 11, TITLE_COLOR))
		for tk in pool_c:
			var c := int(pool_c[tk])
			if c <= 0:
				continue
			var t_str := str(tk)
			var btn := Button.new()
			btn.text = "%s×%d%s" % [str(troop_names.get(t_str, t_str)), c, " ✓" if _map.selected_production_troop == t_str else ""]
			btn.custom_minimum_size = Vector2(56.0, 22.0)
			btn.add_theme_font_size_override("font_size", 10)
			btn.pressed.connect(func() -> void:
				_map.selected_production_troop = t_str
				_refresh_orders_list()
			)
			pool_row.add_child(btn)

		var sel_for_discard := str(_map.selected_production_troop)
		if not sel_for_discard.is_empty() and int(pool_c.get(sel_for_discard, 0)) > 0:
			var discard_row := HBoxContainer.new()
			discard_row.add_theme_constant_override("separation", 6)
			_orders_list.add_child(discard_row)
			var d_troop := sel_for_discard
			var d_label := str(troop_names.get(d_troop, d_troop))
			var discard_btn := Button.new()
			discard_btn.text = "销毁 1 个%s（无地可放时使用）" % d_label
			discard_btn.custom_minimum_size = Vector2(0.0, 22.0)
			discard_btn.add_theme_font_size_override("font_size", 10)
			discard_btn.add_theme_color_override("font_color", Color("ff8787"))
			discard_btn.tooltip_text = "手动销毁 1 个当前选中的待分配单位（不退还资源，防止无地分配卡死）"
			discard_btn.pressed.connect(func() -> void:
				_show_discard_production_dialog(d_troop, d_label)
			)
			discard_row.add_child(discard_btn)

	var deps_c: Dictionary = _map.pending_deployments.get(cid, {})
	var prod_tiles: Array[Dictionary] = _map.get_producible_tiles_for(cid)
	if cid == "CHN":
		_orders_list.add_child(_label("步兵分配后立即部署，确认前可撤回", 11, TITLE_COLOR))
	var sel_troop := str(_map.selected_production_troop)
	for tile in prod_tiles:
		var tid := str(tile["id"])
		var econ: Dictionary = tile.get("economy", {})
		var limit := int(econ.get("production_unit_limit", econ.get("victory_points", 0)))
		var is_industrial := bool(econ.get("can_produce_units", false))
		if cid == "CHN" and not is_industrial:
			limit = int(econ.get("victory_points", 0))
		var can_place_here := is_industrial or (cid == "CHN" and sel_troop == "inf" and int(econ.get("victory_points", 0)) > 0)
		var port_ok: bool = _map.has_production_port(tid, sel_troop)
		var t_deps: Dictionary = deps_c.get(tid, {}).duplicate()
		if cid == "CHN" and _map.mobilized_infantry.has(tid):
			t_deps["inf"] = int(_map.mobilized_infantry[tid])
		var cur := 0
		var parts := []
		for tk in t_deps:
			var c := int(t_deps[tk])
			if c > 0:
				cur += c
				parts.append("%s×%d" % [str(troop_names.get(str(tk), str(tk))), c])
		var row := HBoxContainer.new()
		row.add_theme_constant_override("separation", 4)
		_orders_list.add_child(row)
		var mob_tag := "" if is_industrial else "[动员]"
		var lbl := _label("%s%s (%d/%d) %s" % [mob_tag, tid, cur, limit, ",".join(parts)], 11, TEXT_COLOR if cur <= limit else Color("ff8787"))
		lbl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		if not is_industrial:
			lbl.tooltip_text = "中国非工业领土仅可动员步兵"
		row.add_child(lbl)

		var add_btn := Button.new()
		add_btn.text = "+"
		add_btn.custom_minimum_size = Vector2(22.0, 20.0)
		add_btn.disabled = (remaining <= 0 or cur >= limit or sel_troop.is_empty() or not can_place_here or not port_ok)
		if not port_ok:
			add_btn.tooltip_text = "没有通往当前剧本开放海域的港口"
		add_btn.pressed.connect(func() -> void:
			_map.assign_production_unit(tid, str(_map.selected_production_troop), 1)
		)
		row.add_child(add_btn)

		if cur > 0:
			var last_tk := ""
			for tk in t_deps:
				if int(t_deps[tk]) > 0:
					last_tk = str(tk)
			var rem_btn := Button.new()
			rem_btn.text = "-"
			rem_btn.custom_minimum_size = Vector2(22.0, 20.0)
			rem_btn.pressed.connect(func() -> void:
				if not last_tk.is_empty():
					_map.unassign_production_unit(tid, last_tk, 1)
			)
			row.add_child(rem_btn)

	_orders_list.add_child(_label("提示：选中待分配兵种后，也可直接点击地图上的己方工厂地块放置", 10, MUTED_COLOR))
	if _confirm_planning_button != null:
		var is_locked: bool = _map.phase_confirmations.has(cid)
		_confirm_planning_button.disabled = (not is_locked) and (remaining > 0)
		_apply_phase_confirm_button("确认分配", "所有国家分配完毕并确认后进入下一轮")


func _show_discard_production_dialog(troop: String, troop_label: String) -> void:
	if _map == null:
		return
	var existing := get_node_or_null("DiscardProductionDialog")
	if existing != null:
		existing.queue_free()

	var overlay := ColorRect.new()
	overlay.name = "DiscardProductionDialog"
	overlay.set_anchors_preset(Control.PRESET_FULL_RECT)
	overlay.color = Color(0.02, 0.04, 0.06, 0.55)
	overlay.mouse_filter = Control.MOUSE_FILTER_STOP
	add_child(overlay)

	var center := CenterContainer.new()
	center.set_anchors_preset(Control.PRESET_FULL_RECT)
	overlay.add_child(center)

	var panel := PanelContainer.new()
	panel.custom_minimum_size = Vector2(360.0, 0.0)
	panel.add_theme_stylebox_override("panel", _box(PANEL_BACKGROUND, Color("ff8787"), 16.0, 14.0))
	center.add_child(panel)

	var box := VBoxContainer.new()
	box.add_theme_constant_override("separation", 10)
	panel.add_child(box)

	var title := _label("确认销毁待分配单位", 16, Color("ff8787"))
	box.add_child(title)

	var desc := _label(
		"确定要销毁 1 个待分配的「%s」吗？\n不退还已消耗资源，仅用于无合法地块可放置时解除卡死。" % troop_label,
		12,
		TEXT_COLOR
	)
	desc.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	box.add_child(desc)

	var btns := HBoxContainer.new()
	btns.alignment = BoxContainer.ALIGNMENT_END
	btns.add_theme_constant_override("separation", 8)
	box.add_child(btns)

	var cancel_btn := Button.new()
	cancel_btn.text = "取消"
	cancel_btn.custom_minimum_size = Vector2(72.0, 28.0)
	cancel_btn.pressed.connect(func() -> void: overlay.queue_free())
	btns.add_child(cancel_btn)

	var ok_btn := Button.new()
	ok_btn.text = "确认销毁"
	ok_btn.custom_minimum_size = Vector2(88.0, 28.0)
	ok_btn.add_theme_color_override("font_color", Color("ff8787"))
	ok_btn.pressed.connect(func() -> void:
		_map.discard_production_unit(troop, 1)
		overlay.queue_free()
	)
	btns.add_child(ok_btn)
	_animate_popup_in(panel)


func _render_morale_penalties_panel(cid: String) -> void:
	_orders_title.text = "阶段 7：压力等级结算"
	_orders_title.add_theme_color_override("font_color", TITLE_COLOR)
	_orders_title.modulate = Color.WHITE
	_orders_list.modulate = Color.WHITE

	var need_discard := int(_map.pending_resource_discard.get(cid, 0))
	var need_desert := int(_map.pending_desertions.get(cid, 0))

	if need_discard > 0:
		if not _morale_discard_draft.has(cid):
			_morale_discard_draft[cid] = {"oil": 0, "iron": 0, "osr": 0}
		var d: Dictionary = _morale_discard_draft[cid]
		var sp: Dictionary = _map.get_country_stockpile(cid)
		var d_sum := int(d.get("oil", 0)) + int(d.get("iron", 0)) + int(d.get("osr", 0))
		_orders_list.add_child(_label("劳工与社会动荡：需丢弃 %d 点任意资源 (%d/%d)" % [need_discard, d_sum, need_discard], 12, Color("ff8787")))
		var row := HBoxContainer.new()
		row.add_theme_constant_override("separation", 4)
		_orders_list.add_child(row)
		for rk in [["oil", "油"], ["iron", "钢"], ["osr", "民"]]:
			var rkey: String = str(rk[0])
			var rname: String = str(rk[1])
			var rv := int(d.get(rkey, 0))
			var have := int(sp.get(rkey, 0))
			var bm := Button.new()
			bm.text = "-"
			bm.custom_minimum_size = Vector2(20.0, 20.0)
			bm.disabled = rv <= 0
			bm.pressed.connect(func() -> void:
				d[rkey] = maxi(0, rv - 1)
				_refresh_orders_list()
			)
			row.add_child(bm)
			row.add_child(_label("%s:%d" % [rname, rv], 11, TEXT_COLOR))
			var bp := Button.new()
			bp.text = "+"
			bp.custom_minimum_size = Vector2(20.0, 20.0)
			bp.disabled = (rv >= have or d_sum >= need_discard)
			bp.pressed.connect(func() -> void:
				d[rkey] = rv + 1
				_refresh_orders_list()
			)
			row.add_child(bp)
		var ok_d := Button.new()
		ok_d.text = "确认丢弃"
		ok_d.disabled = (d_sum != need_discard)
		ok_d.add_theme_font_size_override("font_size", 11)
		ok_d.pressed.connect(func() -> void:
			_map.discard_morale_resources(d)
			_morale_discard_draft.erase(cid)
		)
		row.add_child(ok_d)

	if need_desert > 0:
		_orders_list.add_child(_label("大规模叛逃：需从地图撤离 %d 个单位（不减压力）" % need_desert, 12, Color("ff8787")))
		var sel_tile: Dictionary = _map.get_selected_tile()
		var troop_zh := {"inf": "步兵", "art": "炮兵", "arm": "坦克", "ftr": "战斗机", "bmr": "轰炸机", "SS": "潜艇", "CR": "巡洋", "CV": "航母", "BB": "战列"}
		var shown_any := false
		for tile_u in (sel_tile.get("units", []) if not sel_tile.is_empty() else []):
			if not (tile_u is Dictionary) or bool(tile_u.get("is_pending_production", false)):
				continue
			if str(tile_u.get("country_id", "")) != cid:
				continue
			var uid := str(tile_u.get("id", ""))
			var strength: Dictionary = tile_u.get("strength", {})
			for tk in strength:
				var cnt := int(strength[tk])
				if cnt <= 0:
					continue
				shown_any = true
				var t_str := str(tk)
				var urow := HBoxContainer.new()
				urow.add_theme_constant_override("separation", 6)
				_orders_list.add_child(urow)
				var ulbl := _label("#%s %s ×%d" % [uid, str(troop_zh.get(t_str, t_str)), cnt], 11, TEXT_COLOR)
				ulbl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
				urow.add_child(ulbl)
				var db := Button.new()
				db.text = "叛逃-1"
				db.custom_minimum_size = Vector2(56.0, 20.0)
				db.add_theme_font_size_override("font_size", 10)
				db.pressed.connect(func() -> void:
					_map.desert_morale_troop(uid, t_str, 1)
				)
				urow.add_child(db)
		if not shown_any:
			_orders_list.add_child(_label("请点击地图上含己方部队的地块选择叛逃单位", 11, MUTED_COLOR))

	if need_discard == 0 and need_desert == 0:
		_orders_list.add_child(_label("本国压力惩罚已处理完毕（含铁路/指令上限/经济崩溃等被动效果）", 11, Color("8ce99a")))

	if _confirm_planning_button != null:
		var is_locked: bool = _map.phase_confirmations.has(cid)
		_confirm_planning_button.disabled = (not is_locked) and (need_discard > 0 or need_desert > 0)
		_apply_phase_confirm_button("完成压力结算", "所有国家处理完压力惩罚并确认后进入生产阶段")


func _build_game_over_banner(hud_theme: Theme) -> void:
	_game_over_dialog = MATCH_REPORT_DIALOG.new()
	_game_over_dialog.name = "GameOverReportDialog"
	_game_over_dialog.theme = hud_theme
	_game_over_dialog.inspect_board_requested.connect(func() -> void:
		_game_over_dismissed = true
		if _reopen_report_button != null:
			_reopen_report_button.show()
	)
	_game_over_dialog.return_menu_requested.connect(_on_return_to_main_menu)
	add_child(_game_over_dialog)

	_reopen_report_button = Button.new()
	_reopen_report_button.name = "ReopenFinalReportButton"
	_reopen_report_button.theme = hud_theme
	_reopen_report_button.text = "查看终局战报"
	_reopen_report_button.custom_minimum_size = Vector2(148.0, 34.0)
	_reopen_report_button.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	_reopen_report_button.add_theme_font_size_override("font_size", 14)
	_reopen_report_button.add_theme_color_override("font_color", TITLE_COLOR)
	var btn_sb := _box(Color("112738f0"), TITLE_COLOR, 14.0, 5.0)
	btn_sb.set_border_width_all(2)
	btn_sb.set_corner_radius_all(6)
	var btn_hover: StyleBoxFlat = btn_sb.duplicate() as StyleBoxFlat
	btn_hover.bg_color = Color("1b3a52f5")
	_reopen_report_button.add_theme_stylebox_override("normal", btn_sb)
	_reopen_report_button.add_theme_stylebox_override("hover", btn_hover)
	_reopen_report_button.add_theme_stylebox_override("pressed", btn_hover)
	_reopen_report_button.hide()
	_reopen_report_button.pressed.connect(func() -> void:
		_game_over_dismissed = false
		_reopen_report_button.hide()
		_last_shown_report_sig = ""
		_refresh_game_over_banner()
	)
	add_child(_reopen_report_button)
	_reopen_report_button.set_anchors_and_offsets_preset(Control.PRESET_CENTER_TOP)
	_reopen_report_button.offset_top = 86.0
	_reopen_report_button.offset_bottom = 120.0
	_reopen_report_button.offset_left = -74.0
	_reopen_report_button.offset_right = 74.0


func _build_fallback_final_report() -> Dictionary:
	var winner: String = str(_map.game_winner)
	var reason: String = str(_map.game_over_reason)
	var cas: Dictionary = _map.casualty_totals if _map.casualty_totals is Dictionary else {}
	var ax_cas: int = 0
	var al_cas: int = 0
	for k in cas.keys():
		var v: Variant = cas[k]
		if v is Dictionary:
			ax_cas += int((v as Dictionary).get("axis", 0))
			al_cas += int((v as Dictionary).get("allies", 0))
	return {
		"scenario_id": _map.get_selected_scenario_id() if _map.has_method("get_selected_scenario_id") else "eastern_front",
		"mode": "multiplayer" if _map.is_multiplayer_match else ("solo_offline" if _map.solo_ai else "solo_sandbox"),
		"round_number": int(_map.current_round),
		"winner": winner,
		"game_over_reason": reason,
		"nations": {},
		"side_totals": {},
		"casualty_totals": cas,
		"total_casualties": {"axis": ax_cas, "allies": al_cas},
		"battle_count": _map.battle_reports.size(),
		"battle_highlights": _map.battle_reports,
	}


func _refresh_game_over_banner() -> void:
	if _game_over_dialog == null or _map == null:
		return
	var winner := str(_map.game_winner)
	if winner.is_empty():
		_game_over_dismissed = false
		_last_shown_report_sig = ""
		_game_over_dialog.hide()
		if _reopen_report_button != null:
			_reopen_report_button.hide()
		return
	var report: Dictionary = _map.final_report if not _map.final_report.is_empty() else _build_fallback_final_report()
	if _game_over_dismissed:
		if _reopen_report_button != null:
			_reopen_report_button.show()
		return
	if _reopen_report_button != null:
		_reopen_report_button.hide()
	var sig: String = "%s:%s:%d:%d" % [winner, str(report.get("match_id", "")), int(report.get("round_number", 0)), int(report.get("battle_count", 0))]
	if not _game_over_dialog.visible or sig != _last_shown_report_sig:
		_last_shown_report_sig = sig
		_game_over_dialog.call("show_report", report, true)
