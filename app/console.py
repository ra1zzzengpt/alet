"""Fullscreen client. The scheduler does not share the lifetime of the terminal."""

import sqlite3
import time
from functools import lru_cache

from prompt_toolkit import Application
from prompt_toolkit.filters import Condition
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout import ConditionalContainer, HSplit, Layout, VSplit, Window
from prompt_toolkit.layout.controls import FormattedTextControl, UIContent, UIControl
from prompt_toolkit.mouse_events import MouseEventType
from prompt_toolkit.styles import Style
from prompt_toolkit.utils import get_cwidth
from prompt_toolkit.widgets import TextArea

from .control import HELP, command, job_lines, number, stamp, team_lines
from .menus import Menus
from .store import PHASES, STATES, clean, clip

STYLE = Style.from_dict(
    {
        "": "bg:#10151e #dbe5f4",
        "bar": "bg:#1b2636 #cdd9ed",
        "brand": "bg:#68e0c3 #102526 bold",
        "dim": "#8194ae",
        "user": "#98baff bold",
        "cyan": "#68e0c3 bold",
        "amber": "#ffc472",
        "red": "#ff8895 bold",
        "input": "bg:#182331 #f0f5ff",
        "side": "bg:#141d2a",
        "split": "#2d4056",
        "title": "#acc3ec bold",
        "chosen": "bg:#385471 #ffffff bold",
        "footer": "bg:#182331 #99adc7",
    }
)


def part(style, value):
    return ("class:" + style if style else "", value)


@lru_cache(maxsize=256)
def wrap(text, width):
    lines = []
    for paragraph in text.split("\n"):
        start = 0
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
                lines.append(paragraph[start:split])
                start = split + 1
            else:
                end = max(start + 1, end)
                lines.append(paragraph[start:end])
                start = end
        lines.append(paragraph[start:])
    return lines


class Panel(UIControl):
    def __init__(self, render, move):
        self.render = render
        self.move = move

    def mouse_handler(self, mouse_event):
        if mouse_event.event_type == MouseEventType.SCROLL_UP:
            self.move(-3)
        elif mouse_event.event_type == MouseEventType.SCROLL_DOWN:
            self.move(3)
        else:
            return NotImplemented

    def create_content(self, width, height):
        rows = self.render(width, height) or [[]]
        return UIContent(get_line=lambda i: rows[i], line_count=len(rows), show_cursor=False)


