extends CanvasLayer

## Heads-up display for the flat map: tile details, live mouse coordinates and
## view controls.

const PANEL_BACKGROUND := Color("091725e8")
const PANEL_BORDER := Color("385465")
const TITLE_COLOR := Color("e9d5a8")
const TEXT_COLOR := Color("dce9e9")
const MUTED_COLOR := Color("a4bbc1")
const COORDINATE_PLACEHOLDER := "坐标 [经度, 纬度]"
const STOCKPILE_ICONS := [
	["oil", "油", preload("res://assets/resources/oil.png")],
	["iron", "钢", preload("res://assets/resources/iron.png")],
	["osr", "民用物资", preload("res://assets/resources/osr.png")],
]
const TURN_ORDER_SLOTS := 7
const PHASE_LABELS := {
	"ECONOMY": "经济",
	"PLANNING": "战略规划",
	"MOVEMENT": "移动",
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

var _map: Node2D

var _tile_id_label: Label
var _tile_name_label: Label
var _tile_meta_label: Label
var _tile_neighbors_label: Label
var _tile_units_label: Label
var _coordinate_label: Label
var _player_flag_slot: CenterContainer
var _player_stockpile: HBoxContainer
var _stockpile_amounts: Dictionary = {}
var _turn_order_title: Label
var _selected_info: Dictionary = {}
var _hovered_info: Dictionary = {}
var _overlays_visible := true
var _labels_visible := true
var _basemap_button: Button
var _labels_button: Button

var _picked_title: Label
var _picked_edit: TextEdit
var _picked_buttons: HBoxContainer
var _picked_points: Array = []
var _copy_button: Button
var _orders_panel: PanelContainer
var _orders_title: Label
var _orders_list: VBoxContainer
var _bid_round_label: Label
var _bid_input: LineEdit
var _bid_by_country: Dictionary = {}
var _confirm_planning_button: Button
var _switch_country_button: MenuButton
var _turn_order_slots: Array[PanelContainer] = []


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
		_map.picked_points_changed.connect(_on_picked_points_changed)
		_map.basemap_changed.connect(_on_basemap_changed)
		_map.country_selected.connect(_on_country_selected)
		_map.match_state_updated.connect(_on_match_state_updated)
		_map.match_error.connect(_on_match_error)
		_map.planning_orders_changed.connect(_on_planning_orders_changed)

	var screen := VBoxContainer.new()
	screen.mouse_filter = Control.MOUSE_FILTER_IGNORE
	screen.theme = _make_theme()
	screen.add_theme_constant_override("separation", 0)
	add_child(screen)
	screen.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	_add_top_strip(screen)

	var margins := MarginContainer.new()
	margins.mouse_filter = Control.MOUSE_FILTER_IGNORE
	margins.size_flags_vertical = Control.SIZE_EXPAND_FILL
	for side in ["left", "right", "bottom"]:
		margins.add_theme_constant_override("margin_" + side, 22)
	screen.add_child(margins)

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
	_add_picked_panel(picked_row)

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
	_show_country_picker(screen.theme)


func _show_country_picker(picker_theme: Theme) -> void:
	var overlay := ColorRect.new()
	overlay.name = "CountryPicker"
	overlay.color = Color("091725a8")
	overlay.theme = picker_theme
	add_child(overlay)
	overlay.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)

	var center := CenterContainer.new()
	overlay.add_child(center)
	center.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)

	var panel := PanelContainer.new()
	panel.add_theme_stylebox_override("panel", _box(PANEL_BACKGROUND, PANEL_BORDER, 24.0, 20.0))
	center.add_child(panel)

	var layout := VBoxContainer.new()
	layout.add_theme_constant_override("separation", 14)
	panel.add_child(layout)
	var title := _label("选择国家", 23, TITLE_COLOR)
	title.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	layout.add_child(title)

	var options := HBoxContainer.new()
	options.add_theme_constant_override("separation", 12)
	layout.add_child(options)

	var germany := _add_country_button(options, "德国", "GER", "G1", overlay)
	_add_country_button(options, "苏联", "SOV", "R1", overlay)
	germany.grab_focus()


