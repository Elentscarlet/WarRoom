extends Control

const BOARD_SCENE := "res://scenes/flat_map.tscn"
const WINDOW_MODE := preload("res://scripts/window_mode.gd")
const GAME_CLIENT := preload("res://scripts/network/game_client.gd")
const SAVE_MANAGER := preload("res://scripts/save_manager.gd")
const USER_PREFS := preload("res://scripts/user_prefs.gd")
const TERRAIN := preload("res://assets/world_terrain.jpg")
const TEXT_COLOR := Color("e4edf0")
const ACCENT := Color("e9d5a8")
const COUNTRY_LABELS := {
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

var _mode_page: VBoxContainer
var _scenario_page: VBoxContainer
var _multi_connect_page: VBoxContainer
var _lobby_page: VBoxContainer
var _saves_page: VBoxContainer
var _saves_title: Label
var _saves_list_box: VBoxContainer
var _saves_status: Label
var _saves_mode := "solo"
var _busy := false
var _busy_text := ""
var _busy_time := 0.0
var _busy_label: Label = null
var _create_btn: Button
var _join_btn: Button
var _save_room_btn: Button
var _confirm_delete_path := ""
var _solo_button: Button
var _scenario_button: Button
var _europe_button: Button
var _pacific_button: Button
var _global_button: Button
var _start_button: Button
var _selected_scenario_id := ""
var _net_client: Node = null
var _name_input: LineEdit
var _remember_name_check: CheckBox
var _solo_name_input: LineEdit
var _solo_remember_name_check: CheckBox
var _solo_status: Label
var _host_input: LineEdit
var _port_input: LineEdit
var _solo_host_input: LineEdit
var _solo_port_input: LineEdit
var _room_input: LineEdit
var _multi_status: Label
var _lobby_title: Label
var _lobby_players_label: Label
var _lobby_scenarios_box: HBoxContainer
var _lobby_countries_grid: GridContainer
var _lobby_scroll: ScrollContainer
var _lobby_start_button: Button
var _lobby_status: Label
var _latest_lobby: Dictionary = {}


func _ready() -> void:
	theme = _make_theme()
	_add_backdrop()

	var center := CenterContainer.new()
	add_child(center)
	center.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)

	var panel := PanelContainer.new()
	panel.custom_minimum_size = Vector2(540.0, 0.0)
	var panel_style := _box(Color("0b1824f5"), Color("435764"), 32.0, 26.0)
	panel_style.set_corner_radius_all(10)
	panel_style.shadow_color = Color(0.0, 0.0, 0.0, 0.55)
	panel_style.shadow_size = 26
	panel.add_theme_stylebox_override("panel", panel_style)
	center.add_child(panel)

	var body := VBoxContainer.new()
	body.add_theme_constant_override("separation", 20)
	panel.add_child(body)
	var title_box := VBoxContainer.new()
	title_box.add_theme_constant_override("separation", 2)
	body.add_child(title_box)
	var title := _heading("WARROOM", 42, ACCENT)
	title.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	title_box.add_child(title)
	var subtitle := _heading("二战战略指挥 · 多国联机桌游", 13, Color("8fa8b3"))
	subtitle.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	title_box.add_child(subtitle)
	body.add_child(HSeparator.new())
	_add_mode_page(body)
	_add_scenario_page(body)
	_add_multi_connect_page(body)
	_add_lobby_page(body)
	_add_saves_page(body)
	var version_text: String = str(ProjectSettings.get_setting("application/config/version", "1.0"))
	var version_lbl := _heading("v%s" % version_text, 11, Color("5f7886"))
	version_lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	body.add_child(version_lbl)
	var fit_lobby := func() -> void:
		if not _lobby_page.visible:
			return
		# Reserve the header, status, action buttons and panel margins before sizing the grid.
		var fixed_height := panel.get_combined_minimum_size().y - _lobby_scroll.get_combined_minimum_size().y
		var available := maxf(0.0, size.y - fixed_height - 32.0)
		_lobby_scroll.custom_minimum_size.y = minf(available, _lobby_countries_grid.get_combined_minimum_size().y)
	resized.connect(fit_lobby)
	panel.minimum_size_changed.connect(fit_lobby)
	_lobby_countries_grid.minimum_size_changed.connect(fit_lobby)
	_lobby_page.visibility_changed.connect(fit_lobby)
	_show_modes()
	panel.modulate.a = 0.0
	create_tween().tween_property(panel, "modulate:a", 1.0, 0.45).set_trans(Tween.TRANS_SINE).set_ease(Tween.EASE_OUT)


func _add_backdrop() -> void:
	var map_crop := AtlasTexture.new()
	map_crop.atlas = TERRAIN
	# Frame Europe and western Asia from the geographic terrain texture.
	var terrain_size := TERRAIN.get_size()
	map_crop.region = Rect2(
		terrain_size * Vector2(0.45, 0.12), terrain_size * Vector2(0.38, 0.44)
	)

	var map := TextureRect.new()
	map.texture = map_crop
	map.texture_filter = CanvasItem.TEXTURE_FILTER_LINEAR_WITH_MIPMAPS
	map.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	map.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_COVERED
	map.mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_child(map)
	map.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)

	var gradient := Gradient.new()
	gradient.colors = PackedColorArray([Color("091522e8"), Color("09152284")])
	var shade_texture := GradientTexture2D.new()
	shade_texture.gradient = gradient
	shade_texture.fill_from = Vector2(0.2, 0.8)
	shade_texture.fill_to = Vector2(1.0, 0.1)

	var shade := TextureRect.new()
	shade.texture = shade_texture
	shade.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	shade.mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_child(shade)
	shade.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)

	# Slow cinematic pan of the backdrop map.
	var base_x: float = terrain_size.x * 0.45
	var apply_drift := func(v: float) -> void:
		map_crop.region = Rect2(
			Vector2(base_x + sin(v) * terrain_size.x * 0.035, terrain_size.y * 0.12),
			terrain_size * Vector2(0.38, 0.44)
		)
	var drift := create_tween().set_loops()
	drift.tween_method(apply_drift, 0.0, TAU, 70.0)


