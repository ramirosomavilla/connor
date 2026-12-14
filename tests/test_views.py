"""python3 -m unittest discover -s tests   (stdlib only; never opens the mic)"""
import array
import io
import math
import os
import sys
import unittest
from contextlib import redirect_stdout

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from connor import inputs, listen, speech, ui  # noqa: E402


class ClaudeViewTest(unittest.TestCase):
    def test_call_shows_main_argument_and_every_field(self):
        out = ui.claude_call("Edit", {"file_path": "/a/b.py", "old_string": "x = 1\ny = 2", "new_string": "x = 1"})
        self.assertIn("Edit(/a/b.py)", out)
        self.assertIn("old_string:", out)
        self.assertIn("y = 2", out)

    def test_call_cuts_huge_inputs(self):
        out = ui.claude_call("Write", {"file_path": "f", "content": "\n".join(map(str, range(1000)))})
        self.assertIn(f"+{1000 - ui.INPUT_LINES} lines", out)

    def test_result_is_cut_and_reads_content_blocks(self):
        out = ui.claude_result(True, [{"type": "text", "text": "\n".join(f"l{i}" for i in range(50))}])
        self.assertIn("⎿", out)
        self.assertIn("l0", out)
        self.assertNotIn("l49", out)
        self.assertIn(f"+{50 - ui.RESULT_LINES} lines", out)

    def test_text_keeps_say_tags(self):
        self.assertIn("<say>hola</say>", ui.claude_text("<say>hola</say>\n\n## x"))


class DockHistoryTest(unittest.TestCase):
    def test_toggle_redraws_the_other_view(self):
        dock = ui.Dock()                 # no terminal: lines are printed as they come
        buf = io.StringIO()
        with redirect_stdout(buf):
            dock.log("connor-only", None)
            dock.log(None, "claude-only")
            dock.print("both")
            self.assertEqual(buf.getvalue().split(), ["connor-only", "both"])
            buf.truncate(0)
            buf.seek(0)
            dock.toggle_view()
        shown = buf.getvalue()
        self.assertEqual(dock.view, "claude")
        self.assertIn("claude-only", shown)
        self.assertIn("both", shown)
        self.assertNotIn("connor-only", shown)


class PublishedStateTest(unittest.TestCase):
    def test_dock_states_fold_onto_registry_states(self):
        p = ui.Presence()
        p.waiting = True
        self.assertEqual(p.published(False), ("listening", ""))
        p.transcribing = True
        self.assertEqual(p.published(False)[0], "hearing")
        p.busy, p.note = True, "Miro el cli."
        self.assertEqual(p.published(False), ("working", "Miro el cli."))
        p.step = "$ make test"
        self.assertEqual(p.published(True), ("working", "$ make test"))
        p.asking = True
        self.assertEqual(p.published(False)[0], "asking")
        q = ui.Presence()
        q.muted, q.waiting = True, True
        self.assertEqual(q.state(False), "muted")
        self.assertEqual(q.published(False)[0], "listening")
        self.assertEqual(set(ui.INSTANCE_STATE.values()) - {"listening", "hearing", "working", "speaking",
                                                             "paused", "asking"}, set())
        self.assertEqual(set(ui.STATES), set(ui.INSTANCE_STATE))


def _frame(amp):
    return array.array("h", (int(amp * math.sin(i / 3)) for i in range(listen.FRAME_BYTES // 2))).tobytes()


class WindowEnergyTest(unittest.TestCase):
    def tearDown(self):
        speech.gate.noise = 0.0

    def test_quiet_or_noisy_room_is_not_transcribed(self):
        quiet = [_frame(50)] * 66
        self.assertFalse(inputs.Inputs._voiced(quiet))
        speech.gate.noise = 2000          # a loud fan: its level is the floor, not voice
        self.assertFalse(inputs.Inputs._voiced([_frame(3000)] * 66))

    def test_voice_is_transcribed(self):
        self.assertTrue(inputs.Inputs._voiced([_frame(50)] * 50 + [_frame(8000)] * 16))


class LazyServersTest(unittest.TestCase):
    def test_no_server_until_needed_and_none_without_whisper_server(self):
        listen.stop_servers()
        self.assertEqual(listen.running_servers(), [])
        saved = listen._enabled
        listen._enabled = False
        try:
            self.assertIsNone(listen.server("phrase"))
        finally:
            listen._enabled = saved


if __name__ == "__main__":
    unittest.main()
