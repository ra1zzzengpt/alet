import asyncio
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import store, worker
from app.adapters import Output
from app.control import command
from app.plan import prompt
from app.profiles import login_args


class Sessions(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.enterContext(patch.object(store, "VAR", self.root / "data"))
        self.enterContext(patch("app.sessions.shutil.which", return_value="/tmp/cli"))
        self.board = self.open()

    def open(self):
        b = store.Board(self.root)
        b.wake = lambda: None
        self.addCleanup(b.db.close)
        return b

    def test_build_team(self):
        b = self.board
        self.assertFalse(b.roster())
        with self.assertRaises(ValueError):
            b.submit("hello")
        command(b, "add", "freehand gpt-6-luna")
        command(b, "add", "deepseek")
        command(b, "clone", "deepseek 2")
        self.assertEqual(list(b.roster()), ["freehand", "deepseek", "deepseek2", "deepseek3"])
        command(b, "model", "deepseek3 opencode/big-pickle")
        self.assertEqual(b.agents["deepseek3"]["cmd"][3], "opencode/big-pickle")
        self.assertNotEqual(b.agents["deepseek2"]["cmd"][3], "opencode/big-pickle")
        command(b, "role", "deepseek3 qa")
        command(b, "save", "dev")
        command(b, "remove", "freehand")
        self.assertEqual(b.lead, "deepseek")
        b.start("empty")
        self.assertFalse(b.roster())
        command(b, "load", "dev")
        self.assertEqual(b.lead, "freehand")
        self.assertEqual(b.agents["deepseek3"]["role"], "qa")
        self.assertEqual(self.open().agents, b.agents)
        command(b, "clear")
        self.assertFalse(b.lead)

    def test_profiles(self):
        b = self.board
        for source in ("codex", "freehand", "opencode", "claude", "agy", "deepseek-api", "ollama"):
            command(b, "add", source + " custom")
            args = b.agents[source]["cmd"]
            self.assertIn("custom", args)
            self.assertIn(args[args.index("custom") - 1], ["--model", "-m"])
            if source != "ollama":
                self.assertIn("login", login_args(b, source))
        self.assertIn("DEEPSEEK_API_KEY", b.agents["deepseek-api"]["cmd"])
        with self.assertRaises(ValueError):
            command(b, "model", "codex --bad-flag")

    async def test_worker_attaches_only_current_job_images(self):
        b = self.board
        flags = {"codex": "--image", "opencode": "--file"}
        for source in flags:
            command(b, "add", source + " custom")
        for source, flag in flags.items():
            n = b.submit("check", source, [("png", b"one"), ("jpg", b"two")])
            paths = [str(b.dir / "images" / name) for name in json.loads(b.job(n)["images"])]
            step = b.one("SELECT * FROM steps WHERE job=?", n)
            with patch("app.worker.asyncio.create_subprocess_exec", side_effect=OSError) as launch:
                with self.assertRaises(OSError):
                    await worker.execute(b, step)
                args = launch.call_args.args
                self.assertEqual(args[2:6], (flag, paths[0], flag, paths[1]))
                self.assertEqual(args.count(flag), 2)
                self.assertIn("custom", args)
            Path(paths[0]).unlink()
            with self.assertRaisesRegex(ValueError, "Missing attached image"):
                await worker.execute(b, step)

    async def test_image_path_via_stdin_after_reopen(self):
        b = self.board
        command(b, "add", "freehand")
        n = b.submit("check", images=[("png", b"picture")])
        reopened = self.open()
        reopened.cfg["agents"]["freehand"] = {
            "cmd": [sys.executable, "-c", "import sys; print(sys.stdin.read())"]
        }
        step = reopened.one("SELECT * FROM steps WHERE job=?", n)
        text = await worker.execute(reopened, step)
        (name,) = json.loads(reopened.job(n)["images"])
        path = reopened.dir / "images" / name
        self.assertIn(f'"{path}"', text)
        self.assertEqual(path.read_bytes(), b"picture")
        self.assertEqual(path.stat().st_mode & 0o077, 0)

    async def test_dispatcher_respects_owner(self):
        b = self.board
        b.cfg["agents"]["fake"] = {
            "cmd": [sys.executable, "-c", 'import os;print(os.environ["ALET_SESSION"])']
        }
        command(b, "add", "fake")
        n = b.submit("session one")
        self.assertEqual(b.one("SELECT phase FROM steps")[0], "direct")
        with self.assertRaises(ValueError):
            command(b, "remove", "fake")
        b.start("another")
        command(b, "add", "fake")
        n2 = b.submit("session two")
        with self.assertRaises(ValueError):
            b.job(n)
        self.assertNotIn("session one", prompt(b, b.one("SELECT * FROM steps WHERE job=?", n2)))
        tasks = {}
        for _ in range(4):
            worker.schedule(b, tasks)
            await asyncio.gather(*tasks.values())
        self.assertEqual([x[0] for x in b.rows("SELECT result FROM steps ORDER BY id")], ["1", "2"])
        self.assertEqual({e["job"] for e in b.events()}, {n2})
        b.switch(1)
        self.assertEqual({e["job"] for e in b.events()}, {n})

    def test_detail_and_secrets(self):
        b = self.board
        decoder = Output(
            "freehand", self.fail, lambda body, cmd, kind: b.emit(None, "agent", body, kind, cmd)
        )
        decoder.line(json.dumps({"type": "reasoning", "delta": "private"}))
        decoder.line(json.dumps({"type": "text", "delta": "Checking project files"}))
        for cmd in ["make test", "API_KEY=private"]:
            decoder.line(json.dumps({"type": "tool_start", "name": "bash", "args": {"command": cmd}}))
        self.assertEqual(b.event_window(None, None, 30, 0), [])
        events = b.event_window(None, None, 30, 1)
        self.assertEqual(events[0]["body"], "Checking project files")
        self.assertEqual(events[1]["detail"], "make test")
        self.assertNotIn("private", str([dict(e) for e in events]))

    def test_migration(self):
        b = self.board
        path = b.dir / "board.sqlite"
        b.db.close()
        with sqlite3.connect(path) as old:
            old.executescript("""DROP TABLE sessions; DROP TABLE presets; DROP INDEX by_session;
                ALTER TABLE events DROP COLUMN detail; ALTER TABLE events DROP COLUMN sid;
                ALTER TABLE jobs DROP COLUMN sid;
                INSERT INTO events(who,body,kind) VALUES('test','legacy','chat');""")
        old.close()
        b = self.open()
        self.assertFalse(b.members)
        self.assertFalse(b.events())
        b.switch(1)
        self.assertEqual(b.events()[0]["body"], "legacy")
        self.assertIn("deepseek3", b.roster())
