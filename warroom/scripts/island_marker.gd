extends RefCounted

const SIDES := 64


static func from_tile(tile: Dictionary) -> Vector3:
	var circle: Array = tile.get("circle", [])
	if not tile.get("island_marker", false) or circle.size() != 3:
		return Vector3.ZERO
	return Vector3(float(circle[0]), float(circle[1]), float(circle[2]))


static func vertices(circle: Vector3) -> PackedVector2Array:
	var ring := PackedVector2Array()
	for index in SIDES:
		var offset := Vector2.from_angle(TAU * float(index) / SIDES) * circle.z
		ring.append(Vector2(circle.x, circle.y) + offset)
	return ring


static func hit_distance_squared(circle: Vector3, degrees: Vector2) -> float:
	if circle.z <= 0.0:
		return INF
	var delta := Vector2(wrapf(degrees.x - circle.x, -180.0, 180.0), degrees.y - circle.y)
	var distance := delta.length_squared()
	return distance if distance <= circle.z * circle.z else INF
