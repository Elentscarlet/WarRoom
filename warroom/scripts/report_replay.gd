extends PanelContainer

const PHASE := {"initiative": "竞价与顺位", "move": "移动", "battle": "战斗", "production": "生产结余"}
const STATUS := {"moved": "已移动", "invalid": "无效", "skipped": "跳过", "pinned_stopped": "受牵制"}
const STAGES := {"air": "空战", "surface": "地面／海战", "bombing": "轰炸"}
const COLORS := {"yellow": "黄", "blue": "蓝", "green": "绿", "red": "红", "white": "白", "black": "黑"}

var _events: Array
var _countries: Dictionary
var _tiles: Dictionary
var _troops: Dictionary
var _cursor := 0
var _chapters := OptionButton.new()
var _focus := OptionButton.new()
var _prev := Button.new()
var _play := Button.new()
var _next := Button.new()
var _slider := HSlider.new()
var _position := Label.new()
var _title := Label.new()
var _body := Label.new()
var _timer := Timer.new()


func setup(events: Array, focus: Array, countries: Dictionary, tiles: Dictionary, troops: Dictionary) -> void:
	_events = events
	_countries = countries
	_tiles = tiles
	_troops = troops
	var box := VBoxContainer.new()
	box.add_theme_constant_override("separation", 8)
	add_child(box)
	var jumps := HBoxContainer.new()
	box.add_child(jumps)
	var previous := ""
	for i in events.size():
		var event: Dictionary = events[i]
		var chapter := "第 %d 回合 · %s" % [int(event.get("round", 0)), PHASE.get(event.get("kind"), "战斗")]
		if previous != chapter:
			_chapters.add_item(chapter, i)
			previous = chapter
	jumps.add_child(_chapters)
	_chapters.item_selected.connect(func(i: int): _seek(_chapters.get_item_id(i)))
	_focus.add_item("定位关键战役")
	for point in focus:
		var index := int(point["index"])
		if index < 0 or index >= events.size():
			continue
		var event: Dictionary = events[index]
		var reason := "关键失地" if point["reason"] == "territory" else "最大伤亡 ×%d" % int(point["count"])
		_focus.add_item("%s · %s · 第 %d 回合 %s" % [_country(point["country"]), reason,
				int(event["round"]), _tile(event.get("tile_id", ""))])
		_focus.set_item_metadata(_focus.item_count - 1, index)
	_focus.fit_to_longest_item = false
	_focus.size_flags_horizontal = SIZE_EXPAND_FILL
	_focus.visible = _focus.item_count > 1
	_focus.item_selected.connect(func(i: int):
		if i > 0:
			_seek(int(_focus.get_item_metadata(i)))
			_focus.select(0)
	)
	jumps.add_child(_focus)

	var bar := HBoxContainer.new()
	box.add_child(bar)
	_prev.text = "上一步"
	_next.text = "下一步"
	_prev.pressed.connect(func(): _seek(_cursor - 1))
	_next.pressed.connect(func(): _seek(_cursor + 1))
	_play.pressed.connect(_toggle_play)
	for button in [_prev, _play, _next]:
		bar.add_child(button)
	_slider.size_flags_horizontal = SIZE_EXPAND_FILL
	_slider.size_flags_vertical = SIZE_SHRINK_CENTER
	_slider.max_value = events.size() - 1
	_slider.step = 1
	_slider.scrollable = false
	_slider.value_changed.connect(func(value: float): _seek(int(value)))
	bar.add_child(_slider)
	bar.add_child(_position)
	_title.add_theme_color_override("font_color", Color("e9d5a8"))
	_body.add_theme_color_override("font_color", Color("ccdce2"))
	_body.add_theme_font_size_override("font_size", 14)
	for label in [_title, _body]:
		label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
		box.add_child(label)
	_timer.wait_time = 1.8
	add_child(_timer)
	_timer.timeout.connect(func(): _seek(_cursor + 1, true))
	visibility_changed.connect(func():
		if not is_visible_in_tree():
			_pause()
	)
	_seek(0)


func _pause() -> void:
	_timer.stop()
	_play.text = "播放"


func _toggle_play() -> void:
	if not _timer.is_stopped():
		_pause()
		return
	if _cursor == _events.size() - 1:
		_seek(0)
	_play.text = "暂停"
	_timer.start()


