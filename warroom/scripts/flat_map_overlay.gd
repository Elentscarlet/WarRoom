extends Node2D

const BORDER_SHADER := preload("res://shaders/flat_map_border.gdshader")
const PATCH_SIZE := 768.0
const OVERVIEW_MAX_ZOOM := 0.55
const DETAIL_TOLERANCE := 0.55
const OVERVIEW_TOLERANCE := 1.5
const BORDER_PADDING := 30.0

class MeshBatch:
	var points := PackedVector2Array()
	var indices := PackedInt32Array()
	var uv := PackedVector2Array()
	var colors := PackedColorArray()

	func add_fill(ring: PackedVector2Array, triangles: PackedInt32Array) -> void:
		var start := points.size()
		points.append_array(ring)
		for index in triangles:
			indices.append(start + index)

	func add_outline(ring: PackedVector2Array) -> void:
		var start := points.size()
		var count := ring.size()
		for i in count:
			var point := ring[i]
			var incoming := (point - ring[(i + count - 1) % count]).normalized().orthogonal()
			var outgoing := (ring[(i + 1) % count] - point).normalized().orthogonal()
			var miter := (incoming + outgoing).normalized()
			if miter.is_zero_approx():
				miter = outgoing
			miter /= maxf(0.4, miter.dot(outgoing))
			points.append(point)
			points.append(point)
			uv.append(-miter)
			uv.append(miter)
			colors.append(Color.BLACK)
			colors.append(Color.RED)
			var a := start + i * 2
			var b := start + ((i + 1) % count) * 2
			indices.append_array(PackedInt32Array([a, a + 1, b, b, a + 1, b + 1]))

	func build(padding: float = 0.0) -> ArrayMesh:
		if indices.is_empty():
			return null
		var arrays := []
		arrays.resize(Mesh.ARRAY_MAX)
		arrays[Mesh.ARRAY_VERTEX] = points
		arrays[Mesh.ARRAY_INDEX] = indices
		if not uv.is_empty():
			arrays[Mesh.ARRAY_TEX_UV] = uv
			arrays[Mesh.ARRAY_COLOR] = colors
		var mesh := ArrayMesh.new()
		mesh.add_surface_from_arrays(Mesh.PRIMITIVE_TRIANGLES, arrays, [], {}, Mesh.ARRAY_FLAG_USE_2D_VERTICES)
		if padding > 0.0:
			mesh.custom_aabb = mesh.get_aabb().grow(padding)
		return mesh


var _geometries: Array[Dictionary] = []
var _styles: Dictionary = {}
var _copies: Dictionary = {}
var _copy_radius := -1
var _overview := true


func add_tile(id: String, fills: Array, outlines: Array, fill: Color, border: Color) -> void:
	var patches := {}
	for piece in fills:
		var points: PackedVector2Array = piece["points"]
		_patch_at(patches, points)[0].add_fill(points, piece["indices"])
	for ring_data in outlines:
		var ring: PackedVector2Array = ring_data
		var patch := _patch_at(patches, ring)
		var detail_ring := _simplify_outline(ring, DETAIL_TOLERANCE) if ring.size() > 24 else ring
		patch[1].add_outline(detail_ring if detail_ring.size() >= 3 else ring)
		var reduced := _simplify_outline(detail_ring if detail_ring.size() >= 3 else ring, OVERVIEW_TOLERANCE)
		if reduced.size() >= 3:
			patch[2].add_outline(reduced)

	var material := ShaderMaterial.new()
	material.shader = BORDER_SHADER
	material.set_shader_parameter("border_color", border)
	var style := {"fill": fill, "border": material, "instances": []}
	_styles[id] = style
	for patch: Array in patches.values():
		_geometries.append({
			"id": id,
			"style": style,
			"fill": patch[0].build(),
			"detail": patch[1].build(BORDER_PADDING),
			"overview": patch[2].build(BORDER_PADDING),
		})


