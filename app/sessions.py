"""Per-project sessions share a dispatcher, but not a team or conversation."""

import json
import os
import shutil

from .profiles import NAME, materialize, model_id


class Sessions:
    def init_sessions(self):
        with self.tx():
            self.db.execute("""CREATE TABLE IF NOT EXISTS sessions(
                id INTEGER PRIMARY KEY, title TEXT NOT NULL, members TEXT NOT NULL, lead TEXT NOT NULL)""")
            self.db.execute(
                "CREATE TABLE IF NOT EXISTS presets(name TEXT PRIMARY KEY, members TEXT, lead TEXT)"
            )
            for table, field, kind in [
                ("jobs", "sid", "INTEGER NOT NULL DEFAULT 1"),
                ("jobs", "images", "TEXT NOT NULL DEFAULT '[]'"),
                ("events", "sid", "INTEGER NOT NULL DEFAULT 1"),
                ("events", "detail", "TEXT NOT NULL DEFAULT ''"),
                ("events", "phase", "TEXT NOT NULL DEFAULT ''"),
            ]:
                if field not in {r["name"] for r in self.rows(f"PRAGMA table_info({table})")}:
                    self.db.execute(f"ALTER TABLE {table} ADD COLUMN {field} {kind}")
            self.db.execute("CREATE INDEX IF NOT EXISTS by_session ON events(sid,id)")
            if not self.one("SELECT 1 FROM sessions"):
                legacy = self.one("SELECT 1 FROM jobs") or self.one("SELECT 1 FROM events")
                members = {}
                if self.demo or legacy:
                    for key, spec in self.cfg["agents"].items():
                        if (
                            self.setting("enable_" + key, "1" if spec.get("enabled", True) else "0")
                            == "1"
                        ):
                            members[key] = {"source": key}
                    if legacy and not self.demo:
                        for k in ("deepseek2", "deepseek3"):
                            if self.setting("enable_" + k, "1") == "1":
                                members[k] = {"source": "deepseek"}
                lead = self.setting("lead", self.cfg["lead"]) if members else ""
                title = "Demo" if self.demo else "Archive" if legacy else "Session 1"
                self.db.execute(
                    "INSERT INTO sessions VALUES(1,?,?,?)", (title, json.dumps(members), lead)
                )
                self.set("current", "1")
                if legacy and not self.demo:
                    self.db.execute(
                        "INSERT OR IGNORE INTO presets SELECT 'legacy', members, lead FROM sessions WHERE id=1"
                    )
                    self._new("")
        self.sid = int(os.getenv("ALET_SESSION") or self.setting("current", "1"))
        self.db.create_function("active_sid", 0, lambda: self.sid)
        self.db.execute("CREATE TEMP VIEW my_jobs AS SELECT * FROM jobs WHERE sid=active_sid()")
        self.db.execute("CREATE TEMP VIEW my_events AS SELECT * FROM events WHERE sid=active_sid()")

    def _new(self, title):
        n = self.one("SELECT COALESCE(MAX(id),0)+1 FROM sessions")[0]
        self.db.execute(
            "INSERT INTO sessions VALUES(?,?,'{}','')", (n, title.strip()[:64] or f"Session {n}")
        )
        self.set("current", str(n))
        self.sid = n

    def start(self, title="", reuse_empty=False):
        if self.demo:
            raise ValueError("Demo mode uses a fixed team")
        with self.tx():
            if reuse_empty and not self.members and not self.one("SELECT 1 FROM my_events"):
                return
            self._new(title)

    def switch(self, sid):
        if not self.one("SELECT 1 FROM sessions WHERE id=?", sid):
            raise ValueError("Session not found")
        self.sid = sid
        self.set("current", str(sid))

    @property
    def session(self):
        return self.one("SELECT * FROM sessions WHERE id=?", self.sid)

    @property
    def lead(self):
        return self.session["lead"]

    @property
    def members(self):
        return json.loads(self.session["members"])

    @property
    def agents(self):
        return materialize(self.cfg["agents"], self.members)

    def roster(self):
        return {
            k: (
                "missing CLI"
                if not shutil.which(v["cmd"][0])
                else "ready"
                if v.get("enabled_session", True)
                else "off"
            )
            for k, v in self.agents.items()
        }

    def require(self, name):
        if not name:
            raise ValueError("No agents yet · /add to connect one")
        state = self.roster().get(name, "not on the team")
        if state != "ready":
            raise ValueError(f"{name}: {state} · /team, /add or /on")

    def speakers(self):
        # Keep the source and style slot even after an agent leaves the team.
        saved = json.loads(self.setting(f"speakers_{self.sid}", "{}"))
        if isinstance(saved, list):  # Older sessions stored only the names.
            saved = dict.fromkeys(saved, "")
        saved.update({name: spec["source"] for name, spec in self.members.items()})
        return saved

    def save_members(self, members, lead):
        speakers = self.speakers()
        speakers.update({name: spec["source"] for name, spec in members.items()})
        self.set(f"speakers_{self.sid}", json.dumps(speakers))
        for name, old in self.members.items():
            if any(old.get(key) != members.get(name, {}).get(key) for key in ("model", "source")):
                self.db.execute("DELETE FROM context_samples WHERE sid=? AND agent=?", (self.sid, name))
        self.db.execute(
            "UPDATE sessions SET members=?, lead=? WHERE id=?",
            (json.dumps(members, ensure_ascii=False), lead, self.sid),
        )

    def edit_team(self, cmd, arg):
        if self.demo:
            raise ValueError("Demo mode uses a fixed team")
        args = arg.split()
        first = args[0].removeprefix("@") if args else ""
        with self.tx():
            row = self.session
            members, lead = json.loads(row["members"]), row["lead"]
            if cmd == "save":
                if not NAME.fullmatch(arg) or not members:
                    raise ValueError("Save a nonempty team under a name: /save web")
                self.db.execute(
                    "INSERT OR REPLACE INTO presets VALUES(?,?,?)", (arg, row["members"], lead)
                )
                return "Team saved · /load " + arg
            if cmd == "context":
                if len(args) != 2 or first not in members:
                    raise ValueError("Usage: /context name tokens|auto")
                if args[1] == "auto":
                    members[first].pop("window", None)
                elif args[1].isdecimal() and 1 <= int(args[1]) <= 1_000_000_000:
                    members[first]["window"] = int(args[1])
                else:
                    raise ValueError("Enter a token limit such as 128000, or auto")
                self.save_members(members, lead)
                return f"@{first} · display limit: {args[1]}"
            if self.one("SELECT 1 FROM my_jobs WHERE state IN ('running','queued','stopping')"):
                raise ValueError("Work is pending · wait for it to finish or use /new")
            if cmd == "load":
                preset = self.one("SELECT * FROM presets WHERE name=?", arg)
                if not preset:
                    raise ValueError("Preset not found · /presets")
                members, lead = json.loads(preset["members"]), preset["lead"]
                msg = "Loaded team " + arg
            elif cmd == "add":
                if first not in self.cfg["agents"] or len(args) > 3:
                    raise ValueError("Usage: /add source [model] [name] · /sources")
                spec = self.cfg["agents"][first]
                if not shutil.which(spec["cmd"][0]):
                    raise ValueError("CLI not found: " + spec["cmd"][0])
                model = model_id(args[1]) if len(args) > 1 else ""
                name = first
                if len(args) == 3:
                    name = args[2]
                else:
                    index = 1
                    while name in members:
                        index += 1
                        name = f"{first}{index}"
                if not NAME.fullmatch(name) or name in members:
                    raise ValueError("Name taken or invalid. Use lowercase letters, digits, _ and -")
                members[name] = {"source": first, "model": model}
                lead = lead or name
                msg = "Added @" + name + (" · lead" if lead == name else "")
            elif cmd == "clear":
                members, lead = {}, ""
                msg = "Team cleared · messages kept"
            else:
                if first not in members:
                    raise ValueError("Choose an agent · /team")
                if cmd == "clone":
                    if len(args) > 2 or (len(args) == 2 and not args[1].isdigit()):
                        raise ValueError("Usage: /clone name [count]")
                    count = int(args[1]) if len(args) == 2 else 1
                    if not 1 <= count <= 32:
                        raise ValueError("Add between 1 and 32 copies at a time")
                    names = []
                    index = 2
                    base = first.rstrip("0123456789")[:27]
                    while len(names) < count:
                        key = f"{base}{index}"
                        index += 1
                        if key in members:
                            continue
                        names.append(key)
                        members[key] = dict(members[first])
                    msg = "Added: " + ", ".join(names)
                elif cmd == "model":
                    if len(args) != 2:
                        raise ValueError("Usage: /model name ID|default")
                    members[first]["model"] = model_id(args[1])
                    members[first].pop("window", None)
                    msg = f"@{first} · model {args[1]}"
                elif cmd == "role":
                    role = arg.partition(" ")[2].strip()
                    if not role or len(role) > 300:
                        raise ValueError("Usage: /role name description (up to 300 characters)")
                    members[first]["role"] = role
                    msg = "Role updated · @" + first
                elif cmd == "lead":
                    self.require(first)
                    lead = first
                    msg = "Lead · @" + lead
                elif cmd in ("off", "on", "remove"):
                    if cmd == "remove":
                        del members[first]
                    else:
                        members[first]["enabled_session"] = cmd == "on"
                    if lead == first and cmd != "on":
                        lead = ""
                    lead = lead or next(
                        (k for k, v in members.items() if v.get("enabled_session", True)), ""
                    )
                    msg = {"remove": "Removed", "on": "Enabled", "off": "Disabled"}[cmd] + " @" + first
                else:
                    raise ValueError("Unknown command")
            materialize(self.cfg["agents"], members)
            self.save_members(members, lead)
            return msg
