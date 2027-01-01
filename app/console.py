"""Fullscreen client. The scheduler does not share the lifetime of the terminal."""

import sqlite3
import time
from functools import lru_cache, partial

from prompt_toolkit import Application
from prompt_toolkit.application import get_app_session
from prompt_toolkit.filters import Condition
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout import ConditionalContainer, HSplit, Layout, VSplit, Window
from prompt_toolkit.layout.controls import FormattedTextControl
from prompt_toolkit.mouse_events import MouseButton, MouseEventType
from prompt_toolkit.output import ColorDepth
from prompt_toolkit.styles import Style
from prompt_toolkit.utils import get_cwidth
from prompt_toolkit.widgets import TextArea

from .avatars import AVATAR_STYLES, kitty_logos
from .chat import SPEAKER_STYLES, part
from .clicks import Panel, Row, button, clicked
from .clipboard import copy_text, paste_image
from .control import command, job_lines, number
from .menus import Menus
from .panels import Panels
from .store import clip

# Use only the neutral ramp, including selected rows, warnings and inline code.
THEME = {
    **AVATAR_STYLES,
    **SPEAKER_STYLES,
    "": "bg:#101010 #e0e0e0",
    "request": "#fafafa bold",
    "activity": "#c2c2c2",
    "muted": "#949494",
    "errorbody": "#ffffff",
    "bar": "bg:#1c1c1c #dfdfdf",
    "brand": "bg:#f4f4f4 #101010 bold",
    "dim": "#a4a4a4",
    "user": "#ffffff bold",
    "accent": "#eeeeee bold",
    "focus": "#ffffff bold underline",
    "alert": "bg:#eeeeee #121212 bold",
    "input": "bg:#1c1c1c #fafafa",
    "side": "bg:#161616",
    "split": "#535353",
    "title": "#f6f6f6 bold",
    "chosen": "bg:#e4e4e4 #161616 bold",
    "tab": "bg:#353535 #ffffff bold",
    "code": "bg:#262626 #f0f0f0",
    "footer": "bg:#171717 #b2b2b2",
}
STYLE = Style.from_dict(THEME)


@lru_cache(maxsize=256)
def wrap(text, width):
    """Return (separator before line, displayed line) pairs for lossless copying."""
    lines = []
    for paragraph in text.split("\n"):
        start = 0
        separator = "\n"
        while start < len(paragraph):
            end = start
            used = 0
            while end < len(paragraph):
                used += get_cwidth(paragraph[end])
                if used > width:
                    break
                end += 1
            if end == len(paragraph):
                break
            split = paragraph.rfind(" ", start, end + 1)
            if split > start:
                lines.append((separator, paragraph[start:split]))
                separator = " "
                start = split + 1
            else:
                end = max(start + 1, end)
                lines.append((separator, paragraph[start:end]))
                separator = ""
                start = end
        lines.append((separator, paragraph[start:]))
    return lines


