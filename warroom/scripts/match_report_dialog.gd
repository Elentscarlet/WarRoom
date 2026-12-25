extends Control
class_name MatchReportDialog

## Reusable final battle settlement / match report overlay for both in-game end screen and Online Hall.

signal inspect_board_requested
signal return_menu_requested
signal closed

const TEXT_COLOR := Color("e4edf0")
const MUTED_COLOR := Color("9ab0ba")
const ACCENT := Color("e9d5a8")
const AXIS_COLOR := Color("ff8787")
const ALLIES_COLOR := Color("69db7c")
const DRAW_COLOR := Color("ffd43b")

const COUNTRY_NAMES := {
	"GER": "德国",
	"ITA": "意大利",
	"JPN": "日本",
	"SOV": "苏联",
	"UK": "英国",
	"USA": "美国",
	"CHN": "中国",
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

const SCENARIO_LABELS := {
	"eastern_front": "东线战场",
	"war_in_europe": "欧洲战场",
	"war_in_the_pacific": "太平洋战场",
	"global_war": "全球战争",
}

const MODE_LABELS := {
	"solo_deepseek": "单人 · DeepSeek AI",
	"solo_gemini": "单人 · Gemini AI",
	"solo_offline": "单人 · 离线 AI",
	"solo_sandbox": "单人沙盒",
	"multiplayer": "多人联机",
}

const TROOP_LABELS := {
	"inf": "步",
	"art": "炮",
	"arm": "坦",
	"ftr": "战",
	"bmr": "轰",
	"sub": "潜",
	"crs": "巡",
	"bs": "战列",
	"cv": "航母",
}

const STATUS_LABELS := {
	"WHITE": "稳定",
	"YELLOW": "警戒",
	"ORANGE": "动摇",
	"RED": "危急",
	"COLLAPSED": "已崩溃",
}

const STATUS_COLORS := {
	"WHITE": Color("8ce99a"),
	"YELLOW": Color("ffd43b"),
	"ORANGE": Color("ff922b"),
	"RED": Color("ff6b6b"),
	"COLLAPSED": Color("adb5bd"),
}

var _panel: PanelContainer
var _accent_bar: ColorRect
var _title_label: Label
var _reason_label: Label
var _meta_row: HBoxContainer
var _content_box: VBoxContainer
var _scroll: ScrollContainer
var _footer_row: HBoxContainer
var _in_game_mode := true


func _ready() -> void:
	set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	mouse_filter = Control.MOUSE_FILTER_STOP
	hide()
	_build_ui()
	resized.connect(_fit_panel_size)


func _unhandled_input(event: InputEvent) -> void:
	if not visible:
		return
	if event is InputEventKey:
		var key_ev := event as InputEventKey
		if key_ev.pressed and not key_ev.echo and key_ev.keycode == KEY_ESCAPE:
			get_viewport().set_input_as_handled()
			if _in_game_mode:
				hide()
				inspect_board_requested.emit()
			else:
				hide()
				closed.emit()


func _build_ui() -> void:
	var scrim := ColorRect.new()
	scrim.color = Color(0.02, 0.05, 0.09, 0.78)
	scrim.mouse_filter = Control.MOUSE_FILTER_STOP
	add_child(scrim)
	scrim.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)

	var center := CenterContainer.new()
	center.mouse_filter = Control.MOUSE_FILTER_PASS
	add_child(center)
	center.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)

	_panel = PanelContainer.new()
	_panel.custom_minimum_size = Vector2(760.0, 520.0)
	var sb := _box(Color("0b1824fa"), ACCENT, 0.0, 0.0)
	sb.set_border_width_all(2)
	sb.set_corner_radius_all(10)
	sb.shadow_color = Color(0.0, 0.0, 0.0, 0.65)
	sb.shadow_size = 28
	_panel.add_theme_stylebox_override("panel", sb)
	center.add_child(_panel)

	var root_v := VBoxContainer.new()
	root_v.add_theme_constant_override("separation", 0)
	_panel.add_child(root_v)

	_accent_bar = ColorRect.new()
	_accent_bar.custom_minimum_size = Vector2(0.0, 6.0)
	_accent_bar.color = ACCENT
	root_v.add_child(_accent_bar)

	var inner_margin := MarginContainer.new()
	inner_margin.size_flags_vertical = Control.SIZE_EXPAND_FILL
	inner_margin.add_theme_constant_override("margin_left", 24)
	inner_margin.add_theme_constant_override("margin_right", 24)
	inner_margin.add_theme_constant_override("margin_top", 18)
	inner_margin.add_theme_constant_override("margin_bottom", 18)
	root_v.add_child(inner_margin)

	var body := VBoxContainer.new()
	body.size_flags_vertical = Control.SIZE_EXPAND_FILL
	body.add_theme_constant_override("separation", 12)
	inner_margin.add_child(body)

	# Header
	var header := VBoxContainer.new()
	header.add_theme_constant_override("separation", 6)
	body.add_child(header)

	_title_label = _lbl("终局战报", 30, ACCENT)
	_title_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	header.add_child(_title_label)

	_reason_label = _lbl("", 14, TEXT_COLOR)
	_reason_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_reason_label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	header.add_child(_reason_label)

	_meta_row = HBoxContainer.new()
	_meta_row.alignment = BoxContainer.ALIGNMENT_CENTER
	_meta_row.add_theme_constant_override("separation", 8)
	header.add_child(_meta_row)

	body.add_child(HSeparator.new())

	# Scrollable report body
	_scroll = ScrollContainer.new()
	_scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	body.add_child(_scroll)

	_content_box = VBoxContainer.new()
	_content_box.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_content_box.add_theme_constant_override("separation", 14)
	_scroll.add_child(_content_box)

	body.add_child(HSeparator.new())

	# Footer buttons
	_footer_row = HBoxContainer.new()
	_footer_row.alignment = BoxContainer.ALIGNMENT_CENTER
	_footer_row.add_theme_constant_override("separation", 14)
	body.add_child(_footer_row)


