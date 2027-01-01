"""Project-local queue and append-only public timeline."""

import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
import tomllib
from contextlib import contextmanager
from pathlib import Path

from .sessions import Sessions

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "agents.toml"
VAR = ROOT / "var"
STATES = {
    "queued": "queued",
    "running": "running",
    "done": "done",
    "failed": "failed",
    "cancelled": "cancelled",
    "stopping": "stopping",
}
PHASES = {"plan": "planning", "work": "working", "review": "reviewing", "direct": "direct"}


def clean(text):
    text = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", str(text))
    return "".join(ch for ch in text if ch.isprintable() or ch == "\n").strip()


def clip(text, limit=90):
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def config(demo=False):
    if demo:
        return {
            "project": str(VAR / "demo-project"),
            "lead": "freehand",
            "parallel": 2,
            "timeout": 30,
            "max_steps": 5,
            "agents": {
                name: {
                    "role": "Simulation",
                    "cmd": [sys.executable, str(ROOT / "app/demo.py")],
                    "format": "freehand",
                }
                for name in ["freehand", "deepseek", "agy"]
            },
        }
    cfg = tomllib.loads(CONFIG.read_text())
    local = CONFIG.with_name("agents.local.toml")
    if local.is_file():
        cfg.update(tomllib.loads(local.read_text()))
    for key in ("parallel", "timeout", "max_steps"):
        if not isinstance(cfg.get(key), int) or cfg[key] < 1:
            raise ValueError(f"Set {key} to a positive integer in agents.toml")
    profiles = cfg["agents"]
    cfg["agents"] = {}
    for name, agent in profiles.items():
        if not re.fullmatch("[a-z0-9_-]+", name):
            raise ValueError(f"Invalid agent name: {name}")
        cmd = agent["cmd"]
        if not isinstance(cmd, list) or not cmd or not all(isinstance(s, str) for s in cmd):
            raise ValueError(f"Check cmd for {name}")
        if agent.get("format", "text") not in ("text", "freehand", "opencode", "codex", "stream", "agy"):
            raise ValueError(f"Unknown output format for {name}")
        copies = agent.get("copies", 1)
        if type(copies) is not int or not 1 <= copies <= 64:
            raise ValueError(f"copies for {name} must be an integer from 1 to 64")
        for i in range(1, copies + 1):
            key = name if i == 1 else f"{name}{i}"
            if key in cfg["agents"]:
                raise ValueError(f"Duplicate profile name: {key}")
            profile = {**agent, "cmd": cmd.copy()}
            if copies > 1:
                profile["role"] = f"{agent.get('role', name)} · {i}/{copies}"
            cfg["agents"][key] = profile
    if cfg["lead"] not in cfg["agents"]:
        raise ValueError("The lead in agents.toml does not exist")
    return cfg


@contextmanager
def saved_images(directory, images):
    """Keep the files for queued jobs and retries, but not for rejected submissions."""
    paths = []
    try:
        if images:
            directory.mkdir(mode=0o700, exist_ok=True)
        for extension, data in images:
            with tempfile.NamedTemporaryFile(dir=directory, suffix="." + extension, delete=False) as f:
                paths.append(Path(f.name))
                f.write(data)
        yield [path.name for path in paths]
    except BaseException:
        for path in paths:
            path.unlink(missing_ok=True)
        raise


