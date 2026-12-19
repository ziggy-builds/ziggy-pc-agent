import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["ZIGGY_PC_HOME"] = tempfile.mkdtemp(prefix="ziggy_test_")

from ziggy_pc.agent import Brain, Memory, make_blender_script  # noqa: E402


class BrainTests(unittest.TestCase):
    def setUp(self):
        self.brain = Brain(Memory(Path(os.environ["ZIGGY_PC_HOME"]) / "m.json"))

    def test_help_and_greeting(self):
        self.assertIn("github search", self.brain.handle("help").text)
        self.assertEqual(self.brain.handle("hi").mood, "happy")

    def test_memory_roundtrip(self):
        self.brain.handle("remember that the dino game ships Friday")
        self.assertIn("dino game", self.brain.handle("what do you remember").text)
        reloaded = Brain(Memory(Path(os.environ["ZIGGY_PC_HOME"]) / "m.json"))
        self.assertIn("dino game", reloaded.handle("memory").text)

    def test_open_actions_require_confirm(self):
        reply = self.brain.handle("open github")
        self.assertTrue(reply.confirm)
        self.assertEqual(reply.action["kind"], "open_url")
        reply = self.brain.handle("open ziggy-builds/hatchling-godot")
        self.assertEqual(reply.action["target"],
                         "https://github.com/ziggy-builds/hatchling-godot")

    def test_unknown_open_is_honest(self):
        self.assertIsNone(self.brain.handle("open the pod bay doors").action)

    def test_blender_script_generated(self):
        path = make_blender_script("dino", Path(os.environ["ZIGGY_PC_HOME"]))
        self.assertTrue(path.exists())
        self.assertIn("import bpy", path.read_text())
        reply = self.brain.handle("make a blender tree")
        self.assertIn("make_tree.py", reply.text)

    def test_offline_chat_fallback_mentions_ollama(self):
        self.assertIn("ollama", self.brain.handle("tell me a story").text.lower())

    def test_llm_hook_used(self):
        self.brain.llm = lambda prompt: "local answer"
        self.assertEqual(self.brain.handle("anything").text, "local answer")


if __name__ == "__main__":
    unittest.main()