func _fit_panel_size() -> void:
	if _panel == null:
		return
	var vp := get_viewport_rect().size
	if vp.x <= 0.0 or vp.y <= 0.0:
		return
	var target_w: float = clampf(vp.x * 0.86, 560.0, 900.0)
	var target_h: float = clampf(vp.y * 0.86, 440.0, 720.0)
	_panel.custom_minimum_size = Vector2(target_w, target_h)


func show_report(report: Dictionary, in_game_mode: bool = true) -> void:
	_in_game_mode = in_game_mode
	_fit_panel_size()

	var winner: String = str(report.get("winner", ""))
	var accent_col: Color = ACCENT
	if winner == "axis":
		_title_label.text = "轴心国胜利！"
		accent_col = Color("ff922b")
	elif winner == "allies":
		_title_label.text = "同盟国胜利！"
		accent_col = Color("69db7c")
	else:
		_title_label.text = "双方平局"
		accent_col = DRAW_COLOR
	_title_label.add_theme_color_override("font_color", accent_col)
	_accent_bar.color = accent_col

	var reason: String = str(report.get("game_over_reason", "")).strip_edges()
	_reason_label.text = reason if not reason.is_empty() else "已达成终局胜利条件"

	_clear_children(_meta_row)
	var sc_id: String = str(report.get("scenario_id", "eastern_front"))
	var mode_id: String = str(report.get("mode", ""))
	var rounds: int = int(report.get("round_number", 1))
	var duration_sec: int = int(report.get("duration_sec", 0))
	var battle_count: int = int(report.get("battle_count", 0))
	var finished_at: String = str(report.get("finished_at", ""))

	_meta_row.add_child(_chip(str(SCENARIO_LABELS.get(sc_id, sc_id)), Color("1a3346"), Color("5aa0c8")))
	if not mode_id.is_empty():
		var mode_col: Color = Color("3a2b52") if mode_id == "solo_deepseek" else (Color("183754") if mode_id == "solo_gemini" else Color("1f3a2e"))
		var mode_bdr: Color = Color("b197fc") if mode_id == "solo_deepseek" else (Color("74c0fc") if mode_id == "solo_gemini" else Color("6db37a"))
		_meta_row.add_child(_chip(str(MODE_LABELS.get(mode_id, mode_id)), mode_col, mode_bdr))
	_meta_row.add_child(_chip("共 %d 轮" % rounds, Color("172838"), Color("4a6575")))
	if duration_sec > 0:
		_meta_row.add_child(_chip("耗时 %s" % _format_duration(duration_sec), Color("172838"), Color("4a6575")))
	_meta_row.add_child(_chip("战役 %d 场" % battle_count, Color("172838"), Color("4a6575")))
	if not finished_at.is_empty():
		_meta_row.add_child(_chip(_format_time_short(finished_at), Color("12202d"), Color("39505e")))

	_clear_children(_content_box)
	_populate_side_summary(report)
	_populate_nations(report)
	_populate_casualties(report)
	_populate_ai_review(report)
	_populate_battles(report)

	_clear_children(_footer_row)
	if _in_game_mode:
		var inspect_btn := _action_btn("查看棋盘", Color("193246"), Color("5b7e91"))
		inspect_btn.custom_minimum_size = Vector2(140.0, 40.0)
		inspect_btn.pressed.connect(func() -> void:
			hide()
			inspect_board_requested.emit()
		)
		_footer_row.add_child(inspect_btn)

		var menu_btn := _action_btn("返回主菜单", Color("214e3a"), Color("51cf66"))
		menu_btn.custom_minimum_size = Vector2(160.0, 40.0)
		menu_btn.pressed.connect(func() -> void:
			hide()
			return_menu_requested.emit()
		)
		_footer_row.add_child(menu_btn)
	else:
		var close_btn := _action_btn("关闭战报", Color("193246"), ACCENT)
		close_btn.custom_minimum_size = Vector2(160.0, 40.0)
		close_btn.pressed.connect(func() -> void:
			hide()
			closed.emit()
		)
		_footer_row.add_child(close_btn)

	if _scroll != null:
		_scroll.scroll_vertical = 0
	show()
	move_to_front()


