"""Per-run context telemetry, not cumulative billing usage."""

import json
import os
import time
from functools import lru_cache
from pathlib import Path


def positive(value):
    return value if type(value) is int and 0 < value < 2**53 else None


def read_json(path):
    try:
        if path.stat().st_size <= 4_000_000:
            data = json.loads(path.read_text())
            if isinstance(data, dict):
                return data
    except (ValueError, OSError, RecursionError):
        pass
    return {}


def freehand_home():
    return Path(os.getenv("FREEHAND_HOME", Path.home() / ".freehand")).expanduser()


@lru_cache(maxsize=12)
def limits(path, mtime):
    models = read_json(path).get("models", {})
    if isinstance(models, list):
        models = {m.get("slug"): m for m in models if isinstance(m, dict)}
    if not isinstance(models, dict):
        return {}
    return {name: positive(m.get("context_window")) for name, m in models.items() if isinstance(m, dict)}


def window_for(cfg, spec):
    if positive(spec.get("manual_window")):
        return spec["manual_window"]
    model = spec.get("model", "")
    override = positive(cfg.get("context_windows", {}).get(model)) or positive(
        spec.get("context_window")
    )
    if override or not model:
        return override
    paths = {
        "freehand": freehand_home() / "models.json",
        "codex": Path(os.getenv("CODEX_HOME", Path.home() / ".codex")) / "models_cache.json",
    }
    path = paths.get(spec.get("format"))
    if path:
        try:
            return limits(path, path.stat().st_mtime_ns).get(model)
        except OSError:
            pass
    return None


class Meter:
    def __init__(self, board, step, spec, text):
        self.board = board
        self.step = step["id"]
        self.agent = step["agent"]
        self.sid = board.sid
        self.source = spec.get("source", self.agent)
        self.model = spec.get("model", "")
        self.fmt = spec.get("format")
        self.session = None
        self.capacity = window_for(board.cfg, {k: v for k, v in spec.items() if k != "manual_window"})
        self.used = max(1, len(text.encode()) // 4)
        self.estimate = True
        self.last = None
        self.save()

    def save(self):
        sample = (self.used, self.capacity, self.estimate)
        if sample == self.last:
            return
        self.last = sample
        self.board.db.execute(
            """INSERT OR REPLACE INTO context_samples
           (sid,agent,step,source,model,used,capacity,estimate,updated) VALUES(?,?,?,?,?,?,?,?,?)""",
            (self.sid, self.agent, self.step, self.source, self.model, *sample, time.time()),
        )

    def update(self, used=None, capacity=None):
        if positive(used):
            self.used = used
            self.estimate = False
        self.capacity = positive(capacity) or self.capacity
        self.save()

    def freehand(self):
        if self.session:
            stats = read_json(self.session / ".state" / "meta.json")
            self.update(stats.get("last_context_tokens"))

    def event(self, data):
        kind = data.get("type") or data.get("event")
        if self.fmt == "freehand":
            if kind == "session" and isinstance(data.get("path"), str):
                path = Path(data["path"]).resolve()
                if path.parent == (freehand_home() / "sessions").resolve():
                    self.session = path
                    self.update(capacity=read_json(path / "config.json").get("context_window"))
            if kind in ("tool_start", "model_call", "result", "compaction"):
                self.freehand()
            self.update(data.get("last_context_tokens"), data.get("context_window"))
        elif self.fmt == "opencode" and kind == "step_finish":
            tokens = data.get("part", {}).get("tokens", {})
            cache = tokens.get("cache", {})
            # OpenCode breaks cached reads/writes out of input.
            used = sum(
                positive(v) or 0 for v in (tokens.get("input"), cache.get("read"), cache.get("write"))
            )
            self.update(used, data.get("context_window"))
        elif self.fmt == "agy" and kind == "step_update":
            step = data.get("step_update", {})
            usage = step.get("usage", {})
            self.update(
                usage.get("input_tokens"), usage.get("context_window") or step.get("context_window")
            )
        elif self.fmt == "stream":
            if kind == "assistant":
                usage = data.get("message", {}).get("usage", {})
                used = sum(
                    positive(usage.get(k)) or 0
                    for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
                )
                self.update(used, usage.get("context_window"))
            if kind == "result":
                models = data.get("modelUsage", {})
                if len(models) == 1:
                    self.update(capacity=next(iter(models.values())).get("contextWindow"))
        elif self.fmt == "codex":
            # turn.completed.usage can be cumulative over several API calls.
            info = data.get("payload", data).get("info") or data
            self.update(
                info.get("last_token_usage", {}).get("input_tokens"), info.get("model_context_window")
            )


def samples(board):
    return {r["agent"]: r for r in board.rows("SELECT * FROM context_samples WHERE sid=?", board.sid)}


def short(n):
    if not n:
        return "?"
    if n < 1000:
        return str(n)
    return f"{n / 1000:.1f}k" if n < 10000 else f"{n / 1000:.0f}k"


def bar(board, spec, sample, live=False):
    if sample and (sample["source"] != spec["source"] or sample["model"] != spec["model"]):
        sample = None
    cap = (
        positive(spec.get("manual_window"))
        or (sample and sample["capacity"])
        or window_for(board.cfg, spec)
    )
    if not sample:
        return "dim", "ctx  — / " + short(cap)
    used = sample["used"]
    prefix = "≈" if sample["estimate"] else ""
    amount = prefix + short(used) + "/" + short(cap)
    label = "ctx" if live else "last"
    if not cap:
        return "dim", f"{label}  {amount}"
    ratio = used / cap
    ticks = min(6, round(6 * ratio))
    meter = "━" * ticks + "┄" * (6 - ticks)
    pct = "<1%" if ratio < 0.01 else f"{ratio:.0%}"
    return (
        "alert" if ratio >= 0.90 else "focus" if ratio >= 0.70 else "accent"
    ), f"{meter} {prefix}{pct}  {label} {amount}"
