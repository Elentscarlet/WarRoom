extends RefCounted

## Renderer for WWII strategic unit counters following the dual-layer spec:
## - Formation Counter (部队兵牌): 35% header (emblem + echelon + ID) + 65% matrix of individual troop icons.
## - Stacked Unit Chips (堆叠兵牌): diagonal stepped stack of text-free, centered-symbol base unit chips.
## - Strict Land / Naval / Air visual isolation + colorblind-friendly luminance redundancy.

const FORMATION_CARD_SIZE := Vector2(74.8, 74.8)
const CHIP_SIZE := Vector2(38.0, 30.0)
const CHIP_STEP := Vector2(2.0, -5.0)
const CHIP_THICKNESS := 4.0
const SAFE_INSET_RATIO := 0.10

const TROOP_ORDER := {
	"army": ["arm", "art", "inf"],
	"navy": ["CV", "BB", "CR", "SS"],
	"air_force": ["bmr", "ftr"],
}

const COUNTRY_NAMES := {
	"GER": "德国",
	"SOV": "苏联",
	"UK": "英联邦",
	"USA": "美国",
	"ITA": "意大利",
	"JPN": "日本",
	"CHN": "中国",
}

const UNIT_TYPE_TITLES := {
	"army": "师",
	"air_force": "航空队",
	"navy": "舰队",
}

const TROOP_NAMES := {
	"inf": "步兵",
	"art": "炮兵",
	"arm": "坦克",
	"ftr": "战斗机",
	"bmr": "轰炸机",
	"BB": "战列舰",
	"CV": "航母",
	"CR": "巡洋舰",
	"SS": "潜艇",
}

const MAX_COMMAND_UNITS := 8

const SILHOUETTE_TEXTURES := {
	"inf": preload("res://assets/silhouettes/inf.png"),
	"art": preload("res://assets/silhouettes/art.png"),
	"arm": preload("res://assets/silhouettes/arm.png"),
	"ftr": preload("res://assets/silhouettes/ftr.png"),
	"bmr": preload("res://assets/silhouettes/bmr.png"),
	"BB": preload("res://assets/silhouettes/bb.png"),
	"CV": preload("res://assets/silhouettes/cv.png"),
	"CR": preload("res://assets/silhouettes/cr.png"),
	"SS": preload("res://assets/silhouettes/ss.png"),
}

const TROOP_COLORS := {
	"inf": Color("f1c615"),
	"SS": Color("f1c615"),
	"art": Color("4c74ed"),
	"CR": Color("4c74ed"),
	"arm": Color("3fa750"),
	"CV": Color("3fa750"),
	"ftr": Color("3fa750"),
	"BB": Color("d72c32"),
	"bmr": Color("d72c32"),
}

static var use_silhouette_mode: bool = true

# Axis: dark matte backgrounds + pure white ink (#ffffff).
# Allies: light matte backgrounds + pure dark ink (#111418).
const FACTION_STYLES := {
	"GER": {
		"body": Color("434b42"),
		"header": Color("2a3126"),
		"ink": Color("ffffff"),
		"water": Color("182d42"),
		"water_wave": Color("233f5b"),
		"speed": Color(1.0, 1.0, 1.0, 0.20),
		"edge": Color("1c221b"),
	},
	"ITA": {
		"body": Color("3c472f"),
		"header": Color("262e1d"),
		"ink": Color("ffffff"),
		"water": Color("182d42"),
		"water_wave": Color("233f5b"),
		"speed": Color(1.0, 1.0, 1.0, 0.20),
		"edge": Color("1a2114"),
	},
	"JPN": {
		"body": Color("5a2e26"),
		"header": Color("3e1d17"),
		"ink": Color("ffffff"),
		"water": Color("182d42"),
		"water_wave": Color("233f5b"),
		"speed": Color(1.0, 1.0, 1.0, 0.20),
		"edge": Color("2a130f"),
	},
	"SOV": {
		"body": Color("d89a8c"),
		"header": Color("c27b6b"),
		"ink": Color("111418"),
		"water": Color("86a8be"),
		"water_wave": Color("9cbcd0"),
		"speed": Color(1.0, 1.0, 1.0, 0.36),
		"edge": Color("8e574a"),
	},
	"UK": {
		"body": Color("dfd0aa"),
		"header": Color("c8b586"),
		"ink": Color("111418"),
		"water": Color("86a8be"),
		"water_wave": Color("9cbcd0"),
		"speed": Color(1.0, 1.0, 1.0, 0.36),
		"edge": Color("92825d"),
	},
	"USA": {
		"body": Color("9fc2e6"),
		"header": Color("7ca6d4"),
		"ink": Color("111418"),
		"water": Color("86a8be"),
		"water_wave": Color("9cbcd0"),
		"speed": Color(1.0, 1.0, 1.0, 0.36),
		"edge": Color("4f749c"),
	},
	"CHN": {
		"body": Color("e2ca8c"),
		"header": Color("cab06b"),
		"ink": Color("111418"),
		"water": Color("86a8be"),
		"water_wave": Color("9cbcd0"),
		"speed": Color(1.0, 1.0, 1.0, 0.36),
		"edge": Color("968049"),
	},
}

const DEFAULT_STYLE := {
	"body": Color("465058"),
	"header": Color("2c343a"),
	"ink": Color("ffffff"),
	"water": Color("182d42"),
	"water_wave": Color("233f5b"),
	"speed": Color(1.0, 1.0, 1.0, 0.22),
	"edge": Color("1c2226"),
}

# Naval side-view silhouettes on a normalized [0..1, 0..1] grid, bow facing RIGHT.
const NAVAL_SILHOUETTES := {
	"SS": [
		Vector2(0.06, 0.56), Vector2(0.18, 0.45), Vector2(0.40, 0.44),
		Vector2(0.42, 0.24), Vector2(0.47, 0.24), Vector2(0.47, 0.10),
		Vector2(0.51, 0.10), Vector2(0.51, 0.24), Vector2(0.57, 0.26),
		Vector2(0.59, 0.44), Vector2(0.84, 0.46), Vector2(0.95, 0.56),
		Vector2(0.92, 0.68), Vector2(0.76, 0.74), Vector2(0.20, 0.74),
		Vector2(0.06, 0.65),
	],
	"CR": [
		Vector2(0.03, 0.58), Vector2(0.12, 0.58), Vector2(0.14, 0.50),
		Vector2(0.22, 0.50), Vector2(0.24, 0.56), Vector2(0.32, 0.56),
		Vector2(0.35, 0.34), Vector2(0.40, 0.34), Vector2(0.42, 0.50),
		Vector2(0.47, 0.50), Vector2(0.50, 0.30), Vector2(0.55, 0.30),
		Vector2(0.57, 0.48), Vector2(0.61, 0.48), Vector2(0.63, 0.22),
		Vector2(0.68, 0.22), Vector2(0.72, 0.46), Vector2(0.79, 0.46),
		Vector2(0.82, 0.54), Vector2(0.97, 0.52), Vector2(0.91, 0.74),
		Vector2(0.08, 0.74),
	],
	"CV": [
		Vector2(0.03, 0.44), Vector2(0.48, 0.44), Vector2(0.50, 0.28),
		Vector2(0.54, 0.28), Vector2(0.55, 0.16), Vector2(0.58, 0.16),
		Vector2(0.59, 0.28), Vector2(0.64, 0.30), Vector2(0.66, 0.44),
		Vector2(0.97, 0.44), Vector2(0.97, 0.53), Vector2(0.89, 0.55),
		Vector2(0.85, 0.74), Vector2(0.11, 0.74), Vector2(0.07, 0.54),
		Vector2(0.03, 0.52),
	],
	"BB": [
		Vector2(0.03, 0.56), Vector2(0.12, 0.56), Vector2(0.14, 0.45),
		Vector2(0.24, 0.45), Vector2(0.26, 0.54), Vector2(0.33, 0.54),
		Vector2(0.37, 0.26), Vector2(0.43, 0.26), Vector2(0.46, 0.42),
		Vector2(0.51, 0.42), Vector2(0.54, 0.14), Vector2(0.61, 0.14),
		Vector2(0.64, 0.38), Vector2(0.71, 0.38), Vector2(0.73, 0.46),
		Vector2(0.80, 0.46), Vector2(0.82, 0.54), Vector2(0.97, 0.50),
		Vector2(0.91, 0.74), Vector2(0.08, 0.74),
	],
}