func _add_country_button(
		parent: HBoxContainer, title: String, country_id: String, tile_id: String, overlay: Control
) -> Button:
	var button := Button.new()
	button.name = country_id
	button.tooltip_text = title
	button.accessibility_name = title
	button.custom_minimum_size = Vector2(158.0, 110.0)
	button.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	button.pressed.connect(func() -> void:
		if _map.select_country(country_id, tile_id):
			overlay.hide()
			overlay.queue_free()
	)
	parent.add_child(button)

	var center := CenterContainer.new()
	center.mouse_filter = Control.MOUSE_FILTER_IGNORE
	button.add_child(center)
	center.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)

	var content := VBoxContainer.new()
	content.mouse_filter = Control.MOUSE_FILTER_IGNORE
	content.add_theme_constant_override("separation", 8)
	center.add_child(content)

	content.add_child(_make_country_flag(country_id, Vector2(96.0, 54.0)))
	var caption := _label(title, 17, TEXT_COLOR)
	caption.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	content.add_child(caption)
	return button


func _make_country_flag(country_id: String, flag_size: Vector2) -> ColorRect:
	var flag := ColorRect.new()
	flag.custom_minimum_size = flag_size
	flag.mouse_filter = Control.MOUSE_FILTER_IGNORE
	if country_id == "GER":
		flag.color = Color("d2222d")
		for stripe in [[Color("18191c"), 0.0], [Color("f1bc35"), 2.0]]:
			var band := ColorRect.new()
			band.color = stripe[0]
			band.position.y = float(stripe[1]) * flag_size.y / 3.0
			band.size = Vector2(flag_size.x, flag_size.y / 3.0)
			band.mouse_filter = Control.MOUSE_FILTER_IGNORE
			flag.add_child(band)
	else:
		flag.color = Color("bf242b")
		var emblem := _label("☭", roundi(flag_size.y * 0.41), Color("f5cb50"))
		emblem.position = (flag_size * Vector2(0.083, 0.167)).round()
		flag.add_child(emblem)

	return flag


func _on_country_selected(country_id: String) -> void:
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
	_player_stockpile.show()
	if _bid_input != null:
		_bid_input.text = str(_bid_by_country.get(country_id, "0"))
	_refresh_orders_list()
	if _switch_country_button != null and _map != null and _map.is_solo_mode:
		var popup := _switch_country_button.get_popup()
		for idx in range(popup.item_count):
			popup.set_item_checked(idx, str(popup.get_item_metadata(idx)) == country_id)
		_switch_country_button.show()
	if _turn_order_title != null and _map != null and _map.current_phase == "":
		_turn_order_title.text = "第 1 轮 · 经济结算中..."


func _on_match_state_updated(state: Dictionary) -> void:
	if _map != null and not _map.selected_country_id.is_empty():
		_refresh_stockpile(_map.selected_country_id)
	if _turn_order_title != null:
		var round_number := int(state.get("round_number", 1))
		var phase_key := str(state.get("phase", ""))
		var phase_label := str(PHASE_LABELS.get(phase_key, phase_key))
		if _map != null and not _map.pending_turn_order_country.is_empty():
			var country_id: String = _map.pending_turn_order_country
			var country_name := "德国" if country_id == "GER" else "苏联"
			var bid := int(_map.planning_bids.get(country_id, 0))
			_turn_order_title.text = "请 %s 点击上方空位选择顺位 (出价 %d 油)" % [country_name, bid]
		else:
			_turn_order_title.text = "第 %d 轮 · %s" % [round_number, phase_label] if phase_label != "" else "TURN ORDER"
	_refresh_turn_order_slots()
	if _orders_panel != null:
		_orders_panel.visible = str(state.get("phase", "")) == "PLANNING"
		if _bid_round_label != null:
			_bid_round_label.text = "战略出价：轮次 #%d |" % int(state.get("round_number", 1))
		_refresh_orders_list()


func _on_planning_orders_changed(_orders: Array) -> void:
	_refresh_orders_list()


