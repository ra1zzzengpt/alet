"""Searchable inline menus above the prompt. No credentials in the chat buffer."""

import asyncio
import shutil
import time

from prompt_toolkit.application import run_in_terminal
from prompt_toolkit.filters import Condition
from prompt_toolkit.layout import Window
from prompt_toolkit.layout.controls import FormattedTextControl

from .control import COMMANDS
from .profiles import catalog, login, login_args
from .store import clip


class Menus:
    def setup_menus(self):
        self.menu = None
        self.selected = 0
        self.dismissed = False
        self.editor.buffer.on_text_changed += self.changed
        active = Condition(lambda: self.menu is not None or bool(self.options()))
        self.suggestions = Window(
            FormattedTextControl(self.menu_text),
            height=self.menu_height,
            style="class:bar",
            dont_extend_height=True,
        )
        for key, step in [("up", -1), ("down", 1)]:
            self.kb.add(key, filter=active)(lambda e, d=step: self.select(d))

        @self.kb.add("tab", filter=active)
        def complete(e):
            choices = self.options()
            if not choices:
                return
            if self.menu:
                self.editor.buffer.validate_and_handle()
            else:
                self.fill(choices[self.selected % len(choices)][0] + " ")

    def fill(self, text):
        buf = self.editor.buffer
        buf.text = text
        buf.cursor_position = len(text)

    def changed(self, _):
        self.selected = 0
        self.dismissed = False

    def select(self, delta):
        self.selected = (self.selected + delta) % max(1, len(self.options()))

    def options(self):
        text = self.editor.text.lower()
        if self.menu:
            choices = self.menu["choices"]
            if not text:
                return choices
            matches = [(k, v) for k, v in choices if text in k.lower() or text in v.lower()]
            matches.sort(
                key=lambda item: (item[0].lower() != text, not item[0].lower().startswith(text))
            )
            if self.menu["kind"] == "pick_model" and not any(k.lower() == text for k, _ in matches):
                matches.append((self.editor.text.strip(), "Ввести точный ID вручную"))
            return matches
        if self.dismissed or " " in text:
            return []
        if text.startswith("/"):
            return [("/" + k, v) for k, v in COMMANDS.items() if k.startswith(text[1:])]
        if text.startswith("@"):
            return [
                ("@" + k, v["model"] or v["source"])
                for k, v in self.b.agents.items()
                if k.startswith(text[1:])
            ]
        return []

    def menu_height(self):
        opts = self.options()
        if not self.menu and not opts:
            return 0
        size = self.app.output.get_size().rows if hasattr(self, "app") else 24
        return min(max(2, size // 2), max(1, min(7, len(opts))) + 1)

    def menu_text(self):
        opts = self.options()
        if not self.menu and not opts:
            return []
        n = max(1, self.menu_height() - 1)
        idx = self.selected % max(1, len(opts))
        start = max(0, min(idx - n // 2, len(opts) - n))
        title = (
            self.menu["title"]
            if self.menu
            else "Команды"
            if self.editor.text.startswith("/")
            else "Направить агенту"
        )
        if self.menu and self.menu.get("loading"):
            title += "  ·  загружаю модели…"
        count = f"{idx + 1}/{len(opts)}" if opts else "—"
        rows = [("class:cyan", f"  {title}   "), ("class:dim", f"{count}   ↑↓  Enter  Esc")]
        if not opts:
            rows.append(("class:amber", "\n    Нет совпадений"))
        col = min(max(15, max((len(k) + 2 for k, _ in opts[start : start + n]), default=0)), 56)
        for i, (k, v) in enumerate(opts[start : start + n], start):
            chosen = i == idx
            rows.extend(
                [
                    ("", "\n"),
                    (
                        "class:chosen" if chosen else "class:title",
                        ("  › " if chosen else "    ") + f"{clip(k, col - 1):<{col}}",
                    ),
                    ("class:chosen" if chosen else "class:dim", " " + v + "  "),
                ]
            )
        return rows

    def show(self, kind, title, choices, **kw):
        self.menu = dict(kind=kind, title=title, choices=choices, **kw)
        self.selected = 0
        self.notice = ""

    def choose_model(self, source, agent=None, browse=False):
        spec = self.b.cfg["agents"][source]
        title = f"{agent or source} · модель"
        default = spec.get("model") or "настройка CLI"
        self.show(
            "pick_model",
            title,
            [("default", default)],
            source=source,
            agent=agent,
            browse=browse,
            loading=True,
        )
        menu = self.menu

        async def fetch():
            values = await asyncio.to_thread(catalog, source, spec, self.b.project)
            if self.menu is menu:
                menu["choices"].extend((v, "") for v in values if v != "default")
                menu["loading"] = False
                if not values:
                    menu["title"] += " · можно ввести ID"
                self.app.invalidate()

        self.app.create_background_task(fetch())

    def start_login(self, source):
        login_args(self.b, source)

        async def handoff():
            try:
                self.notice = await run_in_terminal(lambda: login(self.b, source), in_executor=True)
            except OSError as exc:
                self.notice = str(exc)
            self.notice_end = time.monotonic() + 7
            self.app.invalidate()

        self.app.create_background_task(handoff())

    def guided(self, cmd, arg):
        """Return true if the command has been handled by the picker."""
        if cmd in ("sessions", "switch", "load") and not arg:
            if cmd == "load":
                choices = [
                    (r["name"], "ведущий · " + r["lead"])
                    for r in self.b.rows("SELECT * FROM presets ORDER BY name")
                ]
                if not choices:
                    raise ValueError("Сначала сохрани состав: /save имя")
                self.show("load", "Заменить состав", choices)
            else:
                rows = self.b.rows("""SELECT s.*, (SELECT count(*) FROM jobs j WHERE j.sid=s.id) AS total,
                      (SELECT title FROM jobs j WHERE j.sid=s.id ORDER BY id LIMIT 1) AS topic
                      FROM sessions s ORDER BY id DESC""")
                self.show(
                    "switch",
                    "Открыть сессию",
                    [
                        (
                            str(r["id"]),
                            f"{'◆ ' if self.b.sid == r['id'] else ''}{r['title']}  ·  {r['total']} задач  {clip(r['topic'] or '', 55)}",
                        )
                        for r in rows
                    ],
                )
            return True
        if self.b.demo and cmd in ("login", "add", "model", "models"):
            raise ValueError("В демо фиксированная команда · запусти alet без --demo")
        if cmd in ("login", "add", "models") and not arg:
            choices = [
                (k, v.get("title", k) + ("" if shutil.which(v["cmd"][0]) else "  · нет CLI"))
                for k, v in self.b.cfg["agents"].items()
                if cmd != "login" or v.get("login")
            ]
            if not choices:
                raise ValueError("В демо нет авторизации")
            self.show(
                cmd,
                {
                    "login": "Войти через CLI",
                    "add": "Добавить · источник",
                    "models": "Модели · источник",
                }[cmd],
                choices,
            )
            return True
        if cmd in ("model", "remove", "lead", "off", "on", "role", "clone") and not arg:
            agents = self.b.agents
            if not agents:
                raise ValueError("Команда пуста · /add")
            self.show(cmd, COMMANDS[cmd], [(k, v["model"] or v["source"]) for k, v in agents.items()])
            return True
        if cmd == "login":
            self.start_login(arg)
            return True
        if cmd in ("add", "model", "models") and len(arg.split()) == 1:
            name = arg.removeprefix("@")
            source = self.b.members.get(name, {}).get("source") if cmd == "model" else name
            if source not in self.b.cfg["agents"]:
                raise ValueError("Нет такого подключения или агента")
            self.choose_model(source, name if cmd == "model" else None, browse=cmd == "models")
            return True
        return False

    def resolve(self, cmd, arg):
        """Use the selected value, not any unrelated prompt text."""
        choices = self.options()
        if self.menu:
            if not choices:
                raise ValueError("Нет совпадений · Esc отменить")
            choice = choices[self.selected % len(choices)][0]
            menu = self.menu
            self.menu = None
            cmd, arg = menu["kind"], choice
            if cmd == "pick_model":
                if menu.get("browse"):
                    self.fill(f"/add {menu['source']} {choice}")
                    return None
                cmd = "model" if menu["agent"] else "add"
                arg = f"{menu['agent'] or menu['source']} {choice}"
            elif cmd == "role":
                self.fill("/role " + arg + " ")
                return None
        elif choices:
            key = choices[self.selected % len(choices)][0]
            if key.startswith("@"):
                self.fill(key + " ")
                return None
            cmd = key[1:]
        return cmd, arg
