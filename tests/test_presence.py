"""Animated presence (v5.3.0): blink rhythm, breathing, face map,
animation toggle persistence. Headless: no tkinter window."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ziggy_pc import agent as A
from ziggy_pc.presence import (BlinkScheduler, animation_enabled,
                               breathing_offset, face_for, frame_index)


class BlinkTests(unittest.TestCase):
    def test_irregular_intervals_within_bounds(self):
        sched = BlinkScheduler(seed=7, start=0.0)
        blinks, was = [], False
        now = 0.0
        while now < 120.0:
            closed = sched.update(now)
            if closed and not was:
                blinks.append(now)
            was = closed
            now += 0.02
        self.assertGreaterEqual(len(blinks), 15)
        gaps = [b - a for a, b in zip(blinks, blinks[1:])]
        # Single gaps 2.5-6s; double-blink gaps ~0.35s allowed.
        for gap in gaps:
            self.assertTrue(gap < 0.6 or 2.4 <= gap <= 6.1, gap)
        self.assertGreater(len(set(round(g, 1) for g in gaps)), 3)

    def test_blink_is_brief(self):
        sched = BlinkScheduler(seed=3, start=0.0)
        closed = [t / 100 for t in range(2000)
                  if sched.update(t / 100)]
        self.assertTrue(closed)
        # ~140ms per blink at 10ms sampling: runs stay short.
        run = longest = 1
        for a, b in zip(closed, closed[1:]):
            run = run + 1 if b - a < 0.02 else 1
            longest = max(longest, run)
        self.assertLessEqual(longest, 16)


class FaceTests(unittest.TestCase):
    def test_reply_mood_wins(self):
        for mood in ("talk", "think", "happy", "sleep"):
            self.assertEqual(
                face_for(mood, valence=-0.9, energy=0.1), mood)

    def test_inner_state_faces(self):
        self.assertEqual(face_for("idle", energy=0.2), "sleep")
        self.assertEqual(face_for("idle", quiet_hours=True,
                                  idle_seconds=900), "sleep")
        self.assertEqual(face_for("idle", quiet_hours=True,
                                  idle_seconds=60), "idle")
        self.assertEqual(face_for("idle", valence=0.6), "happy")
        self.assertEqual(face_for("idle", valence=-0.6,
                                  arousal=0.8), "think")
        self.assertEqual(face_for("idle"), "idle")

    def test_breathing_and_frames(self):
        vals = [breathing_offset(t / 10) for t in range(200)]
        self.assertLessEqual(max(vals), 6.0)
        self.assertGreaterEqual(min(vals), -6.0)
        self.assertEqual(frame_index(1.0, 16, 8), 8)
        self.assertEqual(frame_index(5.0, 0, 8), 0)

    def test_animation_enabled(self):
        self.assertTrue(animation_enabled(None))
        self.assertTrue(animation_enabled({}))
        self.assertFalse(animation_enabled({"animation": False}))


class ToggleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(
            os.environ, {"ZIGGY_PC_HOME": self.tmp.name})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_toggle_persists_to_config(self):
        brain = A.Brain(A.Memory(), config={"animation": True})
        reply = brain.handle("animation off")
        self.assertIn("off", reply.text.lower())
        self.assertFalse(brain.config["animation"])
        saved = json.loads(
            (Path(self.tmp.name) / "config.json").read_text())
        self.assertFalse(saved["animation"])
        reply = brain.handle("animation status")
        self.assertIn("off", reply.text.lower())
        brain.handle("animation on")
        self.assertTrue(brain.config["animation"])

    def test_version(self):
        self.assertEqual(A.VERSION, "5.3.3")


if __name__ == "__main__":
    unittest.main()
