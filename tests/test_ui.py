import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from prompt_toolkit.application import create_app_session
from prompt_toolkit.data_structures import Point
from prompt_toolkit.input import DummyInput
from prompt_toolkit.mouse_events import MouseButton, MouseEvent, MouseEventType
from prompt_toolkit.output import DummyOutput

from app import store
from app.console import Console, Panel
from app.context import Meter, bar, samples
from app.control import command


class ContextAndMouse(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.enterContext(patch.object(store, "VAR", self.root / "data"))
        self.enterContext(patch.dict(os.environ, FREEHAND_HOME=tmp.name))
        self.enterContext(patch("app.sessions.shutil.which", return_value="/tmp/cli"))
        self.b = store.Board(self.root)
        self.addCleanup(self.b.db.close)
        self.b.wake = lambda: None
        command(self.b, "add", "freehand")
        self.spec = self.b.agents["freehand"]
        self.step = {"id": 1, "agent": "freehand"}

    def test_freehand_metadata(self):
        d = self.root / "sessions/test"
        (d / ".state").mkdir(parents=True)
        (d / "config.json").write_text('{"context_window":128000}')
        (d / ".state/meta.json").write_text('{"last_context_tokens":32000,"input_tokens":400000}')
        meter = Meter(self.b, self.step, self.spec, "example")
        meter.event({"type": "session", "path": str(d)})
        meter.event({"type": "result", "usage": {"input_tokens": 400000}})
        sample = samples(self.b)["freehand"]
        self.assertIn("25%", bar(self.b, self.spec, sample)[1])
        self.assertEqual(sample["estimate"], 0)
        command(self.b, "context", "freehand 64000")
        self.assertIn("50%", bar(self.b, self.b.agents["freehand"], sample)[1])
        command(self.b, "context", "freehand auto")
        self.assertIn("25%", bar(self.b, self.b.agents["freehand"], sample)[1])
        command(self.b, "model", "freehand another")
        self.assertNotIn("freehand", samples(self.b))

    def test_no_fictional_percent_or_cumulative_usage(self):
        m = Meter(self.b, self.step, {"format": "codex"}, "test")
        m.event({"type": "turn.completed", "usage": {"input_tokens": 99999}})
        sample = samples(self.b)["freehand"]
        text = bar(self.b, self.spec, sample)[1]
        self.assertIn("≈", text)
        self.assertNotIn("%", text)
        m.event({"info": {"last_token_usage": {"input_tokens": 100}, "model_context_window": 1000}})
        self.assertEqual(m.used, 100)
        self.assertEqual(m.capacity, 1000)
        self.b.start("empty")
        self.assertFalse(samples(self.b))

    def test_provider_inputs(self):
        for fmt, ev in [
            (
                "opencode",
                {
                    "type": "step_finish",
                    "part": {"tokens": {"input": 3, "cache": {"read": 4, "write": 1}}},
                },
            ),
            ("agy", {"event": "step_update", "step_update": {"usage": {"input_tokens": 8}}}),
            (
                "stream",
                {
                    "type": "assistant",
                    "message": {"usage": {"input_tokens": 5, "cache_read_input_tokens": 3}},
                },
            ),
        ]:
            meter = Meter(self.b, self.step, {"format": fmt}, "test")
            meter.event(ev)
            meter.event(ev)
            self.assertEqual(meter.used, 8)
            self.assertFalse(meter.estimate)

    def test_mouse_agent_menu_and_draft(self):
        with create_app_session(input=DummyInput(), output=DummyOutput()):
            ui = Console(self.b)
            ui.fill("черновик")
            panel = Panel(ui.sidebar, ui.move_side)
            panel.create_content(35, 20)
            panel.mouse_handler(
                MouseEvent(Point(2, 1), MouseEventType.MOUSE_UP, MouseButton.LEFT, frozenset())
            )
            self.assertEqual(ui.menu["agent"], "freehand")
            ui.cancel_menu()
            self.assertEqual(ui.editor.text, "черновик")
            ui.click_command("login", "freehand")
            self.assertEqual(ui.menu["kind"], "confirm_login")
            with patch.object(ui, "start_login") as login:
                ui.pick(0)
                login.assert_not_called()
            self.assertEqual(ui.editor.text, "черновик")
