"""v5.3.6 memory recall, from Cat's transcript:

Cat: "what do you remember about our chats?"
Nova: "Nothing saved yet. Say remember that..." — false. The
route checked only explicit "remember that" notes while the
session log, journal, opinions and bond sat full. Generic
memory questions must summarise ALL stores, grouped, with
honest gaps; a genuinely fresh install says so specifically.
Chat exchanges auto-save to the session log (+ daily journal
marker), not only explicit notes.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["ZIGGY_PC_HOME"] = tempfile.mkdtemp(prefix="ziggy_mem_")

import ziggy_pc.agent as A  # noqa: E402
from ziggy_pc.agent import Brain, Memory, _is_memory_summary_intent  # noqa: E402

HOME = Path(os.environ["ZIGGY_PC_HOME"])


class MemoryRecallTests(unittest.TestCase):
    def _brain(self, name):
        home = HOME / name
        home.mkdir(parents=True, exist_ok=True)
        os.environ["ZIGGY_PC_HOME"] = str(home)
        brain = Brain(Memory(home / "memory.json"))
        brain.llm = lambda *a, **k: "generic chat"
        return brain, home

    def _seeded(self, name):
        brain, home = self._brain(name)
        brain.mind.sessions.append(
            "user", "follow these blueprints exactly, alien female")
        brain.mind.sessions.append("assistant", "On it.")
        brain.mind.sessions.append(
            "user", "search github for anything that would make "
                    "you better")
        brain.mind.sessions.append("assistant", "Found six.")
        brain.mind.touch("hello nova")
        brain.journal("Cloned 4 upgrade picks into repos")
        brain.activity.append("clone", "vercel-labs/agent-desktop",
                              artifact=str(home / "repos"))
        return brain, home

    # -- the transcript bug ---------------------------------------
    def test_what_do_you_remember_about_our_chats(self):
        brain, _ = self._seeded("seeded1")
        # No explicit notes at all — the old route said
        # "Nothing saved yet" here.
        self.assertEqual(brain.memory.notes, [])
        reply = brain.handle("what do you remember about our chats?")
        self.assertNotIn("Nothing saved yet", reply.text)
        self.assertIn("Chats:", reply.text)
        self.assertIn("blueprints", reply.text)
        self.assertIn("make you better", reply.text)
        self.assertIn("Journal highlights", reply.text)
        self.assertIn("Cloned 4 upgrade picks", reply.text)
        self.assertIn("Opinions:", reply.text)
        self.assertIn("bond is", reply.text)
        self.assertIn("Last logged action: clone", reply.text)
        self.assertIn("Pinned notes: none yet", reply.text)

    def test_notes_still_listed(self):
        brain, _ = self._seeded("seeded2")
        brain.handle("remember that the dino game ships Friday")
        reply = brain.handle("what do you remember")
        self.assertIn("dino game ships Friday", reply.text)
        self.assertIn("Pinned notes (1)", reply.text)

    def test_memory_variants_route_to_summary(self):
        brain, _ = self._seeded("seeded3")
        for q in ("memory", "your memory", "recall our chats",
                  "what have we talked about",
                  "what do you remember about me",
                  "summarize our conversations",
                  "do you remember me"):
            reply = brain.handle(q)
            self.assertIn("Chats:", reply.text, q)

    def test_specific_topic_is_not_summary(self):
        self.assertFalse(_is_memory_summary_intent(
            "what do you remember about hatchling"))
        brain, _ = self._seeded("seeded4")
        brain.handle("remember that hatchling has a great lake")
        reply = brain.handle(
            "what do you remember about hatchling?")
        self.assertIn("great lake", reply.text)
        self.assertNotIn("Journal highlights", reply.text)

    # -- fresh install honesty ------------------------------------
    def test_fresh_install_says_so_specifically(self):
        brain, _ = self._brain("fresh")
        reply = brain.handle("what do you remember about our chats?")
        self.assertIn("fresh", reply.text)
        self.assertIn("seeded canon, not memories of you",
                      reply.text)
        self.assertIn("auto-save every exchange", reply.text)
        self.assertNotIn("Chats:", reply.text)

    # -- auto-save -------------------------------------------------
    def test_exchanges_auto_saved_without_remember_that(self):
        brain, home = self._brain("autosave")
        brain.handle("build me a volcano level please")
        entries = brain.mind.sessions.entries()
        texts = [e["text"] for e in entries]
        self.assertIn("build me a volcano level please", texts)
        self.assertTrue(any(e["role"] == "assistant"
                            for e in entries))
        # Daily journal marker, exactly once across exchanges.
        brain.handle("and add a lava river")
        journal = "".join(
            p.read_text(encoding="utf-8")
            for p in (home / "journal").glob("*.md"))
        self.assertEqual(journal.count("Chat session with Cat"), 1)
        # And recall now sees the chat with zero pinned notes.
        reply = brain.handle("what do you remember about our chats?")
        self.assertIn("volcano level", reply.text)

    def test_version(self):
        self.assertEqual(A.VERSION, "5.4.2")


if __name__ == "__main__":
    unittest.main()