# Aircraft overhead silhouettes on [-1..1, -1..1] with nose at (0, -1).
# Rotated +45 deg clockwise when drawn so the nose points top-right.
const AIR_SILHOUETTES := {
	"ftr": [
		Vector2(0.00, -0.96), Vector2(0.11, -0.78), Vector2(0.14, -0.34),
		Vector2(0.94, -0.14), Vector2(0.96, 0.04), Vector2(0.86, 0.12),
		Vector2(0.14, 0.14), Vector2(0.10, 0.62), Vector2(0.42, 0.74),
		Vector2(0.40, 0.88), Vector2(0.08, 0.86), Vector2(0.00, 0.96),
		Vector2(-0.08, 0.86), Vector2(-0.40, 0.88), Vector2(-0.42, 0.74),
		Vector2(-0.10, 0.62), Vector2(-0.14, 0.14), Vector2(-0.86, 0.12),
		Vector2(-0.96, 0.04), Vector2(-0.94, -0.14), Vector2(-0.14, -0.34),
		Vector2(-0.11, -0.78),
	],
	"bmr": [
		Vector2(0.00, -0.96), Vector2(0.13, -0.82), Vector2(0.15, -0.36),
		Vector2(0.28, -0.34), Vector2(0.30, -0.52), Vector2(0.40, -0.52),
		Vector2(0.42, -0.32), Vector2(0.56, -0.28), Vector2(0.58, -0.44),
		Vector2(0.67, -0.44), Vector2(0.69, -0.24), Vector2(0.98, -0.14),
		Vector2(0.98, 0.06), Vector2(0.88, 0.12), Vector2(0.15, 0.14),
		Vector2(0.12, 0.60), Vector2(0.48, 0.70), Vector2(0.48, 0.86),
		Vector2(0.10, 0.86), Vector2(0.00, 0.96), Vector2(-0.10, 0.86),
		Vector2(-0.48, 0.86), Vector2(-0.48, 0.70), Vector2(-0.12, 0.60),
		Vector2(-0.15, 0.14), Vector2(-0.88, 0.12), Vector2(-0.98, 0.06),
		Vector2(-0.98, -0.14), Vector2(-0.69, -0.24), Vector2(-0.67, -0.44),
		Vector2(-0.58, -0.44), Vector2(-0.56, -0.28), Vector2(-0.42, -0.32),
		Vector2(-0.40, -0.52), Vector2(-0.30, -0.52), Vector2(-0.28, -0.34),
		Vector2(-0.15, -0.36), Vector2(-0.13, -0.82),
	],
}


static func get_faction_style(country_id: String) -> Dictionary:
	return FACTION_STYLES.get(country_id, DEFAULT_STYLE)


static func get_formation_card_size() -> Vector2:
	return FORMATION_CARD_SIZE


static func expand_unit_slots(unit: Dictionary, include_losses: bool = true) -> Array[Dictionary]:
	var kind := str(unit.get("unit_type", "army"))
	var strength: Dictionary = unit.get("strength", {})
	var losses_raw: Variant = unit.get("losses", unit.get("casualties", {}))
	var losses: Dictionary = losses_raw if losses_raw is Dictionary else {}
	var order: Array = TROOP_ORDER.get(kind, [])

	var keys: Array[String] = []
	for troop in order:
		if strength.has(troop) or (include_losses and losses.has(troop)):
			keys.append(str(troop))
	for troop in strength:
		var t := str(troop)
		if not keys.has(t):
			keys.append(t)
	if include_losses:
		for troop in losses:
			var t := str(troop)
			if not keys.has(t):
				keys.append(t)

	var slots: Array[Dictionary] = []
	for troop in keys:
		var active_count := maxi(0, int(strength.get(troop, 0)))
		for _i in range(active_count):
			slots.append({"troop": troop, "lost": false})
	if include_losses:
		for troop in keys:
			var lost_count := maxi(0, int(losses.get(troop, 0)))
			for _i in range(lost_count):
				slots.append({"troop": troop, "lost": true})
	return slots


static func _stack_layer_rects(total_layers: int) -> Array[Rect2]:
	var raw_rects: Array[Rect2] = []
	var merged := Rect2()
	for idx in range(total_layers):
		var pos := (CHIP_STEP * float(idx)).round()
		var r := Rect2(pos, CHIP_SIZE)
		raw_rects.append(r)
		merged = r if idx == 0 else merged.merge(r)

	var shift := -merged.position
	var normalized: Array[Rect2] = []
	for r in raw_rects:
		normalized.append(Rect2(r.position + shift, r.size))
	return normalized


static func get_stack_footprint(unit: Dictionary) -> Vector2:
	var slots := expand_unit_slots(unit, false)
	var total_layers := maxi(1, slots.size()) + 1
	var rects := _stack_layer_rects(total_layers)
	var merged := rects[0]
	for idx in range(1, rects.size()):
		merged = merged.merge(rects[idx])
	return merged.size


static func format_formation_label(unit: Dictionary) -> String:
	var kind := str(unit.get("unit_type", "army"))
	var uid := str(unit.get("id", ""))
	match kind:
		"navy":
			return "TF-%s" % uid
		"air_force":
			return ("%s CV" if bool(unit.get("is_carrier_air", false)) else "%s AF") % uid
		_:
			return "XX %s" % uid


# ---------------------------------------------------------------------------
# Formation Counter (部队兵牌 — Far / Operational Zoom)
# ---------------------------------------------------------------------------

static func draw_formation_counter(
		canvas: CanvasItem, font: Font, bold_font: Font, unit: Dictionary, rect: Rect2
) -> void:
	var kind := str(unit.get("unit_type", "army"))
	var country_id := str(unit.get("country_id", ""))
	var style := get_faction_style(country_id)
	var ink: Color = style["ink"]

	# Subtle physical drop shadow under the counter.
	canvas.draw_rect(Rect2(rect.position + Vector2(2.5, 3.0), rect.size), Color(0.0, 0.0, 0.0, 0.38))

	# Full-bleed branch background (bleeds cleanly to counter edges).
	_draw_branch_background(canvas, rect, kind, style, 0.0)

	# Top 35% header band (bleeds horizontally; air force uses a banner bar inside the dashed frame).
	var header_height := roundf(rect.size.y * 0.35)
	var header_rect := Rect2(rect.position, Vector2(rect.size.x, header_height))
	var inset_x := roundf(rect.size.x * SAFE_INSET_RATIO)
	var inset_y := roundf(rect.size.y * SAFE_INSET_RATIO)
	var safe_rect := Rect2(
		rect.position + Vector2(inset_x, inset_y),
		rect.size - Vector2(inset_x * 2.0, inset_y * 2.0)
	)

	if kind == "air_force":
		var is_carrier := bool(unit.get("is_carrier_air", false))
		var banner_top := rect.position.y + roundf(rect.size.y * 0.11)
		var banner_h := roundf(rect.size.y * 0.25)
		var banner_rect := Rect2(rect.position.x, banner_top, rect.size.x, banner_h)
		canvas.draw_rect(banner_rect, style["water"] if is_carrier else style["header"])
		var stripe := Color("38bdf8e6") if is_carrier else Color(ink, 0.45)
		var stripe_w := 1.8 if is_carrier else 1.0
		canvas.draw_line(
			Vector2(rect.position.x, banner_top - 2.0),
			Vector2(rect.end.x, banner_top - 2.0), stripe, stripe_w
		)
		canvas.draw_line(
			Vector2(rect.position.x, banner_top + banner_h + 2.0),
			Vector2(rect.end.x, banner_top + banner_h + 2.0), stripe, stripe_w
		)
		if is_carrier:
			var deck_h := roundf(rect.size.y * 0.14)
			canvas.draw_rect(Rect2(rect.position.x, rect.end.y - deck_h, rect.size.x, deck_h), Color(style["water"], 0.85))
		header_rect = banner_rect
	else:
		canvas.draw_rect(header_rect, style["header"])

	# Branch border (strictly inside 10% safe area).
	_draw_branch_border(canvas, safe_rect, kind, ink, 1.6, 0.0, header_height - inset_y)

	# Crisp outer cut edge (amber highlight for pending production units).
	var is_pending := bool(unit.get("is_pending_production", false))
	canvas.draw_rect(rect, Color("ffd43b") if is_pending else Color(style["edge"], 0.85), false, 2.0 if is_pending else 1.0)

	# Header contents: emblem + echelon + bold formation ID (within horizontal safe area).
	var header_safe := Rect2(
		Vector2(safe_rect.position.x, header_rect.position.y),
		Vector2(safe_rect.size.x, header_rect.size.y)
	)
	_draw_formation_header(canvas, font, bold_font, unit, header_safe, ink)

	# Bottom 65% matrix of individual troop micro-icons.
	var matrix_top := rect.position.y + header_height + 2.0
	var matrix_bottom := safe_rect.end.y - (3.0 if kind == "navy" else 2.0)
	var matrix_rect := Rect2(
		Vector2(safe_rect.position.x + 2.0, matrix_top),
		Vector2(safe_rect.size.x - 4.0, maxf(12.0, matrix_bottom - matrix_top))
	)
	_draw_formation_matrix(canvas, font, unit, matrix_rect, ink)