func _add_orders_panel(parent: HBoxContainer) -> void:
	_orders_panel = PanelContainer.new()
	_orders_panel.name = "PlanningOrdersPanel"
	_orders_panel.mouse_filter = Control.MOUSE_FILTER_PASS
	_orders_panel.size_flags_vertical = Control.SIZE_SHRINK_END
	_orders_panel.custom_minimum_size = Vector2(260.0, 0.0)
	_orders_panel.add_theme_stylebox_override("panel", _box(PANEL_BACKGROUND, PANEL_BORDER, 12.0, 10.0))
	_orders_panel.hide()
	parent.add_child(_orders_panel)

	var container := VBoxContainer.new()
	container.mouse_filter = Control.MOUSE_FILTER_IGNORE
	container.add_theme_constant_override("separation", 6)
	_orders_panel.add_child(container)

	var bid_row := HBoxContainer.new()
	bid_row.mouse_filter = Control.MOUSE_FILTER_IGNORE
	bid_row.add_theme_constant_override("separation", 6)
	container.add_child(bid_row)

	_bid_round_label = _label("战略出价：轮次 #1 |", 13, TITLE_COLOR)
	_bid_round_label.vertical_alignment = VERTICAL_ALIGNMENT_CENTER
	bid_row.add_child(_bid_round_label)

	var bid_spacer := Control.new()
	bid_spacer.mouse_filter = Control.MOUSE_FILTER_IGNORE
	bid_spacer.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	bid_row.add_child(bid_spacer)

	var oil_icon := TextureRect.new()
	oil_icon.texture = STOCKPILE_ICONS[0][2]
	oil_icon.texture_filter = CanvasItem.TEXTURE_FILTER_LINEAR_WITH_MIPMAPS
	oil_icon.custom_minimum_size = Vector2(20.0, 20.0)
	oil_icon.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	oil_icon.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	oil_icon.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
	oil_icon.mouse_filter = Control.MOUSE_FILTER_IGNORE
	bid_row.add_child(oil_icon)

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
	bid_row.add_child(_bid_input)

	var divider := HSeparator.new()
	divider.mouse_filter = Control.MOUSE_FILTER_IGNORE
	var divider_style := StyleBoxLine.new()
	divider_style.color = PANEL_BORDER
	divider.add_theme_stylebox_override("separator", divider_style)
	container.add_child(divider)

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
		if _map.is_planning_confirmed():
			_map.cancel_planning_confirmation()
		else:
			var bid := int(_bid_input.text) if not _bid_input.text.is_empty() else 0
			_map.confirm_planning(bid)
		_refresh_orders_list()
	)
	orders_header.add_child(_confirm_planning_button)

	_orders_list = VBoxContainer.new()
	_orders_list.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_orders_list.add_theme_constant_override("separation", 4)
	container.add_child(_orders_list)


func _refresh_orders_list() -> void:
	if _orders_list == null or _map == null:
		return
	for child in _orders_list.get_children():
		_orders_list.remove_child(child)
		child.queue_free()

	var confirmed: bool = _map.is_planning_confirmed()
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

	var orders: Array = _map.get_planning_orders()
	_orders_title.text = "战略指令 (%d/9)" % orders.size()

	for index in range(orders.size()):
		var order: Dictionary = orders[index]
		var unit_name := "%s%s" % [
			order.get("unit_id", ""),
			UNIT_TYPE_SUFFIXES.get(str(order.get("unit_type", "")), ""),
		]
		var summary := "%s -> %s" % [unit_name, order.get("to_tile_id", "")]

		var row := OrderRow.new()
		row.order_index = index
		row.display_text = summary
		row.drag_enabled = not confirmed
		row.reorder_handler = func(from_idx: int, to_idx: int) -> void:
			_map.reorder_planning_order(from_idx, to_idx)
		row.mouse_filter = Control.MOUSE_FILTER_STOP
		row.mouse_default_cursor_shape = Control.CURSOR_ARROW if confirmed else Control.CURSOR_DRAG
		row.add_theme_stylebox_override("panel", _box(Color("142838"), Color("416073"), 8.0, 4.0))
		_orders_list.add_child(row)

		var hbox := HBoxContainer.new()
		hbox.mouse_filter = Control.MOUSE_FILTER_IGNORE
		hbox.add_theme_constant_override("separation", 6)
		row.add_child(hbox)

		var index_label := _label("%d." % (index + 1), 12, MUTED_COLOR)
		hbox.add_child(index_label)

		var text_label := _label(summary, 13, TEXT_COLOR)
		text_label.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		hbox.add_child(text_label)

		var remove_btn := Button.new()
		remove_btn.text = "×"
		remove_btn.tooltip_text = "取消指令"
		remove_btn.disabled = confirmed
		remove_btn.custom_minimum_size = Vector2(22.0, 22.0)
		remove_btn.mouse_default_cursor_shape = Control.CURSOR_ARROW if confirmed else Control.CURSOR_POINTING_HAND
		remove_btn.add_theme_font_size_override("font_size", 13)
		remove_btn.pressed.connect(func() -> void:
			_map.remove_planning_order(index)
		)
		hbox.add_child(remove_btn)