class Console(Panels, Menus):
    def __init__(self, board):
        self.b = board
        self.logos = kitty_logos(get_app_session().output)
        self.sync_speakers()
        self.page, self.job, self.scroll = "log", None, 0
        self.height = 15
        self.mouse = True
        self.pressed = None
        # First visible (event ID, wrapped line) and its pinned copy while reading.
        self.top = self.anchor = None
        self.notice = ""
        self.notice_end = 0
        self.kb = KeyBindings()
        self.images = []
        self.editor = TextArea(
            multiline=False,
            height=1,
            wrap_lines=False,
            style="class:input",
            prompt=self.input_prompt,
            accept_handler=self.submit,
        )
        self.editor.buffer.on_text_changed += self._clear_notice
        self.level = self.side_scroll = 0
        self.setup_keys()
        self.setup_menus()
        wide = Condition(lambda: self.app.output.get_size().columns >= 96)
        side = ConditionalContainer(
            VSplit(
                [
                    Window(width=1, char="│", style="class:split"),
                    Window(Panel(self.sidebar, self.move_side, self.copy), width=35, style="class:side"),
                ]
            ),
            filter=wide,
        )
        layout = HSplit(
            [
                Window(FormattedTextControl(self.header), height=1, style="class:bar"),
                Window(FormattedTextControl(self.tabs), height=1),
                VSplit([Window(Panel(self.content, self.move, self.copy)), side]),
                Window(FormattedTextControl(self.status), height=1),
                self.suggestions,
                Window(height=1, char="─", style="class:split"),
                VSplit(
                    [
                        self.editor,
                        Window(
                            FormattedTextControl(self.send_button),
                            width=16,
                            height=1,
                            style="class:input",
                        ),
                    ]
                ),
                Window(height=1, char="─", style="class:split"),
                Window(FormattedTextControl(self.footer), height=1, style="class:footer"),
            ]
        )
        self.app = Application(
            layout=Layout(layout, focused_element=self.editor),
            full_screen=True,
            color_depth=ColorDepth.TRUE_COLOR if self.logos else None,
            style=STYLE,
            key_bindings=self.kb,
            refresh_interval=0.5,
            mouse_support=Condition(lambda: self.mouse),
        )

        # A release over another control must not click a button (e.g. Send).
        for control in self.app.layout.find_all_controls():
            control.mouse_handler = partial(self.route_mouse, control, control.mouse_handler)

    def route_mouse(self, control, handle, mouse_event):
        if mouse_event.event_type in (MouseEventType.SCROLL_UP, MouseEventType.SCROLL_DOWN):
            self.cancel_drag()
        elif mouse_event.button == MouseButton.LEFT:
            if mouse_event.event_type == MouseEventType.MOUSE_DOWN:
                self.cancel_drag()
                self.pressed = control
            elif self.pressed is not control:
                if clicked(mouse_event):
                    self.cancel_drag()
                return NotImplemented
            elif clicked(mouse_event):
                self.pressed = None
        result = handle(mouse_event)
        if control is self.editor.control and clicked(mouse_event):
            doc = self.editor.document
            if doc.selection:
                self.copy(doc.cut_selection()[1].text)
        return result

    def cancel_drag(self):
        if isinstance(self.pressed, Panel):
            self.pressed.start = None
        self.pressed = None

    def copy(self, text):
        if text:
            self.notice = copy_text(text, self.app.output)
            self.notice_end = time.monotonic() + 2

    def input_prompt(self):
        prefix = [part("accent", "  ❯ ")]
        if self.images and not self.menu:
            count = len(self.images)
            prefix.append(part("focus", f"[{count} image{'s' if count > 1 else ''}] "))
        return prefix

    def attach_image(self):
        try:
            if self.menu or self.editor.text.lstrip().startswith("/"):
                raise ValueError("Paste images in a task, not a command or menu")
            if len(self.images) >= 8:
                raise ValueError("Up to 8 images per task")
            self.images.append(paste_image())
            self.notice = "Image attached · F8 to remove last image"
        except ValueError as exc:
            self.notice = str(exc)
        self.notice_end = time.monotonic() + 4

    def _clear_notice(self, _):
        if self.editor.text:
            self.notice = ""

    def send_button(self):
        return [
            button(
                "accent",
                "  ↵ Select  " if self.menu else "  ↵ Send  ",
                self.editor.buffer.validate_and_handle,
            )
        ]

    def move_side(self, lines):
        self.side_scroll = max(0, self.side_scroll + lines)

    def navigate(self, page):
        if self.menu:
            self.cancel_menu()
        self.page_to(page)

    def cycle(self):
        self.level = (self.level + 1) % 3
        self.page_to("log", self.job)

    def toggle_mouse(self):
        self.cancel_drag()
        self.mouse = not self.mouse
        self.notice = (
            "Mouse enabled" if self.mouse else "Terminal selection enabled · F6 to restore clicks"
        )
        self.notice_end = time.monotonic() + 4

    def palette(self):
        self.begin_click()
        self.fill("/")

    def content(self, width, height):
        self.height = height
        self.sync_speakers()
        rows = []
        w = max(1, width - 5)

        def add(text, color="", margin="  "):
            for sep, line in wrap(text, w):
                rows.append(Row([part(color, margin + line)], prefix=len(margin), separator=sep))

        if self.page == "team":
            rows = self.agent_rows(width, True)
        elif self.page == "jobs":
            for line in job_lines(self.b, self.job):
                if line.startswith("#") and line.split()[0][1:].isdigit():
                    num = int(line.split()[0][1:])
                    rows.append(
                        Row([part("user", "  " + clip(line, w))], lambda n=num: self.job_menu(n))
                    )
                else:
                    add(line)
        elif self.page != "log":
            for line in command(self.b, self.page).splitlines():
                add(line, "accent" if line.isupper() else "")
        else:
            anchor_id = self.anchor[0] if self.anchor is not None else None
            events = self.b.event_window(self.job, anchor_id, height + abs(self.scroll) + 1, self.level)
            positions = []
            at = 0
            if not events:
                rows = self.welcome(width)
            for e in events:
                first = len(rows)
                rows.extend(self.event_rows(e, width, wrap))
                size = len(rows) - first
                positions.extend((e["id"], offset) for offset in range(size))
                if e["id"] == anchor_id:
                    at = first + min(self.anchor[1], size - 1)
            if events:
                bottom = max(0, len(rows) - height)
                start = bottom if self.anchor is None else min(bottom, max(0, at + self.scroll))
                self.top = positions[start]
                self.anchor = self.top if start < bottom else None
                self.scroll = 0
                return rows[start : start + height]
            self.top = self.anchor = None
        self.scroll = min(max(0, len(rows) - height), max(0, self.scroll))
        return rows[self.scroll : self.scroll + height]

    def move(self, lines):
        if self.page == "log" and self.anchor is None and self.top is not None:
            if lines >= 0:
                return
            self.anchor = self.top
        self.scroll += lines
        self.notice = ""

    def jump(self, end):
        self.notice = ""
        self.scroll = 0
        self.anchor = None
        if self.page == "log":
            if not end and self.top is not None:
                self.anchor = (0, 0)
        elif end:
            self.scroll = 10**9

    def status(self):
        if self.notice and time.monotonic() < self.notice_end:
            return [part("focus", "  " + self.notice)]
        if self.menu:
            return [part("dim", "  Type to filter · Enter to select · Esc to close")]
        if self.images:
            return [part("focus", f"  Images: {len(self.images)}/8 · Ctrl+V add · F8 remove last")]
        if self.b.stalled():
            return [part("alert", "  Worker not responding · check processes, then /resume")]
        if self.anchor is not None:
            return [part("focus", "  ↑ Reading history · Ctrl+End to follow new messages")]
        if self.scroll:
            return [part("focus", "  ↕ scrolling · Ctrl+Home to jump to the top")]
        return [
            part("split", "  ── "),
            part(
                "dim",
                "Type a task, @agent or / for commands · Ctrl+V paste image"
                if self.b.lead
                else "/add  connect an agent    /sessions  open a conversation",
            ),
        ]

    def page_to(self, page, job=None):
        self.cancel_drag()
        self.page, self.job, self.scroll = page, job, 0
        self.side_scroll = 0
        self.top = self.anchor = None
        self.notice = ""

    def submit(self, buffer):
        text = buffer.text.strip()
        if not text and not self.menu and not self.images:
            return False
        cmd, arg = "send", text
        if text.startswith("/"):
            parts = text[1:].split(maxsplit=1)
            cmd = parts[0] if parts else "help"
            arg = parts[1] if len(parts) > 1 else ""
        try:
            resolved = self.resolve(cmd, arg)
            if not resolved:
                return True
            cmd, arg = resolved
            if cmd == "dismiss":
                return False
            if self.guided(cmd, arg):
                return False
            if cmd in ("quit", "exit", "q"):
                self.app.exit()
            elif cmd in ("sources", "presets", "help", "jobs", "team", "config"):
                self.page_to(cmd)
            elif cmd in ("log", "show"):
                n = number(arg) if arg or cmd == "show" else None
                if n:
                    self.b.job(n)
                self.page_to("log" if cmd == "log" else "jobs", n)
            else:
                sid = self.b.sid
                msg = command(self.b, cmd, arg, images=self.images if cmd == "send" else ())
                if cmd == "send" or self.b.sid != sid:
                    self.images.clear()
                self.page_to("log")
                self.notice = msg
        except (ValueError, OSError, sqlite3.Error) as exc:
            self.notice = "Error: " + str(exc)
            self.notice_end = time.monotonic() + 7
            if self.draft is not None:
                self.restore_draft()
            return True
        self.notice_end = time.monotonic() + 4
        return False

    def setup_keys(self):
        for key, page in [
            ("f1", "help"),
            ("f2", "log"),
            ("f3", "jobs"),
            ("f4", "team"),
        ]:
            self.kb.add(key)(lambda e, p=page: self.navigate(p))

        for key, direction in (("pageup", -1), ("pagedown", 1)):
            self.kb.add(key)(lambda e, d=direction: self.move(d * max(1, self.height - 2)))
        for key, lines in (("c-up", -1), ("c-down", 1), ("<scroll-up>", -3), ("<scroll-down>", 3)):
            self.kb.add(key)(lambda e, n=lines: self.move(n))
        self.kb.add("c-home")(lambda e: self.jump(False))
        self.kb.add("c-end")(lambda e: self.jump(True))

        @self.kb.add("escape")
        def back(e):
            if self.menu or self.draft is not None:
                self.cancel_menu()
            elif self.options():
                self.dismissed = True
            else:
                self.page_to("log")

        self.kb.add("f5")(lambda e: self.cycle())
        self.kb.add("f6")(lambda e: self.toggle_mouse())

        self.kb.add("c-v")(lambda e: self.attach_image())
        self.kb.add("f7")(lambda e: self.attach_image())

        @self.kb.add("f8")
        def remove_image(e):
            if self.images:
                self.images.pop()
                self.notice = ""

        @self.kb.add("c-c")
        def clear(e):
            self.menu = self.draft = None
            self.images.clear()
            self.editor.buffer.reset()
            self.notice = ""

        @self.kb.add("c-d")
        def leave(e):
            e.app.exit()


def run(board):
    Console(board).app.run()
