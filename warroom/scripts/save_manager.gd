extends RefCounted
class_name SaveManager

const SAVE_DIR := "user://saves"

const SCENARIO_LABELS := {
	"eastern_front": "东线战场",
	"war_in_europe": "欧洲战场",
	"war_in_the_pacific": "太平洋战场",
	"global_war": "全球战争",
}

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


static func ensure_save_dir() -> String:
	var abs_dir: String = ProjectSettings.globalize_path(SAVE_DIR)
	if not DirAccess.dir_exists_absolute(abs_dir):
		DirAccess.make_dir_recursive_absolute(abs_dir)
	return abs_dir


static func default_save_name(scenario_id: String, round_number: int, phase: String) -> String:
	var sc_zh: String = str(SCENARIO_LABELS.get(scenario_id, scenario_id))
	var ph_zh: String = str(PHASE_LABELS.get(phase, phase))
	return "%s 第%d轮·%s" % [sc_zh, round_number, ph_zh]


static func _sanitize_filename(raw: String) -> String:
	var out: String = ""
	for i in range(raw.length()):
		var ch: String = raw.substr(i, 1)
		if ch in ["\\", "/", ":", "*", "?", "\"", "<", ">", "|", "\n", "\r", "\t"]:
			out += "_"
		else:
			out += ch
	out = out.strip_edges()
	if out.length() > 48:
		out = out.substr(0, 48)
	return out


static func save_to_file(save_data: Dictionary, custom_name: String = "") -> Dictionary:
	var abs_dir: String = ensure_save_dir()
	var sc_id: String = str(save_data.get("scenario_id", "eastern_front"))
	var round_num: int = int(save_data.get("round_number", 1))
	var phase: String = str(save_data.get("phase", ""))
	var display_name: String = custom_name.strip_edges()
	if display_name.is_empty():
		display_name = str(save_data.get("name", "")).strip_edges()
	if display_name.is_empty():
		display_name = default_save_name(sc_id, round_num, phase)

	var payload: Dictionary = save_data.duplicate(true)
	payload["name"] = display_name

	var dt: Dictionary = Time.get_datetime_dict_from_system()
	var stamp: String = "%04d%02d%02d_%02d%02d%02d" % [
		int(dt.get("year", 2026)),
		int(dt.get("month", 1)),
		int(dt.get("day", 1)),
		int(dt.get("hour", 0)),
		int(dt.get("minute", 0)),
		int(dt.get("second", 0)),
	]
	var safe_label: String = _sanitize_filename(display_name)
	var suffix := Crypto.new().generate_random_bytes(8).hex_encode()
	var filename := "%s_%s_%s.json" % [stamp, safe_label, suffix]
	var full_path: String = abs_dir.path_join(filename)
	var temp_path := full_path + ".tmp"
	var f := FileAccess.open(temp_path, FileAccess.WRITE)
	if f == null:
		return {
			"ok": false,
			"error": "无法写入存档文件：%s" % full_path,
		}
	var bytes := JSON.stringify(payload, "\t", false).to_utf8_buffer()
	var written := f.store_buffer(bytes)
	f.flush()
	var complete := written and f.get_error() == OK and f.get_length() == bytes.size()
	f.close()
	if not complete or DirAccess.rename_absolute(temp_path, full_path) != OK:
		DirAccess.remove_absolute(temp_path)
		return {"ok": false, "error": "保存失败，请检查磁盘空间和目录权限。"}
	# Same-name saves are overwritten (quick-save / re-saving under one name).
	for old_entry: Dictionary in list_saves():
		if str(old_entry.get("name", "")) == display_name and str(old_entry.get("path", "")) != full_path:
			delete_save_file(str(old_entry.get("path", "")))
	return {
		"ok": true,
		"path": full_path,
		"filename": filename,
		"name": display_name,
	}