func _populate_side_summary(report: Dictionary) -> void:
	var raw_sides: Variant = report.get("side_totals", {})
	var side_totals: Dictionary = raw_sides if raw_sides is Dictionary else {}
	var raw_cas: Variant = report.get("total_casualties", {})
	var total_cas: Dictionary = raw_cas if raw_cas is Dictionary else {}
	var winner: String = str(report.get("winner", ""))

	var raw_ax: Variant = side_totals.get("axis", {})
	var ax: Dictionary = raw_ax if raw_ax is Dictionary else {}
	var raw_al: Variant = side_totals.get("allies", {})
	var al: Dictionary = raw_al if raw_al is Dictionary else {}

	var row := HBoxContainer.new()
	row.add_theme_constant_override("separation", 12)
	_content_box.add_child(row)

	row.add_child(_build_side_card("轴心国阵营", ax, int(total_cas.get("axis", 0)), winner == "axis", Color("451d24"), Color("ff8787")))
	row.add_child(_build_side_card("同盟国阵营", al, int(total_cas.get("allies", 0)), winner == "allies", Color("16362d"), Color("69db7c")))


func _build_side_card(title: String, stats: Dictionary, casualties: int, is_winner: bool, bg: Color, accent: Color) -> Control:
	var card := PanelContainer.new()
	card.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	var sb := _box(bg, accent if is_winner else Color("3b5363"), 14.0, 10.0)
	if is_winner:
		sb.set_border_width_all(2)
	card.add_theme_stylebox_override("panel", sb)

	var v := VBoxContainer.new()
	v.add_theme_constant_override("separation", 6)
	card.add_child(v)

	var head := HBoxContainer.new()
	head.add_theme_constant_override("separation", 8)
	v.add_child(head)
	head.add_child(_lbl(title, 16, accent))
	if is_winner:
		head.add_child(_chip("胜利", Color("3a2f12"), DRAW_COLOR))

	var grid := HBoxContainer.new()
	grid.add_theme_constant_override("separation", 14)
	v.add_child(grid)
	grid.add_child(_stat_pair("领土", "%d 格" % int(stats.get("tiles", 0))))
	grid.add_child(_stat_pair("战略点", "%d VP" % int(stats.get("vp", 0))))
	grid.add_child(_stat_pair("首都", "%d" % int(stats.get("capitals", 0))))
	grid.add_child(_stat_pair("残余兵力", "%d" % int(stats.get("units", 0))))
	grid.add_child(_stat_pair("累计战损", "%d" % casualties))
	return card


