extends RefCounted

## Pure combat calculation helpers for War Room Land & Ocean battles.

const DICE_FACES := [
	"yellow", "yellow", "yellow", "yellow",
	"blue", "blue", "blue",
	"green", "green",
	"red",
	"white",
	"black",
]

const COLOR_LABELS := {
	"yellow": "黄",
	"blue": "蓝",
	"green": "绿",
	"red": "红",
	"white": "白",
	"black": "黑",
}

const COLOR_HEX := {
	"yellow": Color("fcc419"),
	"blue": Color("4dabf7"),
	"green": Color("51cf66"),
	"red": Color("ff6b6b"),
	"white": Color("f8f9fa"),
	"black": Color("343a40"),
}

const MAX_DICE_PER_STAGE := 30
const MAX_CASUALTY_BATCH := 10

const LAND_ADV_TROOPS := ["arm", "art", "inf"]
const SEA_ADV_TROOPS := ["BB", "CV", "CR", "SS"]


static func roll_d12_batch(count: int) -> Dictionary:
	var counts := {"yellow": 0, "blue": 0, "green": 0, "red": 0, "white": 0, "black": 0}
	for _i in range(maxi(0, count)):
		var face: String = DICE_FACES[randi() % DICE_FACES.size()]
		counts[face] += 1
	return counts


static func compute_force_advantage(tokens_by_side: Dictionary, is_sea: bool) -> String:
	var adv_troops: Array = SEA_ADV_TROOPS if is_sea else LAND_ADV_TROOPS
	var counts := {"axis": 0, "allies": 0}
	for side in ["axis", "allies"]:
		var seen := {}
		for tok in tokens_by_side.get(side, []):
			if int(tok.get("hp", 0)) <= 0:
				continue
			var tr := str(tok.get("troop", ""))
			if adv_troops.has(tr):
				seen[tr] = true
		counts[side] = seen.size()
	if counts["axis"] > counts["allies"]:
		return "axis"
	if counts["allies"] > counts["axis"]:
		return "allies"
	return ""


static func compute_stage_power(
	tokens: Array, stage: String, slot_stats: Dictionary
) -> int:
	var total := 0
	for tok in tokens:
		if int(tok.get("hp", 0)) <= 0 or bool(tok.get("escaped", false)):
			continue
		var key := "%s:%s" % [str(tok.get("troop", "")), str(tok.get("stance", ""))]
		var st: Dictionary = slot_stats.get(key, {})
		match stage:
			"air":
				total += int(st.get("air", 0))
			"bombing":
				if str(st.get("surface_label", "")) == "轰炸":
					total += int(st.get("surface", 0))
			"surface":
				if str(st.get("surface_label", "")) != "轰炸":
					total += int(st.get("surface", 0))
	return mini(MAX_DICE_PER_STAGE, total)


static func has_escortable_capital(side_tokens: Array, color: String) -> bool:
	var target_troop := ""
	if color == "green":
		target_troop = "CV"
	elif color == "red":
		target_troop = "BB"
	else:
		return false
	for tok in side_tokens:
		if int(tok.get("hp", 0)) > 0 and not bool(tok.get("escaped", false)) and str(tok.get("troop", "")) == target_troop:
			return true
	return false


static func can_hit_token(color: String, tok: Dictionary, stage: String, allow_escort: bool = false) -> bool:
	var hp := int(tok.get("hp", 0))
	if hp <= 0 or bool(tok.get("escaped", false)):
		return false
	var troop := str(tok.get("troop", ""))
	if stage == "air" and not (troop in ["bmr", "ftr"]):
		return false
	if stage != "air" and troop in ["bmr", "ftr"]:
		return false
	if allow_escort and stage == "surface" and troop == "CR" and str(tok.get("stance", "")) == "护航" and color in ["green", "red"]:
		return true
	match color:
		"yellow":
			return troop in ["inf", "SS"]
		"blue":
			return troop in ["art", "CR"]
		"green":
			return troop in ["arm", "CV", "ftr"]
		"red":
			return troop in ["bmr", "BB"]
		"white":
			return hp == 1 and troop != "SS" and not (troop == "inf" and str(tok.get("stance", "")) == "进攻")
		"black":
			return true
	return false


static func flee_damaged_submarines(side_tokens: Array) -> int:
	var fled := 0
	for tok in side_tokens:
		if str(tok.get("troop", "")) == "SS" and int(tok.get("hp", 0)) == 1 and not bool(tok.get("escaped", false)):
			tok["escaped"] = true
			fled += 1
	return fled


