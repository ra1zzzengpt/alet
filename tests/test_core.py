import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import store, worker
from app.adapters import Output
from app.control import command
from app.plan import conflict, parse_plan, prompt


class BoardCase(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        project = Path(tmp.name)
        self.enterContext(patch.object(store, "VAR", project / "var"))
        self.b = store.Board(project)
        self.addCleanup(self.b.db.close)
        self.b.wake = lambda: None
        self.b.cfg["lead"] = "head"
        self.b.cfg["agents"] = {
            name: {"cmd": [sys.executable, "-c", 'print("готово")']} for name in ["head", "w1", "w2"]
        }
        self.b.save_members({k: {"source": k} for k in self.b.cfg["agents"]}, "head")
        self.tasks = {}

    async def tick(self):
        worker.schedule(self.b, self.tasks)
        await asyncio.gather(*self.tasks.values())

    def test_copies(self):
        path = self.b.project / "test.toml"
        path.write_text(
            'lead="ds"\nparallel=5\ntimeout=10\nmax_steps=5\n[agents.ds]\ncmd=["test"]\ncopies=3\n'
        )
        with patch.object(store, "CONFIG", path):
            profiles = store.config()["agents"]
            self.assertEqual(list(profiles), ["ds", "ds2", "ds3"])
            self.assertIsNot(profiles["ds"]["cmd"], profiles["ds2"]["cmd"])
            path.write_text(path.read_text() + '[agents.ds2]\ncmd=["x"]\n')
            with self.assertRaises(ValueError):
                store.config()

    async def test_accept_failed_work(self):
        b = self.b
        job = b.submit("task")
        b.db.execute("UPDATE steps SET state='done'")
        b.add_step(job, "w1", "work", 1, "часть", [])
        b.add_step(job, "head", "review", 2, "проверка")
        b.db.execute("UPDATE steps SET state='failed' WHERE phase='work'")
        b.db.execute("UPDATE jobs SET state='failed'")
        with self.assertRaises(ValueError):
            command(b, "accept", "1 head")
        command(b, "accept", "1 w1")
        self.assertEqual(b.job(job)["state"], "queued")
        await self.tick()
        await self.tick()
        self.assertEqual(b.job(job)["state"], "done")
        self.assertEqual(len(self.tasks), 1)
        self.assertIn("без повторного запуска", b.one("SELECT result FROM steps WHERE phase='work'")[0])

    def test_scrollback(self):
        from prompt_toolkit.application import create_app_session
        from prompt_toolkit.input import DummyInput
        from prompt_toolkit.output import DummyOutput

        from app.console import Console

        b = self.b
        with b.tx():
            for i in range(1, 551):
                b.emit(1 if i % 2 else 2, "user", f"event {i}")
        with create_app_session(input=DummyInput(), output=DummyOutput()):
            ui = Console(b)
            self.assertEqual(len(ui.content(70, 10)), 10)
            self.assertEqual(ui.top, (541, 0))
            ui.move(-3)
            pinned = ui.content(70, 10)
            self.assertEqual(ui.top, (538, 0))
            b.emit(1, "user", "new event")
            self.assertEqual(ui.content(70, 10), pinned)
            ui.jump(False)
            ui.content(70, 10)
            self.assertEqual(ui.top, (1, 0))
            for _ in range(70):
                ui.move(8)
                ui.content(70, 10)
            self.assertIsNone(ui.anchor)
            self.assertEqual(ui.top, (542, 0))
            ui.page_to("log", 2)
            ui.content(70, 10)
            ui.jump(False)
            ui.content(70, 10)
            self.assertEqual(ui.top, (2, 0))
            ui.jump(True)
            ui.content(70, 10)
            self.assertEqual(ui.top, (532, 0))
            self.assertIsNone(ui.anchor)

    def test_bad_plan_or_scope(self):
        for item in (
            {"files": ["../file"]},
            {"files": ["/root"]},
            {"files": ["a/*"]},
            {"agent": "x"},
            {"stage": 0},
            {"files": "a"},
        ):
            plan = json.dumps({"steps": [{"agent": "w1", "task": "a", **item}]})
            with self.assertRaises(ValueError):
                parse_plan(plan, ["w1"], 3, self.b.project)
        self.assertEqual(parse_plan('```json\n{"answer":"ok"}\n```', [], 1, self.b.project), "ok")

    def test_lock(self):
        def step(name, path):
            return {"agent": name, "files": json.dumps([path])}

        self.assertTrue(conflict(step("a", "*"), step("b", "a")))
        self.assertTrue(conflict(step("a", "src"), step("b", "src/x")))
        self.assertFalse(conflict(step("a", "src"), step("b", "src2")))
        self.assertTrue(conflict(step("a", "a"), step("a", "b")))

    async def test_parallel_then_review(self):
        b = self.b
        job = b.submit("Проверь")
        plan = json.dumps({"steps": [{"agent": n, "task": "ok", "files": [n]} for n in ("w1", "w2")]})
        b.cfg["agents"]["head"]["cmd"][-1] = "print(" + repr(plan) + ")"
        await self.tick()
        b.cfg["agents"]["head"]["cmd"][-1] = (
            'import sys; assert "уточнение" in sys.stdin.read();print("результат")'
        )
        worker.schedule(b, self.tasks)
        self.assertEqual(len(b.rows("SELECT 1 FROM steps WHERE state='running'")), 2)
        command(b, "note", "1 уточнение")
        await asyncio.gather(*self.tasks.values())
        await self.tick()
        await self.tick()
        self.assertEqual(b.job(job)["state"], "done")
        b.submit("Дальше")
        self.assertIn("результат", prompt(b, b.one("SELECT * FROM steps WHERE job=2")))

    async def test_serial_and_pause(self):
        b = self.b
        job = b.submit("один", "w1")
        b.add_step(job, "w2", "work", 0, "два")
        b.add_step(job, "head", "review", 1, "три")
        command(b, "pause")
        await self.tick()
        self.assertEqual(b.job(job)["state"], "queued")
        command(b, "resume")
        for n in [1, 2, 3]:
            await self.tick()
            self.assertEqual(len(b.rows("SELECT 1 FROM steps WHERE state='done'")), n)

    async def test_retry(self):
        b = self.b
        b.cfg["agents"]["w1"]["cmd"][-1] = "raise SystemExit(2)"
        job = b.submit("Текст", "w1")
        await self.tick()
        await self.tick()
        self.assertEqual(b.job(job)["state"], "failed")
        command(b, "retry", "1 w2")
        await self.tick()
        await self.tick()
        self.assertEqual(b.job(job)["state"], "done")

    async def test_cancel(self):
        b = self.b
        b.cfg["agents"]["w1"]["cmd"][-1] = "import time; time.sleep(20)"
        job = b.submit("Текст", "w1")
        worker.schedule(b, self.tasks)
        await asyncio.sleep(0.15)
        command(b, "cancel", "1")
        await self.tick()
        await self.tick()
        self.assertEqual(b.job(job)["state"], "cancelled")

    def test_messaging(self):
        b = self.b
        b.submit("тест", "w1")
        b.db.execute("UPDATE steps SET state='running'")
        with patch.dict(os.environ, ALET_JOB="1", ALET_AGENT="w1"):
            command(b, "say", "привет")
            self.assertIn("привет", command(b, "inbox"))

    def test_crash_recovery(self):
        b = self.b
        b.submit("тест", "w1")
        b.db.execute("UPDATE jobs SET state='running'")
        b.db.execute("UPDATE steps SET state='running'")
        worker.recover(b)
        worker.schedule(b, self.tasks)
        self.assertTrue(b.paused)
        self.assertEqual(b.job(1)["state"], "failed")


class Formats(unittest.TestCase):
    def test_agy_tool_and_result(self):
        events = []
        out = Output("agy", events.append)
        step = {
            "step_index": 0,
            "tool_name": "read_file",
            "tool_info": {"parameters": {"Path": "a.txt"}, "output": "private"},
        }
        for state in ("RUNNING", "DONE"):
            out.line(json.dumps({"event": "step_update", "step_update": {**step, "state": state}}))
        out.line(json.dumps({"event": "result", "result": {"status": "SUCCESS", "response": "готово"}}))
        self.assertEqual(out.result(0), "готово")
        self.assertEqual(len(events), 1)
        self.assertIn("a.txt", events[0])
        self.assertNotIn("private", events[0])

    def test_agy_failure(self):
        out = Output("agy", self.fail)
        out.line(json.dumps({"event": "step_update", "step_update": {"text_delta": "not final"}}))
        with self.assertRaises(ValueError):
            out.result(0)
        out.line(json.dumps({"event": "result", "result": {"status": "FAILED", "response": "quota"}}))
        with self.assertRaisesRegex(ValueError, "quota"):
            out.result(0)

    def test_events(self):
        for fmt, event in [
            ("freehand", {"type": "result", "summary": "тест"}),
            ("opencode", {"type": "text", "part": {"text": "тест"}}),
            ("codex", {"type": "item.completed", "item": {"type": "agent_message", "text": "тест"}}),
            ("stream", {"type": "result", "result": "тест"}),
        ]:
            output = Output(fmt, lambda msg: self.fail(msg))
            output.line(json.dumps({"type": "reasoning", "delta": "ignore"}))
            output.line(json.dumps(event))
            self.assertEqual(output.result(0), "тест")
            with self.assertRaises(ValueError):
                output.result(2)
