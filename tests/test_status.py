"""Working/idle status indicator (v5.3.5)."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault(
    "ZIGGY_PC_HOME", tempfile.mkdtemp(prefix="nova-status-"))

from ziggy_pc.status import STATUS, StatusTracker, format_elapsed
from ziggy_pc.agent import Brain, Memory, execute_action


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class TestTracker(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.st = StatusTracker(clock=self.clock)

    def test_idle_by_default(self):
        snap = self.st.snapshot()
        self.assertEqual(snap["state"], "idle")
        self.assertEqual(snap["title"], "[Idle]")
        text, _ = self.st.pill_text()
        self.assertEqual(text, "● Idle")
        self.assertIn("Idle", self.st.describe())

    def test_task_shows_then_resets_to_idle(self):
        with self.st.task("building", "alien female"):
            self.clock.now += 12
            snap = self.st.snapshot()
            self.assertEqual(snap["state"], "building")
            self.assertEqual(snap["elapsed"], 12)
            self.assertIn("[Working: Building in Blender]",
                          snap["title"])
            text, _ = self.st.pill_text(frame=1)
            self.assertIn("Building in Blender: alien female", text)
            self.assertIn("12s", text)
        self.assertEqual(self.st.snapshot()["state"], "idle")
        self.assertIn("Last finished: ✅ alien female",
                      self.st.describe())

    def test_exception_resets_and_flashes_error(self):
        with self.assertRaises(RuntimeError):
            with self.st.task("cloning", "owner/repo"):
                raise RuntimeError("network gone")
        snap = self.st.snapshot()
        self.assertEqual(snap["state"], "error")
        self.assertIn("network gone", snap["label"])
        self.clock.now += 9  # flash expires
        self.assertEqual(self.st.snapshot()["state"], "idle")

    def test_priority_stack_waiting_beats_thinking(self):
        with self.st.task("thinking", "your message"):
            with self.st.task("speaking", "hello"):
                # thinking outranks speaking
                self.assertEqual(self.st.snapshot()["state"],
                                 "thinking")
            with self.st.task("waiting", "clone owner/repo"):
                snap = self.st.snapshot()
                self.assertEqual(snap["state"], "waiting")
                self.assertEqual(snap["active"], 2)
                text, _ = self.st.pill_text()
                self.assertIn("(+1 more)", text)
            self.assertEqual(self.st.snapshot()["state"],
                             "thinking")
        self.assertEqual(self.st.snapshot()["state"], "idle")

    def test_watchdog_stalled_with_last_step(self):
        with self.st.task("thinking", "hard question"):
            self.st.heartbeat("brain streaming")
            self.clock.now += 30
            self.assertFalse(self.st.snapshot()["stalled"])
            self.clock.now += 61  # >60s budget, no heartbeat
            snap = self.st.snapshot()
            self.assertTrue(snap["stalled"])
            self.assertIn("[Stalled: Thinking]", snap["title"])
            text, color = self.st.pill_text()
            self.assertIn("Stalled", text)
            self.assertIn("brain streaming", text)
            self.assertEqual(color, "#ef4444")
            # heartbeat revives it
            self.st.heartbeat("brain streaming")
            self.assertFalse(self.st.snapshot()["stalled"])

    def test_waiting_never_stalls(self):
        with self.st.task("waiting", "your confirm"):
            self.clock.now += 3600
            self.assertFalse(self.st.snapshot()["stalled"])

    def test_describe_working_lists_others(self):
        with self.st.task("thinking", "msg"):
            with self.st.task("searching", "upgrades for me"):
                out = self.st.describe()
                self.assertIn("Working", out)
                self.assertIn("Searching GitHub", out)
                self.assertIn("Also running:", out)

    def test_format_elapsed(self):
        self.assertEqual(format_elapsed(5), "5s")
        self.assertEqual(format_elapsed(75), "1m 15s")
        self.assertEqual(format_elapsed(3725), "1h 02m")


class TestWiring(unittest.TestCase):
    def setUp(self):
        self.brain = Brain(Memory(
            Path(tempfile.mkdtemp()) / "memory.json"))

    def test_status_command_idle(self):
        reply = self.brain.handle("status")
        self.assertIn("Idle", reply.text)
        reply = self.brain.handle("are you working")
        self.assertIn("Idle", reply.text)

    def test_status_command_while_working(self):
        with STATUS.task("building", "test castle"):
            reply = self.brain.handle("status")
            self.assertIn("Building in Blender", reply.text)
            self.assertIn("test castle", reply.text)

    def test_handle_is_thinking_task(self):
        seen = {}

        def llm(prompt, system=None, history=None, **kw):
            seen["state"] = STATUS.snapshot()["state"]
            return "hi there"

        self.brain.llm = llm
        self.brain.handle("tell me something interesting please")
        # free chat may or may not reach llm depending on route;
        # either way status must be back to idle afterwards
        self.assertEqual(STATUS.snapshot()["state"], "idle")
        if "state" in seen:
            self.assertEqual(seen["state"], "thinking")

    def test_execute_action_state_mapping(self):
        seen = {}

        def fake_inner(action, memory, **kw):
            seen["state"] = STATUS.snapshot()["state"]
            from ziggy_pc.agent import Reply
            return Reply("done", mood="happy")

        import ziggy_pc.agent as agent
        orig = agent._execute_action_inner
        agent._execute_action_inner = fake_inner
        try:
            execute_action(
                {"kind": "git_clone", "label": "clone a/b"},
                self.brain.memory, brain=self.brain)
            self.assertEqual(seen["state"], "cloning")
            execute_action(
                {"kind": "install_qwen_voice", "label": "qwen"},
                self.brain.memory, brain=self.brain)
            self.assertEqual(seen["state"], "installing")
            execute_action(
                {"kind": "blender_freeform", "label": "castle"},
                self.brain.memory, brain=self.brain)
            self.assertEqual(seen["state"], "building")
            execute_action(
                {"kind": "desktop_plan", "label": "click Save"},
                self.brain.memory, brain=self.brain)
            self.assertEqual(seen["state"], "desktop")
        finally:
            agent._execute_action_inner = orig
        self.assertEqual(STATUS.snapshot()["state"], "idle")

    def test_specific_status_commands_not_hijacked(self):
        # "voice status" etc. keep their own routes
        reply = self.brain.handle("animation status")
        self.assertIn("Animation", reply.text)


if __name__ == "__main__":
    unittest.main()