func _stat_pair(label_text: String, val_text: String) -> VBoxContainer:
	var box := VBoxContainer.new()
	box.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	box.add_theme_constant_override("separation", 1)
	var top := _lbl(label_text, 11, MUTED_COLOR)
	var bot := _lbl(val_text, 15, TEXT_COLOR)
	box.add_child(top)
	box.add_child(bot)
	return box


func _populate_nations(report: Dictionary) -> void:
	var raw_nations: Variant = report.get("nations", {})
	if not (raw_nations is Dictionary) or (raw_nations as Dictionary).is_empty():
		return
	var nations: Dictionary = raw_nations as Dictionary

	_content_box.add_child(_section_header("各国终局态势"))

	var ordered_cids: Array[String] = []
	for cid_order: String in ["GER", "ITA", "JPN", "SOV", "UK", "USA", "CHN"]:
		if nations.has(cid_order):
			ordered_cids.append(cid_order)
	for k in nations.keys():
		var ks: String = str(k)
		if not ordered_cids.has(ks):
			ordered_cids.append(ks)

	for cid: String in ordered_cids:
		var raw_entry: Variant = nations.get(cid)
		if not (raw_entry is Dictionary):
			continue
		var entry: Dictionary = raw_entry as Dictionary
		_content_box.add_child(_build_nation_row(cid, entry))