static func _draw_formation_header(
		canvas: CanvasItem, font: Font, bold_font: Font, unit: Dictionary, rect: Rect2, ink: Color
) -> void:
	var kind := str(unit.get("unit_type", "army"))
	var uid := str(unit.get("id", ""))
	var is_pending := bool(unit.get("is_pending_production", false))
	var center := rect.get_center()

	if is_pending:
		_draw_centered_text(canvas, bold_font, "待部署", center, 11, Color("ffd43b"))
		return

	match kind:
		"army":
			# Top line: "XX" echelon; bottom line: bold formation ID (matching army.jpeg).
			_draw_centered_text(canvas, bold_font, "XX", Vector2(center.x, rect.position.y + rect.size.y * 0.30), 8, ink)
			_draw_centered_text(canvas, bold_font, uid, Vector2(center.x, rect.position.y + rect.size.y * 0.72), 15, ink)
		"navy":
			# Left: anchor icon; center-right: bold "TF-<id>"; top-right: small "TF" (matching navy.jpeg).
			var anchor_rect := Rect2(rect.position.x + 1.0, center.y - 7.0, 13.0, 14.0)
			_draw_anchor_emblem(canvas, anchor_rect, ink)
			var text_center := Vector2(center.x + 6.0, center.y + 1.0)
			_draw_centered_text(canvas, bold_font, "TF-%s" % uid, text_center, 14, ink)
			_draw_centered_text(canvas, font, "TF", Vector2(rect.end.x - 7.0, rect.position.y + 6.0), 7, Color(ink, 0.85))
		"air_force":
			# Left: wings emblem; center-right: bold "<id> AF" or "<id> CV" for carrier aircraft.
			var is_carrier := bool(unit.get("is_carrier_air", false))
			var wing_col := Color("38bdf8") if is_carrier else ink
			var wing_rect := Rect2(rect.position.x + 1.0, center.y - 5.0, 15.0, 10.0)
			_draw_wings_emblem(canvas, wing_rect, wing_col)
			var label_text := ("%s CV" if is_carrier else "%s AF") % uid
			_draw_centered_text(canvas, bold_font, label_text, Vector2(center.x + 7.0, center.y), 13, Color.WHITE if is_carrier else ink)


static func _draw_formation_matrix(
		canvas: CanvasItem, font: Font, unit: Dictionary, rect: Rect2, ink: Color
) -> void:
	var kind := str(unit.get("unit_type", "army"))
	var slots := expand_unit_slots(unit, true)
	if slots.is_empty():
		return

	var count := slots.size()
	var cols := 1
	if count == 2:
		cols = 2
	elif count <= 4:
		cols = 2
	elif count <= 6:
		cols = 3
	else:
		cols = 4
	var rows := maxi(1, ceili(float(count) / float(cols)))

	var gap_x := 3.0 if cols <= 3 else 2.0
	var gap_y := 3.0
	var cell_w := (rect.size.x - gap_x * float(cols - 1)) / float(cols)
	var cell_h := (rect.size.y - gap_y * float(rows - 1)) / float(rows)

	for index in range(count):
		@warning_ignore("integer_division")
		var row := index / cols
		var col := index % cols
		var row_items := mini(cols, count - row * cols)
		var row_width := float(row_items) * cell_w + float(row_items - 1) * gap_x
		var row_left := rect.position.x + (rect.size.x - row_width) * 0.5
		var cell := Rect2(
			row_left + float(col) * (cell_w + gap_x),
			rect.position.y + float(row) * (cell_h + gap_y),
			cell_w,
			cell_h
		)

		var slot: Dictionary = slots[index]
		var troop := str(slot["troop"])
		var lost := bool(slot["lost"])
		var slot_ink := Color(ink, 0.30) if lost else ink

		if kind == "navy":
			# Ship silhouette + class abbreviation underneath (matching navy.jpeg).
			var label_h := 8.0
			var icon_rect := Rect2(cell.position.x, cell.position.y, cell.size.x, maxf(8.0, cell.size.y - label_h))
			draw_troop_symbol(canvas, troop, icon_rect, slot_ink, 1.3)
			_draw_centered_text(
				canvas, font, troop.to_upper(),
				Vector2(cell.get_center().x, cell.end.y - 3.5), 8, slot_ink
			)
		else:
			draw_troop_symbol(canvas, troop, cell, slot_ink, 1.4)

		if lost:
			# Casualty feedback: 30% opacity + diagonal strikethrough line.
			var pad := 2.0
			canvas.draw_line(
				Vector2(cell.position.x + pad, cell.end.y - pad),
				Vector2(cell.end.x - pad, cell.position.y + pad),
				Color(ink, 0.85), 1.5, true
			)


# ---------------------------------------------------------------------------
# Stacked Unit Chips (堆叠兵牌 — Close / Tactical Zoom)
# ---------------------------------------------------------------------------

static func draw_stacked_unit_chips(
		canvas: CanvasItem, bold_font: Font, unit: Dictionary, origin: Vector2
) -> Rect2:
	var kind := str(unit.get("unit_type", "army"))
	var country_id := str(unit.get("country_id", ""))
	var style := get_faction_style(country_id)

	var slots := expand_unit_slots(unit, false)
	if slots.is_empty():
		slots.append({"troop": _default_troop_for_kind(kind), "lost": false})

	# Draw bottom-to-top: height-scaled ground shadow, unit chips, then formation command cap.
	var chip_count := slots.size()
	var rects := _stack_layer_rects(chip_count + 1)

	var base_origin := origin.round()

	var bounds := Rect2()
	for idx in range(chip_count):
		var slot: Dictionary = slots[chip_count - 1 - idx]
		var chip_rect := Rect2(base_origin + rects[idx].position, rects[idx].size)
		_draw_single_unit_chip(canvas, str(slot["troop"]), kind, style, chip_rect)
		var extruded := Rect2(chip_rect.position, chip_rect.size + Vector2(0.0, CHIP_THICKNESS))
		bounds = extruded if idx == 0 else bounds.merge(extruded)

	var cap_local: Rect2 = rects[chip_count]
	var cap_rect := Rect2(base_origin + cap_local.position, cap_local.size)
	_draw_stack_command_cap(canvas, bold_font, unit, kind, style, cap_rect)
	return bounds.merge(Rect2(cap_rect.position, cap_rect.size + Vector2(0.0, CHIP_THICKNESS)))


