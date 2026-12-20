"""v5.3.4 context/routing failures, from Cat's transcript:

1. "find a picture of a car" -> bracket fake Blender search bar +
   invented image. Must route to real Chrome image search.
2. "stop the game. time to work" -> date/time reply (the word
   "time" hijacked it). Must switch to work mode.
3. "show me what you would install to make yourself better?" ->
   the same 6 repos already cloned/integrated in v5.0.0. Search
   must exclude integrated/cloned/kept/rejected and say so.
4. "we already did these give new options" -> generic spaceship
   chat. Must rerun excluding the previous shortlist, NEW only.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["ZIGGY_PC_HOME"] = tempfile.mkdtemp(prefix="ziggy_ctx_")

import ziggy_pc.agent as A  # noqa: E402
from ziggy_pc.agent import Brain, Memory  # noqa: E402
from ziggy_pc.proof import strip_stage_directions  # noqa: E402

HOME = Path(os.environ["ZIGGY_PC_HOME"])


def _repo(name, stars=5000):
    return {"name": name, "stars": stars, "desc": f"{name} desc",
            "url": f"https://github.com/{name}", "license": "MIT",
            "pushed_at": "2026-12-01", "language": "Python",
            "archived": False, "fork": False}


# Per-area candidate pools: the already-integrated repo on top,
# a fresh runner-up beneath it.
POOLS = {
    "memory": [_repo("memvid/memvid", 17461),
               _repo("acme/fresh-memory", 900)],
    "tts": [_repo("QwenLM/Qwen3-TTS", 15222),
            _repo("acme/fresh-voice", 800)],
    "vision": [_repo("microsoft/OmniParser", 25692),
               _repo("acme/fresh-vision", 700)],
    "blender": [_repo("sixtysix/blender-plugin", 2565),
                _repo("acme/fresh-blender", 600)],
    "desktop": [_repo("vercel-labs/agent-desktop", 29335),
                _repo("acme/fresh-hands", 500)],
    "companion": [_repo("fathah/hermes-desktop", 14705),
                  _repo("acme/fresh-persona", 400)],
}


def _stub_search(calls):
    def fake(query, limit=5):
        calls.append((query, limit))
        for key, pool in POOLS.items():
            if key in query:
                return [dict(r) for r in pool]
        return [dict(r) for r in POOLS["companion"]]
    return fake


class ContextRoutingTests(unittest.TestCase):
    def setUp(self):
        # Other test modules repoint ZIGGY_PC_HOME at import;
        # data_dir() reads it live, so restore ours per test.
        os.environ["ZIGGY_PC_HOME"] = str(HOME)

    def _brain(self, name):
        brain = Brain(Memory(HOME / name))
        brain.llm = lambda *a, **k: "generic spaceship chat"
        return brain

    # -- 1. picture requests --------------------------------------
    def test_find_picture_routes_to_chrome_image_search(self):
        brain = self._brain("pic.json")
        reply = brain.handle("find a picture of a car")
        self.assertEqual(reply.action["kind"], "open_chrome")
        self.assertIn("tbm=isch", reply.action["target"])
        self.assertIn("q=car", reply.action["target"])
        self.assertNotIn("[", reply.text)
        self.assertNotIn("Blender", reply.text)
        self.assertNotIn("spaceship", reply.text)

    def test_picture_variants(self):
        brain = self._brain("pic2.json")
        for text, needle in (
                ("show me a picture of a red raptor", "red+raptor"),
                ("find pictures of dinosaurs", "dinosaurs"),
                ("search for images of the moon", "moon"),
                ("pictures of cats", "cats")):
            reply = brain.handle(text)
            self.assertEqual(reply.action["kind"], "open_chrome", text)
            self.assertIn(needle, reply.action["target"], text)

    def test_claim_guard_strips_fake_search_bar(self):
        fake = ("[Blender opens a search bar. A car image appears: "
                "a sleek futuristic sports car.] Nice.")
        cleaned = strip_stage_directions(fake)
        self.assertNotIn("search bar", cleaned)
        self.assertNotIn("sports car", cleaned)
        # Variants without opens/appears keywords.
        for variant in ("[Blender search bar. A car image in "
                        "high detail.]",
                        "[Chrome browser showing pictures of cars]",
                        "[A photo of a car]"):
            self.assertNotIn("[", strip_stage_directions(variant),
                             variant)

    # -- 2. work mode, not the clock ------------------------------
    def test_stop_the_game_time_to_work_is_work_mode(self):
        brain = self._brain("work.json")
        reply = brain.handle("stop the game. time to work")
        self.assertIn("work mode", reply.text.lower())
        self.assertNotIn("2026", reply.text)
        self.assertNotIn("Sunday", reply.text)
        self.assertTrue(brain._work_mode)
        self.assertIn("WORK MODE", brain._system_prompt("x", "builder"))

    def test_time_questions_still_answer_clock(self):
        brain = self._brain("clock.json")
        for text in ("what time is it", "time", "what day is it"):
            reply = brain.handle(text)
            self.assertRegex(reply.text, r"\d{4}", text)
        # ...but "time to work" never does.
        reply = brain.handle("time to work")
        self.assertIn("work mode", reply.text.lower())

    # -- 3. search excludes integrated/cloned ---------------------
    def test_search_excludes_integrated_and_states_installed(self):
        brain = self._brain("search.json")
        brain._upgrade_picks = []
        calls = []
        orig = A.github_search
        A.github_search = _stub_search(calls)
        try:
            reply = brain.handle(
                "show me what you would install to make yourself "
                "better?")
        finally:
            A.github_search = orig
        for integrated in ("vercel-labs/agent-desktop",
                           "QwenLM/Qwen3-TTS", "memvid/memvid",
                           "fathah/hermes-desktop"):
            # Named only in the already-installed line, never as
            # a numbered pick.
            self.assertNotIn(f". {integrated} (", reply.text)
            self.assertNotIn(integrated,
                             [p["name"] for p in brain._upgrade_picks])
        self.assertIn("Already in me", reply.text)
        self.assertIn("agent-desktop (desktop hands", reply.text)
        self.assertIn("acme/fresh-memory", reply.text)
        self.assertTrue(all(limit >= 10 for _, limit in calls))

    def test_cloned_repos_folder_excluded(self):
        repos = HOME / "repos"
        (repos / "OmniParser").mkdir(parents=True, exist_ok=True)
        brain = self._brain("cloned.json")
        brain._upgrade_picks = []
        orig = A.github_search
        A.github_search = _stub_search([])
        try:
            reply = brain.handle("search github for anything that "
                                 "would make you better")
        finally:
            A.github_search = orig
        self.assertNotIn("microsoft/OmniParser",
                         [p["name"] for p in brain._upgrade_picks])
        self.assertIn("acme/fresh-vision", reply.text)

    # -- 4. new options follow-up ---------------------------------
    def test_we_already_did_these_give_new_options(self):
        brain = self._brain("new.json")
        brain._upgrade_picks = [
            {"name": "microsoft/OmniParser", "stars": 25692,
             "desc": "", "url": "https://github.com/microsoft/"
             "OmniParser", "license": "CC-BY-4.0",
             "pushed_at": "2026-11-01", "area": "Vision",
             "gives": "sharper eyes"},
            {"name": "sixtysix/blender-plugin", "stars": 2565,
             "desc": "", "url": "https://github.com/sixtysix/"
             "blender-plugin", "license": "BSD-3-Clause",
             "pushed_at": "2026-12-01", "area": "Blender",
             "gives": "stronger Blender hands"}]
        orig = A.github_search
        A.github_search = _stub_search([])
        try:
            reply = brain.handle(
                "we already did these give new options")
        finally:
            A.github_search = orig
        self.assertIn("NEW options only", reply.text)
        self.assertNotIn("spaceship", reply.text)
        names = [p["name"] for p in brain._upgrade_picks]
        self.assertNotIn("microsoft/OmniParser", names)
        self.assertNotIn("sixtysix/blender-plugin", names)
        self.assertIn("acme/fresh-vision", names)
        self.assertIn("acme/fresh-blender", names)

    def test_new_options_none_left_is_honest(self):
        brain = self._brain("none.json")
        brain._upgrade_picks = [
            {"name": "acme/fresh-memory", "stars": 1, "desc": "",
             "url": "https://github.com/acme/fresh-memory",
             "license": "MIT", "pushed_at": "2026-12-01",
             "area": "Memory", "gives": "x"}]
        # Pool where every candidate is integrated or previous.
        def only_known(query, limit=5):
            return [_repo("memvid/memvid"), _repo("acme/fresh-memory")]
        orig = A.github_search
        A.github_search = only_known
        try:
            reply = brain.handle("give new options")
        finally:
            A.github_search = orig
        self.assertIn("nothing new", reply.text)
        self.assertIn("won't re-offer", reply.text)
        self.assertNotIn("spaceship", reply.text)

    def test_intent_helpers(self):
        self.assertTrue(A._is_new_options_intent(
            "we already did these give new options"))
        self.assertTrue(A._is_new_options_intent("different ones"))
        self.assertFalse(A._is_new_options_intent(
            "make a blender dino"))
        self.assertTrue(A._is_work_mode_intent(
            "stop the game. time to work"))
        self.assertFalse(A._is_work_mode_intent("what time is it"))
        self.assertFalse(A._is_time_intent("time to work"))
        self.assertTrue(A._is_time_intent("what time is it"))
        self.assertEqual(A._picture_query("find a picture of a car"),
                         ("image", "car"))
        self.assertIsNone(A._picture_query("find files called car"))


if __name__ == "__main__":
    unittest.main()
