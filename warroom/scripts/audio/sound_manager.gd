extends Node

## Procedural + asset-overridable sound effects manager for War Room.
## Synthesizes crisp retro boardgame / tactical audio into AudioStreamWAV buffers
## at startup, or loads res://assets/audio/<name>.ogg|.wav if present.

const SAMPLE_RATE := 22050
const POOL_SIZE := 8
const COOLDOWN_SEC := 0.055

var muted := false
var volume_db := -6.0

var _streams: Dictionary = {}
var _players: Array[AudioStreamPlayer] = []
var _last_played: Dictionary = {}
var _next_player_idx := 0


func _ready() -> void:
	for _i in range(POOL_SIZE):
		var p := AudioStreamPlayer.new()
		p.volume_db = volume_db
		add_child(p)
		_players.append(p)
	_build_all_sounds()


func set_muted(value: bool) -> void:
	muted = value
	if muted:
		for p in _players:
			p.stop()


func set_volume_linear(linear: float) -> void:
	var clamped := clampf(linear, 0.001, 1.0)
	volume_db = linear_to_db(clamped)
	for p in _players:
		p.volume_db = volume_db


func play(sfx_name: String, pitch_jitter: float = 0.04) -> void:
	if muted or not _streams.has(sfx_name):
		return
	var now := Time.get_ticks_msec() * 0.001
	var prev := float(_last_played.get(sfx_name, -10.0))
	if now - prev < COOLDOWN_SEC:
		return
	_last_played[sfx_name] = now

	var player := _players[_next_player_idx]
	_next_player_idx = (_next_player_idx + 1) % _players.size()
	player.stream = _streams[sfx_name]
	player.volume_db = volume_db
	player.pitch_scale = 1.0 + randf_range(-pitch_jitter, pitch_jitter) if pitch_jitter > 0.0 else 1.0
	player.play()


func _build_all_sounds() -> void:
	_register("ui_click", _synth_tone(640.0, 420.0, 0.055, "sine", 0.32))
	_register("tile_select", _synth_tone(320.0, 220.0, 0.045, "triangle", 0.24))
	_register("ui_open", _synth_chord([440.0, 554.37], 0.11, 0.25))
	_register("ui_close", _synth_tone(390.0, 260.0, 0.08, "sine", 0.24))
	_register("plan_draw", _synth_hoi_order())
	_register("unit_select_army", _synth_hoi_army_select())
	_register("unit_select_navy", _synth_hoi_navy_select())
	_register("unit_select_air", _synth_hoi_air_select())
	_register("confirm", _synth_chord([523.25, 659.25, 783.99], 0.16, 0.26))
	_register("move_unit", _synth_noise_burst(0.14, 240.0, 0.32))
	_register("skip_order", _synth_tone(300.0, 210.0, 0.09, "triangle", 0.22))
	_register("carrier_air", _synth_tone(280.0, 560.0, 0.20, "sawtooth", 0.18))
	_register("battle_start", _synth_chord([220.0, 277.18, 329.63], 0.26, 0.30))
	_register("dice_roll", _synth_dice_rattle())
	_register("hit", _synth_noise_burst(0.16, 130.0, 0.44))
	_register("bombing", _synth_tone(480.0, 110.0, 0.28, "sawtooth", 0.24))
	_register("sub_attack", _synth_tone(480.0, 110.0, 0.28, "sawtooth", 0.24))
	_register("repair", _synth_chord([587.33, 880.0], 0.14, 0.26))
	_register("capture", _synth_fanfare([523.25, 659.25, 783.99, 1046.5], 0.075, 0.26))
	_register("morale_alert", _synth_tone(196.0, 146.83, 0.26, "triangle", 0.32))
	_register("phase_next", _synth_chord([392.0, 523.25], 0.15, 0.24))


const ASSET_ALIASES := {
	"unit_select_army": "army_select.ogg",
	"unit_select_navy": "navy_select.ogg",
	"unit_select_air": "propeller_takeoff.ogg",
}