static func _draw_chip_extrusion(
		canvas: CanvasItem, rect: Rect2, radius: float, side_col: Color, bottom_edge_col: Color
) -> void:
	# Inter-layer ambient occlusion / contact shadow.
	_draw_rounded_rect_filled(
		canvas,
		Rect2(rect.position + Vector2(1.0, CHIP_THICKNESS + 1.0), rect.size),
		radius,
		Color(0.0, 0.0, 0.0, 0.28)
	)
	# 3D extruded vertical side wall + crisp dark bottom rim (exact integer offsets).
	_draw_rounded_rect_filled(
		canvas,
		Rect2(rect.position + Vector2(0.0, CHIP_THICKNESS), rect.size),
		radius,
		bottom_edge_col
	)
	_draw_rounded_rect_filled(
		canvas,
		Rect2(rect.position + Vector2(0.0, CHIP_THICKNESS - 1.0), rect.size),
		radius,
		side_col
	)
	_draw_rounded_rect_filled(
		canvas,
		Rect2(rect.position + Vector2(0.0, CHIP_THICKNESS - 2.0), rect.size),
		radius,
		side_col.lightened(0.08)
	)


static func _draw_chip_top_bevel(canvas: CanvasItem, rect: Rect2, radius: float) -> void:
	# Top-left specular highlight & bottom-right subtle shade for hard plastic/wood bevel feel.
	var r := minf(radius, minf(rect.size.x, rect.size.y) * 0.35)
	canvas.draw_line(
		Vector2(rect.position.x + r, rect.position.y + 1.0),
		Vector2(rect.end.x - r, rect.position.y + 1.0),
		Color(1.0, 1.0, 1.0, 0.38), 1.2, true
	)
	canvas.draw_line(
		Vector2(rect.position.x + 1.0, rect.position.y + r),
		Vector2(rect.position.x + 1.0, rect.end.y - r),
		Color(1.0, 1.0, 1.0, 0.24), 1.1, true
	)
	canvas.draw_line(
		Vector2(rect.position.x + r, rect.end.y - 0.8),
		Vector2(rect.end.x - r, rect.end.y - 0.8),
		Color(0.0, 0.0, 0.0, 0.26), 1.1, true
	)


static func _draw_stack_command_cap(
		canvas: CanvasItem, bold_font: Font, unit: Dictionary, kind: String,
		style: Dictionary, rect: Rect2
) -> void:
	var ink: Color = style["ink"]
	var radius := 4.0
	var uid := str(unit.get("id", ""))

	var hdr_col: Color = style["header"] as Color
	var edge_col: Color = style["edge"] as Color
	_draw_chip_extrusion(canvas, rect, radius, hdr_col.darkened(0.32), edge_col.darkened(0.28))

	# Command cap uses the deeper header tone while keeping branch background accents.
	var cap_style := style.duplicate()
	cap_style["body"] = style["header"]
	_draw_branch_background(canvas, rect, kind, cap_style, radius)

	# 10% safe area branch border.
	var inset := roundf(minf(rect.size.x, rect.size.y) * SAFE_INSET_RATIO)
	var safe_rect := Rect2(
		rect.position + Vector2(inset, inset),
		rect.size - Vector2(inset * 2.0, inset * 2.0)
	)
	_draw_branch_border(canvas, safe_rect, kind, ink, 1.5, 2.0 if kind == "army" else 0.0, 0.0)
	_draw_chip_top_bevel(canvas, rect, radius)
	_draw_rounded_rect_stroke(canvas, rect, radius, Color(edge_col, 0.90), 1.0)

	# Branch emblem / echelon on upper half + bold formation ID on lower half.
	var center_x := safe_rect.get_center().x
	if bool(unit.get("is_pending_production", false)):
		_draw_centered_text(canvas, bold_font, "待部署", Vector2(center_x, safe_rect.get_center().y), 9, Color("ffd43b"))
		canvas.draw_rect(rect, Color("ffd43b"), false, 1.8)
		return
	match kind:
		"army":
			_draw_centered_text(canvas, bold_font, "XX", Vector2(center_x, safe_rect.position.y + safe_rect.size.y * 0.30), 7, ink)
			_draw_centered_text(canvas, bold_font, uid, Vector2(center_x, safe_rect.position.y + safe_rect.size.y * 0.72), 11, ink)
		"navy":
			var anchor_rect := Rect2(center_x - 5.0, safe_rect.position.y + 0.5, 10.0, 9.0)
			_draw_anchor_emblem(canvas, anchor_rect, ink)
			_draw_centered_text(canvas, bold_font, "TF-%s" % uid, Vector2(center_x, safe_rect.position.y + safe_rect.size.y * 0.62), 9, ink)
		"air_force":
			var is_carrier := bool(unit.get("is_carrier_air", false))
			var wing_rect := Rect2(center_x - 8.0, safe_rect.position.y + 1.5, 16.0, 8.0)
			_draw_wings_emblem(canvas, wing_rect, Color("38bdf8") if is_carrier else ink)
			var cap_label := ("%s CV" if is_carrier else "%s AF") % uid
			_draw_centered_text(canvas, bold_font, cap_label, Vector2(center_x, safe_rect.position.y + safe_rect.size.y * 0.70), 9, ink)
			if is_carrier:
				canvas.draw_rect(Rect2(rect.position.x + 2.0, rect.end.y - 3.5, rect.size.x - 4.0, 2.2), Color("38bdf8"))


static func _draw_single_unit_chip(
		canvas: CanvasItem, troop: String, kind: String, style: Dictionary, rect: Rect2
) -> void:
	var radius := 4.0
	if use_silhouette_mode and TROOP_COLORS.has(troop):
		var chip_col: Color = TROOP_COLORS[troop] as Color
		var side_col: Color = chip_col.darkened(0.36)
		var edge_col: Color = chip_col.darkened(0.56)
		var sil_ink := Color("111418")
		_draw_chip_extrusion(canvas, rect, radius, side_col, edge_col)
		_draw_rounded_rect_filled(canvas, rect, radius, chip_col)
		_draw_chip_top_bevel(canvas, rect, radius)
		_draw_rounded_rect_stroke(canvas, rect, radius, edge_col, 1.1)
		var inset_c := roundf(minf(rect.size.x, rect.size.y) * SAFE_INSET_RATIO)
		var inner_rect := Rect2(
			rect.position + Vector2(inset_c, inset_c),
			rect.size - Vector2(inset_c * 2.0, inset_c * 2.0)
		)
		draw_troop_symbol(canvas, troop, inner_rect, sil_ink, 1.7, false)
		return

	var ink: Color = style["ink"]
	var body_col: Color = style["body"] as Color
	var edge_std: Color = style["edge"] as Color
	_draw_chip_extrusion(canvas, rect, radius, body_col.darkened(0.30), edge_std.darkened(0.24))

	# Full-bleed branch background.
	_draw_branch_background(canvas, rect, kind, style, radius)

	# 10% safe area inner border.
	var inset := roundf(minf(rect.size.x, rect.size.y) * SAFE_INSET_RATIO)
	var safe_rect := Rect2(
		rect.position + Vector2(inset, inset),
		rect.size - Vector2(inset * 2.0, inset * 2.0)
	)
	_draw_branch_border(canvas, safe_rect, kind, ink, 1.4, 2.0 if kind == "army" else 0.0, 0.0)
	_draw_chip_top_bevel(canvas, rect, radius)
	_draw_rounded_rect_stroke(canvas, rect, radius, Color(edge_std, 0.82), 1.0)

	# Strictly centered symbol — zero numbers, zero text.
	var symbol_rect := safe_rect.grow(-3.0)
	if kind == "navy":
		if troop == "SS":
			# Submarine sits below the waterline (lower 30% band).
			symbol_rect = Rect2(
				safe_rect.position.x + 2.0,
				rect.position.y + rect.size.y * 0.64,
				safe_rect.size.x - 4.0,
				rect.size.y * 0.25
			)
		else:
			# Surface ships sit right above the waterline.
			symbol_rect = Rect2(
				safe_rect.position.x + 2.0,
				rect.position.y + rect.size.y * 0.26,
				safe_rect.size.x - 4.0,
				rect.size.y * 0.44
			)
	draw_troop_symbol(canvas, troop, symbol_rect, ink, 1.7)