func _build_nation_row(cid: String, entry: Dictionary) -> Control:
	var side: String = str(entry.get("side", ""))
	var border_col: Color = Color("70383f") if side == "axis" else Color("2f6653")
	var row_panel := PanelContainer.new()
	row_panel.add_theme_stylebox_override("panel", _box(Color("102232"), border_col, 12.0, 9.0))

	var h := HBoxContainer.new()
	h.add_theme_constant_override("separation", 12)
	row_panel.add_child(h)

	# Flag + Country + Controller
	var id_col := VBoxContainer.new()
	id_col.custom_minimum_size = Vector2(150.0, 0.0)
	id_col.add_theme_constant_override("separation", 4)
	h.add_child(id_col)

	var top_id := HBoxContainer.new()
	top_id.add_theme_constant_override("separation", 8)
	id_col.add_child(top_id)
	if COUNTRY_FLAG_TEXTURES.has(cid):
		var flag := TextureRect.new()
		flag.texture = COUNTRY_FLAG_TEXTURES[cid] as Texture2D
		flag.custom_minimum_size = Vector2(32.0, 21.0)
		flag.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
		flag.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_COVERED
		flag.texture_filter = CanvasItem.TEXTURE_FILTER_LINEAR_WITH_MIPMAPS
		top_id.add_child(flag)
	top_id.add_child(_lbl(str(COUNTRY_NAMES.get(cid, cid)), 15, TEXT_COLOR))

	var pname: String = str(entry.get("player_name", "玩家"))
	var is_ai: bool = bool(entry.get("is_ai", false))
	id_col.add_child(_lbl(pname if is_ai else ("玩家：%s" % pname), 12, Color("b197fc") if is_ai else ACCENT))

	# Middle metrics
	var mid_col := VBoxContainer.new()
	mid_col.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	mid_col.add_theme_constant_override("separation", 4)
	h.add_child(mid_col)

	var raw_stock: Variant = entry.get("stockpile", {})
	var stock: Dictionary = raw_stock if raw_stock is Dictionary else {}
	var line1 := "领土 %d 格 · %d VP（首都 %d） · 剩余资源：油 %d / 钢 %d / 民 %d" % [
		int(entry.get("tiles", 0)),
		int(entry.get("vp", 0)),
		int(entry.get("capitals", 0)),
		int(stock.get("oil", 0)),
		int(stock.get("iron", 0)),
		int(stock.get("osr", 0)),
	]
	mid_col.add_child(_lbl(line1, 13, TEXT_COLOR))

	var raw_troops: Variant = entry.get("units_by_troop", {})
	var troops: Dictionary = raw_troops if raw_troops is Dictionary else {}
	var troop_parts: Array[String] = []
	for tk: String in ["inf", "art", "arm", "ftr", "bmr", "sub", "crs", "bs", "cv"]:
		var cnt: int = int(troops.get(tk, 0))
		if cnt > 0:
			troop_parts.append("%s%d" % [str(TROOP_LABELS.get(tk, tk)), cnt])
	var troop_str: String = " ".join(troop_parts) if not troop_parts.is_empty() else "全军覆没"
	var line2 := "残余兵力 %d（%s）" % [int(entry.get("total_units", 0)), troop_str]
	mid_col.add_child(_lbl(line2, 12, MUTED_COLOR))

	# Right morale/medals column
	var right_col := VBoxContainer.new()
	right_col.custom_minimum_size = Vector2(126.0, 0.0)
	right_col.alignment = BoxContainer.ALIGNMENT_CENTER
	right_col.add_theme_constant_override("separation", 4)
	h.add_child(right_col)

	var st_key: String = str(entry.get("status", "WHITE"))
	var st_lbl: String = str(STATUS_LABELS.get(st_key, st_key))
	var st_col: Color = STATUS_COLORS.get(st_key, TEXT_COLOR) as Color
	var status_row := HBoxContainer.new()
	status_row.alignment = BoxContainer.ALIGNMENT_END
	status_row.add_theme_constant_override("separation", 6)
	right_col.add_child(status_row)
	status_row.add_child(_chip(st_lbl, Color("162635"), st_col))

	var morale_lbl := _lbl("压力 %d/%d · 勋章 %d" % [
		int(entry.get("stress", 0)),
		int(entry.get("pressure_limit", 0)),
		int(entry.get("medals", 0)),
	], 12, MUTED_COLOR)
	morale_lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT
	right_col.add_child(morale_lbl)

	return row_panel