func _on_match_error(message: String) -> void:
	if _turn_order_title != null:
		_turn_order_title.text = message


func _refresh_stockpile(country_id: String) -> void:
	var stockpile: Dictionary = _map.get_country_stockpile(country_id)
	for resource_id in _stockpile_amounts:
		var amount: Label = _stockpile_amounts[resource_id]
		amount.text = "%d" % int(stockpile.get(resource_id, 0))
		amount.add_theme_font_size_override("font_size", mini(16, floori(38.0 / amount.text.length())))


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
			and (_map.is_solo_mode or pending_country == _map.selected_country_id)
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
	_player_stockpile = HBoxContainer.new()
	_player_stockpile.name = "PlayerStockpile"
	_player_stockpile.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_player_stockpile.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	_player_stockpile.add_theme_constant_override("separation", 9)
	_player_stockpile.hide()
	parent.add_child(_player_stockpile)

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
		icon.texture = resource[2]
		icon.texture_filter = CanvasItem.TEXTURE_FILTER_LINEAR_WITH_MIPMAPS
		icon.custom_minimum_size = Vector2(27.0, 27.0)
		icon.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
		icon.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
		icon.mouse_filter = Control.MOUSE_FILTER_IGNORE
		entry.add_child(icon)

		var amount := _label("0", 16, Color.WHITE)
		amount.accessibility_name = resource[1]
		amount.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
		amount.vertical_alignment = VERTICAL_ALIGNMENT_CENTER
		amount.add_theme_font_override("font", number_font)
		amount.add_theme_color_override("font_outline_color", Color("07111e"))
		amount.add_theme_constant_override("outline_size", 4)
		icon.add_child(amount)
		amount.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
		_stockpile_amounts[resource[0]] = amount


func _process(_delta: float) -> void:
	_update_coordinates()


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
	_refresh_tile_info()


func on_tile_hovered(info: Dictionary) -> void:
	_hovered_info = info
	_refresh_tile_info()