# ---------------------------------------------------------------------------
# Compact Overview Badge (Very Far Global Zoom < 0.4)
# ---------------------------------------------------------------------------

static func draw_compact_badge(
		canvas: CanvasItem, bold_font: Font, kind: String, country_id: String, count: int, rect: Rect2
) -> void:
	var style := get_faction_style(country_id)
	var ink: Color = style["ink"]
	canvas.draw_rect(Rect2(rect.position + Vector2(1.5, 2.0), rect.size), Color(0.0, 0.0, 0.0, 0.35))
	_draw_branch_background(canvas, rect, kind, style, 0.0)
	var inset := clampf(rect.size.x * 0.1, 1.2, 2.5)
	var safe := Rect2(rect.position + Vector2(inset, inset), rect.size - Vector2(inset * 2.0, inset * 2.0))
	_draw_branch_border(canvas, safe, kind, ink, maxf(0.9, rect.size.x * 0.05), 0.0, 0.0)
	canvas.draw_rect(rect, Color(style["edge"], 0.85), false, 1.0)
	_draw_centered_text(canvas, bold_font, str(count), rect.get_center(), maxi(7, roundi(rect.size.x * 0.46)), ink)


# ---------------------------------------------------------------------------
# 9 Base Unit Symbols (Scalable Vector Graphics)
# ---------------------------------------------------------------------------

static func draw_troop_symbol(
		canvas: CanvasItem, troop: String, rect: Rect2, ink: Color, stroke_width: float = 1.5, use_troop_color: bool = true
) -> void:
	if rect.size.x <= 2.0 or rect.size.y <= 2.0:
		return

	if use_silhouette_mode and SILHOUETTE_TEXTURES.has(troop):
		var tex: Texture2D = SILHOUETTE_TEXTURES[troop] as Texture2D
		if tex != null:
			var tsz: Vector2 = tex.get_size()
			if tsz.x > 0.0 and tsz.y > 0.0:
				var scale_f: float = minf(rect.size.x / tsz.x, rect.size.y / tsz.y)
				var dst_sz: Vector2 = tsz * scale_f
				var dst_rect := Rect2(rect.get_center() - dst_sz * 0.5, dst_sz)
				var draw_col: Color = ink
				if use_troop_color and TROOP_COLORS.has(troop):
					var base_col: Color = TROOP_COLORS[troop] as Color
					draw_col = Color(base_col.r, base_col.g, base_col.b, ink.a)
					canvas.draw_texture_rect(tex, Rect2(dst_rect.position + Vector2(1.0, 1.0), dst_rect.size), false, Color(0.0, 0.0, 0.0, 0.42 * ink.a))
				canvas.draw_texture_rect(tex, dst_rect, false, draw_col)
				return

	match troop:
		"inf", "art", "arm":
			_draw_nato_land_symbol(canvas, troop, rect, ink, stroke_width)
		"SS", "CR", "CV", "BB":
			_draw_naval_silhouette(canvas, troop, rect, ink)
		"ftr", "bmr":
			_draw_air_silhouette(canvas, troop, rect, ink)


static func _draw_nato_land_symbol(
		canvas: CanvasItem, troop: String, rect: Rect2, ink: Color, stroke_width: float
) -> void:
	# Standard 1.5 : 1 NATO rectangle centered in rect.
	var max_w := rect.size.x
	var max_h := rect.size.y
	var box_w := minf(max_w, max_h * 1.5)
	var box_h := box_w / 1.5
	var box := Rect2(
		rect.get_center() - Vector2(box_w, box_h) * 0.5,
		Vector2(box_w, box_h)
	)
	var sw := maxf(stroke_width, minf(box_w, box_h) * 0.095)
	canvas.draw_rect(box, ink, false, sw)

	match troop:
		"inf":
			canvas.draw_line(box.position, box.end, ink, sw, true)
			canvas.draw_line(Vector2(box.end.x, box.position.y), Vector2(box.position.x, box.end.y), ink, sw, true)
		"art":
			canvas.draw_circle(box.get_center(), box_h * 0.25, ink, true, -1.0, true)
		"arm":
			var track_w := box_w * 0.66
			var track_h := box_h * 0.48
			var track_rect := Rect2(box.get_center() - Vector2(track_w, track_h) * 0.5, Vector2(track_w, track_h))
			_draw_rounded_rect_stroke(canvas, track_rect, track_h * 0.5, ink, sw)


static func _draw_naval_silhouette(
		canvas: CanvasItem, troop: String, rect: Rect2, ink: Color
) -> void:
	if not NAVAL_SILHOUETTES.has(troop):
		return
	var aspect := 2.6 if troop != "SS" else 3.0
	var draw_w := minf(rect.size.x, rect.size.y * aspect)
	var draw_h := draw_w / aspect
	var center := rect.get_center()
	var origin := center - Vector2(draw_w, draw_h) * 0.5
	var points := PackedVector2Array()
	for pt: Vector2 in NAVAL_SILHOUETTES[troop]:
		points.append(origin + Vector2(pt.x * draw_w, pt.y * draw_h))
	canvas.draw_colored_polygon(points, ink)


static func _draw_air_silhouette(
		canvas: CanvasItem, troop: String, rect: Rect2, ink: Color
) -> void:
	if not AIR_SILHOUETTES.has(troop):
		return
	var radius := minf(rect.size.x, rect.size.y) * 0.46
	var center := rect.get_center()
	var cos45 := 0.70710678
	var sin45 := 0.70710678
	var points := PackedVector2Array()
	for pt: Vector2 in AIR_SILHOUETTES[troop]:
		# Rotate +45 deg clockwise so nose (0, -1) points top-right (+0.707, -0.707).
		var rx := pt.x * cos45 - pt.y * sin45
		var ry := pt.x * sin45 + pt.y * cos45
		points.append(center + Vector2(rx, ry) * radius)
	canvas.draw_colored_polygon(points, ink)


# ---------------------------------------------------------------------------
# Branch Visual Isolation: Full-Bleed Backgrounds & Safe-Area Borders
# ---------------------------------------------------------------------------

