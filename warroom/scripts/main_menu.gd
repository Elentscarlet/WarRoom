extends Control

const BOARD_SCENE := "res://scenes/flat_map.tscn"
const TERRAIN := preload("res://assets/world_terrain.jpg")
const TEXT_COLOR := Color("e4edf0")
const ACCENT := Color("e9d5a8")

var _mode_page: VBoxContainer
var _scenario_page: VBoxContainer
var _solo_button: Button
var _scenario_button: Button
var _start_button: Button


func _ready() -> void:
	theme = _make_theme()
	_add_backdrop()

	var center := CenterContainer.new()
	add_child(center)
	center.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)

	var panel := PanelContainer.new()
	panel.custom_minimum_size = Vector2(460.0, 0.0)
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
	multiplayer.disabled = true
	_mode_page.add_child(multiplayer)


func _add_scenario_page(parent: VBoxContainer) -> void:
	_scenario_page = VBoxContainer.new()
	_scenario_page.add_theme_constant_override("separation", 12)
	parent.add_child(_scenario_page)
	_scenario_page.add_child(_heading("选择剧本", 23, TEXT_COLOR))

	_scenario_button = _button("东线战场 · 苏德", &"EasternFront")
	_scenario_button.toggle_mode = true
	_scenario_page.add_child(_scenario_button)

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
	_scenario_button.toggled.connect(func(selected: bool) -> void:
		_start_button.disabled = not selected
	)


func _show_modes() -> void:
	_scenario_page.hide()
	_mode_page.show()
	_solo_button.grab_focus()


func _show_scenarios() -> void:
	_mode_page.hide()
	_scenario_button.set_pressed_no_signal(false)
	_start_button.disabled = true
	_scenario_page.show()
	_scenario_button.grab_focus()


func _start_game() -> void:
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