func update_tile(id: String, fills: Array, outlines: Array) -> void:
	if not _styles.has(id):
		return
	var style: Dictionary = _styles[id]

	# Remove existing MeshInstance2D nodes for this tile across all copies.
	var old_instances: Array = style["instances"]
	for node: MeshInstance2D in old_instances:
		if is_instance_valid(node):
			node.queue_free()
	old_instances.clear()

	for copy: Dictionary in _copies.values():
		var borders: Array = copy["borders"]
		for idx in range(borders.size() - 1, -1, -1):
			var entry: Array = borders[idx]
			if entry.size() >= 4 and str(entry[3]) == id:
				if is_instance_valid(entry[0]):
					entry[0].queue_free()
				borders.remove_at(idx)

	# Remove old geometries for this tile.
	for idx in range(_geometries.size() - 1, -1, -1):
		if str(_geometries[idx].get("id", "")) == id:
			_geometries.remove_at(idx)

	# Build new patches and attach to each existing copy.
	var patches := {}
	for piece in fills:
		var points: PackedVector2Array = piece["points"]
		_patch_at(patches, points)[0].add_fill(points, piece["indices"])
	for ring_data in outlines:
		var ring: PackedVector2Array = ring_data
		var patch := _patch_at(patches, ring)
		var detail_ring := _simplify_outline(ring, DETAIL_TOLERANCE) if ring.size() > 24 else ring
		patch[1].add_outline(detail_ring if detail_ring.size() >= 3 else ring)
		var reduced := _simplify_outline(detail_ring if detail_ring.size() >= 3 else ring, OVERVIEW_TOLERANCE)
		if reduced.size() >= 3:
			patch[2].add_outline(reduced)

	for patch: Array in patches.values():
		var geom := {
			"id": id,
			"style": style,
			"fill": patch[0].build(),
			"detail": patch[1].build(BORDER_PADDING),
			"overview": patch[2].build(BORDER_PADDING),
		}
		_geometries.append(geom)
		for copy: Dictionary in _copies.values():
			_attach_geometry_to_copy(copy, geom)


func set_tile_style(id: String, fill: Color, border: Color, width: float) -> void:
	if not _styles.has(id):
		return
	var style: Dictionary = _styles[id]
	style["fill"] = fill
	var material: ShaderMaterial = style["border"]
	material.set_shader_parameter("border_color", border)
	material.set_shader_parameter("width_pixels", width)
	for node: MeshInstance2D in style["instances"]:
		node.self_modulate = fill


func update_view(world_width: float, map_width: float, zoom: float) -> void:
	var overview := zoom <= OVERVIEW_MAX_ZOOM
	if overview != _overview:
		_overview = overview
		for copy: Dictionary in _copies.values():
			for entry: Array in copy["borders"]:
				entry[0].mesh = entry[2] if _overview else entry[1]

	# The camera X position is normalized to a single world. Create extra
	# copies only when the visible width can extend into additional worlds.
	var radius := maxi(1, ceili(world_width * 0.5 / map_width + 0.1))
	if radius == _copy_radius:
		return
	_copy_radius = radius
	for index in range(-radius, radius + 1):
		if not _copies.has(index):
			_create_copy(index, map_width)
	for index: int in _copies:
		_copies[index]["node"].visible = absi(index) <= radius


func _create_copy(index: int, map_width: float) -> void:
	var layer := Node2D.new()
	layer.position.x = index * map_width
	add_child(layer)
	var copy := {"node": layer, "borders": []}
	for geometry in _geometries:
		_attach_geometry_to_copy(copy, geometry)
	_copies[index] = copy


func _attach_geometry_to_copy(copy: Dictionary, geometry: Dictionary) -> void:
	var layer: Node2D = copy["node"]
	var borders: Array = copy["borders"]
	var style: Dictionary = geometry["style"]
	if geometry["fill"] != null:
		var fill := MeshInstance2D.new()
		fill.mesh = geometry["fill"]
		fill.self_modulate = style["fill"]
		layer.add_child(fill)
		style["instances"].append(fill)
	if geometry["detail"] != null:
		var outline := MeshInstance2D.new()
		outline.material = style["border"]
		outline.mesh = geometry["overview"] if _overview else geometry["detail"]
		layer.add_child(outline)
		borders.append([outline, geometry["detail"], geometry["overview"], str(geometry.get("id", ""))])


func _patch_at(patches: Dictionary, points: PackedVector2Array) -> Array:
	# Group nearby fragments so the renderer can cull each patch by its mesh AABB.
	var key := Vector2i((points[0] / PATCH_SIZE).floor())
	if not patches.has(key):
		patches[key] = [MeshBatch.new(), MeshBatch.new(), MeshBatch.new()]
	return patches[key]


func _simplify_outline(ring: PackedVector2Array, tolerance: float = OVERVIEW_TOLERANCE) -> PackedVector2Array:
	# Simplify strokes only. Both sides of a land/sea border still fill to
	# their original coordinates, including narrow water and island holes.
	var count := ring.size()
	var last := count - 1
	var keep := PackedByteArray()
	keep.resize(count)
	keep[0] = 1
	keep[last] = 1
	var spans: Array[Vector2i] = [Vector2i(0, last)]
	var max_distance := tolerance * tolerance
	while not spans.is_empty():
		var span: Vector2i = spans.pop_back()
		var far := -1
		var best_dist := max_distance
		for index in range(span.x + 1, span.y):
			var closest := Geometry2D.get_closest_point_to_segment(ring[index], ring[span.x], ring[span.y])
			var distance := ring[index].distance_squared_to(closest)
			if distance > best_dist:
				best_dist = distance
				far = index
		if far >= 0:
			keep[far] = 1
			spans.append(Vector2i(span.x, far))
			spans.append(Vector2i(far, span.y))
	var simplified := PackedVector2Array()
	for index in count:
		if keep[index]:
			simplified.append(ring[index])
	return simplified