class Console(Menus):
    def __init__(self, board):
        self.b = board
        self.page, self.job, self.scroll = "log", None, 0
        self.height = 15
        self.mouse = True
        # First visible (event ID, wrapped line) and its pinned copy while reading.
        self.top = self.anchor = None
        self.notice = ""
        self.notice_end = 0
        self.kb = KeyBindings()
        self.editor = TextArea(
            multiline=False,
            height=1,
            wrap_lines=False,
            style="class:input",
            prompt=[part("cyan", "  ❯ ")],
            accept_handler=self.submit,
        )
        self.level = 0
        self.setup_keys()
        self.setup_menus()
        wide = Condition(lambda: self.app.output.get_size().columns >= 96)
        side = ConditionalContainer(
            VSplit(
                [
                    Window(width=1, char="│", style="class:split"),
                    Window(Panel(self.sidebar, self.move), width=29, style="class:side"),
                ]
            ),
            filter=wide,
        )
        layout = HSplit(
            [
                Window(FormattedTextControl(self.header), height=1, style="class:bar"),
                Window(FormattedTextControl(self.tabs), height=1),
                VSplit([Window(Panel(self.content, self.move)), side]),
                Window(FormattedTextControl(self.status), height=1),
                self.suggestions,
                self.editor,
                Window(FormattedTextControl(self.footer), height=1, style="class:footer"),
            ]
        )
        self.app = Application(
            layout=Layout(layout, focused_element=self.editor),
            full_screen=True,
            style=STYLE,
            key_bindings=self.kb,
            refresh_interval=0.5,
            mouse_support=Condition(lambda: self.mouse),
        )

    def header(self):
        mode = "ДЕМО" if self.b.demo else "alet"
        state = "Ⅱ пауза" if self.b.paused else "● очередь открыта"
        active = self.b.one(
            "SELECT count(*) FROM steps WHERE state='running' AND job IN (SELECT id FROM my_jobs)"
        )[0]
        queued = self.b.one("SELECT count(*) FROM my_jobs WHERE state='queued'")[0]
        return [
            part("brand", f"  {mode}  "),
            part("title", "  " + clean(self.b.project.name)),
            part("dim", "  /  "),
            part("cyan", f"№{self.b.sid}  ·  " + ("◆ " + self.b.lead if self.b.lead else "нет агентов")),
            part("amber" if self.b.paused else "dim", "    " + state),
            part("", f"   в работе {active}   ждут {queued}"),
        ]

    def tabs(self):
        items = [
            ("log", "F2  Лента"),
            ("jobs", "F3  Задания"),
            ("team", "F4  Команда"),
            ("help", "F1  Справка"),
        ]
        label = "   #" + str(self.job) if self.job else ""
        return [part("cyan" if k == self.page else "dim", "  " + v + "  ") for k, v in items] + [
            part("amber", label)
        ]

    def sidebar(self, width, height):
        rows = [[], [part("title", "  УЧАСТНИКИ")], []]
        busy = {
            s["agent"]: s
            for s in self.b.rows(
                "SELECT * FROM steps WHERE state='running' AND job IN (SELECT id FROM my_jobs)"
            )
        }
        agents = self.b.agents
        if not agents:
            rows.append([part("cyan", "  + /add  агент")])
        for name, state in self.b.roster().items():
            if state == "выкл":
                continue
            task = busy.get(name)
            label = "◆ " if name == self.b.lead else "· "
            rows.append(
                [
                    part("cyan" if task else "", f"  {label}{clip(name, 13):<14}"),
                    part("amber" if task else "dim", PHASES[task["phase"]] if task else state),
                ]
            )
            spec = agents[name]
            rows.append(
                [part("dim", "    " + clip(spec["model"] or spec["source"] + " · default", width - 5))]
            )
            if task:
                elapsed = int(time.time() - task["started"])
                rows.append([part("dim", f"    #{task['job']} · {elapsed // 60:02}:{elapsed % 60:02}")])
        rows += [[], [part("title", "  ПОСЛЕДНИЕ ЗАДАНИЯ")], []]
        jobs = self.b.rows(
            "SELECT * FROM my_jobs ORDER BY state IN ('running','stopping') DESC, id DESC LIMIT 10"
        )
        for j in jobs:
            state = j["state"]
            color = {"failed": "red", "running": "amber", "done": "cyan"}.get(state, "dim")
            rows += [
                [part(color, f"  #{j['id']}  {STATES[state]}")],
                [part("dim", "  " + clip(clean(j["title"]), width - 4))],
                [],
            ]
        if not jobs:
            rows.append([part("dim", "  Очередь пуста")])
        return rows[:height]

    def content(self, width, height):
        self.height = height
        rows = []
        w = max(1, width - 5)

        def add(text, color="", margin="  "):
            rows.extend([[part(color, margin + line)] for line in wrap(text, w)])

        if self.page != "log":
            sources = {
                "sources": lambda: command(self.b, "sources").splitlines(),
                "presets": lambda: command(self.b, "presets").splitlines(),
                "help": lambda: HELP.splitlines(),
                "team": lambda: team_lines(self.b),
                "jobs": lambda: job_lines(self.b, self.job),
                "config": lambda: command(self.b, "config").splitlines(),
            }
            rows.append([])
            for line in sources[self.page]():
                for segment in line.splitlines():
                    add(segment, "cyan" if segment.startswith(("#", "◆")) or segment.isupper() else "")
        else:
            anchor_id = self.anchor[0] if self.anchor is not None else None
            events = self.b.event_window(self.job, anchor_id, height + abs(self.scroll) + 1, self.level)
            positions = []
            at = 0
            if not events:
                rows += [[], []]
                add("◆  alet   /   Agent tool from Let", "cyan")
                add(f"{self.b.project}   ·   {self.b.session['title']}", "dim")
                rows.append([])
                if not self.b.members:
                    add("/add       Подключить агента и выбрать модель", "user")
                    add("/login     Войти через родной CLI, если нужно")
                    add("/load      Загрузить сохранённую команду")
                    add("/sessions  Вернуться к предыдущему разговору")
                    rows.append([])
                    add("Первый агент станет ведущим. Пароли и ключи в чат не вводи.", "dim")
                else:
                    add("Команда готова. Напиши задачу или обратись через @имя.", "title")
                    for line in team_lines(self.b):
                        add(line, "user")
                    rows.append([])
                    add(
                        "Симуляция без обращений к моделям."
                        if self.b.demo
                        else "Действуют тарифы провайдеров. /save имя — сохранить состав.",
                        "amber",
                    )
            for e in events:
                first = len(rows)
                kind = e["kind"]
                color = {
                    "request": "user",
                    "result": "cyan",
                    "error": "red",
                    "tool": "dim",
                    "note": "amber",
                    "start": "amber",
                }.get(kind, "title")
                tag = ("#" + str(e["job"]) + "  ") if e["job"] else ""
                author = e["who"]
                prefix = f"  {stamp(e['ts'])}  {tag}{author}  "
                if kind in ("tool", "info", "start") and get_cwidth(prefix) < width - 12:
                    rows.append(
                        [part("dim", prefix), part(color, clip(e["body"], width - len(prefix) - 2))]
                    )
                else:
                    rows += [[], [part("dim", "  " + stamp(e["ts"]) + "  " + tag), part(color, author)]]
                    add(e["body"], color if kind in ("error", "request", "note") else "", "    ")
                if self.level == 2 and e["detail"]:
                    add("$ " + e["detail"], "amber", "    ")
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
            return [part("amber", "  " + self.notice)]
        if self.menu:
            return [part("dim", "  Вводи для поиска · Enter выбрать · Esc отменить")]
        if self.b.stalled():
            return [part("red", "  Диспетчер не отвечает · проверь процессы, затем /resume")]
        if self.anchor is not None:
            return [part("amber", "  ↑ История · Ctrl+End к новым сообщениям")]
        if self.scroll:
            return [part("amber", "  ↕ прокрутка · Ctrl+Home в начало")]
        return [
            part("split", "  ── "),
            part(
                "dim",
                "Напиши задачу или / для команд"
                if self.b.lead
                else "/add  подключить агента    /sessions  открыть чат",
            ),
        ]

    def footer(self):
        mode = ("Сводка", "Действия", "Команды")[self.level]
        return [
            part("cyan", f"  F5 {mode}  "),
            part("", "  / подсказки   PgUp/Dn лента   F6 мышь   Ctrl+D выход"),
        ]

    def page_to(self, page, job=None):
        self.page, self.job, self.scroll = page, job, 0
        self.top = self.anchor = None
        self.notice = ""

    def submit(self, buffer):
        text = buffer.text.strip()
        if not text and not self.menu:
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
                msg = command(self.b, cmd, arg)
                self.page_to("log")
                self.notice = msg
        except (ValueError, OSError, sqlite3.Error) as exc:
            self.notice = "Ошибка: " + str(exc)
            self.notice_end = time.monotonic() + 7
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
            self.kb.add(key)(lambda e, p=page: self.page_to(p))

        for key, direction in (("pageup", -1), ("pagedown", 1)):
            self.kb.add(key)(lambda e, d=direction: self.move(d * max(1, self.height - 2)))
        for key, lines in (("c-up", -1), ("c-down", 1), ("<scroll-up>", -3), ("<scroll-down>", 3)):
            self.kb.add(key)(lambda e, n=lines: self.move(n))
        self.kb.add("c-home")(lambda e: self.jump(False))
        self.kb.add("c-end")(lambda e: self.jump(True))

        @self.kb.add("escape")
        def back(e):
            if self.menu:
                self.menu = None
                self.fill("")
            elif self.options():
                self.dismissed = True
            else:
                self.page_to("log")

        @self.kb.add("f5")
        def cycle(e):
            self.level = (self.level + 1) % 3
            self.page_to("log", self.job)

        @self.kb.add("f6")
        def toggle_mouse(e):
            self.mouse = not self.mouse
            self.notice = (
                "Прокрутка мышью включена"
                if self.mouse
                else "Мышь передана терминалу · F6 вернуть прокрутку"
            )
            self.notice_end = time.monotonic() + 4

        @self.kb.add("c-c")
        def clear(e):
            self.menu = None
            self.editor.buffer.reset()
            self.notice = ""

        @self.kb.add("c-d")
        def leave(e):
            e.app.exit()


def run(board):
    Console(board).app.run()