func _input(event: InputEvent) -> void:
	WINDOW_MODE.handle_input(get_window(), event)


func _add_mode_page(parent: VBoxContainer) -> void:
	_mode_page = VBoxContainer.new()
	_mode_page.add_theme_constant_override("separation", 12)
	parent.add_child(_mode_page)
	_mode_page.add_child(_heading("选择模式", 23, TEXT_COLOR))

	_solo_button = _button("单人模式\n对战 AI · 选择剧本开始", &"SinglePlayer")
	_solo_button.custom_minimum_size.y = 68.0
	_solo_button.pressed.connect(_show_scenarios)
	_mode_page.add_child(_solo_button)

	var load_btn := _button("读取存档\n继续之前保存的对局", &"LoadSoloSave")
	load_btn.custom_minimum_size.y = 68.0
	load_btn.pressed.connect(func() -> void: _show_saves("solo"))
	_mode_page.add_child(load_btn)

	var multiplayer := _button("多人模式\n局域网联机 · 也可从存档开房", &"Multiplayer")
	multiplayer.custom_minimum_size.y = 68.0
	multiplayer.pressed.connect(_show_multi_connect)
	_mode_page.add_child(multiplayer)

	var fullscreen := _button("", &"ToggleFullscreen")
	var window := get_window()
	var refresh := _refresh_fullscreen_button.bind(fullscreen)
	fullscreen.pressed.connect(func() -> void: WINDOW_MODE.toggle(window))
	window.size_changed.connect(refresh)
	_mode_page.add_child(fullscreen)
	refresh.call()


func _refresh_fullscreen_button(button: Button) -> void:
	if Engine.is_embedded_in_editor() or get_window().is_embedded():
		button.disabled = true
		button.text = "全屏（请在独立窗口运行）"
		return
	button.text = "退出全屏  (F11)" if WINDOW_MODE.is_fullscreen(get_window()) else "进入全屏  (F11)"


func _add_scenario_page(parent: VBoxContainer) -> void:
	_scenario_page = VBoxContainer.new()
	_scenario_page.add_theme_constant_override("separation", 12)
	parent.add_child(_scenario_page)
	_scenario_page.add_child(_heading("选择剧本", 23, TEXT_COLOR))

	_scenario_button = _button("东线战场 · 苏德", &"EasternFront")
	_scenario_button.toggle_mode = true
	_scenario_page.add_child(_scenario_button)

	_europe_button = _button("欧洲战场 · 五国", &"WarInEurope")
	_europe_button.toggle_mode = true
	_scenario_page.add_child(_europe_button)

	_pacific_button = _button("太平洋战场 · 四国", &"WarInPacific")
	_pacific_button.toggle_mode = true
	_scenario_page.add_child(_pacific_button)

	_global_button = _button("全球战争 · 七国", &"GlobalWar")
	_global_button.toggle_mode = true
	_scenario_page.add_child(_global_button)

	var solo_name_row := HBoxContainer.new()
	solo_name_row.add_theme_constant_override("separation", 8)
	_scenario_page.add_child(solo_name_row)
	_solo_name_input = LineEdit.new()
	_solo_name_input.placeholder_text = "请输入玩家 ID（必填）"
	_solo_name_input.text = USER_PREFS.get_player_name()
	_solo_name_input.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_solo_name_input.text_changed.connect(func(new_text: String) -> void:
		_sync_player_name_inputs(new_text, true)
	)
	solo_name_row.add_child(_solo_name_input)
	_solo_remember_name_check = CheckBox.new()
	_solo_remember_name_check.text = "记住ID"
	_solo_remember_name_check.button_pressed = USER_PREFS.is_remember_player_name()
	_solo_remember_name_check.tooltip_text = "勾选后自动保存玩家 ID，下次进入无需重新输入"
	_solo_remember_name_check.add_theme_font_size_override("font_size", 14)
	_solo_remember_name_check.add_theme_color_override("font_color", TEXT_COLOR)
	_solo_remember_name_check.add_theme_color_override("font_pressed_color", ACCENT)
	var solo_cb_empty := StyleBoxEmpty.new()
	solo_cb_empty.content_margin_left = 4.0
	solo_cb_empty.content_margin_right = 4.0
	for st: String in ["normal", "hover", "pressed", "hover_pressed", "focus"]:
		_solo_remember_name_check.add_theme_stylebox_override(st, solo_cb_empty)
	_solo_remember_name_check.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	_solo_remember_name_check.toggled.connect(func(pressed: bool) -> void:
		if _remember_name_check != null:
			_remember_name_check.set_pressed_no_signal(pressed)
		USER_PREFS.set_player_name(_solo_name_input.text, pressed)
	)
	solo_name_row.add_child(_solo_remember_name_check)

	var solo_srv: Dictionary = USER_PREFS.get_solo_server()
	var solo_srv_row := HBoxContainer.new()
	solo_srv_row.add_theme_constant_override("separation", 8)
	_solo_host_input = LineEdit.new()
	_solo_host_input.placeholder_text = "云端 AI 服务器 IP/域名（留空用本机）"
	_solo_host_input.text = str(solo_srv.get("host", ""))
	_solo_host_input.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	solo_srv_row.add_child(_solo_host_input)
	_solo_port_input = LineEdit.new()
	_solo_port_input.text = str(solo_srv.get("port", "8765"))
	_solo_port_input.custom_minimum_size.x = 76.0
	solo_srv_row.add_child(_solo_port_input)
	_scenario_page.add_child(solo_srv_row)

	_solo_status = _heading("", 13, Color("ff8787"))
	_solo_status.visible = false
	_scenario_page.add_child(_solo_status)

	var actions := HBoxContainer.new()
	actions.add_theme_constant_override("separation", 10)
	_scenario_page.add_child(actions)

	var back := _button("返回", &"Back")
	back.custom_minimum_size.x = 100.0
	back.pressed.connect(_show_modes)
	actions.add_child(back)

	_start_button = _button("开始游戏", &"StartGame")
	_start_button.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_start_button.pressed.connect(_start_game)
	actions.add_child(_start_button)
	var select_sc := func(btn: Button, sc_id: String, selected: bool) -> void:
		if selected:
			for other in [_scenario_button, _europe_button, _pacific_button, _global_button]:
				if other != btn:
					other.set_pressed_no_signal(false)
			_selected_scenario_id = sc_id
		elif not _scenario_button.button_pressed and not _europe_button.button_pressed and not _pacific_button.button_pressed and not _global_button.button_pressed:
			_selected_scenario_id = ""
		_start_button.disabled = _selected_scenario_id.is_empty()
	_scenario_button.toggled.connect(func(s: bool) -> void: select_sc.call(_scenario_button, "eastern_front", s))
	_europe_button.toggled.connect(func(s: bool) -> void: select_sc.call(_europe_button, "war_in_europe", s))
	_pacific_button.toggled.connect(func(s: bool) -> void: select_sc.call(_pacific_button, "war_in_the_pacific", s))
	_global_button.toggled.connect(func(s: bool) -> void: select_sc.call(_global_button, "global_war", s))