static func _draw_branch_background(
		canvas: CanvasItem, rect: Rect2, kind: String, style: Dictionary, radius: float
) -> void:
	if radius > 0.0:
		_draw_rounded_rect_filled(canvas, rect, radius, style["body"])
	else:
		canvas.draw_rect(rect, style["body"])

	if kind == "navy":
		# Wavy waterline band: slimmer on compact/stacked chips so the bottom rim stays crisp.
		var is_small_chip: bool = rect.size.y <= 36.0
		var water_ratio: float = 0.84 if is_small_chip else 0.70
		var water_top := roundf(rect.position.y + rect.size.y * water_ratio)
		var water_h := rect.end.y - water_top
		var water_rect := Rect2(rect.position.x, water_top, rect.size.x, water_h)
		if radius > 0.0:
			_draw_bottom_rounded_rect_filled(canvas, water_rect, radius, style["water"])
		else:
			canvas.draw_rect(water_rect, style["water"])
		var wave_color: Color = style["water_wave"]
		var wave_count := 4 if rect.size.x >= 60.0 else 3
		var wave_rows: int = 1 if is_small_chip else 2
		for row_idx in range(wave_rows):
			var wy := water_top + water_h * (0.52 if is_small_chip else (0.38 if row_idx == 0 else 0.76))
			var wave_pts := PackedVector2Array()
			var steps := wave_count * 6
			var margin := radius * 0.5 if (radius > 0.0 and (row_idx == 1 or is_small_chip)) else 0.0
			for s in range(steps + 1):
				var t := float(s) / float(steps)
				var wx := lerpf(rect.position.x + margin, rect.end.x - margin, t)
				var phase := t * float(wave_count) * TAU + float(row_idx) * PI
				var dy := sin(phase) * maxf(0.9 if is_small_chip else 1.2, water_h * 0.11)
				wave_pts.append(Vector2(wx, clampf(wy + dy, water_top + 0.8, rect.end.y - 0.8)))
			canvas.draw_polyline(wave_pts, wave_color, 1.0 if is_small_chip else 1.3, true)

	elif kind == "air_force":
		# 45-degree diagonal speed lines (bottom-left to top-right), clipped to rect.
		var speed_color: Color = style["speed"]
		var spacing := 14.0 if rect.size.x >= 60.0 else 10.0
		var span := rect.size.x + rect.size.y
		var margin := radius * 1.4 if radius > 0.0 else 0.0
		var offset := maxf(spacing * 0.7, margin)
		var limit := span - margin
		var line_idx := 0
		while offset < limit:
			var x1 := rect.position.x + maxf(0.0, offset - rect.size.y)
			var y1 := rect.position.y + minf(rect.size.y, offset)
			var x2 := rect.position.x + minf(rect.size.x, offset)
			var y2 := rect.position.y + maxf(0.0, offset - rect.size.x)
			var width := 1.8 if (line_idx % 2 == 0) else 1.0
			canvas.draw_line(Vector2(x1, y1), Vector2(x2, y2), speed_color, width, true)
			offset += spacing
			line_idx += 1


static func _draw_branch_border(
		canvas: CanvasItem, safe_rect: Rect2, kind: String, ink: Color,
		width: float, radius: float, header_cut_y: float
) -> void:
	match kind:
		"army":
			if radius > 0.0:
				_draw_rounded_rect_stroke(canvas, safe_rect, radius, ink, width)
			else:
				canvas.draw_rect(safe_rect, ink, false, width)
		"navy":
			# Open top, side verticals (starting below header if formation counter), thick bottom waterline bar.
			var top_y := safe_rect.position.y + maxf(0.0, header_cut_y + 3.0)
			var bottom_y := safe_rect.end.y
			canvas.draw_line(Vector2(safe_rect.position.x, top_y), Vector2(safe_rect.position.x, bottom_y), ink, width, true)
			canvas.draw_line(Vector2(safe_rect.end.x, top_y), Vector2(safe_rect.end.x, bottom_y), ink, width, true)
			var bar_h := maxf(2.4, width * 2.1)
			canvas.draw_rect(
				Rect2(safe_rect.position.x - width * 0.5, bottom_y - bar_h * 0.5, safe_rect.size.x + width, bar_h),
				ink
			)
		"air_force":
			var dash := 5.0 if safe_rect.size.x >= 55.0 else 3.5
			var gap := 3.5 if safe_rect.size.x >= 55.0 else 2.5
			_draw_dashed_rect(canvas, safe_rect, ink, width, dash, gap)


# ---------------------------------------------------------------------------
# Branch Emblems & Drawing Primitives
# ---------------------------------------------------------------------------

static func _draw_anchor_emblem(canvas: CanvasItem, rect: Rect2, ink: Color) -> void:
	var cx := rect.get_center().x
	var top := rect.position.y
	var bottom := rect.end.y
	var w := rect.size.x
	var h := rect.size.y
	# Top ring
	canvas.draw_arc(Vector2(cx, top + 2.2), 1.8, 0.0, TAU, 10, ink, 1.2, true)
	# Vertical shank
	canvas.draw_line(Vector2(cx, top + 4.0), Vector2(cx, bottom - 1.0), ink, 1.4, true)
	# Horizontal stock
	canvas.draw_line(Vector2(cx - w * 0.28, top + h * 0.42), Vector2(cx + w * 0.28, top + h * 0.42), ink, 1.3, true)
	# Curved flukes
	canvas.draw_arc(Vector2(cx, bottom - h * 0.36), w * 0.38, 0.15 * PI, 0.85 * PI, 12, ink, 1.4, true)


static func _draw_wings_emblem(canvas: CanvasItem, rect: Rect2, ink: Color) -> void:
	var c := rect.get_center()
	var hw := rect.size.x * 0.48
	var hh := rect.size.y * 0.42
	# Central star/roundel
	canvas.draw_circle(c, maxf(1.8, hh * 0.55), ink, true, -1.0, true)
	# Left & right stylized wing feathers
	for side in [-1.0, 1.0]:
		var pts := PackedVector2Array([
			Vector2(c.x + side * hw * 0.22, c.y - hh * 0.45),
			Vector2(c.x + side * hw, c.y - hh * 0.45),
			Vector2(c.x + side * hw * 0.82, c.y + hh * 0.05),
			Vector2(c.x + side * hw * 0.65, c.y + hh * 0.45),
			Vector2(c.x + side * hw * 0.22, c.y + hh * 0.28),
		])
		canvas.draw_colored_polygon(pts, ink)


static func _draw_rounded_rect_filled(
		canvas: CanvasItem, rect: Rect2, radius: float, color: Color
) -> void:
	var pts := _rounded_rect_points(rect, radius)
	canvas.draw_colored_polygon(pts, color)


static func _draw_bottom_rounded_rect_filled(
		canvas: CanvasItem, rect: Rect2, radius: float, color: Color
) -> void:
	var r := minf(radius, minf(rect.size.x * 0.5, rect.size.y))
	if r <= 0.5:
		canvas.draw_rect(rect, color)
		return
	var pts := PackedVector2Array([
		rect.position,
		Vector2(rect.end.x, rect.position.y),
	])
	var br := Vector2(rect.end.x - r, rect.end.y - r)
	for step in range(5):
		var angle := lerpf(0.0, PI * 0.5, float(step) / 4.0)
		pts.append(br + Vector2(cos(angle), sin(angle)) * r)
	var bl := Vector2(rect.position.x + r, rect.end.y - r)
	for step in range(5):
		var angle := lerpf(PI * 0.5, PI, float(step) / 4.0)
		pts.append(bl + Vector2(cos(angle), sin(angle)) * r)
	canvas.draw_colored_polygon(pts, color)


static func _draw_rounded_rect_stroke(
		canvas: CanvasItem, rect: Rect2, radius: float, color: Color, width: float
) -> void:
	var pts := _rounded_rect_points(rect, radius)
	pts.append(pts[0])
	canvas.draw_polyline(pts, color, width, true)


static func _rounded_rect_points(rect: Rect2, radius: float) -> PackedVector2Array:
	var r := minf(radius, minf(rect.size.x, rect.size.y) * 0.5)
	var pts := PackedVector2Array()
	if r <= 0.5:
		return PackedVector2Array([
			rect.position, Vector2(rect.end.x, rect.position.y),
			rect.end, Vector2(rect.position.x, rect.end.y),
		])
	var corners := [
		[Vector2(rect.end.x - r, rect.position.y + r), -PI * 0.5, 0.0],
		[Vector2(rect.end.x - r, rect.end.y - r), 0.0, PI * 0.5],
		[Vector2(rect.position.x + r, rect.end.y - r), PI * 0.5, PI],
		[Vector2(rect.position.x + r, rect.position.y + r), PI, PI * 1.5],
	]
	for corner in corners:
		var center: Vector2 = corner[0]
		var a0: float = corner[1]
		var a1: float = corner[2]
		for step in range(5):
			var angle := lerpf(a0, a1, float(step) / 4.0)
			pts.append(center + Vector2(cos(angle), sin(angle)) * r)
	return pts