func _register(sfx_name: String, fallback: AudioStreamWAV) -> void:
	var candidates: Array[String] = []
	if ASSET_ALIASES.has(sfx_name):
		candidates.append("res://assets/audio/%s" % str(ASSET_ALIASES[sfx_name]))
	candidates.append("res://assets/audio/%s.ogg" % sfx_name)
	candidates.append("res://assets/audio/%s.wav" % sfx_name)
	for path in candidates:
		if ResourceLoader.exists(path):
			var loaded := ResourceLoader.load(path)
			if loaded is AudioStream:
				_streams[sfx_name] = loaded
				return
		if path.ends_with(".ogg") and FileAccess.file_exists(path):
			var ogg := AudioStreamOggVorbis.load_from_file(path)
			if ogg != null:
				_streams[sfx_name] = ogg
				return
	_streams[sfx_name] = fallback


func _samples_to_wav(samples: PackedFloat32Array) -> AudioStreamWAV:
	var wav := AudioStreamWAV.new()
	wav.format = AudioStreamWAV.FORMAT_16_BITS
	wav.mix_rate = SAMPLE_RATE
	wav.stereo = false
	var bytes := PackedByteArray()
	bytes.resize(samples.size() * 2)
	for i in range(samples.size()):
		var s := clampi(roundi(samples[i] * 32767.0), -32768, 32767)
		bytes[i * 2] = s & 0xFF
		bytes[i * 2 + 1] = (s >> 8) & 0xFF
	wav.data = bytes
	return wav


func _osc(phase: float, wave: String) -> float:
	match wave:
		"triangle":
			return 2.0 * absf(2.0 * (phase - floorf(phase + 0.5))) - 1.0
		"sawtooth":
			return 2.0 * (phase - floorf(phase + 0.5))
		_:
			return sin(phase * TAU)


func _synth_tone(f0: float, f1: float, dur: float, wave: String, amp: float) -> AudioStreamWAV:
	var n := int(dur * float(SAMPLE_RATE))
	var buf := PackedFloat32Array()
	buf.resize(n)
	var phase := 0.0
	for i in range(n):
		var t := float(i) / float(maxi(1, n - 1))
		var freq := lerpf(f0, f1, t)
		var env := sin(PI * t) if t < 0.1 else pow(1.0 - t, 1.5)
		phase += freq / float(SAMPLE_RATE)
		buf[i] = _osc(phase, wave) * env * amp
	return _samples_to_wav(buf)


func _synth_chord(freqs: Array, dur: float, amp: float) -> AudioStreamWAV:
	var n := int(dur * float(SAMPLE_RATE))
	var buf := PackedFloat32Array()
	buf.resize(n)
	var inv := 1.0 / float(maxi(1, freqs.size()))
	for i in range(n):
		var t := float(i) / float(maxi(1, n - 1))
		var env := minf(1.0, t * 14.0) * pow(1.0 - t, 1.4)
		var sum := 0.0
		for f in freqs:
			sum += sin(float(i) / float(SAMPLE_RATE) * float(f) * TAU)
		buf[i] = sum * inv * env * amp
	return _samples_to_wav(buf)


func _synth_fanfare(freqs: Array, step_dur: float, amp: float) -> AudioStreamWAV:
	var step_n := int(step_dur * float(SAMPLE_RATE))
	var total := step_n * freqs.size()
	var buf := PackedFloat32Array()
	buf.resize(total)
	for idx in range(freqs.size()):
		var f := float(freqs[idx])
		for j in range(step_n):
			var t := float(j) / float(maxi(1, step_n - 1))
			var env := minf(1.0, t * 12.0) * pow(1.0 - t, 1.2)
			buf[idx * step_n + j] = sin(float(j) / float(SAMPLE_RATE) * f * TAU) * env * amp
	return _samples_to_wav(buf)


func _synth_noise_burst(dur: float, low_freq: float, amp: float) -> AudioStreamWAV:
	var n := int(dur * float(SAMPLE_RATE))
	var buf := PackedFloat32Array()
	buf.resize(n)
	var lp := 0.0
	for i in range(n):
		var t := float(i) / float(maxi(1, n - 1))
		var env := pow(1.0 - t, 2.0)
		var raw := randf_range(-1.0, 1.0)
		lp = lerpf(lp, raw, 0.25)
		var thump := sin(float(i) / float(SAMPLE_RATE) * lerpf(low_freq, low_freq * 0.45, t) * TAU)
		buf[i] = (lp * 0.55 + thump * 0.45) * env * amp
	return _samples_to_wav(buf)


