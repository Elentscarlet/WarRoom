extends SceneTree

const REPORT := preload("res://scripts/match_report_dialog.gd")
var failures := 0


func _check(ok: bool, message: String) -> void:
	if not ok:
		failures += 1
		push_error(message)


func _initialize() -> void:
	call_deferred("_run")


func _run() -> void:
	var dialog := REPORT.new()
	root.add_child(dialog)
	var battle := {"kind": "battle", "round": 2, "tile_id": "R1", "stage": "结算",
			"captured_by": "GER", "captured_from": "SOV", "capital": true,
			"casualties": {"SOV": {"inf": 3}},
			"dice_history": [{"stage": "surface", "batch": 1, "axis": {"yellow": 2}}]}
	var events := [
		{"round": 1, "kind": "initiative", "order": ["GER", "SOV"], "bids": {"GER": 1}},
		{"round": 1, "kind": "move", "country_id": "GER", "status": "skipped", "target": "G6"},
		{"round": 1, "kind": "production", "stocks": {"GER": {"oil": 1, "iron": 0, "osr": 2, "stress": 1}}},
		battle,
	]
	dialog.show_report({"replay": {"events": events, "focus": [
			{"country": "SOV", "index": 3, "reason": "loss", "count": 3}]}})
	var panel = dialog.find_child("ReplayPanel", true, false)
	_check(panel._prev.disabled and panel._chapters.item_count == 4, "chapter count")
	panel._next.pressed.emit()
	_check("跳过" in panel._title.text and "G6" in panel._body.text, "skipped order")
	panel._chapters.item_selected.emit(2)
	_check("物资 2" in panel._body.text, "production")
	panel._focus.item_selected.emit(1)
	_check(panel._next.disabled and "首都" in panel._body.text and "黄×2" in panel._body.text, "focus")
	panel._play.pressed.emit()
	_check(panel._cursor == 0 and not panel._timer.is_stopped(), "restart")
	panel._timer.timeout.emit()
	_check(panel._cursor == 1, "autoplay")
	dialog.hide()
	_check(panel._timer.is_stopped(), "hidden dialog must pause playback")
	dialog.show_report({"battle_highlights": [battle]}, false)
	panel = dialog.find_child("ReplayPanel", true, false)
	_check(panel._play.disabled and "R1" in panel._title.text, "legacy report")
	dialog.show_report({})
	_check(dialog.find_child("ReplayPanel", true, false) == null, "stale replay")
	for path in OS.get_cmdline_user_args():
		var report: Dictionary = JSON.parse_string(FileAccess.get_file_as_string(path))
		dialog.show_report(report, false)
		panel = dialog.find_child("ReplayPanel", true, false)
		for i in panel._events.size():
			panel._seek(i)
			_check(not panel._title.text.is_empty(), "missing event title")
		print("Rendered %d events" % panel._events.size())
	dialog.queue_free()
	await process_frame
	print("Report replay failures: ", failures)
	quit(1 if failures else 0)