static func _draw_dashed_rect(
		canvas: CanvasItem, rect: Rect2, color: Color, width: float, dash_len: float, gap_len: float
) -> void:
	var corners := [
		rect.position,
		Vector2(rect.end.x, rect.position.y),
		rect.end,
		Vector2(rect.position.x, rect.end.y),
	]
	var pattern := dash_len + gap_len
	for i in range(4):
		var start: Vector2 = corners[i]
		var finish: Vector2 = corners[(i + 1) % 4]
		var seg := finish - start
		var length := seg.length()
		if length <= 0.001:
			continue
		var dir := seg / length
		var pos := 0.0
		while pos < length:
			var end_pos := minf(pos + dash_len, length)
			canvas.draw_line(start + dir * pos, start + dir * end_pos, color, width, true)
			pos += pattern


static func _draw_centered_text(
		canvas: CanvasItem, font: Font, text: String, center: Vector2, size: int, color: Color
) -> void:
	var width := font.get_string_size(text, HORIZONTAL_ALIGNMENT_LEFT, -1, size).x
	var baseline := (center + Vector2(-width * 0.5, font.get_ascent(size) - font.get_height(size) * 0.5)).round()
	canvas.draw_string(font, baseline, text, HORIZONTAL_ALIGNMENT_LEFT, -1, size, color)


static func _draw_aligned_text(
		canvas: CanvasItem, font: Font, text: String, x: float, center_y: float,
		size: int, color: Color, right_align: bool = false
) -> void:
	var width := font.get_string_size(text, HORIZONTAL_ALIGNMENT_LEFT, -1, size).x
	var pos_x := (x - width) if right_align else x
	var baseline_y := center_y + font.get_ascent(size) - font.get_height(size) * 0.5
	canvas.draw_string(font, Vector2(roundf(pos_x), roundf(baseline_y)), text, HORIZONTAL_ALIGNMENT_LEFT, -1, size, color)


# ---------------------------------------------------------------------------
# Hover Tooltip (Stacked Unit Chips Strength Breakdown)
# ---------------------------------------------------------------------------

static func draw_unit_tooltip(
		canvas: CanvasItem, font: Font, bold_font: Font,
		unit: Dictionary, anchor_rect: Rect2, viewport_size: Vector2
) -> void:
	var kind := str(unit.get("unit_type", "army"))
	var country_id := str(unit.get("country_id", ""))
	var uid := str(unit.get("id", ""))
	var tile_id := str(unit.get("tile_id", ""))
	var style := get_faction_style(country_id)

	var country_zh := str(COUNTRY_NAMES.get(country_id, country_id))
	var type_zh := "待部署" if bool(unit.get("is_pending_production", false)) else ("舰载机" if (kind == "air_force" and bool(unit.get("is_carrier_air", false))) else str(UNIT_TYPE_TITLES.get(kind, "")))
	var title_text := "%s · %s (%s)" % [country_zh, type_zh, tile_id] if bool(unit.get("is_pending_production", false)) else "%s · %s%s (%s)" % [country_zh, uid, type_zh, format_formation_label(unit)]

	var strength: Dictionary = unit.get("strength", {})
	var losses_raw: Variant = unit.get("losses", unit.get("casualties", {}))
	var losses: Dictionary = losses_raw if losses_raw is Dictionary else {}
	var order: Array = TROOP_ORDER.get(kind, [])

	var ordered_troops: Array[String] = []
	for troop in order:
		if strength.has(troop) or losses.has(troop):
			ordered_troops.append(str(troop))
	for troop in strength:
		var t := str(troop)
		if not ordered_troops.has(t):
			ordered_troops.append(t)
	for troop in losses:
		var t := str(troop)
		if not ordered_troops.has(t):
			ordered_troops.append(t)

	var rows: Array[Dictionary] = []
	var total_active := 0
	for troop in ordered_troops:
		var active := maxi(0, int(strength.get(troop, 0)))
		var lost := maxi(0, int(losses.get(troop, 0)))
		if active == 0 and lost == 0:
			continue
		total_active += active
		var label := "%s %s" % [str(TROOP_NAMES.get(troop, troop)), troop.to_upper()]
		var count_text := "× %d" % active if lost == 0 else "× %d (损 %d)" % [active, lost]
		rows.append({"troop": troop, "label": label, "count": count_text, "lost_only": active == 0})

	var footer_left := "位置 %s" % tile_id if not tile_id.is_empty() else ""
	var footer_right := "总计 %d / %d 单位" % [total_active, MAX_COMMAND_UNITS]

	var pad_x := 12.0
	var pad_y := 9.0
	var accent_w := 4.0
	var icon_w := 24.0
	var icon_gap := 8.0
	var row_h := 22.0
	var header_h := 22.0
	var footer_h := 18.0
	var divider_gap := 10.0

	var title_w := bold_font.get_string_size(title_text, HORIZONTAL_ALIGNMENT_LEFT, -1, 13).x
	var max_row_w := title_w
	for row in rows:
		var lw := font.get_string_size(str(row["label"]), HORIZONTAL_ALIGNMENT_LEFT, -1, 12).x
		var cw := bold_font.get_string_size(str(row["count"]), HORIZONTAL_ALIGNMENT_LEFT, -1, 12).x
		max_row_w = maxf(max_row_w, icon_w + icon_gap + lw + 18.0 + cw)
	var footer_w := font.get_string_size(footer_left, HORIZONTAL_ALIGNMENT_LEFT, -1, 11).x \
		+ font.get_string_size(footer_right, HORIZONTAL_ALIGNMENT_LEFT, -1, 11).x + 16.0
	max_row_w = maxf(max_row_w, footer_w)

	var width := ceilf(maxf(192.0, max_row_w + pad_x * 2.0 + accent_w))
	var body_h := float(maxi(1, rows.size())) * row_h
	var height := ceilf(pad_y * 2.0 + header_h + divider_gap + body_h + divider_gap + footer_h)

	# Position to the right of the hovered stack; flip left if overflowing viewport right edge.
	var margin := 14.0
	var top_safe := 76.0
	var pos_x := anchor_rect.end.x + 10.0
	if pos_x + width > viewport_size.x - margin:
		pos_x = anchor_rect.position.x - width - 10.0
	pos_x = clampf(pos_x, margin, maxf(margin, viewport_size.x - width - margin))
	var pos_y := clampf(anchor_rect.position.y, top_safe, maxf(top_safe, viewport_size.y - height - margin))
	var rect := Rect2(roundf(pos_x), roundf(pos_y), width, height)

	# Drop shadow + HUD-styled panel + faction accent bar.
	_draw_rounded_rect_filled(canvas, Rect2(rect.position + Vector2(3.0, 4.0), rect.size), 5.0, Color(0.0, 0.0, 0.0, 0.45))
	_draw_rounded_rect_filled(canvas, rect, 5.0, Color("091725f2"))
	canvas.draw_rect(Rect2(rect.position.x + 1.0, rect.position.y + 4.0, accent_w, rect.size.y - 8.0), style["body"])
	_draw_rounded_rect_stroke(canvas, rect, 5.0, Color("4a6b7f"), 1.2)

	var content_left := rect.position.x + accent_w + pad_x
	var content_right := rect.end.x - pad_x
	var cursor_y := rect.position.y + pad_y

	# Title row
	_draw_aligned_text(canvas, bold_font, title_text, content_left, cursor_y + header_h * 0.5, 13, Color("e9d5a8"))
	cursor_y += header_h

	# Top divider
	var div1_y := roundf(cursor_y + divider_gap * 0.5)
	canvas.draw_line(Vector2(content_left, div1_y), Vector2(content_right, div1_y), Color("385465"), 1.0)
	cursor_y += divider_gap

	# Troop rows
	if rows.is_empty():
		_draw_aligned_text(canvas, font, "无有效兵力", content_left, cursor_y + row_h * 0.5, 12, Color("a4bbc1"))
		cursor_y += row_h
	else:
		for row in rows:
			var row_center_y := cursor_y + row_h * 0.5
			var icon_rect := Rect2(content_left, row_center_y - 8.0, icon_w, 16.0)
			var icon_color := Color("a4bbc166") if bool(row["lost_only"]) else Color("eef4f6")
			draw_troop_symbol(canvas, str(row["troop"]), icon_rect, icon_color, 1.3)
			var text_color := Color("a4bbc1") if bool(row["lost_only"]) else Color("dce9e9")
			_draw_aligned_text(canvas, font, str(row["label"]), content_left + icon_w + icon_gap, row_center_y, 12, text_color)
			_draw_aligned_text(canvas, bold_font, str(row["count"]), content_right, row_center_y, 12, Color("f3e7ad"), true)
			cursor_y += row_h

	# Bottom divider
	var div2_y := roundf(cursor_y + divider_gap * 0.5)
	canvas.draw_line(Vector2(content_left, div2_y), Vector2(content_right, div2_y), Color("385465"), 1.0)
	cursor_y += divider_gap

	# Footer summary
	var footer_center_y := cursor_y + footer_h * 0.5
	if not footer_left.is_empty():
		_draw_aligned_text(canvas, font, footer_left, content_left, footer_center_y, 11, Color("a4bbc1"))
	_draw_aligned_text(canvas, font, footer_right, content_right, footer_center_y, 11, Color("a4bbc1"), true)


