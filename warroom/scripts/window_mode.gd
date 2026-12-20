extends RefCounted

static var _previous_mode := Window.MODE_WINDOWED


static func is_fullscreen(window: Window) -> bool:
	return window.mode in [Window.MODE_FULLSCREEN, Window.MODE_EXCLUSIVE_FULLSCREEN]


static func toggle(window: Window) -> void:
	if Engine.is_embedded_in_editor() or window.is_embedded():
		return
	if is_fullscreen(window):
		window.mode = _previous_mode
	else:
		_previous_mode = Window.MODE_MAXIMIZED if window.mode == Window.MODE_MAXIMIZED else Window.MODE_WINDOWED
		window.mode = Window.MODE_FULLSCREEN


static func handle_input(window: Window, event: InputEvent) -> void:
	if event is InputEventKey and event.pressed and not event.echo and event.keycode == KEY_F11:
		window.set_input_as_handled()
		toggle(window)