func _synth_dice_rattle() -> AudioStreamWAV:
	var dur := 0.22
	var n := int(dur * float(SAMPLE_RATE))
	var buf := PackedFloat32Array()
	buf.resize(n)
	var clicks := [0.01, 0.055, 0.095, 0.145, 0.185]
	for c_t in clicks:
		var start := int(float(c_t) * float(SAMPLE_RATE))
		var click_n := int(0.025 * float(SAMPLE_RATE))
		var freq := randf_range(950.0, 1550.0)
		for j in range(click_n):
			if start + j >= n:
				break
			var t := float(j) / float(click_n)
			var env := pow(1.0 - t, 2.5)
			buf[start + j] += sin(float(j) / float(SAMPLE_RATE) * freq * TAU) * env * 0.26
	return _samples_to_wav(buf)


func _synth_hoi_army_select() -> AudioStreamWAV:
	# Rifle bolt rack + stock slap (拍枪/上膛)
	var dur := 0.14
	var n := int(dur * float(SAMPLE_RATE))
	var buf := PackedFloat32Array()
	buf.resize(n)
	for i in range(n):
		var t := float(i) / float(SAMPLE_RATE)
		# Bolt pull metallic click at t=0, bolt forward lock + slap at t=0.055
		var e1 := exp(-t * 110.0)
		var e2 := exp(-maxf(0.0, t - 0.052) * 85.0) if t >= 0.052 else 0.0
		var bolt1 := (randf_range(-1.0, 1.0) * 0.55 + sin(t * 2400.0 * TAU) * 0.45) * e1
		var bolt2 := (randf_range(-1.0, 1.0) * 0.40 + sin(t * 320.0 * TAU) * 0.35 + sin(t * 1850.0 * TAU) * 0.25) * e2
		buf[i] = (bolt1 * 0.5 + bolt2 * 0.65) * 0.45
	return _samples_to_wav(buf)


func _synth_hoi_navy_select() -> AudioStreamWAV:
	# Deep ship foghorn / steam whistle (船只汽笛)
	var dur := 0.34
	var n := int(dur * float(SAMPLE_RATE))
	var buf := PackedFloat32Array()
	buf.resize(n)
	for i in range(n):
		var t := float(i) / float(SAMPLE_RATE)
		var norm := t / dur
		var env := minf(1.0, norm * 7.0) * pow(1.0 - norm, 0.75)
		var h1 := _osc(t * 110.0, "sawtooth") * 0.45
		var h2 := _osc(t * 164.8, "sawtooth") * 0.35
		var h3 := sin(t * 220.0 * TAU) * 0.20
		buf[i] = (h1 + h2 + h3) * env * 0.28
	return _samples_to_wav(buf)


func _synth_hoi_air_select() -> AudioStreamWAV:
	# Propeller spin-up / takeoff chop (螺旋桨起飞)
	var dur := 0.28
	var n := int(dur * float(SAMPLE_RATE))
	var buf := PackedFloat32Array()
	buf.resize(n)
	var phase := 0.0
	for i in range(n):
		var t := float(i) / float(SAMPLE_RATE)
		var norm := t / dur
		var env := minf(1.0, norm * 6.0) * pow(1.0 - norm, 0.65)
		var blade_hz := lerpf(24.0, 48.0, norm)
		var chop := 0.5 + 0.5 * sin(t * blade_hz * TAU)
		var eng_hz := lerpf(95.0, 185.0, norm)
		phase += eng_hz / float(SAMPLE_RATE)
		var eng := _osc(phase, "sawtooth") * 0.5 + randf_range(-1.0, 1.0) * 0.25
		buf[i] = eng * chop * env * 0.36
	return _samples_to_wav(buf)


func _synth_hoi_order() -> AudioStreamWAV:
	var dur := 0.12
	var n := int(dur * float(SAMPLE_RATE))
	var buf := PackedFloat32Array()
	buf.resize(n)
	for i in range(n):
		var t := float(i) / float(SAMPLE_RATE)
		var e1 := exp(-t * 80.0)
		var e2 := exp(-maxf(0.0, t - 0.045) * 55.0) if t >= 0.045 else 0.0
		var s1 := sin(t * 620.0 * TAU) * e1
		var s2 := (sin(t * 930.0 * TAU) * 0.7 + sin(t * 1395.0 * TAU) * 0.3) * e2
		buf[i] = (s1 * 0.4 + s2 * 0.6) * 0.36
	return _samples_to_wav(buf)
