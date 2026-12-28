"""Mouse targets for formatted text and the two scrollable panels."""

from prompt_toolkit.mouse_events import MouseButton, MouseEventType


def clicked(event):
    return event.event_type == MouseEventType.MOUSE_UP and event.button == MouseButton.LEFT


def button(style, text, action, wheel=None):
    def handle(event):
        if clicked(event):
            action()
        elif wheel and event.event_type in (MouseEventType.SCROLL_UP, MouseEventType.SCROLL_DOWN):
            wheel(-1 if event.event_type == MouseEventType.SCROLL_UP else 1)
        else:
            return NotImplemented

    return ("class:" + style, text, handle)


class Row(list):
    def __init__(self, fragments, action):
        super().__init__(fragments)
        self.action = action