func _add_multi_connect_page(parent: VBoxContainer) -> void:
	_multi_connect_page = VBoxContainer.new()
	_multi_connect_page.add_theme_constant_override("separation", 10)
	parent.add_child(_multi_connect_page)
	_multi_connect_page.add_child(_heading("多人联机", 23, TEXT_COLOR))

	var name_row := HBoxContainer.new()
	name_row.add_theme_constant_override("separation", 8)
	_multi_connect_page.add_child(name_row)
	_name_input = LineEdit.new()
	_name_input.placeholder_text = "请输入玩家 ID（必填）"
	_name_input.text = USER_PREFS.get_player_name()
	_name_input.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_name_input.text_changed.connect(func(new_text: String) -> void: _sync_player_name_inputs(new_text, false))
	name_row.add_child(_name_input)
	_remember_name_check = CheckBox.new()
	_remember_name_check.text = "记住ID"
	_remember_name_check.button_pressed = USER_PREFS.is_remember_player_name()
	_remember_name_check.tooltip_text = "勾选后自动保存玩家 ID，下次进入无需重新输入"
	_remember_name_check.add_theme_font_size_override("font_size", 14)
	_remember_name_check.add_theme_color_override("font_color", TEXT_COLOR)
	_remember_name_check.add_theme_color_override("font_pressed_color", ACCENT)
	var cb_empty := StyleBoxEmpty.new()
	cb_empty.content_margin_left = 4.0
	cb_empty.content_margin_right = 4.0
	for st: String in ["normal", "hover", "pressed", "hover_pressed", "focus"]:
		_remember_name_check.add_theme_stylebox_override(st, cb_empty)
	_remember_name_check.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	_remember_name_check.toggled.connect(func(pressed: bool) -> void:
		if _solo_remember_name_check != null:
			_solo_remember_name_check.set_pressed_no_signal(pressed)
		_save_player_name_pref(_name_input.text)
	)
	name_row.add_child(_remember_name_check)

	var multi_srv: Dictionary = USER_PREFS.get_multi_server()
	var addr_row := HBoxContainer.new()
	addr_row.add_theme_constant_override("separation", 8)
	_multi_connect_page.add_child(addr_row)
	_host_input = LineEdit.new()
	_host_input.placeholder_text = "服务器 IP/域名 (127.0.0.1 为本机开服)"
	_host_input.text = str(multi_srv.get("host", "127.0.0.1"))
	_host_input.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_host_input.text_changed.connect(func(_new_text: String) -> void: _refresh_multi_create_labels())
	addr_row.add_child(_host_input)
	_port_input = LineEdit.new()
	_port_input.placeholder_text = "端口"
	_port_input.text = str(multi_srv.get("port", "8765"))
	_port_input.custom_minimum_size.x = 90.0
	addr_row.add_child(_port_input)

	_room_input = LineEdit.new()
	_room_input.placeholder_text = "输入 4 位房间号（加入房间时填写）"
	_multi_connect_page.add_child(_room_input)

	_multi_status = _heading("", 13, ACCENT)
	_multi_connect_page.add_child(_multi_status)

	var btn_row := HBoxContainer.new()
	btn_row.add_theme_constant_override("separation", 8)
	_multi_connect_page.add_child(btn_row)
	var create_btn := _button("创建房间(本机开服)", &"CreateRoom")
	create_btn.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	create_btn.pressed.connect(func() -> void:
		var pname: String = _name_input.text.strip_edges()
		if pname.is_empty():
			_set_status(_multi_status, "请先输入玩家 ID（不能为空）", true)
			_name_input.grab_focus()
			return
		_save_player_name_pref(pname)
		USER_PREFS.set_multi_server(_host_input.text, _port_input.text)
		var target := _resolve_multi_target()
		var host_str: String = str(target["host"])
		var port_num: int = int(target["port"])
		var is_local: bool = bool(target["is_local"])
		var client := _ensure_net_client()
		if is_local:
			client.configure_remote("127.0.0.1", port_num, true, "0.0.0.0")
			_begin_busy(_multi_status, "正在启动本机服务并创建房间")
		else:
			client.configure_remote(host_str, port_num, false, "", target["url"])
			_begin_busy(_multi_status, "正在连接 %s:%d 创建房间" % [host_str, port_num])
		client.create_room(pname, "eastern_front")
	)
	_create_btn = create_btn
	btn_row.add_child(create_btn)

	var join_btn := _button("加入房间", &"JoinRoom")
	join_btn.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	join_btn.pressed.connect(func() -> void:
		var pname: String = _name_input.text.strip_edges()
		if pname.is_empty():
			_set_status(_multi_status, "请先输入玩家 ID（不能为空）", true)
			_name_input.grab_focus()
			return
		var code: String = _room_input.text.strip_edges().to_upper()
		if code.is_empty():
			_set_status(_multi_status, "请输入房间号", true)
			return
		_save_player_name_pref(pname)
		USER_PREFS.set_multi_server(_host_input.text, _port_input.text)
		var target := _resolve_multi_target()
		var host_str: String = str(target["host"])
		var port_num: int = int(target["port"])
		var client := _ensure_net_client()
		client.configure_remote(host_str, port_num, false, "", target["url"])
		_begin_busy(_multi_status, "正在连接 %s:%d 加入房间 %s" % [host_str, port_num, code])
		client.join_room(code, pname)
	)
	_join_btn = join_btn
	btn_row.add_child(join_btn)

	var save_room_btn := _button("从存档创建房间(本机开服)", &"CreateRoomFromSave")
	save_room_btn.pressed.connect(func() -> void: _show_saves("multiplayer"))
	_save_room_btn = save_room_btn
	_multi_connect_page.add_child(save_room_btn)
	_refresh_multi_create_labels()

	var back := _button("返回", &"MultiBack")
	back.pressed.connect(func() -> void:
		_cancel_network()
		_show_modes()
	)
	_multi_connect_page.add_child(back)