func _populate_casualties(report: Dictionary) -> void:
	var raw_cas: Variant = report.get("casualty_totals", {})
	if not (raw_cas is Dictionary) or (raw_cas as Dictionary).is_empty():
		return
	var cas_map: Dictionary = raw_cas as Dictionary

	var round_nums: Array[int] = []
	for k in cas_map.keys():
		var ks: String = str(k)
		if ks.is_valid_int():
			round_nums.append(int(ks))
	round_nums.sort()
	if round_nums.is_empty():
		return

	_content_box.add_child(_section_header("每轮阵营战损对比（轴心 vs 同盟）"))

	var max_val: int = 1
	for r: int in round_nums:
		var raw_v: Variant = cas_map.get(str(r), {})
		if raw_v is Dictionary:
			var vd: Dictionary = raw_v as Dictionary
			max_val = maxi(max_val, maxi(int(vd.get("axis", 0)), int(vd.get("allies", 0))))

	var panel := PanelContainer.new()
	panel.add_theme_stylebox_override("panel", _box(Color("0e1e2c"), Color("314857"), 12.0, 10.0))
	_content_box.add_child(panel)

	var list_v := VBoxContainer.new()
	list_v.add_theme_constant_override("separation", 6)
	panel.add_child(list_v)

	for r: int in round_nums:
		var raw_v: Variant = cas_map.get(str(r), {})
		var vd: Dictionary = raw_v if raw_v is Dictionary else {}
		var ax_c: int = int(vd.get("axis", 0))
		var al_c: int = int(vd.get("allies", 0))

		var row := HBoxContainer.new()
		row.add_theme_constant_override("separation", 10)
		list_v.add_child(row)

		var r_lbl := _lbl("第 %d 轮" % r, 12, MUTED_COLOR)
		r_lbl.custom_minimum_size = Vector2(54.0, 0.0)
		row.add_child(r_lbl)

		var ax_lbl := _lbl("轴心 %2d" % ax_c, 12, AXIS_COLOR)
		ax_lbl.custom_minimum_size = Vector2(62.0, 0.0)
		row.add_child(ax_lbl)

		var ax_bar := ProgressBar.new()
		ax_bar.show_percentage = false
		ax_bar.max_value = float(max_val)
		ax_bar.value = float(ax_c)
		ax_bar.custom_minimum_size = Vector2(0.0, 12.0)
		ax_bar.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		ax_bar.size_flags_vertical = Control.SIZE_SHRINK_CENTER
		var ax_fill := StyleBoxFlat.new()
		ax_fill.bg_color = Color("d9534f")
		ax_fill.set_corner_radius_all(3)
		var bar_bg := StyleBoxFlat.new()
		bar_bg.bg_color = Color("172836")
		bar_bg.set_corner_radius_all(3)
		ax_bar.add_theme_stylebox_override("fill", ax_fill)
		ax_bar.add_theme_stylebox_override("background", bar_bg)
		row.add_child(ax_bar)

		var al_bar := ProgressBar.new()
		al_bar.show_percentage = false
		al_bar.max_value = float(max_val)
		al_bar.value = float(al_c)
		al_bar.custom_minimum_size = Vector2(0.0, 12.0)
		al_bar.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		al_bar.size_flags_vertical = Control.SIZE_SHRINK_CENTER
		var al_fill := StyleBoxFlat.new()
		al_fill.bg_color = Color("40c057")
		al_fill.set_corner_radius_all(3)
		al_bar.add_theme_stylebox_override("fill", al_fill)
		al_bar.add_theme_stylebox_override("background", bar_bg)
		row.add_child(al_bar)

		var al_lbl := _lbl("同盟 %2d" % al_c, 12, ALLIES_COLOR)
		al_lbl.custom_minimum_size = Vector2(62.0, 0.0)
		al_lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT
		row.add_child(al_lbl)


func _populate_ai_review(report: Dictionary) -> void:
	var raw_rev: Variant = report.get("ai_review")
	if not (raw_rev is Dictionary):
		return
	var rev: Dictionary = raw_rev as Dictionary
	var summary_text: String = str(rev.get("match_summary", "")).strip_edges()
	var raw_good: Variant = rev.get("good_plays", [])
	var good_list: Array = raw_good if raw_good is Array else []
	var raw_bad: Variant = rev.get("mistakes", [])
	var bad_list: Array = raw_bad if raw_bad is Array else []
	if summary_text.is_empty() and good_list.is_empty() and bad_list.is_empty():
		return

	_content_box.add_child(_section_header("AI 战后复盘"))
	var panel := PanelContainer.new()
	panel.add_theme_stylebox_override("panel", _box(Color("161c2e"), Color("7048e8"), 12.0, 10.0))
	_content_box.add_child(panel)

	var v := VBoxContainer.new()
	v.add_theme_constant_override("separation", 6)
	panel.add_child(v)

	if not summary_text.is_empty():
		var s_lbl := _lbl(summary_text, 13, TEXT_COLOR)
		s_lbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
		v.add_child(s_lbl)
	for g in good_list:
		var gl := _lbl("＋ 亮点：%s" % str(g), 12, ALLIES_COLOR)
		gl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
		v.add_child(gl)
	for b in bad_list:
		var bl := _lbl("－ 失误：%s" % str(b), 12, AXIS_COLOR)
		bl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
		v.add_child(bl)