static func draw_compact_group_tooltip(
		canvas: CanvasItem, font: Font, bold_font: Font,
		units: Array, anchor_rect: Rect2, viewport_size: Vector2
) -> void:
	if units.is_empty():
		return
	if units.size() == 1 and units[0] is Dictionary:
		draw_unit_tooltip(canvas, font, bold_font, units[0], anchor_rect, viewport_size)
		return

	var first: Dictionary = units[0]
	var kind := str(first.get("unit_type", "army"))
	var country_id := str(first.get("country_id", ""))
	var tile_id := str(first.get("tile_id", ""))
	var style := get_faction_style(country_id)

	var country_zh := str(COUNTRY_NAMES.get(country_id, country_id))
	var type_zh := "待部署" if bool(first.get("is_pending_production", false)) else ("舰载机" if (kind == "air_force" and bool(first.get("is_carrier_air", false))) else str(UNIT_TYPE_TITLES.get(kind, "")))
	var title_text := "%s · %s × %d" % [country_zh, type_zh, units.size()]
	if not tile_id.is_empty():
		title_text += " (%s)" % tile_id

	var order: Array = TROOP_ORDER.get(kind, [])
	var rows: Array[Dictionary] = []
	var grand_total := 0
	for item in units:
		if not (item is Dictionary):
			continue
		var u: Dictionary = item
		var uid := str(u.get("id", ""))
		var u_label := "待部署" if bool(u.get("is_pending_production", false)) else "%s%s" % [uid, type_zh]
		var strength: Dictionary = u.get("strength", {})
		var parts: Array[String] = []
		var seen: Dictionary = {}
		for troop in order:
			var t := str(troop)
			var cnt := maxi(0, int(strength.get(t, 0)))
			if cnt > 0:
				parts.append("%s×%d" % [str(TROOP_NAMES.get(t, t)), cnt])
				grand_total += cnt
				seen[t] = true
		for troop in strength:
			var t := str(troop)
			if seen.has(t):
				continue
			var cnt := maxi(0, int(strength.get(t, 0)))
			if cnt > 0:
				parts.append("%s×%d" % [str(TROOP_NAMES.get(t, t)), cnt])
				grand_total += cnt
		rows.append({
			"left": u_label,
			"right": " ".join(parts) if not parts.is_empty() else "无兵力",
		})

	var footer_left := "位置 %s" % tile_id if not tile_id.is_empty() else ""
	var footer_right := "合计 %d 单位" % grand_total

	var pad_x := 12.0
	var pad_y := 9.0
	var accent_w := 4.0
	var row_h := 22.0
	var header_h := 22.0
	var footer_h := 18.0
	var divider_gap := 10.0

	var max_row_w := bold_font.get_string_size(title_text, HORIZONTAL_ALIGNMENT_LEFT, -1, 13).x
	for row in rows:
		var lw := bold_font.get_string_size(str(row["left"]), HORIZONTAL_ALIGNMENT_LEFT, -1, 12).x
		var rw := font.get_string_size(str(row["right"]), HORIZONTAL_ALIGNMENT_LEFT, -1, 12).x
		max_row_w = maxf(max_row_w, lw + 18.0 + rw)
	var footer_w := font.get_string_size(footer_left, HORIZONTAL_ALIGNMENT_LEFT, -1, 11).x \
		+ font.get_string_size(footer_right, HORIZONTAL_ALIGNMENT_LEFT, -1, 11).x + 16.0
	max_row_w = maxf(max_row_w, footer_w)

	var width := ceilf(maxf(204.0, max_row_w + pad_x * 2.0 + accent_w))
	var body_h := float(maxi(1, rows.size())) * row_h
	var height := ceilf(pad_y * 2.0 + header_h + divider_gap + body_h + divider_gap + footer_h)

	var margin := 14.0
	var top_safe := 76.0
	var pos_x := anchor_rect.end.x + 10.0
	if pos_x + width > viewport_size.x - margin:
		pos_x = anchor_rect.position.x - width - 10.0
	pos_x = clampf(pos_x, margin, maxf(margin, viewport_size.x - width - margin))
	var pos_y := clampf(anchor_rect.position.y, top_safe, maxf(top_safe, viewport_size.y - height - margin))
	var rect := Rect2(roundf(pos_x), roundf(pos_y), width, height)

	_draw_rounded_rect_filled(canvas, Rect2(rect.position + Vector2(3.0, 4.0), rect.size), 5.0, Color(0.0, 0.0, 0.0, 0.45))
	_draw_rounded_rect_filled(canvas, rect, 5.0, Color("091725f2"))
	canvas.draw_rect(Rect2(rect.position.x + 1.0, rect.position.y + 4.0, accent_w, rect.size.y - 8.0), style["body"])
	_draw_rounded_rect_stroke(canvas, rect, 5.0, Color("4a6b7f"), 1.2)

	var content_left := rect.position.x + accent_w + pad_x
	var content_right := rect.end.x - pad_x
	var cursor_y := rect.position.y + pad_y

	_draw_aligned_text(canvas, bold_font, title_text, content_left, cursor_y + header_h * 0.5, 13, Color("e9d5a8"))
	cursor_y += header_h

	var div1_y := roundf(cursor_y + divider_gap * 0.5)
	canvas.draw_line(Vector2(content_left, div1_y), Vector2(content_right, div1_y), Color("385465"), 1.0)
	cursor_y += divider_gap

	for row in rows:
		var row_center_y := cursor_y + row_h * 0.5
		_draw_aligned_text(canvas, bold_font, str(row["left"]), content_left, row_center_y, 12, Color("dce9e9"))
		_draw_aligned_text(canvas, font, str(row["right"]), content_right, row_center_y, 12, Color("f3e7ad"), true)
		cursor_y += row_h

	var div2_y := roundf(cursor_y + divider_gap * 0.5)
	canvas.draw_line(Vector2(content_left, div2_y), Vector2(content_right, div2_y), Color("385465"), 1.0)
	cursor_y += divider_gap

	var footer_center_y := cursor_y + footer_h * 0.5
	if not footer_left.is_empty():
		_draw_aligned_text(canvas, font, footer_left, content_left, footer_center_y, 11, Color("a4bbc1"))
	_draw_aligned_text(canvas, font, footer_right, content_right, footer_center_y, 11, Color("a4bbc1"), true)


static func _default_troop_for_kind(kind: String) -> String:
	match kind:
		"navy":
			return "CR"
		"air_force":
			return "ftr"
		_:
			return "inf"