func _add_lobby_page(parent: VBoxContainer) -> void:
	_lobby_page = VBoxContainer.new()
	_lobby_page.add_theme_constant_override("separation", 10)
	parent.add_child(_lobby_page)

	_lobby_title = _heading("联机房间", 22, ACCENT)
	_lobby_title.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	_lobby_page.add_child(_lobby_title)

	_lobby_players_label = _heading("", 13, TEXT_COLOR)
	_lobby_players_label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_lobby_players_label.max_lines_visible = 2
	_lobby_players_label.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	_lobby_page.add_child(_lobby_players_label)

	_lobby_scenarios_box = HBoxContainer.new()
	_lobby_scenarios_box.add_theme_constant_override("separation", 6)
	_lobby_page.add_child(_lobby_scenarios_box)
	for sc_id: String in ["eastern_front", "war_in_europe", "war_in_the_pacific", "global_war"]:
		var sc_btn := Button.new()
		sc_btn.text = str(SCENARIO_LABELS.get(sc_id, sc_id))
		sc_btn.custom_minimum_size = Vector2(0.0, 34.0)
		sc_btn.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		sc_btn.add_theme_font_size_override("font_size", 13)
		var target_sc := sc_id
		sc_btn.pressed.connect(func() -> void:
			if _net_client != null:
				_net_client.set_room_scenario(target_sc)
		)
		_lobby_scenarios_box.add_child(sc_btn)

	_lobby_scroll = ScrollContainer.new()
	_lobby_scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	_lobby_scroll.follow_focus = true
	_lobby_page.add_child(_lobby_scroll)
	_lobby_countries_grid = GridContainer.new()
	_lobby_countries_grid.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_lobby_countries_grid.add_theme_constant_override("h_separation", 8)
	_lobby_countries_grid.add_theme_constant_override("v_separation", 8)
	_lobby_scroll.add_child(_lobby_countries_grid)

	_lobby_status = _heading("点击国家认领控制权（可一人控多国）", 13, ACCENT)
	_lobby_status.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_lobby_page.add_child(_lobby_status)

	var lobby_actions := HBoxContainer.new()
	lobby_actions.add_theme_constant_override("separation", 10)
	_lobby_page.add_child(lobby_actions)

	var leave_btn := _button("离开房间", &"LeaveRoom")
	leave_btn.custom_minimum_size.x = 120.0
	leave_btn.pressed.connect(func() -> void:
		if _net_client != null:
			_net_client.leave_room()
		_show_multi_connect()
	)
	lobby_actions.add_child(leave_btn)

	_lobby_start_button = _button("开始对局", &"LobbyStart")
	_lobby_start_button.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_lobby_start_button.pressed.connect(func() -> void:
		if _net_client != null:
			_net_client.start_room_match()
	)
	lobby_actions.add_child(_lobby_start_button)


func _add_saves_page(parent: VBoxContainer) -> void:
	_saves_page = VBoxContainer.new()
	_saves_page.add_theme_constant_override("separation", 10)
	parent.add_child(_saves_page)

	_saves_title = _heading("选择存档", 22, ACCENT)
	_saves_page.add_child(_saves_title)

	var scroll := ScrollContainer.new()
	scroll.custom_minimum_size = Vector2(0.0, 290.0)
	scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	_saves_page.add_child(scroll)

	_saves_list_box = VBoxContainer.new()
	_saves_list_box.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_saves_list_box.add_theme_constant_override("separation", 8)
	scroll.add_child(_saves_list_box)

	_saves_status = _heading("", 13, ACCENT)
	_saves_page.add_child(_saves_status)

	var back := _button("返回", &"SavesBack")
	back.pressed.connect(func() -> void:
		_cancel_network()
		if _saves_mode == "multiplayer":
			_show_multi_connect()
		else:
			_show_modes()
	)
	_saves_page.add_child(back)


func _ensure_net_client() -> Node:
	if _net_client != null and is_instance_valid(_net_client):
		return _net_client
	var tree := get_tree()
	if tree != null and tree.has_meta("multiplayer_client"):
		var existing: Variant = tree.get_meta("multiplayer_client")
		if existing is Node and is_instance_valid(existing):
			_net_client = existing
			return _net_client
	_net_client = GAME_CLIENT.new()
	_net_client.name = "MultiplayerGameClient"
	tree.root.add_child(_net_client)
	tree.set_meta("multiplayer_client", _net_client)
	_net_client.lobby_received.connect(_on_lobby_received)
	_net_client.state_received.connect(_on_multi_match_started)
	_net_client.request_failed.connect(_on_multi_error)
	return _net_client


func _process(delta: float) -> void:
	if not _busy or _busy_label == null or not is_instance_valid(_busy_label):
		return
	_busy_time += delta
	_busy_label.text = _busy_text + ".".repeat(int(_busy_time * 2.5) % 4)


func _begin_busy(label: Label, text: String) -> void:
	_busy = true
	_busy_label = label
	_busy_text = text
	_busy_time = 0.0
	label.add_theme_color_override("font_color", ACCENT)
	label.text = text
	_refresh_busy_buttons()


func _end_busy() -> void:
	_busy = false
	_busy_label = null
	_refresh_busy_buttons()


func _refresh_busy_buttons() -> void:
	for b: Button in [_create_btn, _join_btn, _save_room_btn]:
		if b != null:
			b.disabled = _busy


