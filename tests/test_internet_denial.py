"""v5.3.8 internet denial, from Cat's transcript:

Cat: "what creature lives the deepest in the ocean"
Nova: "The Mariana Trench has the hadal snailfish ..."
Cat: "no i havent can you show a picture"
Nova: describes it, offers a Blender sketch.
Cat: "use the internet to show me it"
Nova: "I don't have internet access" — false; Chrome show-me,
picture search (v5.3.4), web search/fetch and GitHub all exist.

Fixes: follow-up picture routing resolves the subject from
recent chat; capability self-knowledge in the persona prompt;
false-incapability guard rewrites denial sentences.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["ZIGGY_PC_HOME"] = tempfile.mkdtemp(prefix="ziggy_net_")

import ziggy_pc.agent as A  # noqa: E402
from ziggy_pc.agent import Brain, Memory  # noqa: E402
from ziggy_pc.proof import guard_capability_denials  # noqa: E402

HOME = Path(os.environ["ZIGGY_PC_HOME"])

SNAILFISH_HISTORY = [
    {"role": "user",
     "content": "what creature lives the deepest in the ocean"},
    {"role": "assistant",
     "content": "The Mariana Trench has the hadal snailfish — "
                "it lives over 6 miles deep, where pressure is "
                "100x Earth's. They're tiny, translucent, and "
                "survive with weird enzymes. Ever seen one?"},
    {"role": "user", "content": "no i havent can you show a picture"},
]


class InternetDenialTests(unittest.TestCase):
    def setUp(self):
        os.environ["ZIGGY_PC_HOME"] = str(HOME)

    def _brain(self, name, history=None):
        brain = Brain(Memory(HOME / name))
        brain.llm = lambda *a, **k: (
            "I don't have internet access, but I can build a "
            "3D model of the hadal snailfish in Blender.")
        brain.history = list(history or [])
        brain._last_subject = ""
        return brain

    # -- 1. follow-up picture routing -----------------------------
    def test_show_a_picture_resolves_snailfish(self):
        brain = self._brain("a.json", SNAILFISH_HISTORY)
        reply = brain.handle("can you show a picture")
        self.assertEqual(reply.action["kind"], "open_chrome")
        self.assertIn("tbm=isch", reply.action["target"])
        self.assertIn("q=hadal+snailfish", reply.action["target"])
        self.assertNotIn("don't have internet", reply.text)
        self.assertNotIn("Blender", reply.text)

    def test_use_the_internet_to_show_me_it(self):
        brain = self._brain("b.json", SNAILFISH_HISTORY)
        reply = brain.handle("use the internet to show me it")
        self.assertEqual(reply.action["kind"], "open_chrome")
        self.assertIn("q=hadal+snailfish", reply.action["target"])
        self.assertNotIn("don't have internet", reply.text)

    def test_pronoun_variants(self):
        for text in ("show me it", "show it to me",
                     "let me see it", "what does it look like",
                     "google it", "show a picture"):
            brain = self._brain("c.json", SNAILFISH_HISTORY)
            reply = brain.handle(text)
            self.assertEqual(reply.action["kind"], "open_chrome",
                             text)
            self.assertIn("hadal+snailfish",
                          reply.action["target"], text)

    def test_internet_with_explicit_subject(self):
        brain = self._brain("d.json")
        reply = brain.handle(
            "use the internet to show me a hadal snailfish")
        self.assertIn("q=hadal+snailfish", reply.action["target"])
        reply = brain.handle(
            "use the internet to show me a picture of a red raptor")
        self.assertIn("q=red+raptor", reply.action["target"])

    def test_no_subject_asks_instead_of_denying(self):
        brain = self._brain("e.json")
        # Shared test HOME has earlier tests' sessions; a fresh
        # install has none.
        brain.mind.sessions.entries = lambda: []
        reply = brain.handle("show me it")
        self.assertIn("picture of what", reply.text)
        self.assertIn("I do have internet", reply.text)
        self.assertNotIn("don't have internet", reply.text)

    def test_followup_does_not_hijack_other_show_me(self):
        self.assertIsNone(A._followup_picture_query(
            "show me what you would install to make yourself "
            "better"))
        self.assertIsNone(A._followup_picture_query(
            "show your soul"))
        self.assertIsNone(A._followup_picture_query(
            "show progress"))
        self.assertIsNone(A._followup_picture_query(
            "show me the render"))

    def test_subject_extraction(self):
        self.assertEqual(
            A._subject_from_text(
                "The Mariana Trench has the hadal snailfish — "
                "it lives over 6 miles deep."),
            "hadal snailfish")
        self.assertEqual(
            A._subject_from_text(
                "It's called the blobfish, and it looks sad."),
            "blobfish")
        self.assertIsNone(A._subject_from_text(
            "what creature lives the deepest in the ocean"))
        self.assertIsNone(A._subject_from_text("use the internet "
                                              "to show me it"))

    # -- 2. capability self-knowledge -----------------------------
    def test_persona_knows_capabilities(self):
        brain = self._brain("f.json")
        prompt = brain._system_prompt("show me it", "companion")
        self.assertIn("you DO have internet", prompt)
        self.assertIn("Chrome show-me", prompt)
        self.assertIn("picture/video search", prompt)
        self.assertIn("web search/fetch", prompt)
        self.assertIn("GitHub", prompt)
        self.assertIn("Look button is your camera", prompt)
        self.assertIn("desktop hands:", prompt)
        self.assertIn("NEVER claim you have no internet", prompt)
        self.assertIn("you DO have internet",
                      A.PERSONAS["nova"])

    # -- 3. false-incapability guard ------------------------------
    def test_denial_guard_rewrites(self):
        for fake in (
                "I don't have internet access, but I can build "
                "a 3D model in Blender.",
                "I don't have a camera, but I can describe it.",
                "Sorry, I'm offline right now.",
                "I can't browse the web.",
                "I have no internet, so no pictures."):
            cleaned = guard_capability_denials(fake)
            self.assertIn("I do have internet", cleaned, fake)
            self.assertNotIn("don't have", cleaned, fake)

    def test_denial_guard_keeps_real_limits(self):
        for real in (
                "I can't access your bank online.",
                "I don't have access to your email password.",
                "Desktop hands aren't installed yet.",
                "Things I can do right now, no internet brain "
                "needed: open chrome."):
            self.assertEqual(guard_capability_denials(real), real)

    def test_free_chat_denial_never_reaches_cat(self):
        brain = self._brain("g.json", SNAILFISH_HISTORY)
        reply = brain.handle("tell me something interesting")
        self.assertNotIn("don't have internet", reply.text)
        self.assertIn("I do have internet", reply.text)

    def test_version(self):
        self.assertEqual(A.VERSION, "5.3.9")


if __name__ == "__main__":
    unittest.main()
