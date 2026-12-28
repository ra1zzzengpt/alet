"""Terminal views shared by the sidebar, tabs and the chat."""

import re
import time
from functools import partial

from prompt_toolkit.utils import get_cwidth

from .clicks import Row, button
from .context import bar, samples
from .control import stamp
from .store import PHASES, STATES, clean, clip


def part(style, text):
    return ("class:" + style if style else "", text)


def styled(text, base=""):
    """Minimal inline emphasis, with terminal-width wrapping done by the caller."""
    fragments = []
    for i, chunk in enumerate(re.split(r"(\*\*[^*]+\*\*|`[^`]+`)", text)):
        if i % 2:
            fragments.append(
                part("title", chunk[2:-2]) if chunk.startswith("**") else part("code", chunk[1:-1])
            )
        else:
            fragments.append(part(base, chunk))
    return fragments


class Panels:
    def header(self):
        b = self.b
        session = b.session
        running = b.one(
            "SELECT count(*) FROM steps WHERE state='running' AND job IN (SELECT id FROM my_jobs)"
        )[0]
        pending = b.one("SELECT count(*) FROM my_jobs WHERE state='queued'")[0]
        paused = b.paused
        cols = self.app.output.get_size().columns
        return [
            button("brand", "  ◢ alet  " if not b.demo else "  ◢ DEMO  ", lambda: self.navigate("log")),
            part("title", "  " + clip(clean(b.project.name), 18)),
            part("split", " / "),
            button(
                "cyan",
                clip(clean(session["title"]), 22 if cols >= 90 else 12) + " ▾ ",
                lambda: self.click_command("sessions"),
            ),
            button(
                "amber" if paused else "dim",
                "   ▶ продолжить  " if paused else "   Ⅱ пауза  ",
                lambda: self.click_command("resume" if paused else "pause"),
            ),
            part("dim", f"  {running} в работе · {pending} в очереди"),
        ]

    def tabs(self):
        items = [("log", "Чат"), ("jobs", "Задачи"), ("team", "Команда"), ("help", "Помощь")]
        parts = [
            button("tab" if self.page == key else "dim", f"  {title}  ", partial(self.navigate, key))
            for key, title in items
        ]
        parts += [
            button("cyan", "  ＋ Агент  ", partial(self.click_command, "add")),
            button("dim", " Сессии ▾  ", partial(self.click_command, "sessions")),
            button("dim", " Войти  ", partial(self.click_command, "login")),
        ]
        if self.job:
            parts.append(button("amber", f"  #{self.job} × ", partial(self.navigate, "log")))
        return parts

    def agent_rows(self, width, full=False):
        agents = self.b.agents
        observations = samples(self.b)
        busy = {
            t["agent"]: t
            for t in self.b.rows(
                "SELECT * FROM steps WHERE state='running' AND job IN (SELECT id FROM my_jobs)"
            )
        }
        rows = [
            Row(
                [
                    part("title", "  КОМАНДА  "),
                    part("dim", str(len(agents))),
                    part("cyan", "     + добавить"),
                ],
                partial(self.click_command, "add"),
            )
        ]
        for name, state in self.b.roster().items():
            spec = agents[name]
            task = busy.get(name)
            sample = observations.get(name)
            action = partial(self.agent_menu, name)
            if task:
                seconds = max(0, int(time.time() - task["started"]))
                state = f"{PHASES[task['phase']]} {seconds // 60}:{seconds % 60:02}"
            mark = "◆" if name == self.b.lead else "●" if task else "·"
            color = "amber" if task else "dim" if state != "готов" else "title"
            rows.append(
                Row(
                    [
                        part(color, f"  {mark} {clip(name, 13):<14}"),
                        part("amber" if task else "dim", state),
                    ],
                    action,
                )
            )
            model = spec["model"] or spec["source"] + " · default"
            rows.append(Row([part("dim", "    " + clip(model, width - 5))], action))
            if task and sample and sample["step"] != task["id"]:
                sample = None
            hue, label = bar(self.b, spec, sample, task is not None)
            rows.append(Row([part(hue, "    " + label)], action))
            if full:
                rows.append(Row([part("dim", "    " + clip(spec["role"], width - 5))], action))
                rows.append([])
        if full:
            rows.append([part("dim", "  ctx — текущий запрос · last — последний запуск")])
            rows.append([part("dim", "  ≈ оценка текста поручения · ? лимит не передан")])
        return rows

    def sidebar(self, width, height):
        rows = self.agent_rows(width)
        rows.extend([[], Row([part("title", "  ЗАДАЧИ  ›")], partial(self.navigate, "jobs"))])
        jobs = self.b.rows(
            "SELECT * FROM my_jobs ORDER BY state IN ('running','stopping') DESC, id DESC LIMIT 10"
        )
        for j in jobs:
            state = j["state"]
            color = {"failed": "red", "running": "amber", "done": "cyan"}.get(state, "dim")
            action = partial(self.job_menu, j["id"])
            rows.extend(
                [
                    Row([part(color, f"  #{j['id']}  {STATES[state]}")], action),
                    Row([part("dim", "  " + clip(clean(j["title"]), width - 4))], action),
                ]
            )
        if not jobs:
            rows.append([part("dim", "  Пока пусто")])
        self.side_scroll = max(0, min(self.side_scroll, len(rows) - height))
        return rows[self.side_scroll : self.side_scroll + height]

    def welcome(self, width):
        b = self.b
        rows = [
            [],
            [
                part("cyan", "    ▄██▄    "),
                part("title", "alet  "),
                part("dim", "/  Agent tool from Let"),
            ],
            [part("cyan", "   ██  ██   "), part("dim", clip(str(b.project), max(10, width - 14)))],
            [part("cyan", "  ██▀▀▀▀██  "), part("user", "◆ " + b.lead if b.lead else "Новая команда")],
            [],
        ]
        if not b.members:
            items = [
                ("add", "＋  Добавить агента", "CLI и модель"),
                ("login", "↗  Войти", "через родной CLI"),
                ("load", "◇  Загрузить состав", "сохранённые команды"),
                ("sessions", "◷  Сессии", "продолжить разговор"),
            ]
            for cmd, title, subtitle in items:
                rows.append(
                    Row(
                        [part("user", f"  ┃  {title:<24}"), part("dim", subtitle)],
                        partial(self.click_command, cmd),
                    )
                )
            rows.extend([[], [part("dim", "  Первый агент станет ведущим. Не вводи ключи в чат.")]])
        else:
            rows.append([part("title", "  Напиши задачу команде или выбери @агента.")])
            if width < 72 or self.app.output.get_size().columns < 96:
                rows += self.agent_rows(width)
            rows.append(
                [
                    part(
                        "dim",
                        "  Демо без запросов к моделям."
                        if b.demo
                        else "  /save имя — сохранить состав. Действуют тарифы CLI.",
                    )
                ]
            )
        return rows

    def event_rows(self, e, width, wrap):
        kind = e["kind"]
        body = e["body"]
        who = e["who"]
        tag = f"#{e['job']}  " if e["job"] else ""
        color = {
            "request": "user",
            "result": "cyan",
            "error": "red",
            "note": "amber",
            "start": "amber",
            "tool": "dim",
        }.get(kind, "title")
        action = partial(self.job_menu, e["job"]) if e["job"] else None
        if kind in ("tool", "start", "progress"):
            action = self.cycle
        title = f"  {tag}{who}  "
        if kind in ("start", "info", "tool") and get_cwidth(title) < width - 12:
            lead = {"start": "▸ ", "info": "· ", "tool": "  "}[kind]
            rows = [
                Row(
                    [part("dim", title), part(color, lead + clip(body, width - get_cwidth(title) - 3))],
                    action,
                )
            ]
        else:
            rows = [
                [],
                Row(
                    [
                        part(color, ("  ┃ " if kind == "request" else "  ✦ ") + who),
                        part("dim", f"   {tag}{stamp(e['ts'])}"),
                    ],
                    action,
                ),
            ]
            code = False
            for paragraph in body.split("\n"):
                if paragraph.startswith("```"):
                    code = not code
                    rows.append([part("split", "    ─── " + paragraph[3:])])
                    continue
                heading = paragraph.startswith(("# ", "## ", "### "))
                if heading:
                    paragraph = paragraph.lstrip("# ")
                for line in wrap(paragraph, max(1, width - 6)):
                    if kind == "request":
                        rows.append([part("user", "  ┃ " + line)])
                    elif code:
                        rows.append([part("code", "    " + line)])
                    else:
                        rows.append(
                            [
                                part("", "    "),
                                *styled(
                                    line,
                                    "title" if heading else color if kind in ("note", "error") else "",
                                ),
                            ]
                        )
        if self.level == 2 and e["detail"]:
            rows.extend(
                [part("code", "    " + ("$ " if i == 0 else "  ") + line)]
                for i, line in enumerate(wrap(e["detail"], max(1, width - 7)))
            )
        return rows

    def footer(self):
        mode = ("Сводка", "Действия", "Команды")[self.level]
        return [
            button("cyan", f"  F5 {mode} ▾  ", self.cycle),
            button("dim", " / Команды  ", self.palette),
            button("dim", " Состав  ", partial(self.click_command, "load")),
            button("dim", " F6 мышь  ", self.toggle_mouse),
            button("dim", " Ctrl+D выход  ", self.app.exit),
        ]