class Board(Sessions):
    def __init__(self, path=None, demo=False):
        self.demo = demo
        self.cfg = config(demo)
        default = Path(self.cfg["project"]).expanduser()
        if demo:
            default.mkdir(parents=True, exist_ok=True)
            path = default
        elif path is None:
            path = os.getenv("ALET_PROJECT") or (
                default if Path.cwd() in (ROOT, Path.home()) else Path.cwd()
            )
        self.project = Path(path).expanduser().resolve(strict=True)
        if not self.project.is_dir():
            raise ValueError("Choose a project directory")
        key = hashlib.sha256(os.fsencode(self.project)).hexdigest()[:20]
        self.dir = VAR / ("demo" if demo else key)
        self.dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.lock = self.dir / "worker.lock"
        self.db = sqlite3.connect(self.dir / "board.sqlite", timeout=8, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            PRAGMA foreign_keys=ON;
            CREATE TABLE IF NOT EXISTS context_samples(
                sid INTEGER NOT NULL, agent TEXT NOT NULL, step INTEGER, source TEXT, model TEXT,
                used INTEGER, capacity INTEGER, estimate INTEGER, updated REAL, PRIMARY KEY(sid,agent));
            CREATE TABLE IF NOT EXISTS jobs(
                id INTEGER PRIMARY KEY, title TEXT NOT NULL, state TEXT NOT NULL,
                lead TEXT NOT NULL, created REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS steps(
                id INTEGER PRIMARY KEY, job INTEGER REFERENCES jobs(id), agent TEXT NOT NULL,
                phase TEXT NOT NULL, stage INTEGER NOT NULL, task TEXT NOT NULL, files TEXT NOT NULL,
                state TEXT DEFAULT 'queued', result TEXT DEFAULT '', started REAL, ended REAL);
            CREATE INDEX IF NOT EXISTS by_job ON steps(job,stage);
            CREATE TABLE IF NOT EXISTS events(
                id INTEGER PRIMARY KEY, ts REAL, job INTEGER, who TEXT, kind TEXT, body TEXT);
            CREATE INDEX IF NOT EXISTS timeline ON events(job,id);
            CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
        """)

        self.init_sessions()

    def rows(self, sql, *args):
        return self.db.execute(sql, args).fetchall()

    def one(self, sql, *args):
        return self.db.execute(sql, args).fetchone()

    @contextmanager
    def tx(self):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            yield

    def emit(self, job, who, body, kind="info", detail="", phase=""):
        self.db.execute(
            "INSERT INTO events(ts,job,who,kind,body,sid,detail,phase) VALUES(?,?,?,?,?,?,?,?)",
            (time.time(), job, who, kind, clean(body)[:32000], self.sid, clean(detail)[:4000], phase),
        )

    def events(self, job=None, limit=150):
        if job is not None:
            return self.rows("SELECT * FROM my_events WHERE job=? ORDER BY id DESC LIMIT ?", job, limit)[
                ::-1
            ]
        return self.rows("SELECT * FROM my_events ORDER BY id DESC LIMIT ?", limit)[::-1]

    def event_window(self, job, anchor, count, level=0):
        """Filter before pagination so even long tool runs leave a full window."""
        where = "job=? AND " if job is not None else ""
        params = (job,) if job is not None else ()
        if level == 0:
            # Finished starts add little in Summary. Keep them in Activity and Commands.
            where += """kind NOT IN ('tool','progress') AND (kind!='start' OR NOT EXISTS (
                SELECT 1 FROM events finished WHERE finished.job=my_events.job
                AND finished.who=my_events.who AND finished.id>my_events.id
                AND finished.kind IN ('result','error'))) AND """
        if anchor is None:
            return self.rows(
                f"SELECT * FROM my_events WHERE {where}1 ORDER BY id DESC LIMIT ?", *params, count
            )[::-1]
        args = (*params, anchor, count)
        before = self.rows(f"SELECT * FROM my_events WHERE {where}id<? ORDER BY id DESC LIMIT ?", *args)
        after = self.rows(f"SELECT * FROM my_events WHERE {where}id>=? ORDER BY id LIMIT ?", *args)
        return before[::-1] + after

    def setting(self, key, default=""):
        row = self.one("SELECT value FROM settings WHERE key=?", key)
        return row[0] if row else default

    def set(self, key, value):
        self.db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (key, value))

    @property
    def paused(self):
        return self.setting("paused") == "1"

    def add_step(self, job, agent, phase, stage, task, files=None):
        self.db.execute(
            "INSERT INTO steps(job,agent,phase,stage,task,files) VALUES(?,?,?,?,?,?)",
            (
                job,
                agent,
                phase,
                stage,
                task,
                json.dumps(["*"] if files is None else files, ensure_ascii=False),
            ),
        )

    def submit(self, text, target=None, images=()):
        if images and not text.strip():
            text = "Describe the attached images."
        if not text.strip() or len(text) > 16000:
            raise ValueError("A task must contain 1 to 16,000 characters")
        with saved_images(self.dir / "images", images) as names, self.tx():
            name = target or self.lead
            self.require(name)
            job = self.db.execute(
                "INSERT INTO jobs(title,state,lead,created,sid,images) VALUES(?,'queued',?,?,?,?)",
                (text, name, time.time(), self.sid, json.dumps(names)),
            ).lastrowid
            direct = target is not None or list(self.roster().values()).count("ready") == 1
            self.add_step(job, name, "direct" if direct else "plan", 0, text)
            request = ("@" + target + " " if target else "") + text
            if names:
                request += "\n" + " ".join(f"[Image {i}]" for i in range(1, len(names) + 1))
            self.emit(job, "You", request, "request")
        self.wake()
        return job

    def job(self, num):
        job = self.one("SELECT * FROM my_jobs WHERE id=?", num)
        if not job:
            raise ValueError("Job not found in this session")
        return job

    def change(self, action, num, arg=""):
        with self.tx():
            job = self.job(num)
            if action == "note":
                if not arg or job["state"] not in ("running", "queued", "failed"):
                    raise ValueError("Choose an unfinished job and provide a note")
                self.emit(num, "You", arg, "note")
            elif action == "cancel":
                if job["state"] not in ("running", "queued", "failed"):
                    raise ValueError("Job already closed or stopping")
                self.db.execute(
                    "UPDATE steps SET state='cancelled' WHERE job=? AND state='queued'", (num,)
                )
                active = self.one("SELECT 1 FROM steps WHERE job=? AND state='running'", num)
                self.db.execute(
                    "UPDATE jobs SET state=? WHERE id=?", ("stopping" if active else "cancelled", num)
                )
                self.emit(num, "alet", "Cancellation requested. File changes will be kept.")
            elif action == "accept":
                failed = self.rows(
                    "SELECT * FROM steps WHERE job=? AND state='failed' AND phase='work' AND agent=?",
                    num,
                    arg,
                )
                if job["state"] != "failed" or len(failed) != 1:
                    raise ValueError("Choose one failed work step: /accept N agent")
                msg = f"The owner accepted the files from @{arg} without rerunning the step. No report is available. The lead should verify the files on disk."
                self.db.execute(
                    "UPDATE steps SET state='done', result=? WHERE id=?", (msg, failed[0]["id"])
                )
                self.emit(num, "You", msg, "note")
                if not self.one("SELECT 1 FROM steps WHERE job=? AND state='failed'", num):
                    self.db.execute("UPDATE jobs SET state='queued' WHERE id=?", (num,))
            elif action == "retry":
                if job["state"] != "failed":
                    raise ValueError("Only failed jobs can be retried")
                for step in self.rows("SELECT * FROM steps WHERE job=? AND state='failed'", num):
                    agent = arg or step["agent"]
                    self.require(agent)
                    self.db.execute(
                        "UPDATE steps SET state='queued', started=NULL, ended=NULL, result='', agent=? WHERE id=?",
                        (agent, step["id"]),
                    )
                self.db.execute("UPDATE jobs SET state='queued' WHERE id=?", (num,))
                self.emit(num, "alet", "Retrying failed steps" + (f" → {arg}" if arg else ""))
            else:
                raise ValueError("Unknown command")
        if action != "note":
            self.wake()

    def stalled(self):
        if self.paused or not self.one(
            "SELECT 1 FROM jobs WHERE state IN ('running','stopping','queued')"
        ):
            return False
        last = self.one("SELECT MAX(ts) FROM events")[0] or 0
        return time.time() - max(last, float(self.setting("heartbeat", "0"))) > 8

    def wake(self):
        args = [sys.executable, str(ROOT / "main.py"), "-C", str(self.project)]
        if self.demo:
            args.append("--demo")
        with (self.dir / "worker.log").open("ab") as log:
            subprocess.Popen(
                args + ["_worker"],
                start_new_session=True,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=log,
                cwd=ROOT,
            )