static func filter_allocatable_hits(
	raw_hits: Dictionary, defender_tokens: Array, stage: String, miss_black_white: bool
) -> Dictionary:
	if stage == "bombing":
		return {"effective": {}, "missed": {}}
	var effective := {}
	var missed := {}
	for c in ["yellow", "blue", "green", "red", "black", "white"]:
		var cnt := int(raw_hits.get(c, 0))
		if cnt <= 0:
			continue
		if miss_black_white and c in ["white", "black"]:
			missed[c] = cnt
			continue
		var allow_escort := (stage == "surface" and has_escortable_capital(defender_tokens, c))
		var has_target := false
		if c == "white":
			for tok in defender_tokens:
				var hp := int(tok.get("hp", 0))
				var tr := str(tok.get("troop", ""))
				var st := str(tok.get("stance", ""))
				if hp <= 0 or bool(tok.get("escaped", false)):
					continue
				if stage == "air" and not (tr in ["bmr", "ftr"]):
					continue
				if stage != "air" and (tr in ["bmr", "ftr"]):
					continue
				if tr != "SS" and not (tr == "inf" and st == "进攻"):
					has_target = true
					break
		else:
			for tok in defender_tokens:
				if can_hit_token(c, tok, stage, allow_escort):
					has_target = true
					break
		if has_target:
			effective[c] = cnt
		else:
			missed[c] = cnt
	return {"effective": effective, "missed": missed}


static func pick_lowest_hp_token_index(slot_tokens: Array, color: String, stage: String, allow_escort: bool = false) -> int:
	# Prioritize already-damaged units (lowest positive hp first) before full-hp units.
	var best_idx := -1
	var best_hp := 999
	for idx in range(slot_tokens.size()):
		var tok: Dictionary = slot_tokens[idx]
		var hp := int(tok.get("hp", 0))
		if hp <= 0 or bool(tok.get("escaped", false)):
			continue
		if not can_hit_token(color, tok, stage, allow_escort):
			continue
		if hp < best_hp:
			best_hp = hp
			best_idx = idx
	return best_idx


static func compute_bombing_resource_losses(
	raw_hits: Dictionary, tile_prod: Dictionary, target_stockpile: Dictionary
) -> Dictionary:
	var oil_loss := mini(int(raw_hits.get("red", 0)), mini(int(tile_prod.get("oil", 0)), int(target_stockpile.get("oil", 0))))
	var iron_loss := mini(int(raw_hits.get("blue", 0)), mini(int(tile_prod.get("iron", 0)), int(target_stockpile.get("iron", 0))))
	var osr_loss := mini(int(raw_hits.get("yellow", 0)), mini(int(tile_prod.get("osr", 0)), int(target_stockpile.get("osr", 0))))
	return {
		"oil": maxi(0, oil_loss),
		"iron": maxi(0, iron_loss),
		"osr": maxi(0, osr_loss),
	}


static func pick_repairable_token_index(slot_tokens: Array, country_id: String) -> int:
	for idx in range(slot_tokens.size()):
		var tok: Dictionary = slot_tokens[idx]
		if str(tok.get("country_id", "")) != country_id:
			continue
		var hp := int(tok.get("hp", 0))
		var max_hp := int(tok.get("max_hp", 0))
		if hp == 1 and hp < max_hp:
			return idx
	return -1


static func auto_allocate_unambiguous_hits(
	raw_hits: Dictionary, side_tokens: Array, stage: String
) -> Dictionary:
	var hits := raw_hits.duplicate(true)
	if stage == "bombing":
		return {"remaining": {}, "auto_applied": 0}
	var auto_applied := 0
	var changed := true
	while changed:
		changed = false
		for c in ["yellow", "blue", "green", "red", "black", "white"]:
			while int(hits.get(c, 0)) > 0:
				var allow_escort := (stage == "surface" and has_escortable_capital(side_tokens, c))
				var slot_map := {}
				for tok in side_tokens:
					if can_hit_token(c, tok, stage, allow_escort):
						var key := "%s:%s" % [str(tok.get("troop", "")), str(tok.get("stance", ""))]
						if not slot_map.has(key):
							slot_map[key] = []
						slot_map[key].append(tok)
				if slot_map.is_empty():
					var has_earlier := false
					if c == "white":
						for pc in ["yellow", "blue", "green", "red", "black"]:
							if int(hits.get(pc, 0)) > 0:
								has_earlier = true
								break
					if has_earlier:
						break
					hits.erase(c)
					changed = true
					break
				if slot_map.size() == 1:
					var only_key: String = slot_map.keys()[0]
					var slot_toks: Array = slot_map[only_key]
					var idx := pick_lowest_hp_token_index(slot_toks, c, stage, allow_escort)
					if idx < 0:
						hits.erase(c)
						changed = true
						break
					slot_toks[idx]["hp"] = maxi(0, int(slot_toks[idx]["hp"]) - 1)
					hits[c] = int(hits[c]) - 1
					if int(hits[c]) <= 0:
						hits.erase(c)
					auto_applied += 1
					changed = true
				else:
					break
	return {"remaining": hits, "auto_applied": auto_applied}