func _set_status(label: Label, text: String, is_error: bool) -> void:
	if label == null:
		return
	label.add_theme_color_override("font_color", Color("ff8787") if is_error else ACCENT)
	label.text = text


func _cancel_network() -> void:
	if not _busy:
		return
	_end_busy()
	if _net_client != null and is_instance_valid(_net_client) and _net_client.has_method("disconnect_from_server"):
		_net_client.disconnect_from_server()


func _on_lobby_received(lobby: Dictionary) -> void:
	_end_busy()
	_latest_lobby = lobby
	_show_lobby()
	_refresh_lobby_ui()


func _on_multi_error(message: String) -> void:
	_end_busy()
	_set_status(_multi_status, message, true)
	_set_status(_lobby_status, message, true)
	_set_status(_saves_status, message, true)


func _on_multi_match_started(state: Dictionary) -> void:
	var tree := get_tree()
	if tree == null or (not _lobby_page.visible and not _multi_connect_page.visible):
		return
	var sc_id: String = str(state.get("scenario_id", _latest_lobby.get("scenario_id", "eastern_front")))
	var my_pid: String = str(_latest_lobby.get("my_player_id", ""))
	if my_pid.is_empty() and _net_client != null and is_instance_valid(_net_client):
		my_pid = str(_net_client.my_player_id)
	tree.set_meta("selected_scenario_id", sc_id)
	tree.set_meta("multiplayer_initial_state", state)
	tree.set_meta("multiplayer_player_id", my_pid)
	get_tree().change_scene_to_file(BOARD_SCENE)


func _refresh_lobby_ui() -> void:
	if _latest_lobby.is_empty():
		return
	var room_id: String = str(_latest_lobby.get("room_id", ""))
	var sc_id: String = str(_latest_lobby.get("scenario_id", "eastern_front"))
	var my_pid: String = str(_latest_lobby.get("my_player_id", ""))
	var host_pid: String = str(_latest_lobby.get("host_player_id", ""))
	var is_host: bool = (my_pid == host_pid)
	var players: Dictionary = _latest_lobby.get("players", {})
	var assigns: Dictionary = _latest_lobby.get("country_assignments", {})

	var from_save: bool = bool(_latest_lobby.get("from_save", false))
	var save_meta_v: Variant = _latest_lobby.get("save_meta", {})
	var save_meta: Dictionary = save_meta_v if save_meta_v is Dictionary else {}
	if from_save:
		var sname: String = str(save_meta.get("name", "")).strip_edges()
		if sname.is_empty():
			sname = str(SCENARIO_LABELS.get(sc_id, sc_id))
		var rnum: int = int(save_meta.get("round_number", 1))
		var ph_key: String = str(save_meta.get("phase", ""))
		var ph_zh: String = str(SAVE_MANAGER.PHASE_LABELS.get(ph_key, ph_key))
		_lobby_title.text = "房间号: %s · 存档: %s（第%d轮·%s）" % [room_id, sname, rnum, ph_zh]
	else:
		_lobby_title.text = "房间号: %s · %s" % [room_id, str(SCENARIO_LABELS.get(sc_id, sc_id))]
	var p_names: Array[String] = []
	for pid_k in players.keys():
		var pname: String = str(players[pid_k])
		if str(pid_k) == host_pid:
			pname += "(房主)"
		p_names.append(pname)
	_lobby_players_label.text = "在线玩家: %s" % "、".join(p_names)
	_lobby_players_label.tooltip_text = _lobby_players_label.text
	_lobby_title.tooltip_text = _lobby_title.text
	_lobby_countries_grid.columns = 3 if assigns.size() > 4 else 2

	_lobby_scenarios_box.visible = not from_save
	var sc_keys := ["eastern_front", "war_in_europe", "war_in_the_pacific", "global_war"]
	for i in range(mini(sc_keys.size(), _lobby_scenarios_box.get_child_count())):
		var b := _lobby_scenarios_box.get_child(i) as Button
		b.disabled = (not is_host) or from_save
		b.modulate = Color(1.0, 1.0, 1.0) if sc_keys[i] == sc_id else Color(0.72, 0.78, 0.82)

	for ch in _lobby_countries_grid.get_children():
		_lobby_countries_grid.remove_child(ch)
		ch.queue_free()

	var any_claimed := false
	for cid_k in assigns.keys():
		var cid: String = str(cid_k)
		var owner_pid: Variant = assigns[cid]
		var claimed: bool = owner_pid is String and not str(owner_pid).is_empty()
		if claimed:
			any_claimed = true
		var owner_name := "未认领"
		if claimed:
			owner_name = str(players.get(str(owner_pid), str(owner_pid)))
		var btn := Button.new()
		btn.text = ""
		btn.clip_contents = true
		btn.tooltip_text = "%s（%s）" % [str(COUNTRY_LABELS.get(cid, cid)), owner_name]
		btn.custom_minimum_size = Vector2(200.0, 112.0)
		btn.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		btn.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
		var mine: bool = claimed and str(owner_pid) == my_pid
		btn.disabled = claimed and not mine and not is_host
		var border_col: Color = Color("51cf66") if mine else (Color("e9d5a8") if claimed else Color("738f98"))
		var btn_style := StyleBoxFlat.new()
		btn_style.bg_color = Color("0e1e2e")
		btn_style.border_color = border_col
		btn_style.set_border_width_all(2)
		btn_style.set_corner_radius_all(6)
		btn_style.set_content_margin_all(0)
		btn.add_theme_stylebox_override("normal", btn_style)
		var hover_style: StyleBoxFlat = btn_style.duplicate() as StyleBoxFlat
		hover_style.border_color = Color("ffd43b") if not mine else Color("8ce99a")
		btn.add_theme_stylebox_override("hover", hover_style)
		btn.add_theme_stylebox_override("pressed", hover_style)
		btn.add_theme_stylebox_override("disabled", btn_style)

		if COUNTRY_FLAG_TEXTURES.has(cid):
			var flag := TextureRect.new()
			flag.texture = COUNTRY_FLAG_TEXTURES[cid] as Texture2D
			flag.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
			flag.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_COVERED
			flag.texture_filter = CanvasItem.TEXTURE_FILTER_LINEAR_WITH_MIPMAPS
			flag.mouse_filter = Control.MOUSE_FILTER_IGNORE
			flag.modulate = Color(0.62, 0.62, 0.62, 1.0) if btn.disabled else Color.WHITE
			btn.add_child(flag)
			flag.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
			flag.offset_left = 2.0
			flag.offset_top = 2.0
			flag.offset_right = -2.0
			flag.offset_bottom = -2.0

		var overlay_bar := ColorRect.new()
		overlay_bar.color = Color("081420c8")
		overlay_bar.mouse_filter = Control.MOUSE_FILTER_IGNORE
		btn.add_child(overlay_bar)
		overlay_bar.set_anchors_and_offsets_preset(Control.PRESET_BOTTOM_WIDE)
		overlay_bar.offset_left = 2.0
		overlay_bar.offset_right = -2.0
		overlay_bar.offset_top = -26.0
		overlay_bar.offset_bottom = -2.0

		var lbl := Label.new()
		lbl.text = owner_name
		lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
		lbl.vertical_alignment = VERTICAL_ALIGNMENT_CENTER
		lbl.mouse_filter = Control.MOUSE_FILTER_IGNORE
		lbl.add_theme_font_size_override("font_size", 14)
		var lbl_col: Color = Color("8ce99a") if mine else (Color("c9d5d9") if claimed else Color("e4edf0"))
		lbl.add_theme_color_override("font_color", lbl_col)
		overlay_bar.add_child(lbl)
		lbl.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)

		var frame_border := Panel.new()
		frame_border.mouse_filter = Control.MOUSE_FILTER_IGNORE
		var frame_sb := StyleBoxFlat.new()
		frame_sb.draw_center = false
		frame_sb.border_color = border_col
		frame_sb.set_border_width_all(2)
		frame_sb.set_corner_radius_all(6)
		frame_border.add_theme_stylebox_override("panel", frame_sb)
		btn.add_child(frame_border)
		frame_border.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)

		var target_cid: String = cid
		var will_claim: bool = not mine
		btn.pressed.connect(func() -> void:
			if _net_client != null:
				_net_client.select_room_country(target_cid, will_claim)
		)
		_lobby_countries_grid.add_child(btn)

	_lobby_start_button.visible = is_host
	_lobby_start_button.disabled = not any_claimed
	_lobby_status.text = "点击国家认领/取消认领（未认领国家由 AI 占位）" if is_host else "等待房主开始对局..."


