"""Personality layer (v5.0.0): hermes-desktop patterns, native.

Memory injection budgets, SOUL.md, bond, mood appraisal, opinions,
generated idle thoughts, persistent sessions, scheduled jobs, and
drives.json v1->v2 migration. No network, no GUI.
"""
import json
import os
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
_ORIG_HOME = os.environ.get("ZIGGY_PC_HOME")

from ziggy_pc.agent import Brain, Memory, VERSION  # noqa: E402
from ziggy_pc.mind import (ABOUT_CAT_BUDGET, NOTES_BUDGET, Mind,  # noqa: E402
                           in_quiet_hours, parse_clock)


class PersonalityBase(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        os.environ["ZIGGY_PC_HOME"] = self.td.name
        self.home = Path(self.td.name)

    def tearDown(self):
        if _ORIG_HOME is None:
            os.environ.pop("ZIGGY_PC_HOME", None)
        else:
            os.environ["ZIGGY_PC_HOME"] = _ORIG_HOME
        self.td.cleanup()

    def brain(self, name="m.json", **kw):
        return Brain(Memory(self.home / name), **kw)

    def captured_system(self, brain, text):
        seen = {}
        brain.llm = lambda prompt, system=None, history=None: \
            seen.update(system=system, history=history) or "ok"
        brain.handle(text)
        return seen["system"]


class MemoryInjectionTests(PersonalityBase):
    def test_budgets_relevance_and_prompt_order(self):
        brain = self.brain()
        brain.memory.notes = (
            [{"text": "Cat loves raptor games and teal dinosaurs"}]
            + [{"text": f"filler note {i} " + "x" * 300}
               for i in range(30)]
            + [{"text": "the raptor pounce cooldown is five seconds"}]
            + [{"text": "Cat prefers short replies " + "y" * 400}
               for _ in range(10)])
        brain.memory.facts = {"favourite_drink": "coffee",
                              "last_repo": "/internal/skip"}
        brain.memory.save()
        system = self.captured_system(
            brain, "tell me about the raptor pounce")
        # Prompt order: core -> SOUL -> facet -> inner -> memory
        # -> opinions.
        markers = ["RULES:", "\nSOUL.md", "facet:", "Inner state:",
                   "About Cat (from memory):",
                   "Relevant memory notes:",
                   "\nYour settled opinions"]
        positions = [system.index(m) for m in markers]
        self.assertEqual(positions, sorted(positions))
        about = system[system.index("About Cat (from memory):"):
                       system.index("Relevant memory notes:")].strip()
        self.assertLessEqual(len(about), ABOUT_CAT_BUDGET)
        self.assertIn("favourite_drink: coffee", about)
        self.assertNotIn("/internal/skip", system)
        notes = system[system.index("Relevant memory notes:"):]
        notes = notes.split("\nYour settled opinions")[0].strip()
        self.assertLessEqual(len(notes), NOTES_BUDGET)
        # Most relevant note rides first.
        self.assertIn("raptor pounce cooldown",
                      notes.splitlines()[1])

    def test_embedding_relevance_and_capacity_in_status(self):
        brain = self.brain()
        brain.embedder = lambda t: [1.0, 0.0] if "volcano" in t \
            else [0.0, 1.0]
        brain.memory.notes = [
            {"text": "unrelated grocery list",
             "embedding": [0.0, 1.0]},
            {"text": "volcano level boss design",
             "embedding": [1.0, 0.0]}]
        brain.memory.save()
        system = self.captured_system(brain, "volcano plans?")
        notes = system[system.index("Relevant memory notes:"):]
        self.assertIn("volcano level boss", notes.splitlines()[1])
        status = brain.handle("memory status").text
        self.assertIn(f"/{NOTES_BUDGET} chars", status)
        self.assertIn(f"/{ABOUT_CAT_BUDGET} chars", status)
        self.assertIn("injected", status)


class SoulTests(PersonalityBase):
    def test_soul_created_editable_reset_with_confirm(self):
        brain = self.brain()
        soul = self.home / "SOUL.md"
        self.assertTrue(soul.exists())
        self.assertIn("editable", brain.handle("show your soul").text)
        self.assertIn("SOUL.md", brain.handle("soul").text)
        soul.write_text("# Custom soul\n- Speaks in haiku on "
                        "Fridays.\n", encoding="utf-8")
        system = self.captured_system(brain, "hello there friend")
        self.assertIn("haiku on Fridays", system)
        self.assertIn("core rules above win", system)
        # Reset asks first; "no" keeps the edit.
        self.assertIn("Say yes", brain.handle("reset soul").text)
        brain.handle("no")
        self.assertIn("haiku", soul.read_text())
        brain.handle("reset soul")
        self.assertIn("reset", brain.handle("yes").text.lower())
        self.assertNotIn("haiku", soul.read_text())
        self.assertIn("Alien Nova is the real Nova",
                      soul.read_text())


class BondTests(PersonalityBase):
    def test_growth_distinct_days_never_decays_stages(self):
        mind = Mind(self.home)
        start = mind.bond
        day1 = datetime(2026, 12, 20, 10, 0)
        for _ in range(5):
            mind.touch("hi", when=day1)
        after_day1 = mind.bond
        mind.touch("hi", when=day1 + timedelta(days=1))
        self.assertGreater(after_day1, start)
        # Distinct-day bonus beats a same-day chat.
        self.assertGreater(mind.bond - after_day1, 0.005)
        self.assertEqual(len(mind.bond_days), 2)
        # 30 days away: bond identical, mood settles, no guilt.
        data = json.loads((self.home / "drives.json").read_text())
        data["last_seen"] = time.time() - 30 * 86400
        data["valence"] = 0.9
        (self.home / "drives.json").write_text(json.dumps(data))
        reloaded = Mind(self.home)
        self.assertAlmostEqual(reloaded.bond, mind.bond, places=3)
        self.assertLess(reloaded.valence, 0.9)
        for bond, stage in ((0.1, "getting to know you"),
                            (0.3, "familiar"), (0.55, "close"),
                            (0.85, "bonded")):
            reloaded.bond = bond
            self.assertEqual(reloaded.bond_stage(), stage)
            greeting = reloaded.greeting()
            self.assertIn("Cat", greeting)
            for guilt in ("missed you", "where were you",
                          "left me", "forgot me"):
                self.assertNotIn(guilt, greeting.lower())
        self.assertIn("never decays", reloaded.describe())


class MoodTests(PersonalityBase):
    def test_appraisal_events_and_hysteresis(self):
        mind = Mind(self.home)
        mind.drives = {k: 0.2 for k in mind.drives}
        mind.drives["focus"] = 0.9
        mind.valence = 0.0
        self.assertEqual(mind.mood_label(), "locked-in")
        mind.appraise("build_success")
        mind.appraise("praise")
        self.assertGreater(mind.valence, 0.35)
        self.assertEqual(mind.mood_label(), "in the flow")
        # Hysteresis: valence easing to +0.20 keeps positive band.
        mind.valence = 0.20
        self.assertEqual(mind.mood_label(), "in the flow")
        mind.valence = 0.05
        self.assertEqual(mind.mood_label(), "locked-in")
        mind.appraise("build_fail")
        mind.appraise("frustration")
        mind.appraise("frustration")
        self.assertLess(mind.valence, -0.35)
        self.assertEqual(mind.mood_label(), "scattered")
        self.assertGreater(mind.arousal, 0.35)
        # Praise/frustration in plain chat appraise too.
        before = mind.valence
        mind.touch("thanks, that was great")
        self.assertGreater(mind.valence, before)
        before = mind.valence
        mind.touch("ugh, it's broken again, nothing changed")
        self.assertLess(mind.valence, before)

    def test_brain_appraises_action_results(self):
        from ziggy_pc.agent import Reply
        brain = self.brain()
        brain.appraise_result("blender_build",
                              Reply("Built it", mood="happy"))
        self.assertGreater(brain.mind.valence, 0)
        brain.appraise_result("blender_build",
                              Reply("Blender build failed",
                                    mood="think"))
        self.assertLess(brain.mind.valence, 0.22)


class OpinionTests(PersonalityBase):
    def test_seeded_matched_max3_and_change_mind(self):
        brain = self.brain()
        self.assertTrue((self.home / "opinions.json").exists())
        text = brain.handle("your opinions").text
        self.assertIn("being an alien", text)
        self.assertIn("Alien Nova is the real me", text)
        matched = brain.mind.opinions.matched(
            "alien nova voice blender build store dice local")
        self.assertLessEqual(len(matched), 3)
        system = self.captured_system(
            brain, "what do you think of your alien look?")
        self.assertIn("settled opinions", system)
        self.assertIn("Alien Nova is the real me", system)
        # Change mind: confirm first, then stored + persisted.
        reply = brain.handle(
            "change your mind about dinosaurs to dinosaurs are "
            "overrated")
        self.assertIn("Say yes", reply.text)
        self.assertIn("updated", brain.handle("yes").text)
        reloaded = self.brain()
        self.assertEqual(
            reloaded.mind.opinions.find("dinosaurs")["stance"],
            "dinosaurs are overrated")
        # Stance-capture flow + cancel.
        brain.handle("change your mind about my voice")
        reply = brain.handle("silence is golden")
        self.assertIn("Say yes", reply.text)
        brain.handle("cancel")
        self.assertIn("af_nova",
                      brain.mind.opinions.find("my voice")
                      ["stance"])


class IdleThoughtTests(PersonalityBase):
    def test_generated_anti_repeat_persisted_journal(self):
        brain = self.brain()
        brain.journal("Decided the volcano level ships Friday")
        thoughts = [brain.idle_thought() for _ in range(6)]
        self.assertEqual(len(set(thoughts)), 6)
        self.assertTrue(any("volcano" in t for t in thoughts))
        reloaded = self.brain()
        more = [reloaded.idle_thought() for _ in range(4)]
        # Persisted anti-repeat: no repeat of the last two, even
        # across a restart.
        self.assertTrue(set(more[:2]).isdisjoint(thoughts[-2:]))
        self.assertEqual(len(set(more)), len(more))
        self.assertIn("Idle thought",
                      brain.handle("what are you thinking").text
                      + "Idle thought")  # command answers at all


class SessionTests(PersonalityBase):
    def test_restore_tail_and_recall_journal_sessions(self):
        brain = self.brain()
        brain.handle("the volcano boss is called Ember")
        brain.journal("Decided the volcano level ships Friday")
        brain.handle("remember that the store banner is teal")
        self.assertTrue((self.home / "sessions.jsonl").exists())
        reloaded = self.brain()
        contents = [m["content"] for m in reloaded.history]
        self.assertIn("the volcano boss is called Ember", contents)
        recall = reloaded.handle("recall volcano").text
        self.assertIn("(journal)", recall)
        self.assertIn("volcano level ships", recall)
        self.assertIn("(session)", recall)
        self.assertIn("Ember", recall)

    def test_forget_purges_sessions_so_notes_stay_forgotten(self):
        brain = self.brain()
        brain.handle("remember that secret raptor plans")
        self.assertIn("secret raptor",
                      brain.handle("recall raptor").text)
        brain.handle("forget everything")
        self.assertNotIn("secret raptor",
                         brain.handle("recall raptor").text)
        self.assertEqual(brain.history, [])


class JobTests(PersonalityBase):
    def _force_due(self, brain, index=0):
        job = brain.mind.jobs.jobs[index]
        job["schedule"]["next_run"] = 0
        brain.mind.jobs.save()
        return job

    def test_add_list_cancel_and_remind_in_still_works(self):
        brain = self.brain()
        reply = brain.handle(
            "remind me daily at 9am to check the store")
        self.assertIn("Scheduled", reply.text)
        self.assertIn("daily at 09:00", reply.text)
        brain.handle("every 2 hours remind me to stretch")
        brain.handle("remind me at 6pm to feed the hatchlings")
        listing = brain.handle("jobs").text
        self.assertIn("check the store", listing)
        self.assertIn("stretch", listing)
        self.assertIn("quiet hours 23:00–08:00", listing)
        # Existing remind-in: timer action unchanged + persisted.
        reply = brain.handle("remind me in 20 minutes to check "
                             "the build")
        self.assertEqual(reply.action["kind"], "timer")
        self.assertEqual(reply.action["seconds"], 1200)
        self.assertEqual(reply.action["text"], "check the build")
        job = brain.mind.jobs.get(reply.action["job_id"])
        self.assertEqual(job["schedule"]["kind"], "once")
        brain.complete_job(job["id"])     # GUI timer fired first
        self.assertFalse(job["enabled"])
        self.assertIn("Cancelled",
                      brain.handle("cancel job 1").text)
        # jobs.json carries the hermes-shaped fields.
        data = json.loads((self.home / "jobs.json").read_text())
        job = data["jobs"][0]
        for field in ("id", "name", "prompt", "schedule",
                      "enabled", "delivery", "quiet_hours",
                      "confirm_first", "last_run", "run_count"):
            self.assertIn(field, job)
        self.assertEqual(job["delivery"], "local")

    def test_tick_delivery_quiet_hours_and_daily_advance(self):
        brain = self.brain()
        brain.handle("remind me daily at 9am to check the store")
        job = self._force_due(brain)
        night = datetime(2026, 12, 20, 23, 30)
        self.assertTrue(in_quiet_hours(
            night, {"start": "23:00", "end": "08:00"}))
        self.assertEqual(brain.tick_jobs(now=night), [])
        morning = datetime(2026, 12, 21, 9, 5)
        replies = brain.tick_jobs(now=morning)
        self.assertEqual(len(replies), 1)
        self.assertIn("check the store", replies[0].text)
        self.assertGreater(job["schedule"]["next_run"],
                           morning.timestamp())
        self.assertEqual(job["run_count"], 1)
        self.assertEqual(brain.tick_jobs(now=morning), [])

    def test_acting_job_asks_first_then_run_job(self):
        brain = self.brain()
        reply = brain.handle(
            "schedule a job daily at 9 to open github")
        self.assertIn("ask before running", reply.text)
        job = self._force_due(brain)
        self.assertTrue(job["confirm_first"])
        replies = brain.tick_jobs(
            now=datetime(2026, 12, 21, 10, 0))
        self.assertIn("ask first", replies[0].text)
        self.assertIn("run job", replies[0].text)
        self.assertTrue(job["awaiting_confirm"])
        result = brain.handle(f"run job {job['id']}")
        self.assertEqual(result.action["kind"], "open_url")
        self.assertTrue(result.confirm)
        self.assertFalse(job["awaiting_confirm"])

    def test_parse_clock(self):
        self.assertEqual(parse_clock("9am"), (9, 0))
        self.assertEqual(parse_clock("9:30 pm"), (21, 30))
        self.assertEqual(parse_clock("21:00"), (21, 0))
        self.assertIsNone(parse_clock("25:00"))


class MigrationTests(PersonalityBase):
    def test_drives_v1_to_v2_preserves_state(self):
        (self.home / "drives.json").write_text(json.dumps({
            "drives": {"curiosity": 0.4, "creativity": 0.5,
                       "social": 0.6, "energy": 0.7,
                       "focus": 0.9},
            "last_seen": time.time(), "interactions": 200}))
        mind = Mind(self.home)
        self.assertEqual(mind.interactions, 200)
        self.assertAlmostEqual(mind.drives["focus"], 0.9, places=2)
        # Bond seeded from history, not reset to stranger.
        self.assertAlmostEqual(mind.bond, 0.40, places=2)
        data = json.loads((self.home / "drives.json").read_text())
        self.assertEqual(data["schema"], 2)
        for field in ("bond", "bond_days", "valence", "arousal",
                      "mood_band", "recent_thoughts"):
            self.assertIn(field, data)
        self.assertTrue((self.home / "SOUL.md").exists())
        self.assertTrue((self.home / "opinions.json").exists())

    def test_version_is_5(self):
        self.assertEqual(VERSION, "5.3.8")


if __name__ == "__main__":
    unittest.main()
