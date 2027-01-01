import json
import os
import subprocess
import tempfile
import unittest
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from prompt_toolkit.application import create_app_session
from prompt_toolkit.data_structures import Point, Size
from prompt_toolkit.formatted_text import fragment_list_width
from prompt_toolkit.input import DummyInput, create_pipe_input
from prompt_toolkit.mouse_events import MouseButton, MouseEvent, MouseEventType
from prompt_toolkit.output import DummyOutput
from prompt_toolkit.output.vt100 import Vt100_Output

from app import store
from app.clipboard import copy_text, paste_image
from app.console import Console, Panel
from app.context import Meter, bar, samples
from app.control import command


def mouse(kind, x, y):
    return MouseEvent(Point(x, y), kind, MouseButton.LEFT, frozenset())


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
            ui.fill("draft")
            panel = Panel(ui.sidebar, ui.move_side)
            panel.create_content(35, 20)
            panel.mouse_handler(
                MouseEvent(Point(2, 1), MouseEventType.MOUSE_UP, MouseButton.LEFT, frozenset())
            )
            self.assertEqual(ui.menu["agent"], "freehand")
            ui.cancel_menu()
            self.assertEqual(ui.editor.text, "draft")
            ui.click_command("login", "freehand")
            self.assertEqual(ui.menu["kind"], "confirm_login")
            with patch.object(ui, "start_login") as login:
                ui.pick(0)
                login.assert_not_called()
            self.assertEqual(ui.editor.text, "draft")

    def test_drag_copies_visible_text_only_on_release(self):
        with create_app_session(input=DummyInput(), output=DummyOutput()):
            ui = Console(self.b)
            copied = []
            panel = Panel(ui.content, ui.move, copied.append)
            code = "  print('abcdefghijklmnop')\n  return 42"
            self.b.emit(1, "freehand", f"Привет `мир`\n```py\n{code}\n```", "result")
            panel.create_content(24, 20)
            bottom = len(panel.rows) - 1
            panel.mouse_handler(mouse(MouseEventType.MOUSE_DOWN, 99, bottom))
            panel.mouse_handler(mouse(MouseEventType.MOUSE_MOVE, 7, 4))
            self.b.emit(1, "freehand", "new message", "result")
            content = panel.create_content(24, 20)
            self.assertTrue(any("reverse" in style for style, _ in content.get_line(4)))
            self.assertEqual(copied, [])
            panel.mouse_handler(mouse(MouseEventType.MOUSE_UP, 7, 4))
            self.assertEqual(copied, [code])
            panel.create_content(24, 20)
            panel.mouse_handler(mouse(MouseEventType.MOUSE_DOWN, 8, 2))
            panel.mouse_handler(mouse(MouseEventType.MOUSE_UP, 14, 2))
            self.assertEqual(copied[-1], "вет мир")

    def test_drag_does_not_open_agent_menu(self):
        with create_app_session(input=DummyInput(), output=DummyOutput()):
            ui = Console(self.b)
            ui.fill("draft")
            main, side = [c for c in ui.app.layout.find_all_controls() if isinstance(c, Panel)]
            side.create_content(35, 20)
            main.create_content(60, 20)
            with patch("app.console.copy_text", return_value="Copied") as copy:
                side.mouse_handler(mouse(MouseEventType.MOUSE_DOWN, 4, 1))
                side.mouse_handler(mouse(MouseEventType.MOUSE_UP, 11, 1))
                copy.assert_called_once_with("freehand", ui.app.output)
                self.assertIsNone(ui.menu)
                main.mouse_handler(mouse(MouseEventType.MOUSE_DOWN, 1, 0))
                side.mouse_handler(mouse(MouseEventType.MOUSE_UP, 4, 1))
                self.assertIsNone(ui.menu)
                self.assertIsNone(main.start)
                side.mouse_handler(mouse(MouseEventType.MOUSE_DOWN, 4, 1))
                side.mouse_handler(mouse(MouseEventType.MOUSE_UP, 4, 1))
                self.assertEqual(ui.menu["agent"], "freehand")
                copy.assert_called_once()

    def test_editor_selection_copies_without_changing_draft(self):
        output = DummyOutput()
        y = output.get_size().rows - 2
        with create_pipe_input() as inp, create_app_session(input=inp, output=output):
            ui = Console(self.b)
            ui.fill("hello world")
            with patch("app.console.copy_text", return_value="Copied") as copy:
                # Left press, drag, release in the editor, then Ctrl+D.
                inp.send_text(f"\x1b[<0;5;{y}M\x1b[<32;10;{y}M\x1b[<0;10;{y}m\x04")
                ui.app.run()
                copy.assert_called_once_with("hello", output)
                self.assertEqual(ui.editor.text, "hello world")

    def test_clipboard_backends(self):
        output = Vt100_Output(StringIO(), lambda: Size(30, 120))
        with (
            patch.dict(os.environ, WAYLAND_DISPLAY="wayland-0", DISPLAY=":0"),
            patch("app.clipboard.subprocess.run") as run,
        ):
            run.side_effect = [FileNotFoundError(), None]
            copy_text("привет", output)
            self.assertEqual(run.call_args_list[0].args[0], ["wl-copy"])
            self.assertEqual(run.call_args.args[0], ["xclip", "-selection", "clipboard"])
            self.assertEqual(run.call_args.kwargs["input"], "привет".encode())
            self.assertEqual(output.stdout.getvalue(), "")
            run.side_effect = OSError()
            copy_text("hello", output)
            self.assertEqual(output.stdout.getvalue(), "\x1b]52;c;aGVsbG8=\x07")

    def test_image_clipboard(self):
        def output(data):
            return subprocess.CompletedProcess([], 0, stdout=data)

        png = (store.ROOT / "docs/brand/alet-mark.png").read_bytes()
        with (
            patch.dict(os.environ, WAYLAND_DISPLAY="wayland-0", DISPLAY=":0"),
            patch("app.clipboard.subprocess.run") as run,
        ):
            run.side_effect = [output(b"text/plain\nimage/png\n"), output(png)]
            self.assertEqual(paste_image(), ("png", png))
            self.assertEqual(run.call_args.args[0], ["wl-paste", "--no-newline", "--type", "image/png"])
            run.side_effect = [FileNotFoundError(), output(b"image/png\n"), output(png)]
            self.assertEqual(paste_image(), ("png", png))
            self.assertEqual(run.call_args.args[0][0], "xclip")
            run.side_effect = [output(b"text/plain\n")]
            with self.assertRaisesRegex(ValueError, "No PNG"):
                paste_image()
            run.side_effect = [output(b"image/png"), output(b"not a PNG")]
            with self.assertRaisesRegex(ValueError, "Invalid image"):
                paste_image()
            run.side_effect = [output(b"image/png"), output(png)]
            with patch("app.clipboard.MAX_IMAGE_BYTES", 10), self.assertRaisesRegex(ValueError, "20 MB"):
                paste_image()

    def test_paste_image_keys_and_text(self):
        with (
            create_pipe_input() as inp,
            create_app_session(input=inp, output=DummyOutput()),
            patch("app.console.paste_image", side_effect=[("png", b"first"), ("jpg", b"second")]),
        ):
            ui = Console(self.b)
            # Ctrl+V, F7, F8, bracketed text paste, Enter, Ctrl+D.
            inp.send_text("@freehand \x16\x1b[18~\x1b[19~\x1b[200~check this\x1b[201~\r\x04")
            ui.app.run()
            self.assertEqual(ui.images, [])
            job = self.b.job(1)
            self.assertEqual(job["title"], "check this")
            (name,) = json.loads(job["images"])
            self.assertEqual((self.b.dir / "images" / name).read_bytes(), b"first")
            self.assertIn("[Image 1]", self.b.events(1)[0]["body"])

    def test_image_draft_lifetime(self):
        with (
            create_app_session(input=DummyInput(), output=DummyOutput()),
            patch("app.console.paste_image", return_value=("png", b"picture")),
        ):
            ui = Console(self.b)
            ui.attach_image()
            ui.fill("@missing check")
            ui.editor.buffer.validate_and_handle()
            self.assertEqual(len(ui.images), 1)
            self.assertFalse(list((self.b.dir / "images").glob("*")))
            ui.fill("")
            ui.editor.buffer.validate_and_handle()
            self.assertEqual(ui.images, [])
            self.assertEqual(len(json.loads(self.b.job(1)["images"])), 1)
            ui.attach_image()
            ui.click_command("new")
            self.assertEqual(ui.images, [])

    def test_speakers_keep_their_styles_and_symbols(self):
        command(self.b, "clone", "freehand 2")
        with create_app_session(input=DummyInput(), output=DummyOutput()):
            ui = Console(self.b)
            symbols = ui.speaker_marks.copy()
            self.assertEqual(len(set(symbols.values())), 3)
            before = ui.speaker_styles.copy()
            self.assertEqual(len(set(before.values())), 3)
            first = ui.speaker("freehand")
            self.assertEqual(ui.inline("@freehand"), [("class:" + first, "@freehand")])
            command(self.b, "remove", "freehand")
            command(self.b, "add", "freehand default helper")
            ui.sync_speakers()
            for k, v in before.items():
                self.assertEqual(ui.speaker(k), v)
                self.assertEqual(ui.mark(k), symbols[k])
            self.assertNotIn(ui.speaker("helper"), before.values())
            members = ui.agent_rows(60)
            self.assertIn(
                "class:" + ui.speaker("freehand2"),
                [s for row in members for s, t in row if "freehand2" in t],
            )

    def test_profile_badges_follow_aliases_clones_and_old_sessions(self):
        command(self.b, "add", "deepseek-api default dev")
        self.b.set(f"speakers_{self.b.sid}", '["freehand", "dev"]')
        command(self.b, "clone", "dev")
        self.b.emit(1, "dev", "Working", "start")
        self.b.emit(1, "dev", "Done", "result")
        with create_app_session(input=DummyInput(), output=DummyOutput()):
            ui = Console(self.b)
            self.assertEqual(ui.avatar("dev"), ("badge", "DS"))
            self.assertEqual(ui.avatar("dev2"), ui.avatar("dev"))
            self.assertNotEqual(ui.avatar("freehand"), ui.avatar("dev"))
            self.assertIn(("class:badge", "DS"), ui.agent_rows(35)[4])
            ui.fill("@dev2")
            self.assertTrue(any(f[:2] == ("class:badge", "DS") for f in ui.menu_text()))
            ui.pick(0)
            self.assertEqual(ui.editor.text, "@dev2 ")
            command(self.b, "remove", "dev")
            ui.level = 1
            rows = ui.content(60, 20)
            self.assertEqual(sum(("class:badge", "DS") in row for row in rows), 2)

    def test_kitty_avatars_are_two_cells_and_share_deepseek_logo(self):
        output = Vt100_Output(StringIO(), lambda: Size(30, 120), term="xterm-kitty")
        with (
            patch.dict(os.environ, TMUX="", NO_COLOR="", PROMPT_TOOLKIT_COLOR_DEPTH=""),
            create_app_session(input=DummyInput(), output=output),
        ):
            ui = Console(self.b)
            for source in self.b.cfg["agents"]:
                style, text = ui.avatar(source, source)
                self.assertTrue(style.startswith("logo-"))
                self.assertEqual(fragment_list_width([("", text)]), 2)
            self.assertEqual(ui.avatar("dev", "deepseek-api"), ui.avatar("qa", "deepseek"))
            ui.header()
            output.flush()
            self.assertEqual(output.stdout.getvalue().count("\x1b_G"), 7)

    def test_summary_retains_live_agents_and_history(self):
        b = self.b
        b.emit(1, "dev", "starting", "start")
        b.emit(1, "qa", "testing", "start")
        b.emit(1, "dev", "running checks", "tool")
        b.emit(1, "dev", "Checked.", "result", phase="work")
        b.emit(2, "qa", "Done", "result", phase="work")
        visible = b.event_window(1, None, 10)
        self.assertEqual([r["body"] for r in visible], ["testing", "Checked."])
        self.assertEqual(
            [r["kind"] for r in b.event_window(1, None, 10, 1)], ["start", "start", "tool", "result"]
        )
        self.assertEqual(visible[-1]["phase"], "work")
        b.emit(1, "dev", "next stage", "start")
        self.assertEqual(b.event_window(1, None, 1)[0]["body"], "next stage")

    def test_turn_labels_and_code(self):
        with create_app_session(input=DummyInput(), output=DummyOutput()):
            ui = Console(self.b)
            self.b.emit(1, "You", "Verify `search`", "request")
            self.b.emit(1, "freehand", "Plan:\n1 · @freehand  Test", "result", phase="plan")
            self.b.emit(1, "freehand", "```sh\nmake test\n```", "result", phase="work")
            self.b.emit(1, "freehand", "**Done**", "result", phase="review")
            rows = ui.content(65, 40)
            text = "\n".join("".join(t for _, t in row) for row in rows)
            for label in ("You   Request", "freehand   Plan", "freehand   Report", "freehand   Review"):
                self.assertIn(label, text)
            self.assertNotIn("**", text)
            self.assertIn(("class:code", "make test"), [item for row in rows for item in row])

    def test_theme_is_monochrome(self):
        import re

        from app.console import THEME

        for style in THEME.values():
            for rgb in re.findall(r"#[a-fA-F0-9]{6}", style):
                self.assertEqual(rgb[1:3], rgb[3:5])
                self.assertEqual(rgb[3:5], rgb[5:7])
