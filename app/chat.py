"""Readable chat turns, compact activity lines, and consistent speaker accents."""

import re
from functools import partial

from prompt_toolkit.formatted_text import fragment_list_width
from prompt_toolkit.utils import get_cwidth

from .avatars import BADGES, PLACEHOLDER
from .clicks import Row
from .control import stamp
from .store import clip

# Custom profiles without a logo keep their original speaker symbols.
MARKS = ("●", "▲", "■", "◇", "✦", "◎", "▶", "◈", "○", "△", "□", "▽")
TONES = ("#fafafa", "#b6b6b6", "#dedede", "#c8c8c8")
SPEAKER_STYLES = {f"actor{i}": f"{TONES[i % len(TONES)]} bold" for i in range(len(MARKS))}


def part(style, text):
    return ("class:" + style if style else "", text)


def fit(text, width):
    """Single-line ellipsis measured in terminal columns, not codepoints."""
    text = " ".join(text.split())
    if get_cwidth(text) <= width:
        return text
    used = 0
    for i, c in enumerate(text):
        used += get_cwidth(c)
        if used >= width:
            return text[:i] + "…"
    return text


class Chat:
    def sync_speakers(self):
        names = self.b.speakers()
        self.speaker_sources = names
        self.speaker_styles = {name: f"actor{i % len(MARKS)}" for i, name in enumerate(names)}
        self.speaker_marks = {name: MARKS[i % len(MARKS)] for i, name in enumerate(names)}

    def mark(self, name):
        return self.speaker_marks.get(name, "·")

    def avatar(self, name, source=None):
        key = (source or self.speaker_sources.get(name, "")).rstrip("0123456789")
        if key == "deepseek-api":
            key = "deepseek"
        if key not in BADGES:
            return self.speaker(name), self.mark(name) + " "
        if self.logos:
            return "logo-" + key, PLACEHOLDER
        return "badge", BADGES[key]

    def speaker(self, name):
        return self.speaker_styles.get(name, "title")

    def inline(self, text, base=""):
        fragments = []
        for chunk in re.split(r"(\*\*[^*]+\*\*|`[^`]+`|(?<!\w)@[a-z][a-z0-9_-]*)", text):
            if not chunk:
                continue
            if chunk.startswith("**") and chunk.endswith("**") and len(chunk) > 4:
                fragments.append(part("title", chunk[2:-2]))
            elif chunk.startswith("`") and chunk.endswith("`") and len(chunk) > 2:
                fragments.append(part("code", chunk[1:-1]))
            elif chunk.startswith("@") and chunk[1:] in self.speaker_styles:
                fragments.append(part(self.speaker(chunk[1:]), chunk))
            else:
                fragments.append(part(base, chunk))
        return fragments

    def event_rows(self, e, width, wrap):
        kind, body = e["kind"], e["body"]
        owner = kind in ("request", "note")
        name = "You" if owner else e["who"]
        accent = "user" if owner else self.speaker(name)
        job = e["job"]
        action = partial(self.job_menu, job) if job else None
        if kind == "info":
            mark = "✓" if body == "Job complete" else "·"
            summary = f"#{job}  {body}" if job else body
            return [Row([part("dim", f"  {mark}  " + fit(summary, width - 6))], action)]
        if kind in ("start", "tool", "progress"):
            mark = {"start": "▸", "tool": "↳", "progress": "·"}[kind]
            line = [
                part("", "   "),
                part(*self.avatar(name)),
                part(accent, f" {clip(name, 18)}  {mark} "),
            ]
            style = "activity" if kind == "start" else "dim"
            space = max(1, width - fragment_list_width(line) - 2)
            line.append(part(style, fit(body.removeprefix("↳ "), space)))
            rows = [Row(line, self.cycle)]
            if kind == "tool" and self.level == 2 and e["detail"]:
                for i, (sep, line) in enumerate(wrap(e["detail"], max(1, width - 11))):
                    rows.append(
                        Row(
                            [part("split", "      │ "), part("code", ("$ " if i == 0 else "  ") + line)],
                            self.cycle,
                            prefix=10,
                            separator=sep,
                        )
                    )
            return rows

        phase = e["phase"]
        if kind == "error":
            label = "! Error "
        elif kind == "note":
            label = "Note"
        elif kind == "request":
            label = "Request"
        elif kind == "chat":
            label = "Update"
        elif phase == "plan" and body.startswith("Plan:\n"):
            label = "Plan"
            body = body.removeprefix("Plan:\n")
        else:
            label = {"work": "Report", "review": "Review", "direct": "Reply"}.get(phase, "Reply")
        header = [
            part("", " "),
            part(accent, " ◆") if owner else part(*self.avatar(name)),
            part(accent, f" {clip(name, 24)}"),
            part("alert" if kind == "error" else "dim", "   " + label),
        ]
        meta = (f"#{job}   " if job else "") + stamp(e["ts"])
        gap = width - fragment_list_width(header) - get_cwidth(meta) - 2
        if gap >= 2:
            header.append(part("muted", " " * gap + meta))
        rows = [[], Row(header, action)]
        # Shorter text lines on ultrawide terminals. Commands and code use the full width.
        text_width = max(1, min(90, width - 7))
        code = False
        for paragraph in body.split("\n"):
            if paragraph.startswith("```"):
                code = not code
                if code:
                    rows.append(
                        [
                            part(accent, "  │ "),
                            part("muted", " ┌─ " + fit(paragraph[3:] or "code", max(1, width - 10))),
                        ]
                    )
                continue
            heading = not code and paragraph.startswith(("# ", "## ", "### "))
            if heading:
                paragraph = paragraph.lstrip("# ")
            for sep, line in wrap(paragraph, max(1, width - 10) if code else text_width):
                rail = part(accent, "  │  ")
                if code:
                    fragments = [rail, part("split", "│ "), part("code", line)]
                else:
                    style = (
                        "title"
                        if heading
                        else "request"
                        if owner
                        else "errorbody"
                        if kind == "error"
                        else ""
                    )
                    fragments = [rail, *self.inline(line, style)]
                rows.append(Row(fragments, prefix=7 if code else 5, separator=sep))
        rows[-1][0] = part(accent, "  ╰  ")
        return rows
