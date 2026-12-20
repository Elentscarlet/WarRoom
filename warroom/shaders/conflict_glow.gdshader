shader_type canvas_item;
render_mode unshaded;

void fragment() {
	// Radius is measured in icon widths. Leave the icon and its hit box fixed.
	float radius = length(UV - vec2(0.5)) * 2.0;
	float pulse = 0.5 - 0.5 * cos(TIME * TAU / 2.0);
	float edge = mix(0.56, 0.65, pulse);
	float aa = max(fwidth(radius), 0.015);
	float ring = 1.0 - smoothstep(0.018, 0.035 + aa, abs(radius - edge));
	float halo = 1.0 - smoothstep(0.42, edge + 0.32, radius);
	vec3 gold = mix(vec3(1.0, 0.73, 0.12), vec3(1.0, 0.95, 0.52), pulse);
	vec3 tint = mix(vec3(1.0, 0.48, 0.04), gold, ring);
	COLOR = vec4(tint, max(ring * (0.72 + 0.28 * pulse), halo * (0.34 + 0.42 * pulse)));
}
