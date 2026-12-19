extends Control

const BOARD_SCENE := "res://scenes/flat_map.tscn"
const GAME_CLIENT := preload("res://scripts/network/game_client.gd")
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
var _solo_button: Button
var _scenario_button: Button
var _europe_button: Button
var _pacific_button: Button
var _global_button: Button
var _start_button: Button
var _selected_scenario_id := ""
var _net_client: Node = null
var _name_input: LineEdit
var _host_input: LineEdit
var _port_input: LineEdit
var _room_input: LineEdit
var _multi_status: Label
var _lobby_title: Label
var _lobby_players_label: Label
var _lobby_scenarios_box: HBoxContainer
var _lobby_countries_grid: GridContainer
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
	panel.add_theme_stylebox_override(
		"panel", _box(Color("0b1824f5"), Color("435764"), 32.0, 26.0)
	)
	center.add_child(panel)

	var body := VBoxContainer.new()
	body.add_theme_constant_override("separation", 20)
	panel.add_child(body)
	body.add_child(_heading("WARROOM", 36, ACCENT))
	body.add_child(HSeparator.new())
	_add_mode_page(body)
	_add_scenario_page(body)
	_add_multi_connect_page(body)
	_add_lobby_page(body)
	_show_modes()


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


func _add_mode_page(parent: VBoxContainer) -> void:
	_mode_page = VBoxContainer.new()
	_mode_page.add_theme_constant_override("separation", 12)
	parent.add_child(_mode_page)
	_mode_page.add_child(_heading("选择模式", 23, TEXT_COLOR))

	_solo_button = _button("单人模式", &"SinglePlayer")
	_solo_button.pressed.connect(_show_scenarios)
	_mode_page.add_child(_solo_button)

	var multiplayer := _button("多人模式", &"Multiplayer")
	multiplayer.pressed.connect(_show_multi_connect)
	_mode_page.add_child(multiplayer)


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

	_name_input = LineEdit.new()
	_name_input.placeholder_text = "玩家昵称"
	_name_input.text = "指挥官"
	_multi_connect_page.add_child(_name_input)

	var addr_row := HBoxContainer.new()
	addr_row.add_theme_constant_override("separation", 8)
	_multi_connect_page.add_child(addr_row)
	_host_input = LineEdit.new()
	_host_input.placeholder_text = "房主 IP (默认 127.0.0.1)"
	_host_input.text = "127.0.0.1"
	_host_input.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	addr_row.add_child(_host_input)
	_port_input = LineEdit.new()
	_port_input.placeholder_text = "端口"
	_port_input.text = "8765"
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
			pname = "房主"
		var port_num: int = int(_port_input.text.strip_edges()) if _port_input.text.strip_edges().is_valid_int() else 8765
		var client := _ensure_net_client()
		client.configure_remote("127.0.0.1", port_num, true, "0.0.0.0")
		_multi_status.text = "正在启动本机服务并创建房间..."
		client.create_room(pname, "eastern_front")
	)
	btn_row.add_child(create_btn)

	var join_btn := _button("加入房间", &"JoinRoom")
	join_btn.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	join_btn.pressed.connect(func() -> void:
		var code: String = _room_input.text.strip_edges().to_upper()
		if code.is_empty():
			_multi_status.text = "请输入房间号"
			return
		var pname: String = _name_input.text.strip_edges()
		if pname.is_empty():
			pname = "玩家"
		var host_str: String = _host_input.text.strip_edges()
		if host_str.is_empty():
			host_str = "127.0.0.1"
		var port_num: int = int(_port_input.text.strip_edges()) if _port_input.text.strip_edges().is_valid_int() else 8765
		var client := _ensure_net_client()
		client.configure_remote(host_str, port_num, false)
		_multi_status.text = "正在连接 %s:%d 加入房间 %s..." % [host_str, port_num, code]
		client.join_room(code, pname)
	)
	btn_row.add_child(join_btn)

	var back := _button("返回", &"MultiBack")
	back.pressed.connect(_show_modes)
	_multi_connect_page.add_child(back)


func _add_lobby_page(parent: VBoxContainer) -> void:
	_lobby_page = VBoxContainer.new()
	_lobby_page.add_theme_constant_override("separation", 10)
	parent.add_child(_lobby_page)

	_lobby_title = _heading("联机房间", 22, ACCENT)
	_lobby_page.add_child(_lobby_title)

	_lobby_players_label = _heading("", 13, TEXT_COLOR)
	_lobby_players_label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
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

	_lobby_countries_grid = GridContainer.new()
	_lobby_countries_grid.columns = 2
	_lobby_countries_grid.add_theme_constant_override("h_separation", 8)
	_lobby_countries_grid.add_theme_constant_override("v_separation", 8)
	_lobby_page.add_child(_lobby_countries_grid)

	_lobby_status = _heading("点击国家认领控制权（可一人控多国）", 13, ACCENT)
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


func _on_lobby_received(lobby: Dictionary) -> void:
	_latest_lobby = lobby
	_show_lobby()
	_refresh_lobby_ui()


func _on_multi_error(message: String) -> void:
	if _multi_status != null:
		_multi_status.text = message
	if _lobby_status != null:
		_lobby_status.text = message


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

	_lobby_title.text = "房间号: %s · %s" % [room_id, str(SCENARIO_LABELS.get(sc_id, sc_id))]
	var p_names: Array[String] = []
	for pid_k in players.keys():
		var pname: String = str(players[pid_k])
		if str(pid_k) == host_pid:
			pname += "(房主)"
		p_names.append(pname)
	_lobby_players_label.text = "在线玩家: %s" % "、".join(p_names)

	var sc_keys := ["eastern_front", "war_in_europe", "war_in_the_pacific", "global_war"]
	for i in range(mini(sc_keys.size(), _lobby_scenarios_box.get_child_count())):
		var b := _lobby_scenarios_box.get_child(i) as Button
		b.disabled = not is_host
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
	_mode_page.show()
	_solo_button.grab_focus()


func _show_multi_connect() -> void:
	_mode_page.hide()
	_scenario_page.hide()
	_lobby_page.hide()
	_multi_status.text = ""
	_multi_connect_page.show()


func _show_lobby() -> void:
	_mode_page.hide()
	_scenario_page.hide()
	_multi_connect_page.hide()
	_lobby_page.show()


func _show_scenarios() -> void:
	_mode_page.hide()
	if _multi_connect_page != null:
		_multi_connect_page.hide()
	if _lobby_page != null:
		_lobby_page.hide()
	_scenario_button.set_pressed_no_signal(false)
	_europe_button.set_pressed_no_signal(false)
	_pacific_button.set_pressed_no_signal(false)
	_global_button.set_pressed_no_signal(false)
	_selected_scenario_id = ""
	_start_button.disabled = true
	_scenario_page.show()
	_scenario_button.grab_focus()


func _start_game() -> void:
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