func _show_modes() -> void:
	_scenario_page.hide()
	if _multi_connect_page != null:
		_multi_connect_page.hide()
	if _lobby_page != null:
		_lobby_page.hide()
	if _saves_page != null:
		_saves_page.hide()
	_mode_page.show()
	_solo_button.grab_focus()


func _show_multi_connect() -> void:
	_mode_page.hide()
	_scenario_page.hide()
	_lobby_page.hide()
	if _saves_page != null:
		_saves_page.hide()
	_multi_status.text = ""
	_multi_connect_page.show()


func _show_lobby() -> void:
	_mode_page.hide()
	_scenario_page.hide()
	_multi_connect_page.hide()
	if _saves_page != null:
		_saves_page.hide()
	_lobby_page.show()


func _show_scenarios() -> void:
	_mode_page.hide()
	if _multi_connect_page != null:
		_multi_connect_page.hide()
	if _lobby_page != null:
		_lobby_page.hide()
	if _saves_page != null:
		_saves_page.hide()
	_scenario_button.set_pressed_no_signal(false)
	_europe_button.set_pressed_no_signal(false)
	_pacific_button.set_pressed_no_signal(false)
	_global_button.set_pressed_no_signal(false)
	_selected_scenario_id = ""
	_start_button.disabled = true
	_scenario_page.show()
	_scenario_button.grab_focus()


func _show_saves(mode: String) -> void:
	_saves_mode = mode
	_confirm_delete_path = ""
	_mode_page.hide()
	_scenario_page.hide()
	_multi_connect_page.hide()
	_lobby_page.hide()
	_saves_title.text = "从存档创建多人房间" if mode == "multiplayer" else "读取单人存档"
	_saves_status.text = ""
	_refresh_saves_list()
	_saves_page.show()


