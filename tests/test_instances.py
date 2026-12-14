"""python3 -m unittest discover -s tests   (stdlib only; never opens the mic)"""
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from connor import instances  # noqa: E402


def write_instance(pid, started, **extra):
    rec = {"pid": pid, "session": f"sess-{pid}-0000-0000", "agent": "claude", "cwd": f"/tmp/proj{pid}",
           "project": f"proj{pid}", "state": "listening", "step": "", "state_since": started,
           "started": started, "updated": time.time()}
    rec.update(extra)
    instances._write_json(instances._path(pid), rec)
    return rec


class InstancesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["CONNOR_STATE_DIR"] = self.tmp.name
        instances._mic_cache.clear()
        self.procs = [subprocess.Popen(["sleep", "60"]) for _ in range(3)]
        self.a, self.b, self.c = (p.pid for p in self.procs)

    def tearDown(self):
        instances.unregister()
        for p in self.procs:
            p.kill()
            p.wait()
        self.tmp.cleanup()
        os.environ.pop("CONNOR_STATE_DIR", None)

    def dead_pid(self):
        p = subprocess.Popen(["true"])
        p.wait()
        return p.pid

    def test_dead_and_silent_instances_are_swept(self):
        write_instance(self.a, 1)
        dead = self.dead_pid()
        write_instance(dead, 2)
        write_instance(self.b, 3, updated=time.time() - instances.STALE_AFTER - 5)    # pid reused
        with open(os.path.join(instances._instances_dir(), "junk.json"), "w") as f:
            f.write("{not json")
        live = instances.list_instances()
        self.assertEqual([r["pid"] for r in live], [self.a])
        self.assertEqual(sorted(os.listdir(instances._instances_dir())), [f"{self.a}.json"])

    def test_newest_has_the_mic_by_default_and_focus_moves_it(self):
        write_instance(self.a, 1)
        write_instance(self.b, 2)
        self.assertTrue(instances.has_mic(self.b))
        self.assertFalse(instances.has_mic(self.a))
        self.assertEqual(instances.focus(str(self.a)), self.a)
        self.assertTrue(instances.has_mic(self.a))
        self.assertFalse(instances.has_mic(self.b))
        self.assertEqual(instances.focus(f"sess-{self.b}"), self.b)              # session prefix
        self.assertEqual(instances.focus(f"proj{self.a}"), self.a)              # project name
        with self.assertRaises(LookupError):
            instances.focus("nope")
        self.assertEqual(instances.focus("none"), 0)
        self.assertFalse(instances.has_mic(self.a) or instances.has_mic(self.b))

    def test_dead_mic_owner_falls_back_to_newest(self):
        write_instance(self.a, 1)
        write_instance(self.b, 2)
        instances.focus(str(self.a))
        self.procs[0].kill()
        self.procs[0].wait()
        instances._mic_cache.clear()
        self.assertTrue(instances.has_mic(self.b))

    def test_register_takes_the_mic_and_unregister_hands_it_back(self):
        write_instance(self.a, 1)
        rec = instances.register(agent="claude", session="abc", cwd="/tmp/somewhere/myproj")
        self.assertEqual(rec["project"], "myproj")
        self.assertTrue(instances.has_mic())
        self.assertFalse(instances.has_mic(self.a))
        instances.set_state("working", "Reading cli.py")
        saved = instances._read_json(instances._path(os.getpid()))
        self.assertEqual((saved["state"], saved["step"]), ("working", "Reading cli.py"))
        instances.set_state("working")                       # keeps the step
        self.assertEqual(instances._read_json(instances._path(os.getpid()))["step"], "Reading cli.py")
        instances.update(session="def", cwd="/tmp/other")
        saved = instances._read_json(instances._path(os.getpid()))
        self.assertEqual((saved["session"], saved["project"]), ("def", "other"))
        instances.unregister()
        self.assertFalse(os.path.exists(instances._path(os.getpid())))
        instances._mic_cache.clear()
        self.assertTrue(instances.has_mic(self.a))

    def test_unregistered_process_always_has_the_mic(self):
        self.assertTrue(instances.has_mic())
        self.assertEqual(instances.speed(), 1.0)

    def test_speed_default_and_per_instance(self):
        write_instance(self.a, 1)
        write_instance(self.b, 2)
        instances.set_speed("1.5x")
        self.assertEqual(instances.speed(self.a), 1.5)
        instances.set_speed("0.5", str(self.b))
        self.assertEqual((instances.speed(self.a), instances.speed(self.b)), (1.5, 0.5))
        instances.set_speed(1)                                # a global change clears overrides
        self.assertEqual(instances.speed(self.b), 1.0)
        with self.assertRaises(ValueError):
            instances.set_speed("9")
        instances.register(cwd="/tmp/x")
        instances.set_speed("0.5", str(os.getpid()))
        self.assertEqual(instances.rate(195), "98")

    def test_cli_json_and_text(self):
        write_instance(self.a, 1, state="working", step="Running tests")
        write_instance(self.b, 2)
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(instances.main(["instances", "--json"]), 0)
        data = json.loads(out.getvalue())
        self.assertEqual(data["active_pid"], self.b)
        self.assertEqual([r["has_mic"] for r in data["instances"]], [True, False])
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(instances.main(["focus", str(self.a)]), 0)
            self.assertEqual(instances.main(["speed", "1.5", str(self.a)]), 0)
            self.assertEqual(instances.main(["instances"]), 0)
        self.assertIn("* mic", out.getvalue().splitlines()[-1])
        self.assertIn("1.5x · Running tests", out.getvalue())
        self.assertEqual(instances.main(["focus", "missing"]), 1)
        self.assertEqual(instances.main(["bogus"]), 2)

    def test_control_writes_are_atomic(self):
        instances.focus("none")
        leftovers = [n for n in os.listdir(self.tmp.name) if n.startswith(".tmp-")]
        self.assertEqual(leftovers, [])
        self.assertEqual(instances.read_control()["active_pid"], 0)


if __name__ == "__main__":
    unittest.main()
