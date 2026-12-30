"""Mouse targets for formatted text and the two scrollable panels."""

from prompt_toolkit.formatted_text import fragment_list_to_text
from prompt_toolkit.layout.controls import UIContent, UIControl
from prompt_toolkit.layout.utils import explode_text_fragments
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
    def __init__(self, fragments, action=None, *, prefix=0, separator="\n"):
        super().__init__(fragments)
        self.action = action
        # Don't copy decorative gutters or turn soft wraps into newlines.
        self.prefix = prefix
        self.separator = separator


class Panel(UIControl):
    def __init__(self, render, move, copy=None):
        self.render = render
        self.move = move
        self.copy = copy
        self.rows = []
        self.start = None

    def mouse_handler(self, mouse_event):
        kind, pos = mouse_event.event_type, mouse_event.position
        if kind in (MouseEventType.SCROLL_UP, MouseEventType.SCROLL_DOWN):
            self.start = None
            self.move(-3 if kind == MouseEventType.SCROLL_UP else 3)
        elif mouse_event.button != MouseButton.LEFT or not 0 <= pos.y < len(self.rows):
            return NotImplemented
        elif kind == MouseEventType.MOUSE_DOWN:
            self.start = self.end = pos
        elif kind == MouseEventType.MOUSE_MOVE and self.start is not None:
            self.end = pos
        elif clicked(mouse_event):
            self.end = pos
            if self.start is not None and self.start != self.end:
                text = self.selected_text()
                self.start = None
                if text and self.copy:
                    self.copy(text)
            else:
                self.start = None
                action = self.rows[pos.y].action
                if action:
                    action()
        else:
            return NotImplemented

    def selection(self, i):
        if self.start is None or self.start == self.end:
            return None
        first, last = sorted((self.start, self.end), key=lambda p: (p.y, p.x))
        if first.y <= i <= last.y:
            row = self.rows[i]
            start = max(row.prefix, first.x if i == first.y else 0)
            return slice(start, last.x + 1 if i == last.y else None)

    def selected_text(self):
        parts = []
        for i, row in enumerate(self.rows):
            span = self.selection(i)
            if span:
                if parts:
                    parts.append(row.separator)
                parts.append(fragment_list_to_text(row)[span])
        return "".join(parts)

    def line(self, i):
        row = self.rows[i]
        span = self.selection(i)
        if span:
            row = explode_text_fragments(row)
            row[span] = [(style + " reverse", char) for style, char in row[span]]
        # Give blank lines and the position after the last character a mouse target.
        return [*row, ("", " ")]

    def create_content(self, width, height):
        # Keep the text under the pointer stable while new messages arrive.
        if self.start is None:
            rows = self.render(width, height) or [[]]
            self.rows = [row if isinstance(row, Row) else Row(row) for row in rows]
        return UIContent(get_line=self.line, line_count=len(self.rows), show_cursor=False)
