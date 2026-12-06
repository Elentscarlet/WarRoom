shader_type canvas_item;
render_mode unshaded;

uniform vec4 border_color : source_color = vec4(1.0);
uniform float width_pixels = 1.6;

varying float stroke_side;

void vertex() {
	// UV stores the miter vector and red stores the side of the stroke.
	stroke_side = COLOR.r * 2.0 - 1.0;
	float pixels_per_unit = length((CANVAS_MATRIX * MODEL_MATRIX)[0].xy);
	VERTEX += UV * (width_pixels * 0.5 + 0.8) / max(pixels_per_unit, 0.0001);
}

void fragment() {
	float solid_edge = (width_pixels * 0.5 - 0.2) / (width_pixels * 0.5 + 0.8);
	float coverage = 1.0 - smoothstep(solid_edge, 1.0, abs(stroke_side));
	COLOR = vec4(border_color.rgb, border_color.a * coverage);
}