func _refresh_saves_list() -> void:
	for ch in _saves_list_box.get_children():
		_saves_list_box.remove_child(ch)
		ch.queue_free()

	var saves: Array[Dictionary] = SAVE_MANAGER.list_saves()
	if saves.is_empty():
		var empty_lbl := _heading("暂无本地存档（在对局右上角点击「存档」即可保存）", 14, Color("9ab0ba"))
		empty_lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
		empty_lbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
		_saves_list_box.add_child(empty_lbl)
		return

	for entry in saves:
		var row_panel := PanelContainer.new()
		row_panel.add_theme_stylebox_override("panel", _box(Color("112434"), Color("3d5a6c"), 12.0, 8.0))
		_saves_list_box.add_child(row_panel)

		var row := HBoxContainer.new()
		row.add_theme_constant_override("separation", 10)
		row_panel.add_child(row)

		var info := VBoxContainer.new()
		info.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		info.add_theme_constant_override("separation", 2)
		row.add_child(info)

		var is_mp_save: bool = str(entry.get("mode", "solo")) == "multiplayer"
		var entry_name: String = str(entry.get("name", ""))
		var name_row := HBoxContainer.new()
		name_row.add_theme_constant_override("separation", 6)
		info.add_child(name_row)

		var mode_chip := PanelContainer.new()
		mode_chip.add_theme_stylebox_override("panel", _box(Color("1d3a4c") if is_mp_save else Color("2a3d2c"), Color("5aa0c8") if is_mp_save else Color("6db37a"), 6.0, 0.0))
		var chip_lbl := _heading("多人" if is_mp_save else "单人", 11, TEXT_COLOR)
		mode_chip.add_child(chip_lbl)
		name_row.add_child(mode_chip)

		var name_lbl := _heading(entry_name, 15, TEXT_COLOR)
		name_lbl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		name_lbl.clip_text = true
		name_lbl.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
		name_row.add_child(name_lbl)

		var name_edit := LineEdit.new()
		name_edit.visible = false
		name_edit.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		name_row.add_child(name_edit)

		var flags_row := HBoxContainer.new()
		flags_row.add_theme_constant_override("separation", 4)
		info.add_child(flags_row)
		var human_list: Array = entry.get("human_countries", [])
		for cid_v in entry.get("countries", []):
			var cid: String = str(cid_v)
			if not COUNTRY_FLAG_TEXTURES.has(cid):
				continue
			var is_human: bool = human_list.has(cid)
			var flag := TextureRect.new()
			flag.texture = COUNTRY_FLAG_TEXTURES[cid] as Texture2D
			flag.custom_minimum_size = Vector2(26.0, 17.0)
			flag.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
			flag.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_COVERED
			flag.texture_filter = CanvasItem.TEXTURE_FILTER_LINEAR_WITH_MIPMAPS
			flag.modulate = Color.WHITE if is_human else Color(1.0, 1.0, 1.0, 0.4)
			flag.tooltip_text = "%s（%s）" % [str(COUNTRY_LABELS.get(cid, cid)), "玩家" if is_human else "AI"]
			flags_row.add_child(flag)

		var sub_text: String = "%s · 第%d轮 %s · %s" % [
			str(entry.get("scenario_label", "")),
			int(entry.get("round_number", 1)),
			str(entry.get("phase_label", "")),
			str(entry.get("saved_at", "")).replace("T", " ").left(19),
		]
		var sub_lbl := _heading(sub_text, 12, Color("9eb6c0"))
		info.add_child(sub_lbl)

		var save_path: String = str(entry.get("path", ""))
		var load_btn := Button.new()
		load_btn.text = "开房" if _saves_mode == "multiplayer" else "加载"
		load_btn.custom_minimum_size = Vector2(72.0, 36.0)
		load_btn.size_flags_vertical = Control.SIZE_SHRINK_CENTER
		load_btn.add_theme_font_size_override("font_size", 14)
		load_btn.add_theme_color_override("font_color", Color("8ce99a"))
		load_btn.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
		load_btn.pressed.connect(func() -> void: _on_save_chosen(save_path))
		row.add_child(load_btn)

		var rename_btn := Button.new()
		rename_btn.text = "改名"
		rename_btn.custom_minimum_size = Vector2(56.0, 36.0)
		rename_btn.size_flags_vertical = Control.SIZE_SHRINK_CENTER
		rename_btn.add_theme_font_size_override("font_size", 13)
		rename_btn.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
		rename_btn.pressed.connect(func() -> void:
			name_lbl.visible = false
			name_edit.visible = true
			name_edit.text = entry_name
			name_edit.grab_focus()
			name_edit.select_all()
		)
		name_edit.text_submitted.connect(func(new_text: String) -> void:
			if SAVE_MANAGER.rename_save(save_path, new_text):
				_refresh_saves_list()
			else:
				_set_status(_saves_status, "重命名失败", true)
		)
		row.add_child(rename_btn)

		var confirming: bool = (_confirm_delete_path == save_path)
		var del_btn := Button.new()
		del_btn.text = "确认删除?" if confirming else "删除"
		del_btn.custom_minimum_size = Vector2(88.0 if confirming else 56.0, 36.0)
		del_btn.size_flags_vertical = Control.SIZE_SHRINK_CENTER
		del_btn.add_theme_font_size_override("font_size", 13)
		del_btn.add_theme_color_override("font_color", Color.WHITE if confirming else Color("ff8787"))
		if confirming:
			del_btn.add_theme_stylebox_override("normal", _box(Color("7a2a2a"), Color("ff8787"), 10.0, 6.0))
			del_btn.add_theme_stylebox_override("hover", _box(Color("923232"), Color("ffa8a8"), 10.0, 6.0))
		del_btn.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
		del_btn.pressed.connect(func() -> void:
			if _confirm_delete_path == save_path:
				_confirm_delete_path = ""
				SAVE_MANAGER.delete_save_file(save_path)
				_refresh_saves_list()
				return
			_confirm_delete_path = save_path
			_refresh_saves_list()
			get_tree().create_timer(3.0).timeout.connect(func() -> void:
				if _confirm_delete_path == save_path and _saves_page.visible:
					_confirm_delete_path = ""
					_refresh_saves_list()
			)
		)
		row.add_child(del_btn)


func _on_save_chosen(save_path: String) -> void:
	if _busy:
		return
	var save_data: Dictionary = SAVE_MANAGER.load_save_file(save_path)
	if save_data.is_empty():
		_set_status(_saves_status, "存档文件损坏或格式不受支持", true)
		return
	var sc_id: String = str(save_data.get("scenario_id", "eastern_front"))
	if _saves_mode == "multiplayer":
		var pname: String = _name_input.text.strip_edges()
		if pname.is_empty():
			_set_status(_saves_status, "请先返回联机页面输入玩家 ID（不能为空）", true)
			return
		_save_player_name_pref(pname)
		USER_PREFS.set_multi_server(_host_input.text, _port_input.text)
		var target := _resolve_multi_target()
		var host_str: String = str(target["host"])
		var port_num: int = int(target["port"])
		var is_local: bool = bool(target["is_local"])
		var client := _ensure_net_client()
		if is_local:
			client.configure_remote("127.0.0.1", port_num, true, "0.0.0.0")
			_begin_busy(_saves_status, "正在启动本机服务并从存档创建房间")
		else:
			client.configure_remote(host_str, port_num, false, "", target["url"])
			_begin_busy(_saves_status, "正在连接 %s:%d 从存档创建房间" % [host_str, port_num])
		client.create_room_from_save(pname, save_data)
	else:
		var tree := get_tree()
		if tree == null:
			return
		var pname: String = _solo_name_input.text.strip_edges() if _solo_name_input != null else USER_PREFS.get_player_name()
		if pname.is_empty():
			_set_status(_saves_status, "请先在单人模式或联机页面输入玩家 ID（不能为空）", true)
			return
		_save_player_name_pref(pname)
		var h: String = _solo_host_input.text if _solo_host_input != null else ""
		var p: String = _solo_port_input.text if _solo_port_input != null else "8765"
		tree.set_meta("solo_player_name", pname)
		tree.set_meta("solo_server_target", _resolve_server_target(h, p))
		tree.set_meta("selected_scenario_id", sc_id)
		tree.set_meta("solo_save_data", save_data)
		tree.change_scene_to_file(BOARD_SCENE)