func _refresh_tile_info() -> void:
	var active := _hovered_info if not _hovered_info.is_empty() else _selected_info
	var neighbors := PackedStringArray(active.get("neighbors", []))
	_tile_neighbors_label.visible = not neighbors.is_empty()
	_tile_neighbors_label.text = "相邻地块  " + ", ".join(neighbors)
	var unit_lines := PackedStringArray()
	for unit in active.get("units", []):
		var counts := PackedStringArray()
		for troop in unit["strength"]:
			counts.append("%s×%d" % [troop, unit["strength"][troop]])
		var unit_name := "%s%s" % [unit["id"], UNIT_TYPE_SUFFIXES.get(unit.get("unit_type", ""), "")]
		unit_lines.append("%s %s  %s" % [unit["country_id"], unit_name, "  ".join(counts)])
	_tile_units_label.visible = not unit_lines.is_empty()
	_tile_units_label.text = "\n".join(unit_lines)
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
	_tile_meta_label.text = "%s · %s · %s" % [prefix, faction_zh, kind_zh]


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

	_switch_country_button = MenuButton.new()
	_switch_country_button.name = "SwitchCountryButton"
	_switch_country_button.text = "切换"
	_switch_country_button.tooltip_text = "切换主控国家"
	_switch_country_button.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	_switch_country_button.custom_minimum_size.x = _player_flag_slot.custom_minimum_size.x
	_switch_country_button.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	_switch_country_button.hide()
	var country_popup := _switch_country_button.get_popup()
	for entry in [["德国", "GER"], ["苏联", "SOV"]]:
		var idx := country_popup.item_count
		country_popup.add_radio_check_item(entry[0], idx)
		country_popup.set_item_metadata(idx, entry[1])
	country_popup.id_pressed.connect(func(id: int) -> void:
		if _map == null:
			return
		var target_country := str(country_popup.get_item_metadata(id))
		_map.switch_solo_country(target_country)
	)
	settings_area.add_child(_switch_country_button)

	var settings := MenuButton.new()
	settings.name = "UnitDisplaySettings"
	settings.text = "设置"
	settings.tooltip_text = "切换部队兵种图标"
	settings.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	settings.custom_minimum_size.x = _player_flag_slot.custom_minimum_size.x
	settings.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	settings_area.add_child(settings)

	var symbols := settings.get_popup()
	symbols.add_radio_check_item("北约式符号", 0)
	symbols.add_radio_check_item("兵种剪影", 1)
	symbols.set_item_checked(0, true)
	symbols.id_pressed.connect(func(id: int) -> void:
		symbols.set_item_checked(0, id == 0)
		symbols.set_item_checked(1, id == 1)
		_map.set_unit_silhouettes(id == 1)
	)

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


func _add_tile_info(parent: HBoxContainer) -> void:
	var panel := PanelContainer.new()
	panel.mouse_filter = Control.MOUSE_FILTER_IGNORE
	panel.size_flags_vertical = Control.SIZE_SHRINK_END
	panel.custom_minimum_size = Vector2(260.0, 0.0)
	panel.add_theme_stylebox_override("panel", _box(PANEL_BACKGROUND, PANEL_BORDER, 14.0, 10.0))
	parent.add_child(panel)

	var lines := VBoxContainer.new()
	lines.mouse_filter = Control.MOUSE_FILTER_IGNORE
	lines.add_theme_constant_override("separation", 2)
	panel.add_child(lines)

	_tile_id_label = _label("", 18, TITLE_COLOR)
	_tile_name_label = _label("", 14, TEXT_COLOR)
	_tile_meta_label = _label("", 12, MUTED_COLOR)
	_tile_neighbors_label = _label("", 12, MUTED_COLOR)
	_tile_neighbors_label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_tile_units_label = _label("", 12, TEXT_COLOR)
	_coordinate_label = _label(COORDINATE_PLACEHOLDER, 13, TEXT_COLOR)
	lines.add_child(_tile_id_label)
	lines.add_child(_tile_name_label)
	lines.add_child(_tile_meta_label)
	lines.add_child(_tile_neighbors_label)
	lines.add_child(_tile_units_label)
	lines.add_child(_coordinate_label)


