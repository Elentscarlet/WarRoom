extends RefCounted
class_name UserPrefs

const PREFS_PATH := "user://user_prefs.cfg"
const SECTION_PLAYER := "player"
const SECTION_SERVER := "server"
const SECTION_AI := "ai"
const DEFAULT_PLAYER_NAME := ""


static func _load_cfg() -> ConfigFile:
	var cfg := ConfigFile.new()
	if FileAccess.file_exists(PREFS_PATH):
		cfg.load(PREFS_PATH)
	return cfg


static func _save_cfg(cfg: ConfigFile) -> void:
	cfg.save(PREFS_PATH)


static func is_remember_player_name() -> bool:
	var cfg := _load_cfg()
	return bool(cfg.get_value(SECTION_PLAYER, "remember_name", true))


static func get_player_name(fallback: String = DEFAULT_PLAYER_NAME) -> String:
	var cfg := _load_cfg()
	if not bool(cfg.get_value(SECTION_PLAYER, "remember_name", true)):
		return fallback
	var saved: String = str(cfg.get_value(SECTION_PLAYER, "name", "")).strip_edges()
	return saved if not saved.is_empty() else fallback


static func set_player_name(player_name: String, remember: bool = true) -> void:
	var cfg := _load_cfg()
	cfg.set_value(SECTION_PLAYER, "remember_name", remember)
	var clean: String = player_name.strip_edges()
	if remember and not clean.is_empty():
		cfg.set_value(SECTION_PLAYER, "name", clean)
	elif cfg.has_section_key(SECTION_PLAYER, "name"):
		cfg.erase_section_key(SECTION_PLAYER, "name")
	_save_cfg(cfg)


static func get_multi_server() -> Dictionary:
	var cfg := _load_cfg()
	var host: String = str(cfg.get_value(SECTION_SERVER, "multi_host", "127.0.0.1")).strip_edges()
	var port: String = str(cfg.get_value(SECTION_SERVER, "multi_port", "8765")).strip_edges()
	return {
		"host": host if not host.is_empty() else "127.0.0.1",
		"port": port if not port.is_empty() else "8765",
	}


static func set_multi_server(host: String, port: String) -> void:
	var cfg := _load_cfg()
	var clean_host: String = host.strip_edges()
	var clean_port: String = port.strip_edges()
	cfg.set_value(SECTION_SERVER, "multi_host", clean_host if not clean_host.is_empty() else "127.0.0.1")
	cfg.set_value(SECTION_SERVER, "multi_port", clean_port if not clean_port.is_empty() else "8765")
	_save_cfg(cfg)


static func get_solo_server() -> Dictionary:
	var cfg := _load_cfg()
	var host: String = str(cfg.get_value(SECTION_SERVER, "solo_host", "")).strip_edges()
	var port: String = str(cfg.get_value(SECTION_SERVER, "solo_port", "8765")).strip_edges()
	return {
		"host": host,
		"port": port if not port.is_empty() else "8765",
	}


static func set_solo_server(host: String, port: String) -> void:
	var cfg := _load_cfg()
	cfg.set_value(SECTION_SERVER, "solo_host", host.strip_edges())
	var clean_port: String = port.strip_edges()
	cfg.set_value(SECTION_SERVER, "solo_port", clean_port if not clean_port.is_empty() else "8765")
	_save_cfg(cfg)


static func get_hall_server() -> Dictionary:
	var cfg := _load_cfg()
	var host: String = str(cfg.get_value(SECTION_SERVER, "hall_host", "")).strip_edges()
	var port: String = str(cfg.get_value(SECTION_SERVER, "hall_port", "")).strip_edges()
	if host.is_empty():
		var solo_h: String = str(cfg.get_value(SECTION_SERVER, "solo_host", "")).strip_edges()
		if not solo_h.is_empty():
			host = solo_h
			if port.is_empty():
				port = str(cfg.get_value(SECTION_SERVER, "solo_port", "8765")).strip_edges()
		else:
			host = str(cfg.get_value(SECTION_SERVER, "multi_host", "127.0.0.1")).strip_edges()
			if port.is_empty():
				port = str(cfg.get_value(SECTION_SERVER, "multi_port", "8765")).strip_edges()
	return {
		"host": host if not host.is_empty() else "127.0.0.1",
		"port": port if not port.is_empty() else "8765",
	}


static func set_hall_server(host: String, port: String) -> void:
	var cfg := _load_cfg()
	var clean_host: String = host.strip_edges()
	var clean_port: String = port.strip_edges()
	cfg.set_value(SECTION_SERVER, "hall_host", clean_host if not clean_host.is_empty() else "127.0.0.1")
	cfg.set_value(SECTION_SERVER, "hall_port", clean_port if not clean_port.is_empty() else "8765")
	_save_cfg(cfg)


static func is_remember_ai_key() -> bool:
	var cfg := _load_cfg()
	return bool(cfg.get_value(SECTION_AI, "remember_key", true))


static func get_ai_key() -> String:
	var cfg := _load_cfg()
	if not bool(cfg.get_value(SECTION_AI, "remember_key", true)):
		return ""
	return str(cfg.get_value(SECTION_AI, "key", "")).strip_edges()


static func set_ai_key(ai_key: String, remember: bool = true) -> void:
	var cfg := _load_cfg()
	cfg.set_value(SECTION_AI, "remember_key", remember)
	var clean: String = ai_key.strip_edges()
	if remember and not clean.is_empty():
		cfg.set_value(SECTION_AI, "key", clean)
	elif cfg.has_section_key(SECTION_AI, "key"):
		cfg.erase_section_key(SECTION_AI, "key")
	_save_cfg(cfg)