func _resolve_server_target(raw_host: String, raw_port: String) -> Dictionary:
	var host_str: String = raw_host.strip_edges()
	var scheme := ""
	for prefix in ["ws://", "wss://", "http://", "https://"]:
		if host_str.to_lower().begins_with(prefix):
			scheme = "wss" if prefix in ["wss://", "https://"] else "ws"
			host_str = host_str.substr(prefix.length())
			break
	var path := ""
	var suffix := host_str.length()
	for sep in ["/", "?"]:
		var pos := host_str.find(sep)
		if pos >= 0:
			suffix = mini(suffix, pos)
	path = host_str.substr(suffix)
	host_str = host_str.left(suffix).strip_edges()
	var port_text: String = raw_port.strip_edges()
	var port_num: int = int(port_text) if port_text.is_valid_int() else 8765
	if not scheme.is_empty():
		port_num = 443 if scheme == "wss" else 80
	var colon := host_str.rfind(":")
	if colon > host_str.rfind("]") and (host_str.count(":") == 1 or host_str.begins_with("[")):
		var embedded := host_str.substr(colon + 1)
		if embedded.is_valid_int():
			port_num = int(embedded)
			host_str = host_str.left(colon)
	elif host_str.count(":") > 1 and not host_str.begins_with("["):
		host_str = "[" + host_str + "]"
	var is_local := scheme.is_empty() and path.is_empty() and host_str.to_lower() in ["", "127.0.0.1", "localhost", "0.0.0.0"]
	if is_local:
		host_str = "127.0.0.1"
	return {
		"host": host_str,
		"url": "%s://%s:%d%s" % ["ws" if scheme.is_empty() else scheme, host_str, port_num, path],
		"port": port_num,
		"is_local": is_local,
	}


func _resolve_multi_target() -> Dictionary:
	var h: String = _host_input.text if _host_input != null else ""
	var p: String = _port_input.text if _port_input != null else "8765"
	return _resolve_server_target(h, p)


func _refresh_multi_create_labels() -> void:
	var is_local: bool = bool(_resolve_multi_target().get("is_local", true))
	if _create_btn != null:
		_create_btn.text = "创建房间(本机开服)" if is_local else "创建房间(云服务器)"
	if _save_room_btn != null:
		_save_room_btn.text = "从存档创建房间(本机开服)" if is_local else "从存档创建房间(云服务器)"


func _sync_player_name_inputs(raw_name: String, from_solo: bool) -> void:
	if from_solo and _name_input != null and _name_input.text != raw_name:
		_name_input.text = raw_name
	elif not from_solo and _solo_name_input != null and _solo_name_input.text != raw_name:
		_solo_name_input.text = raw_name
	if _solo_status != null and not raw_name.strip_edges().is_empty():
		_solo_status.visible = false
	_save_player_name_pref(raw_name)


func _save_player_name_pref(raw_name: String) -> void:
	var remember: bool = true
	if _solo_remember_name_check != null:
		remember = _solo_remember_name_check.button_pressed
	elif _remember_name_check != null:
		remember = _remember_name_check.button_pressed
	USER_PREFS.set_player_name(raw_name, remember)


func _start_game() -> void:
	var pname: String = _solo_name_input.text.strip_edges() if _solo_name_input != null else ""
	if pname.is_empty():
		if _solo_status != null:
			_solo_status.text = "请先输入玩家 ID（不能为空）"
			_solo_status.visible = true
		if _solo_name_input != null:
			_solo_name_input.grab_focus()
		return
	_save_player_name_pref(pname)
	var h: String = _solo_host_input.text if _solo_host_input != null else ""
	var p: String = _solo_port_input.text if _solo_port_input != null else "8765"
	USER_PREFS.set_solo_server(h, p)
	get_tree().set_meta("solo_player_name", pname)
	get_tree().set_meta("solo_server_target", _resolve_server_target(h, p))
	get_tree().set_meta("selected_scenario_id", _selected_scenario_id if not _selected_scenario_id.is_empty() else "eastern_front")
	get_tree().change_scene_to_file(BOARD_SCENE)


func _button(title: String, node_name: StringName) -> Button:
	var button := Button.new()
	button.name = node_name
	button.text = title
	button.custom_minimum_size.y = 52.0
	button.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	return button


func _heading(title: String, size: int, color: Color) -> Label:
	var label := Label.new()
	label.text = title
	label.add_theme_font_size_override("font_size", size)
	label.add_theme_color_override("font_color", color)
	return label


func _make_theme() -> Theme:
	var menu_theme := Theme.new()
	menu_theme.set_font_size("font_size", "Button", 19)
	menu_theme.set_color("font_color", "Button", TEXT_COLOR)
	menu_theme.set_color("font_pressed_color", "Button", ACCENT)
	menu_theme.set_color("font_disabled_color", "Button", Color("758793"))
	menu_theme.set_stylebox("normal", "Button", _box(Color("173044"), Color("456476"), 14, 8))
	menu_theme.set_stylebox("hover", "Button", _box(Color("24485a"), Color("738f98"), 14, 8))
	menu_theme.set_stylebox("pressed", "Button", _box(Color("29444b"), ACCENT, 14, 8))
	menu_theme.set_stylebox("disabled", "Button", _box(Color("14232f"), Color("334652"), 14, 8))
	menu_theme.set_stylebox("focus", "Button", _box(Color.TRANSPARENT, ACCENT, 14, 8))
	return menu_theme


func _box(fill: Color, border: Color, horizontal: float, vertical: float) -> StyleBoxFlat:
	var box := StyleBoxFlat.new()
	box.bg_color = fill
	box.border_color = border
	box.set_border_width_all(1)
	box.set_corner_radius_all(7)
	box.content_margin_left = horizontal
	box.content_margin_right = horizontal
	box.content_margin_top = vertical
	box.content_margin_bottom = vertical
	return box