func _populate_battles(report: Dictionary) -> void:
	var raw_hl: Variant = report.get("battle_highlights", [])
	if not (raw_hl is Array) or (raw_hl as Array).is_empty():
		return
	var highlights: Array = raw_hl as Array

	_content_box.add_child(_section_header("关键战役记录（共 %d 场）" % int(report.get("battle_count", highlights.size()))))

	var panel := PanelContainer.new()
	panel.add_theme_stylebox_override("panel", _box(Color("0e1e2c"), Color("314857"), 12.0, 10.0))
	_content_box.add_child(panel)

	var v := VBoxContainer.new()
	v.add_theme_constant_override("separation", 6)
	panel.add_child(v)

	for item_v in highlights:
		if not (item_v is Dictionary):
			continue
		var item: Dictionary = item_v as Dictionary
		var r_num: int = int(item.get("round", 0))
		var tid: String = str(item.get("tile_id", ""))
		var stage: String = str(item.get("stage", ""))
		var raw_p: Variant = item.get("participants", [])
		var p_names: Array[String] = []
		if raw_p is Array:
			for c in (raw_p as Array):
				var cs: String = str(c)
				p_names.append(str(COUNTRY_NAMES.get(cs, cs)))
		var summary: String = str(item.get("summary", ""))
		var prefix := "R%d · %s" % [r_num, tid]
		if not stage.is_empty():
			prefix += " [%s]" % stage
		if not p_names.is_empty():
			prefix += " (%s)" % " vs ".join(p_names)
		var line := _lbl("%s：%s" % [prefix, summary], 12, TEXT_COLOR)
		line.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
		v.add_child(line)


func _section_header(title: String) -> Label:
	var lbl := _lbl(title, 15, ACCENT)
	return lbl


func _chip(text: String, bg: Color, border: Color) -> PanelContainer:
	var chip := PanelContainer.new()
	var sb := _box(bg, border, 8.0, 2.0)
	sb.set_corner_radius_all(4)
	chip.add_theme_stylebox_override("panel", sb)
	var lbl := _lbl(text, 12, TEXT_COLOR)
	chip.add_child(lbl)
	return chip


func _action_btn(text: String, bg: Color, border: Color) -> Button:
	var btn := Button.new()
	btn.text = text
	btn.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	btn.add_theme_font_size_override("font_size", 15)
	btn.add_theme_color_override("font_color", TEXT_COLOR)
	var normal := _box(bg, border, 14.0, 6.0)
	var hover := _box(bg.lightened(0.12), border.lightened(0.15), 14.0, 6.0)
	btn.add_theme_stylebox_override("normal", normal)
	btn.add_theme_stylebox_override("hover", hover)
	btn.add_theme_stylebox_override("pressed", hover)
	return btn


func _lbl(text: String, font_size: int, color: Color) -> Label:
	var l := Label.new()
	l.text = text
	l.add_theme_font_size_override("font_size", font_size)
	l.add_theme_color_override("font_color", color)
	return l


func _box(fill: Color, border: Color, horizontal: float, vertical: float) -> StyleBoxFlat:
	var sb := StyleBoxFlat.new()
	sb.bg_color = fill
	sb.border_color = border
	sb.set_border_width_all(1)
	sb.set_corner_radius_all(6)
	sb.content_margin_left = horizontal
	sb.content_margin_right = horizontal
	sb.content_margin_top = vertical
	sb.content_margin_bottom = vertical
	return sb


func _clear_children(node: Node) -> void:
	for ch in node.get_children():
		node.remove_child(ch)
		ch.queue_free()


static func _format_duration(seconds: int) -> String:
	if seconds < 60:
		return "%d秒" % seconds
	var mins: int = int(seconds / 60)
	var secs: int = seconds % 60
	if mins < 60:
		return "%d分%02d秒" % [mins, secs]
	var hrs: int = int(mins / 60)
	var rem_m: int = mins % 60
	return "%d小时%02d分" % [hrs, rem_m]


static func _format_time_short(iso_str: String) -> String:
	var clean: String = iso_str.replace("T", " ")
	if clean.length() >= 16:
		return clean.substr(5, 11)
	return clean