func _seek(index: int, autoplay := false) -> void:
	_cursor = clampi(index, 0, _events.size() - 1)
	_prev.disabled = _cursor == 0
	_next.disabled = _cursor == _events.size() - 1
	_play.disabled = _events.size() < 2
	if not autoplay or _next.disabled:
		_pause()
	_slider.set_value_no_signal(_cursor)
	_position.text = "%d / %d" % [_cursor + 1, _events.size()]
	for i in range(_chapters.item_count - 1, -1, -1):
		if _chapters.get_item_id(i) <= _cursor:
			_chapters.select(i)
			break
	_render(_events[_cursor])


func _country(cid: String) -> String:
	return str(_countries.get(cid, cid))


func _tile(tid: String) -> String:
	return "%s (%s)" % [_tiles[tid], tid] if _tiles.has(tid) else tid


func _counts(counts: Dictionary, names: Dictionary) -> String:
	var parts: PackedStringArray = []
	for key in counts:
		if int(counts[key]) > 0:
			parts.append("%s×%d" % [names.get(key, key), int(counts[key])])
	return " ".join(parts)


func _render(event: Dictionary) -> void:
	var lines: PackedStringArray = []
	match event.get("kind", ""):
		"initiative":
			var order: PackedStringArray = []
			for cid in event["order"]:
				order.append(_country(cid))
			_title.text = "顺位尚未确定" if order.is_empty() else "行动顺位    " + " → ".join(order)
			for cid in event["bids"]:
				lines.append("%s %d 油" % [_country(cid), int(event["bids"][cid])])
			_body.text = "竞价    " + "    ·    ".join(lines)
			return
		"move":
			var status: String = event.get("status", "")
			var mode := "铁路" if event.get("mode") == "rail" else "移动"
			_title.text = "%s  %s  ·  %s  ·  %s" % [_country(event["country_id"]),
					event.get("unit_id", ""), mode, STATUS.get(status, status)]
			var start := _tile(event.get("from_tile_id", ""))
			var dest := _tile(event.get("to_tile_id", ""))
			if not start.is_empty():
				lines.append("%s → %s" % [start, dest])
			if event.has("target") or (start.is_empty() and not dest.is_empty()):
				lines.append("指令目标    " + _tile(event.get("target", event.get("to_tile_id", ""))))
		"production":
			_title.text = "生产结算后库存与压力"
			for cid in event["stocks"]:
				var stock: Dictionary = event["stocks"][cid]
				lines.append("%s    石油 %d    钢铁 %d    民用物资 %d    压力 %d" % [_country(cid),
						int(stock["oil"]), int(stock["iron"]), int(stock["osr"]), int(stock["stress"])])
		"battle":
			_title.text = "%s  ·  %s" % [_tile(event.get("tile_id", "")), event.get("stage", "战斗")]
			if event.get("captured_by"):
				var owner := _country(event["captured_from"]) if event.get("captured_from") else "原控制方未知"
				var note := "首都" if event.get("capital", false) else ("生产地" if event.get("factory", false) else "领土")
				lines.append("%s易手    %s → %s" % [note, owner, _country(event["captured_by"])])
			if event.get("captured_units"):
				lines.append("缴获在建单位    " + _counts(event["captured_units"], _troops))
			for cid in event.get("casualties", {}):
				lines.append("%s损失    %s" % [_country(cid), _counts(event["casualties"][cid], _troops)])
			if not event.get("casualties"):
				lines.append(str(event.get("summary", "")))
			for cid in event.get("bomb_resource_losses", {}):
				var resources := {"oil": "石油", "iron": "钢铁", "osr": "民用物资"}
				lines.append("%s轰炸损失    %s" % [_country(cid), _counts(event["bomb_resource_losses"][cid], resources)])
			for roll in event.get("dice_history", []):
				for side in ["axis", "allies"]:
					var dice := _counts(roll.get(side, {}), COLORS)
					if not dice.is_empty():
						lines.append("%s 第%d批  ·  %s    %s" % [STAGES.get(roll["stage"], roll["stage"]),
								int(roll["batch"]), "轴心" if side == "axis" else "同盟", dice])
	_body.text = "\n".join(lines)
