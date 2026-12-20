"""Proactive check-ins (v5.1.0): stubbed fetchers and clock.

Baseline-silent first look, real-change triggers, quiet hours,
daily/min-gap/per-source caps, opt-out, absence, parse/fetch
failure silence, build + watched-file completion, tone. No
network, no GUI.
"""
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
_ORIG_HOME = os.environ.get("ZIGGY_PC_HOME")

from ziggy_pc.agent import Brain, Memory, Reply, VERSION  # noqa: E402
from ziggy_pc.proactive import (ProactiveCheckins,  # noqa: E402
                                parse_store, parse_treehouse)

T0 = datetime(2026, 12, 21, 10, 0)      # a daytime Monday-ish


def treehouse_page(plays, likes=1):
    return (f"<html><title>Primal Frontier</title>"
            f"<p>{plays} plays · {likes} likes</p></html>")


def store_page(products):
    cards = "".join(
        f'<div class="card"><a href="https://payhip.com/b/{pid}">'
        f"{title}</a> <span>${price:.2f}</span></div>"
        for pid, title, price in products)
    return f"<html><title>GalaxyWrites - Payhip</title>{cards}</html>"


BASE_STORE = [("J8pT3", "GRAVEBOUND", 9.99),
              ("TC5BR", "SOVEREIGN'S CITY", 9.99)]


class StubFetcher:
    def __init__(self):
        self.pages = {"treehouse": treehouse_page(13),
                      "store": store_page(BASE_STORE)}
        self.calls = []
        self.fail = False

    def __call__(self, url, timeout=8):
        self.calls.append(url)
        if self.fail:
            raise OSError("network down")
        return self.pages["treehouse" if "treehouse" in url
                          else "store"]