static func list_saves() -> Array[Dictionary]:
	var result: Array[Dictionary] = []
	var abs_dir: String = ensure_save_dir()
	var dir := DirAccess.open(abs_dir)
	if dir == null:
		return result
	dir.list_dir_begin()
	var fname: String = dir.get_next()
	while not fname.is_empty():
		if not dir.current_is_dir() and fname.to_lower().ends_with(".json"):
			var full_path: String = abs_dir.path_join(fname)
			var parsed: Dictionary = load_save_file(full_path)
			if not parsed.is_empty():
				var sc_id: String = str(parsed.get("scenario_id", "eastern_front"))
				var round_num: int = int(parsed.get("round_number", 1))
				var phase: String = str(parsed.get("phase", ""))
				var mode: String = str(parsed.get("mode", "solo"))
				var saved_at: String = str(parsed.get("saved_at", ""))
				var display_name: String = str(parsed.get("name", "")).strip_edges()
				if display_name.is_empty():
					display_name = default_save_name(sc_id, round_num, phase)
				var all_countries: Array = []
				var human_countries: Array = []
				var st_v: Variant = parsed.get("state", {})
				if st_v is Dictionary:
					var cs_v: Variant = (st_v as Dictionary).get("countries", {})
					if cs_v is Dictionary:
						for cid_k in (cs_v as Dictionary).keys():
							all_countries.append(str(cid_k))
							var c_entry: Variant = (cs_v as Dictionary)[cid_k]
							if c_entry is Dictionary and not str((c_entry as Dictionary).get("player_id", "ai_")).begins_with("ai_"):
								human_countries.append(str(cid_k))
				result.append({
					"path": full_path,
					"filename": fname,
					"name": display_name,
					"countries": all_countries,
					"human_countries": human_countries,
					"scenario_id": sc_id,
					"scenario_label": str(SCENARIO_LABELS.get(sc_id, sc_id)),
					"round_number": round_num,
					"phase": phase,
					"phase_label": str(PHASE_LABELS.get(phase, phase)),
					"mode": mode,
					"saved_at": saved_at,
					"modified_time": FileAccess.get_modified_time(full_path),
				})
		fname = dir.get_next()
	dir.list_dir_end()
	result.sort_custom(func(a: Dictionary, b: Dictionary) -> bool:
		var ta: int = int(a.get("modified_time", 0))
		var tb: int = int(b.get("modified_time", 0))
		if ta != tb:
			return ta > tb
		return str(a.get("filename", "")) > str(b.get("filename", ""))
	)
	return result


static func load_save_file(path: String) -> Dictionary:
	if path.is_empty() or not FileAccess.file_exists(path):
		return {}
	var text: String = FileAccess.get_file_as_string(path)
	if text.is_empty():
		return {}
	var parsed: Variant = JSON.parse_string(text)
	if not (parsed is Dictionary):
		return {}
	var d: Dictionary = parsed as Dictionary
	if int(d.get("format_version", 0)) != 1 or not (d.get("state") is Dictionary):
		return {}
	return d


static func delete_save_file(path: String) -> bool:
	if path.is_empty() or not FileAccess.file_exists(path):
		return false
	return DirAccess.remove_absolute(path) == OK


static func rename_save(path: String, new_name: String) -> bool:
	var clean: String = new_name.strip_edges()
	if clean.is_empty():
		return false
	var data: Dictionary = load_save_file(path)
	if data.is_empty():
		return false
	data["name"] = clean
	var temp_path: String = path + ".tmp"
	var f := FileAccess.open(temp_path, FileAccess.WRITE)
	if f == null:
		return false
	var bytes: PackedByteArray = JSON.stringify(data, "\t", false).to_utf8_buffer()
	f.store_buffer(bytes)
	f.flush()
	f.close()
	if DirAccess.rename_absolute(temp_path, path) != OK:
		DirAccess.remove_absolute(temp_path)
		return false
	return true


## Keeps only the newest `keep` auto-saves (named "[自动] ...").
static func prune_autosaves(keep: int) -> void:
	var seen := 0
	for entry: Dictionary in list_saves():
		if not str(entry.get("name", "")).begins_with("[自动]"):
			continue
		seen += 1
		if seen > keep:
			delete_save_file(str(entry.get("path", "")))
