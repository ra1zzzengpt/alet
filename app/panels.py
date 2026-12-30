"""Terminal views shared by the sidebar, tabs and the chat."""

import time
from functools import partial

from .chat import Chat, part
from .clicks import Row, button
from .context import bar, samples
from .store import PHASES, STATES, clean, clip


class Panels(Chat):
    def header(self):
        # Upload once on entering the full-screen buffer (also after login).
        if self.logos and self.app.renderer.last_rendered_screen is None:
            self.app.output.write_raw(self.logos)
        b = self.b
        session = b.session
        running = b.one(
            "SELECT count(*) FROM steps WHERE state='running' AND job IN (SELECT id FROM my_jobs)"
        )[0]
        pending = b.one("SELECT count(*) FROM my_jobs WHERE state='queued'")[0]
        paused = b.paused
        cols = self.app.output.get_size().columns
        return [
            button(
                "brand",
                "  >_ alet  " if not b.demo else "  >_ alet / demo  ",
                lambda: self.navigate("log"),
            ),
            part("title", "  " + clip(clean(b.project.name), 18)),
            part("split", " / "),
            button(
                "accent",
                clip(clean(session["title"]), 22 if cols >= 90 else 12) + " ▾ ",
                lambda: self.click_command("sessions"),
            ),
            button(
                "focus" if paused else "dim",
                "   ▶ Resume  " if paused else "   Ⅱ Pause  ",
                lambda: self.click_command("resume" if paused else "pause"),
            ),
            part(
                "dim",
                f"  {running} running · {pending} queued"
                if cols >= 84
                else f"  {running} run / {pending} wait",
            ),
        ]

    def tabs(self):
        items = [("log", "Chat"), ("jobs", "Jobs"), ("team", "Team"), ("help", "Help")]
        parts = [
            button("tab" if self.page == key else "dim", f"  {title}  ", partial(self.navigate, key))
            for key, title in items
        ]
        parts += [
            button("accent", "  + Agent  ", partial(self.click_command, "add")),
            button("dim", " Sessions ▾  ", partial(self.click_command, "sessions")),
            button("dim", " Sign in  ", partial(self.click_command, "login")),
        ]
        if self.job:
            parts.append(button("focus", f"  #{self.job} × ", partial(self.navigate, "log")))
        return parts

    def agent_rows(self, width, full=False):
        self.sync_speakers()
        agents = self.b.agents
        lead = self.b.lead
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
                    part("title", "  TEAM  "),
                    part("dim", str(len(agents))),
                    part("accent", "     + Add"),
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
            if name == lead and not task and state == "ready":
                state = "lead"
            color = self.speaker(name) if state in ("lead", "ready") or task else "dim"
            rows.append(
                Row(
                    [
                        part("", " "),
                        part(*self.avatar(name)),
                        part(color, f" {clip(name, 13):<14}"),
                        part("focus" if task else "dim", state),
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
            rows.append([part("dim", "  ctx — current request · last — last run")])
            rows.append([part("dim", "  ≈ prompt estimate · ? limit unknown")])
        return rows

    def sidebar(self, width, height):
        rows = self.agent_rows(width)
        rows.extend([[], Row([part("title", "  JOBS  ›")], partial(self.navigate, "jobs"))])
        jobs = self.b.rows(
            "SELECT * FROM my_jobs ORDER BY state IN ('running','stopping') DESC, id DESC LIMIT 10"
        )
        for j in jobs:
            state = j["state"]
            color = {"failed": "alert", "running": "focus", "done": "accent"}.get(state, "dim")
            action = partial(self.job_menu, j["id"])
            rows.extend(
                [
                    Row([part(color, f"  #{j['id']}  {STATES[state]}")], action),
                    Row([part("dim", "  " + clip(clean(j["title"]), width - 4))], action),
                ]
            )
        if not jobs:
            rows.append([part("dim", "  No jobs yet")])
        self.side_scroll = max(0, min(self.side_scroll, len(rows) - height))
        return rows[self.side_scroll : self.side_scroll + height]

    def welcome(self, width):
        b = self.b
        # A split peak and the >_ prompt mirror the vector mark without images or special fonts.
        rows = [[]]
        if width >= 51 and self.height >= 15:
            mark = (
                ("      ◢██◤", ""),
                ("     ◢██◤ ", "◣"),
                ("    ◢██◤ ", "◥█◣"),
                ("   ◢██◤   ", "◥█◣"),
                ("  ◢██◤  >_ ", "◥█◣"),
            )
            lettering = (
                "        ██            ██",
                " ▄███▄█ ██  ▄███▄   ▄▄██▄▄",
                "██   ██ ██ ██▄▄▄██    ██",
                "██   ██ ██ ██         ██",
                " ▀▀▀▀ ▀ ▀▀  ▀▀▀▀▀     ▀▀▀▀",
            )
            for (left, right), word in zip(mark, lettering):
                rows.append(
                    [
                        part("title", left),
                        part("dim", right),
                        part("title", " " * (17 - len(left + right)) + word),
                    ]
                )
            rows.extend([[], [part("title", "  alet"), part("dim", "   /   Agent tool from Let")]])
        else:
            rows.append([part("title", "  >_ alet"), part("dim", "   /   Agent tool from Let")])
        rows.extend([[part("dim", "  " + clip(str(b.project), max(10, width - 5)))], []])
        if not b.members:
            items = [
                ("add", "+  Add agent", "CLI and model"),
                ("login", "↗  Sign in", "via the original CLI"),
                ("load", "◇  Load team", "saved presets"),
                ("sessions", "◷  Sessions", "resume a conversation"),
            ]
            for cmd, title, subtitle in items:
                rows.append(
                    Row(
                        [part("title", f"  {title:<24}"), part("dim", subtitle)],
                        partial(self.click_command, cmd),
                    )
                )
            rows.extend(
                [[], [part("dim", "  Your first agent leads the team. Keep API keys out of chat.")]]
            )
        else:
            rows.append([part("title", "  Send a task to the team or address an @agent.")])
            if self.app.output.get_size().columns < 96:
                rows += self.agent_rows(width)
            rows.append(
                [
                    part(
                        "dim",
                        "  Offline demo · no model calls."
                        if b.demo
                        else "  /save name to keep this team. Provider charges may apply.",
                    )
                ]
            )
        return rows

    def footer(self):
        mode = ("Summary", "Activity", "Commands")[self.level]
        return [
            button("accent", f"  F5 {mode} ▾  ", self.cycle),
            button("dim", " / Commands  ", self.palette),
            button("dim", " Presets  ", partial(self.click_command, "load")),
            button("dim", " F6 mouse  ", self.toggle_mouse),
            button("dim", " Ctrl+D exit  ", self.app.exit),
        ]