class ProactiveBase(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        os.environ["ZIGGY_PC_HOME"] = self.td.name
        self.home = Path(self.td.name)
        self.fetcher = StubFetcher()

    def tearDown(self):
        if _ORIG_HOME is None:
            os.environ.pop("ZIGGY_PC_HOME", None)
        else:
            os.environ["ZIGGY_PC_HOME"] = _ORIG_HOME
        self.td.cleanup()

    def engine(self, **config):
        return ProactiveCheckins(self.home, fetcher=self.fetcher,
                                 config=config or None)

    def baselined(self, **config):
        eng = self.engine(**config)
        eng.note_interaction(T0)
        self.assertEqual(eng.tick(now=T0), [])   # silent baseline
        return eng


class ParserTests(ProactiveBase):
    def test_treehouse_shapes_and_rejections(self):
        self.assertEqual(parse_treehouse(treehouse_page(13, 2)),
                         {"plays": 13, "likes": 2})
        self.assertEqual(
            parse_treehouse('Primal Frontier {"plays": 1,234}'),
            {"plays": 1234, "likes": None})
        self.assertIsNone(parse_treehouse("<p>99 plays</p>"))
        self.assertIsNone(parse_treehouse(
            "<title>Primal Frontier</title><p>play now!</p>"))
        self.assertIsNone(parse_treehouse(""))

    def test_store_shapes_and_rejections(self):
        parsed = parse_store(store_page(BASE_STORE))
        self.assertEqual(parsed["count"], 2)
        self.assertEqual(parsed["products"]["J8pT3"],
                         {"title": "GRAVEBOUND", "price": 9.99})
        self.assertIsNone(parse_store(
            "<title>GalaxyWrites</title><p>JS renders this</p>"))
        self.assertIsNone(parse_store(store_page(BASE_STORE)
                                      .replace("GalaxyWrites",
                                               "OtherShop")))


class TriggerTests(ProactiveBase):
    def test_baseline_silent_then_plays_change_once(self):
        eng = self.baselined()
        self.assertEqual(eng.tick(now=T0 + timedelta(hours=1)), [])
        self.fetcher.pages["treehouse"] = treehouse_page(16, 3)
        msgs = eng.tick(now=T0 + timedelta(hours=2))
        self.assertEqual(len(msgs), 1)
        self.assertIn("3 new plays", msgs[0]["text"])
        self.assertIn("16 total", msgs[0]["text"])
        self.assertIn("Likes are up too: 3", msgs[0]["text"])
        self.assertEqual(msgs[0]["sources"], ["treehouse"])
        # No repeat, and a dip/recovery is parser noise, not news.
        self.assertEqual(eng.tick(now=T0 + timedelta(hours=7)), [])
        self.fetcher.pages["treehouse"] = treehouse_page(9)
        self.assertEqual(eng.tick(now=T0 + timedelta(hours=8)), [])
        self.fetcher.pages["treehouse"] = treehouse_page(16)
        self.assertEqual(eng.tick(now=T0 + timedelta(hours=9)), [])

    def test_store_add_price_remove(self):
        eng = self.baselined()
        self.fetcher.pages["store"] = store_page(
            BASE_STORE + [("AbC12", "AI DUNGEON MASTER", 12.50)])
        msgs = eng.tick(now=T0 + timedelta(hours=1))
        self.assertIn("New on the GalaxyWrites shelf: "
                      "AI DUNGEON MASTER ($12.50)", msgs[0]["text"])
        self.assertIn("holds 3 products now (was 2)",
                      msgs[0]["text"])
        self.fetcher.pages["store"] = store_page(
            [("J8pT3", "GRAVEBOUND", 7.99),
             ("AbC12", "AI DUNGEON MASTER", 12.50)])
        # Next morning: past the store's 12h per-source cooldown.
        msgs = eng.tick(now=T0 + timedelta(hours=23))
        self.assertIn("GRAVEBOUND changed price on GalaxyWrites: "
                      "$9.99 → $7.99", msgs[0]["text"])
        self.assertIn("SOVEREIGN'S CITY is no longer",
                      msgs[0]["text"])

    def test_simultaneous_changes_combine_into_one(self):
        eng = self.baselined()
        self.fetcher.pages["treehouse"] = treehouse_page(20)
        self.fetcher.pages["store"] = store_page(
            BASE_STORE + [("AbC12", "NEW THING", 5.00)])
        msgs = eng.tick(now=T0 + timedelta(hours=1))
        self.assertEqual(len(msgs), 1)
        self.assertEqual(sorted(msgs[0]["sources"]),
                         ["store", "treehouse"])
        self.assertIn("20 total", msgs[0]["text"])
        self.assertIn("NEW THING", msgs[0]["text"])

    def test_poll_interval_gates_network(self):
        eng = self.baselined()
        calls = len(self.fetcher.calls)
        eng.tick(now=T0 + timedelta(minutes=5))
        self.assertEqual(len(self.fetcher.calls), calls)
        eng.tick(now=T0 + timedelta(minutes=31))
        self.assertEqual(len(self.fetcher.calls), calls + 2)


class CapTests(ProactiveBase):
    def test_quiet_hours_hold_then_morning_delivery(self):
        eng = self.baselined()
        self.fetcher.pages["treehouse"] = treehouse_page(14)
        night = datetime(2026, 12, 21, 23, 30)
        self.assertEqual(eng.tick(now=night), [])
        self.assertEqual(len(eng.state["pending"]), 1)
        morning = datetime(2026, 12, 22, 8, 5)
        msgs = eng.tick(now=morning)
        self.assertEqual(len(msgs), 1)
        self.assertIn("14 total", msgs[0]["text"])

    def test_min_gap_and_daily_cap(self):
        eng = self.baselined()
        self.fetcher.pages["treehouse"] = treehouse_page(14)
        self.assertEqual(
            len(eng.tick(now=T0 + timedelta(hours=1))), 1)
        self.fetcher.pages["store"] = store_page(
            BASE_STORE + [("AbC12", "NEW THING", 5.00)])
        # 1h later: min gap (4h) holds it.
        self.assertEqual(eng.tick(now=T0 + timedelta(hours=2)), [])
        self.assertEqual(
            len(eng.tick(now=T0 + timedelta(hours=5, minutes=5))),
            1)
        # Daily cap (2) now reached: a build finishing is held
        # until tomorrow even past the min gap.
        eng.note_interaction(T0 + timedelta(hours=5))
        (self.home / "last_build.json").write_text(json.dumps(
            {"desc": "volcano level", "at": 1, "finished": False}))
        eng.tick(now=T0 + timedelta(hours=5, minutes=40))
        (self.home / "last_build.json").write_text(json.dumps(
            {"desc": "volcano level", "at": 2, "finished": True,
             "ok": True}))
        self.assertEqual(
            eng.tick(now=T0 + timedelta(hours=9, minutes=30)), [])
        msgs = eng.tick(now=T0 + timedelta(days=1))
        self.assertEqual(len(msgs), 1)
        self.assertIn("volcano level", msgs[0]["text"])

    def test_per_source_cooldown(self):
        eng = self.baselined()
        self.fetcher.pages["treehouse"] = treehouse_page(14)
        self.assertEqual(
            len(eng.tick(now=T0 + timedelta(hours=1))), 1)
        self.fetcher.pages["treehouse"] = treehouse_page(15)
        # Past min gap + under daily cap, inside 12h cooldown.
        self.assertEqual(eng.tick(now=T0 + timedelta(hours=6)), [])
        msgs = eng.tick(now=T0 + timedelta(days=1))
        self.assertIn("15 total", msgs[0]["text"])

    def test_pending_expires_instead_of_stale_news(self):
        eng = self.baselined()
        self.fetcher.pages["treehouse"] = treehouse_page(14)
        eng.tick(now=datetime(2026, 12, 21, 23, 30))   # held
        later = datetime(2026, 12, 24, 10, 0)          # >48h on
        eng.note_interaction(later)
        self.assertEqual(eng.tick(now=later), [])
        self.assertEqual(eng.state["pending"], [])


class OptOutAndFailureTests(ProactiveBase):
    def test_opt_out_stops_polling_check_now_still_works(self):
        eng = self.baselined()
        eng.set_enabled(False)
        self.fetcher.pages["treehouse"] = treehouse_page(30)
        calls = len(self.fetcher.calls)
        self.assertEqual(eng.tick(now=T0 + timedelta(hours=2)), [])
        self.assertEqual(len(self.fetcher.calls), calls)
        msgs = eng.tick(now=T0 + timedelta(hours=2), force=True)
        self.assertIn("30 total", msgs[0]["text"])
        eng.set_enabled(True)
        self.assertIn("ON", eng.summary(now=T0))

    def test_parse_and_fetch_failures_silent_baseline_kept(self):
        eng = self.baselined()
        self.fetcher.pages["treehouse"] = "<html>redesign!</html>"
        self.assertEqual(eng.tick(now=T0 + timedelta(hours=1)), [])
        self.assertIn("treehouse", eng.state["last_error"])
        self.assertEqual(
            eng.state["baselines"]["treehouse"]["plays"], 13)
        self.fetcher.fail = True
        self.assertEqual(eng.tick(now=T0 + timedelta(hours=2)), [])
        self.assertIn("network down",
                      eng.state["last_error"]["store"]["error"])
        self.assertIn("silent", eng.summary(now=T0))
        self.fetcher.fail = False
        self.fetcher.pages["treehouse"] = treehouse_page(14)
        msgs = eng.tick(now=T0 + timedelta(hours=3))
        self.assertIn("1 new play", msgs[0]["text"])
        self.assertNotIn("treehouse", eng.state["last_error"])


class AbsenceTests(ProactiveBase):
    def test_long_absence_once_no_guilt_then_reset(self):
        eng = self.baselined()
        self.assertEqual(eng.tick(now=T0 + timedelta(hours=47)), [])
        msgs = eng.tick(now=T0 + timedelta(hours=49))
        self.assertEqual(len(msgs), 1)
        self.assertEqual(msgs[0]["sources"], ["absence"])
        for guilt in ("missed you", "where were you", "forgot"):
            self.assertNotIn(guilt, msgs[0]["text"].lower())
        self.assertEqual(eng.tick(now=T0 + timedelta(hours=55)), [])
        eng.note_interaction(T0 + timedelta(hours=56))
        msgs = eng.tick(now=T0 + timedelta(hours=56 + 49))
        self.assertEqual(msgs[0]["sources"], ["absence"])

    def test_post_launch_grace_hour(self):
        eng = self.baselined()
        launch = T0 + timedelta(hours=72)     # back after 3 days
        eng.note_startup(launch)
        # Greeting covers the return; no absence note right away.
        self.assertEqual(eng.tick(now=launch + timedelta(
            minutes=30)), [])
        # Still no chat an hour after launch: now it may queue.
        msgs = eng.tick(now=launch + timedelta(hours=2))
        self.assertEqual(msgs[0]["sources"], ["absence"])

    def test_interaction_drops_queued_absence_note(self):
        eng = self.baselined()
        night = T0 + timedelta(hours=61)      # 23:00, quiet
        self.assertEqual(night.hour, 23)
        self.assertEqual(eng.tick(now=night), [])
        self.assertEqual(len(eng.state["pending"]), 1)
        eng.note_interaction(night + timedelta(minutes=5))
        self.assertEqual(eng.state["pending"], [])


class BuildAndFileTests(ProactiveBase):
    def _write_build(self, desc, at, finished, ok=True):
        (self.home / "last_build.json").write_text(json.dumps(
            {"desc": desc, "at": at, "finished": finished,
             "ok": ok}))

    def test_build_request_silent_completion_announced(self):
        eng = self.baselined()
        self._write_build("alien bust", 100, False)
        self.assertEqual(eng.tick(now=T0 + timedelta(hours=1)), [])
        self._write_build("alien bust", 200, True)
        msgs = eng.tick(now=T0 + timedelta(hours=2))
        self.assertIn("build finished while you were away: "
                      "alien bust", msgs[0]["text"])

    def test_build_seen_live_or_failed(self):
        eng = self.baselined()
        self._write_build("dino", 100, False)
        eng.tick(now=T0 + timedelta(hours=1))
        eng.note_interaction(T0 + timedelta(hours=2))
        self._write_build("dino", 200, True)
        # Cat chatted 5 minutes ago: he saw it land, stay quiet.
        self.assertEqual(
            eng.tick(now=T0 + timedelta(hours=2, minutes=5)), [])
        self._write_build("castle", 300, False)
        eng.tick(now=T0 + timedelta(hours=3))
        self._write_build("castle", 400, True, ok=False)
        msgs = eng.tick(now=T0 + timedelta(hours=4))
        self.assertIn("but it failed: castle", msgs[0]["text"])
        self.assertEqual(msgs[0]["mood"], "think")

    def test_watched_file_appears_after_settling(self):
        eng = self.baselined(min_gap_hours=0)
        target = self.home / "render.glb"
        eng.watch_file(str(target))
        self.assertEqual(eng.tick(now=T0 + timedelta(hours=1)), [])
        target.write_bytes(b"x" * 2048)
        fresh = T0 + timedelta(hours=2)
        os.utime(target, (fresh.timestamp() - 5,) * 2)
        # Still being written (mtime 5s old < 20s settle): hold.
        self.assertEqual(eng.tick(now=fresh), [])
        settled = fresh + timedelta(seconds=30)
        msgs = eng.tick(now=settled)
        self.assertIn("Watched file appeared: render.glb "
                      "(2,048 bytes)", msgs[0]["text"])
        self.assertTrue(eng.unwatch_file("render.glb"))
        self.assertEqual(eng.state["watch_files"], [])


class ToneTests(ProactiveBase):
    def test_drives_and_mood_colour_opener_facts_exact(self):
        openers = []
        for drives, valence in (
                ({"social": 0.9, "focus": 0.2}, 0.0),
                ({"social": 0.2, "focus": 0.9}, 0.0),
                ({"social": 0.2, "focus": 0.2}, 0.6)):
            with tempfile.TemporaryDirectory() as td:
                fetcher = StubFetcher()
                eng = ProactiveCheckins(Path(td), fetcher=fetcher)
                eng.note_interaction(T0)
                eng.tick(now=T0)
                fetcher.pages["treehouse"] = treehouse_page(14)
                msgs = eng.tick(now=T0 + timedelta(hours=1),
                                drives=drives, valence=valence)
                self.assertIn("14 total", msgs[0]["text"])
                openers.append(msgs[0]["text"].split(".")[0])
        self.assertEqual(len(set(openers)), 3)


class BrainIntegrationTests(ProactiveBase):
    def brain(self):
        return Brain(Memory(self.home / "m.json"),
                     proactive_fetcher=self.fetcher)

    def test_commands_and_check_now(self):
        brain = self.brain()
        self.assertIn("check-in", brain.handle("help").text)
        reply = brain.handle("check now")     # sets baselines
        self.assertIn("nothing new", reply.text)
        self.assertIn("13 plays", reply.text)
        self.fetcher.pages["treehouse"] = treehouse_page(18)
        reply = brain.handle("check now")
        self.assertIn("5 new plays", reply.text)
        self.assertIn("18 total", reply.text)
        self.assertIn("ON", brain.handle("check-in status").text)
        self.assertIn("off", brain.handle("check-ins off")
                      .text.lower())
        self.assertFalse(brain.proactive.enabled)
        self.assertIn("on", brain.handle("check-ins on")
                      .text.lower())
        self.assertTrue(brain.proactive.enabled)
        watched = str(self.home / "out.glb")
        self.assertIn("Watching", brain.handle(
            f"watch file {watched}").text)
        self.assertIn("out.glb",
                      brain.handle("check-in status").text)
        self.assertIn("Stopped watching", brain.handle(
            "stop watching out.glb").text)
        # State persisted for the next launch.
        state = json.loads(
            (self.home / "proactive.json").read_text())
        self.assertEqual(state["baselines"]["treehouse"]["plays"],
                         18)
        self.assertIsNotNone(state["last_interaction"])

    def test_tick_proactive_reply_and_build_marker(self):
        brain = self.brain()
        brain.proactive.note_interaction(T0)
        self.assertEqual(brain.tick_proactive(now=T0), [])
        self.fetcher.pages["store"] = store_page(
            BASE_STORE + [("AbC12", "NEW THING", 5.00)])
        replies = brain.tick_proactive(now=T0 + timedelta(hours=1))
        self.assertEqual(len(replies), 1)
        self.assertIn("NEW THING", replies[0].text)
        self.assertEqual(replies[0].mood, "happy")
        # A completed build action flips the finished marker.
        brain.appraise_result("blender_build",
                              Reply("Built it", mood="happy"),
                              label="Blender build: dino")
        marker = json.loads(
            (self.home / "last_build.json").read_text())
        self.assertTrue(marker["finished"])
        self.assertEqual(marker["desc"], "Blender build: dino")
        self.assertEqual(VERSION, "5.1.0")


if __name__ == "__main__":
    unittest.main()