func _add_picked_panel(parent: HBoxContainer) -> void:
	var panel := PanelContainer.new()
	panel.mouse_filter = Control.MOUSE_FILTER_IGNORE
	panel.size_flags_vertical = Control.SIZE_SHRINK_END
	panel.custom_minimum_size = Vector2(330.0, 0.0)
	panel.add_theme_stylebox_override("panel", _box(PANEL_BACKGROUND, PANEL_BORDER, 12.0, 8.0))
	parent.add_child(panel)

	var lines := VBoxContainer.new()
	lines.mouse_filter = Control.MOUSE_FILTER_IGNORE
	lines.add_theme_constant_override("separation", 5)
	panel.add_child(lines)

	_picked_title = _label("拾取坐标 (0)", 13, TITLE_COLOR)
	lines.add_child(_picked_title)

	_picked_edit = TextEdit.new()
	_picked_edit.editable = false
	_picked_edit.custom_minimum_size = Vector2(318.0, 130.0)
	_picked_edit.wrap_mode = TextEdit.LINE_WRAPPING_NONE
	_picked_edit.placeholder_text = "右键点击地图拾取顶点"
	_picked_edit.add_theme_font_size_override("font_size", 12)
	_picked_edit.visible = false
	lines.add_child(_picked_edit)

	_picked_buttons = HBoxContainer.new()
	_picked_buttons.add_theme_constant_override("separation", 6)
	_picked_buttons.visible = false
	lines.add_child(_picked_buttons)
	_copy_button = _add_button(_picked_buttons, "复制", "复制坐标数组", Callable(self, &"_on_copy_points"), 54.0, 14)
	_add_button(_picked_buttons, "清空", "清空拾取点", Callable(self, &"_on_clear_points"), 54.0, 14)


func _on_picked_points_changed(points: Array) -> void:
	_picked_points = points.duplicate()
	_picked_title.text = "拾取坐标 (%d)" % points.size()
	_picked_edit.text = ""
	if _map != null and _map.has_method("get_picked_points_text"):
		_picked_edit.text = _map.get_picked_points_text()

	var has_points := not points.is_empty()
	_picked_edit.visible = has_points
	_picked_buttons.visible = has_points

	if has_points:
		_picked_edit.set_v_scroll(_picked_edit.get_line_count())


func _on_copy_points() -> void:
	if _picked_edit == null or _picked_edit.text.is_empty():
		return
	DisplayServer.clipboard_set(_picked_edit.text)
	if _copy_button != null:
		_copy_button.text = "已复制"
		_copy_button.disabled = true
		await get_tree().create_timer(1.0).timeout
		if is_instance_valid(_copy_button):
			_copy_button.text = "复制"
			_copy_button.disabled = false


func _on_clear_points() -> void:
	if _map != null and _map.has_method("clear_picked_points"):
		_map.clear_picked_points()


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

	var hint := _label("拖动平移 · 滚轮缩放 · 左键选区 · 右键拾取坐标", 13, MUTED_COLOR)
	hint.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	layout.add_child(hint)

	var buttons := HBoxContainer.new()
	buttons.mouse_filter = Control.MOUSE_FILTER_IGNORE
	buttons.add_theme_constant_override("separation", 5)
	layout.add_child(buttons)
	_add_button(buttons, "+", "放大", Callable(self, &"_on_zoom_in"), 36.0, 21)
	_add_button(buttons, "−", "缩小", Callable(self, &"_on_zoom_out"), 36.0, 21)
	_add_button(buttons, "重置", "重置视角", Callable(self, &"_on_reset"), 54.0, 14)
	_basemap_button = _add_button(buttons, "地形图", "切换底图：地形图 / 示意图", Callable(self, &"_on_cycle_basemap"), 76.0, 14)
	_add_toggle_button(buttons, "区划", "显示/隐藏地块划分", _toggle_overlays, 54.0)
	_labels_button = _add_toggle_button(buttons, "编号", "显示/隐藏地块编号", _toggle_labels, 54.0)


func _on_zoom_in() -> void:
	if _map != null:
		_map.zoom_in()


func _on_zoom_out() -> void:
	if _map != null:
		_map.zoom_out()


func _on_reset() -> void:
	if _map != null:
		_map.reset_view()


func _on_cycle_basemap() -> void:
	if _map != null and _map.has_method("cycle_basemap"):
		_map.cycle_basemap()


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
	theme.set_stylebox("normal", "Button", _box(Color("142838"), Color("354f5d")))
	theme.set_stylebox("hover", "Button", _box(Color("1e414a"), Color("6d9d99")))
	theme.set_stylebox("pressed", "Button", _box(Color("1e3b48"), Color("9eaf92")))
	theme.set_stylebox("focus", "Button", _box(Color.TRANSPARENT, Color("a4c5b0")))
	return theme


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
