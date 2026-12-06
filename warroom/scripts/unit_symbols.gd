extends RefCounted

const SYMBOL_SIZE := Vector2(20.0, 14.0)
const SYMBOL_ABBREVIATIONS := {"ftr": "F", "bmr": "B"}

# Hand-drawn silhouettes on a 20 by 14 pixel grid.
const SILHOUETTES := {
	"inf": [
		Vector2(8, 4), Vector2(12, 4), Vector2(15, 8), Vector2(13, 9),
		Vector2(12, 7), Vector2(12, 10), Vector2(14, 14), Vector2(11, 14),
		Vector2(10, 11), Vector2(8, 14), Vector2(5, 14), Vector2(8, 9),
		Vector2(8, 7), Vector2(6, 9), Vector2(4, 8),
	],
	"art": [
		Vector2(3, 8), Vector2(8, 8), Vector2(17, 2), Vector2(19, 4),
		Vector2(12, 9), Vector2(15, 12), Vector2(12, 13), Vector2(8, 10), Vector2(3, 11),
	],
	"arm": [
		Vector2(1, 8), Vector2(6, 8), Vector2(7, 5), Vector2(13, 5),
		Vector2(14, 6), Vector2(20, 6), Vector2(20, 8), Vector2(14, 8),
		Vector2(19, 9), Vector2(18, 13), Vector2(2, 13), Vector2(0, 11),
	],
	"ftr": [
		Vector2(10, 0), Vector2(12, 5), Vector2(19, 10), Vector2(19, 12),
		Vector2(12, 9), Vector2(12, 12), Vector2(14, 14), Vector2(6, 14),
		Vector2(8, 12), Vector2(8, 9), Vector2(1, 12), Vector2(1, 10), Vector2(8, 5),
	],
	"bmr": [
		Vector2(10, 0), Vector2(12, 2), Vector2(12, 5), Vector2(19, 6),
		Vector2(20, 9), Vector2(12, 8), Vector2(12, 11), Vector2(16, 12),
		Vector2(16, 14), Vector2(4, 14), Vector2(4, 12), Vector2(8, 11),
		Vector2(8, 8), Vector2(0, 9), Vector2(1, 6), Vector2(8, 5), Vector2(8, 2),
	],
	"BB": [
		Vector2(0, 9), Vector2(3, 9), Vector2(3, 7), Vector2(7, 7),
		Vector2(7, 4), Vector2(11, 4), Vector2(11, 7), Vector2(16, 7),
		Vector2(16, 9), Vector2(20, 9), Vector2(17, 13), Vector2(3, 13),
	],
	"CV": [
		Vector2(0, 8), Vector2(8, 8), Vector2(8, 5), Vector2(12, 5),
		Vector2(12, 8), Vector2(20, 8), Vector2(20, 10), Vector2(17, 13), Vector2(3, 13),
	],
	"CR": [
		Vector2(0, 9), Vector2(5, 9), Vector2(5, 7), Vector2(9, 7),
		Vector2(9, 4), Vector2(11, 4), Vector2(11, 7), Vector2(14, 7),
		Vector2(14, 9), Vector2(20, 9), Vector2(16, 13), Vector2(3, 13),
	],
	"SS": [
		Vector2(0, 10), Vector2(3, 8), Vector2(8, 8), Vector2(8, 5),
		Vector2(12, 5), Vector2(12, 8), Vector2(17, 8), Vector2(20, 10),
		Vector2(17, 12), Vector2(3, 12),
	],
}


static func draw_symbol(
		canvas: Node2D, font: Font, troop: String, position: Vector2, ink: Color, silhouette: bool
) -> void:
	if silhouette and SILHOUETTES.has(troop):
		var points := PackedVector2Array()
		for point: Vector2 in SILHOUETTES[troop]:
			points.append(position + point)
		canvas.draw_colored_polygon(points, ink)
		if troop == "inf":
			canvas.draw_circle(position + Vector2(10, 2), 1.8, ink, true, -1.0, true)
		if troop == "art":
			canvas.draw_circle(position + Vector2(7, 11), 2.5, ink, true, -1.0, true)
		return

	canvas.draw_rect(Rect2(position, SYMBOL_SIZE), ink, false, 1.0)
	match troop:
		"inf":
			canvas.draw_line(position + Vector2(1, 1), position + Vector2(19, 13), ink, 1.0, true)
			canvas.draw_line(position + Vector2(19, 1), position + Vector2(1, 13), ink, 1.0, true)
		"art":
			canvas.draw_circle(position + SYMBOL_SIZE * 0.5, 2.5, ink, true, -1.0, true)
		"arm":
			var oval := PackedVector2Array()
			for index in range(25):
				var angle := TAU * float(index) / 24.0
				oval.append(position + SYMBOL_SIZE * 0.5 + Vector2(7.0 * cos(angle), 3.4 * sin(angle)))
			canvas.draw_polyline(oval, ink, 1.0, true)
		_:
			var text: String = SYMBOL_ABBREVIATIONS.get(troop, troop.to_upper())
			var width := font.get_string_size(text, HORIZONTAL_ALIGNMENT_LEFT, -1, 8).x
			canvas.draw_string(font, position + Vector2(roundf((20.0 - width) * 0.5), 10), text,
				HORIZONTAL_ALIGNMENT_LEFT, -1, 8, ink)
