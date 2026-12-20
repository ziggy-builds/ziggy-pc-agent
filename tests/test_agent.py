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


class V2Tests(unittest.TestCase):
    def setUp(self):
        self.brain = Brain(Memory(Path(os.environ["ZIGGY_PC_HOME"]) / "m2.json"))

    def test_blender_build_action(self):
        import ziggy_pc.agent as A
        orig = A.find_blender
        A.find_blender = lambda: "/fake/blender"
        try:
            r = self.brain.handle("make a red blender dino")
            self.assertEqual(r.action["kind"], "blender_build")
            self.assertEqual(r.action["color"], "red")
            self.assertTrue(r.confirm)
            r = self.brain.handle("build a village in blender")
            self.assertEqual(r.action["target"], "village")
        finally:
            A.find_blender = orig

    def test_git_and_timer_and_clipboard_parse(self):
        self.assertEqual(self.brain.handle(
            "clone owner/repo").action["kind"], "git_clone")
        r = self.brain.handle("remind me in 20 minutes to check the build")
        self.assertEqual(r.action["seconds"], 1200)
        self.assertEqual(r.action["text"], "check the build")
        r = self.brain.handle("copy hello cat to clipboard")
        self.assertEqual(r.action["text"], "hello cat")
        r = self.brain.handle("commit and push v2 wiring")
        self.assertTrue(r.action["push"])

    def test_git_commit_execute(self):
        import subprocess
        from ziggy_pc.agent import execute_action
        repo = Path(os.environ["ZIGGY_PC_HOME"]) / "repo"
        repo.mkdir(exist_ok=True)
        subprocess.run(["git", "init", "-q", "-b", "main", str(repo)])
        subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@t.t"])
        subprocess.run(["git", "-C", str(repo), "config", "user.name", "t"])
        (repo / "a.txt").write_text("hi")
        self.brain.memory.facts["last_repo"] = str(repo)
        result = execute_action(
            {"kind": "git_commit", "message": "first", "push": False},
            self.brain.memory)
        self.assertIn("Committed", result.text)
        self.assertIn("clean", self.brain.handle("what changed").text)


class V3Tests(unittest.TestCase):
    def setUp(self):
        self.brain = Brain(Memory(Path(os.environ["ZIGGY_PC_HOME"]) / "m3.json"))

    def test_script_safety(self):
        from ziggy_pc.agent import validate_blender_script
        self.assertEqual(validate_blender_script(
            "import bpy\nbpy.ops.mesh.primitive_cube_add()"), [])
        self.assertTrue(validate_blender_script(
            "import bpy, os\nos.system('x')"))
        self.assertTrue(validate_blender_script("print('no bpy')"))

    def test_freeform_parse_and_reject(self):
        self.brain.llm_code = lambda prompt, system=None: (
            "```python\nimport bpy\n"
            "bpy.ops.mesh.primitive_cone_add()\n```")
        r = self.brain.handle("build in blender: a stone arch")
        self.assertEqual(r.action["kind"], "blender_freeform")
        self.assertTrue(r.confirm)
        self.brain.llm_code = lambda prompt, system=None: (
            "```python\nimport bpy, subprocess\n```")
        r = self.brain.handle("build in blender: something bad")
        self.assertIsNone(r.action)
        self.assertIn("rejected", r.text)

    def test_routing_and_recall(self):
        from ziggy_pc.agent import choose_model
        models = ["llama3.2:latest", "qwen2.5-coder:7b", "qwen3-vl:4b-instruct"]
        self.assertEqual(choose_model(models, "code", {}),
                         "qwen2.5-coder:7b")
        self.assertEqual(choose_model(models, "vision", {}),
                         "qwen3-vl:4b-instruct")
        self.brain.embedder = lambda t: [1.0, 0.0] if "raptor" in t \
            else [0.0, 1.0]
        self.brain.handle("remember that the raptor pounce is 5 seconds")
        self.assertIn("raptor", self.brain.handle("recall raptor").text)

    def test_apply_update(self):
        import zipfile
        from ziggy_pc.agent import apply_update
        base = Path(os.environ["ZIGGY_PC_HOME"]) / "upd"
        root = base / "ziggy-pc-agent"
        (root / "ziggy_pc").mkdir(parents=True, exist_ok=True)
        (root / "ziggy_pc" / "agent.py").write_text("old")
        zpath = base / "rel.zip"
        with zipfile.ZipFile(zpath, "w") as z:
            z.writestr("ziggy-pc-agent/ziggy_pc/agent.py", "new")
            z.writestr("ziggy-pc-agent/../evil.txt", "evil")
        result = apply_update(zpath, root)
        self.assertIn("Updated", result.text)
        self.assertEqual((root / "ziggy_pc" / "agent.py").read_text(),
                         "new")
        self.assertFalse((base / "evil.txt").exists())

    def test_vision_payload(self):
        from ziggy_pc.agent import build_vision_payload
        img = Path(os.environ["ZIGGY_PC_HOME"]) / "x.png"
        img.write_bytes(b"\x89PNG")
        payload = build_vision_payload(str(img), "what is this?",
                                       "moondream")
        self.assertEqual(payload["model"], "moondream")
        self.assertTrue(payload["messages"][0]["images"][0])


class V4Tests(unittest.TestCase):
    def setUp(self):
        self.brain = Brain(Memory(Path(os.environ["ZIGGY_PC_HOME"]) / "m4.json"))

    def test_github_tools(self):
        r = self.brain.handle("github tools")
        self.assertIn("blender-mcp", r.text)
        self.assertIn("piper", r.text)
        r = self.brain.handle("install tool piper")
        self.assertEqual(r.action["kind"], "tool_install")
        self.assertTrue(r.confirm)
        r = self.brain.handle("install tool nope")
        self.assertIsNone(r.action)

    def test_nova_persona(self):
        from ziggy_pc.agent import PERSONAS
        self.assertIn("Nova", PERSONAS["nova"])
        self.assertIn("AI-generated", PERSONAS["nova"])


class MindTests(unittest.TestCase):
    def test_drives_facets_and_prompt(self):
        from ziggy_pc.mind import Mind, facet_for
        self.assertEqual(facet_for("fix the blender build"), "builder")
        self.assertEqual(facet_for("post the payhip promo"), "promo")
        self.assertEqual(facet_for("hey nova"), "companion")
        with tempfile.TemporaryDirectory() as td:
            m = Mind(Path(td))
            m.interact("build a game in blender?")
            self.assertTrue((Path(td) / "drives.json").exists())
            self.assertIn("Builder facet", m.prompt_suffix("builder"))
            self.assertIn("feeling", m.describe())
            self.assertTrue(m.idle_thought())


class V473Tests(unittest.TestCase):
    """Retry must survive restart; self-bust must describe Nova."""

    def _brain(self, prompts):
        def coder(prompt, system=None):
            prompts.append(prompt)
            return "```py\nimport bpy\nprint('ok')\n```"
        return Brain(
            Memory(Path(os.environ["ZIGGY_PC_HOME"]) / "m473.json"),
            llm_code=coder)

    def test_fix_it_after_restart_retries_last_build(self):
        prompts = []
        brain = self._brain(prompts)
        reply = brain.handle("build a 3D bust of yourself")
        self.assertEqual(reply.action["kind"], "blender_freeform")
        # Nova identity reaches the coder model, not just "yourself".
        self.assertIn("female alien", prompts[-1])
        self.assertIn("gold crescent", prompts[-1])
        # Simulate update + restart: new Brain; v5 restores the
        # session tail instead of amnesia.
        prompts.clear()
        restarted = self._brain(prompts)
        self.assertTrue(any("bust" in m["content"]
                            for m in restarted.history))
        reply = restarted.handle("fix it try again")
        self.assertEqual(reply.action["kind"], "blender_freeform")
        self.assertIn("bust", prompts[-1])

    def test_extract_code_block_variants(self):
        from ziggy_pc.agent import extract_code_block
        self.assertEqual(
            extract_code_block("Sure!\n```py\nimport bpy\n```"),
            "import bpy")
        self.assertEqual(
            extract_code_block("Here:\n```python\nimport bpy\nx = 1"),
            "import bpy\nx = 1")
        self.assertEqual(extract_code_block("import bpy"), "import bpy")


class VoiceTextTests(unittest.TestCase):
    def test_laughter_becomes_tag(self):
        from ziggy_pc.voice_text import expressive_text, strip_tags
        out = expressive_text("Hahaha, that worked first try!", "happy")
        self.assertIn("[laugh]", out)
        self.assertNotIn("Hahaha", out)
        self.assertNotIn("[", strip_tags(out))

    def test_mood_tags_are_sparing_and_deterministic(self):
        from ziggy_pc.voice_text import expressive_text
        line = "Done! The build is ready and it looks great!"
        self.assertEqual(expressive_text(line, "happy"),
                         expressive_text(line, "happy"))
        plain = "The file is in your Documents folder."
        self.assertEqual(expressive_text(plain, "idle"), plain)

    def test_clean_reply_keeps_cues_drops_markdown(self):
        from ziggy_pc.voice_text import clean_reply, expressive_text
        out = expressive_text(
            clean_reply("**Done** *sigh* that was close... haha"), "idle")
        self.assertIn("[sigh]", out)
        self.assertIn("[laugh]", out)
        self.assertNotIn("*", out)

    def test_sentence_split_first_chunk_short(self):
        from ziggy_pc.voice_text import split_sentences
        text = ("Short one. " + "This is a much longer sentence that "
                "keeps going with more and more detail about the build "
                "and everything in it. ") * 3
        chunks = split_sentences(text.strip())
        self.assertGreater(len(chunks), 1)
        self.assertLessEqual(len(chunks[0]), 160)
        self.assertTrue(all(len(c) <= 300 for c in chunks))

    def test_expressive_voice_commands(self):
        brain = Brain(Memory(Path(os.environ["ZIGGY_PC_HOME"]) / "mv.json"))
        reply = brain.handle("install expressive voice")
        self.assertTrue(reply.confirm)
        self.assertEqual(reply.action["kind"], "install_expressive_voice")
        reply = brain.handle("voice engine kokoro")
        self.assertIn("kokoro", reply.text)
        reply = brain.handle("voice status")
        self.assertIn("Chatterbox", reply.text)
        self.assertIn("Kokoro", reply.text)


class ChatterboxLoadTests(unittest.TestCase):
    """v4.9.0 bug: library chatter before the ready line read as
    'no response'. Protocol parsing must scan, not take line 1."""

    def test_scan_skips_chatter(self):
        from ziggy_pc.app import _scan_protocol, _plain_voice_error
        lines = ["Fetching 8 files: 100%|####|", "Warning: something",
                 '{"ready": true, "device": "cuda"}']
        self.assertEqual(_scan_protocol(lines, "ready")["device"], "cuda")
        self.assertIsNone(_scan_protocol(lines, "ok"))
        self.assertIn("GPU ran out of memory",
                      _plain_voice_error("CUDA out of memory. Tried..."))
        self.assertIn("network", _plain_voice_error("ConnectionError"))

    def test_await_slow_start_and_crash(self):
        import queue as _queue
        import threading
        import time as _time
        from ziggy_pc.app import _ChatterboxClient
        client = _ChatterboxClient()
        client._lines = _queue.Queue()
        client.proc = type("P", (), {"poll": lambda self: None})()

        def feed():
            _time.sleep(0.2)
            client._lines.put("Downloading model...\n")
            client._lines.put('{"ready": true, "device": "cuda"}\n')
        threading.Thread(target=feed, daemon=True).start()
        self.assertTrue(client._await("ready", 5)["ready"])
        # Crash: process exits, no protocol line -> clear error, no hang.
        client._lines = _queue.Queue()
        client.proc = type("P", (), {"poll": lambda self: 1,
                                     "returncode": 1})()
        with self.assertRaises(RuntimeError) as ctx:
            client._await("ready", 5)
        self.assertIn("exited", str(ctx.exception))

    def test_synth_retries_once_then_rests(self):
        from ziggy_pc.app import _ChatterboxClient
        client = _ChatterboxClient()
        calls = []

        def boom():
            calls.append(1)
            raise RuntimeError("voice engine exited while loading")
        client._start = boom
        self.assertIsNone(client.synth("hello", 0.8))
        self.assertEqual(len(calls), 2)  # first try + one retry
        self.assertTrue(client.dead)
        self.assertIn("exited", client.last_error)

    def test_server_protocol_isolated_from_chatter(self):
        import json as _json
        import subprocess as _sp
        root = Path(tempfile.mkdtemp(prefix="cb_stub_"))
        (root / "chatterbox").mkdir()
        (root / "torch.py").write_text(
            "class _C:\n"
            "    @staticmethod\n"
            "    def is_available(): return False\n"
            "    @staticmethod\n"
            "    def empty_cache(): pass\n"
            "cuda = _C()\n")
        (root / "torchaudio.py").write_text(
            "def save(path, wav, sr):\n"
            "    open(path, 'wb').write(b'x' * 2000)\n")
        (root / "perth.py").write_text(
            "class PerthImplicitWatermarker:\n    pass\n")
        (root / "chatterbox" / "__init__.py").write_text("")
        (root / "chatterbox" / "tts_turbo.py").write_text(
            "class ChatterboxTurboTTS:\n"
            "    sr = 24000\n"
            "    @classmethod\n"
            "    def from_pretrained(cls, device=None):\n"
            "        print('Fetching files: 100%')  # stdout chatter\n"
            "        return cls()\n"
            "    def prepare_conditionals(self, ref): pass\n"
            "    def generate(self, text, temperature=0.8):\n"
            "        print('synthesizing...')\n"
            "        return object()\n")
        ref = root / "ref.wav"
        ref.write_bytes(b"x" * 2000)
        out_wav = root / "out.wav"
        server = (Path(__file__).resolve().parent.parent
                  / "ziggy_pc" / "chatterbox_server.py")
        env = dict(os.environ, PYTHONPATH=str(root))
        proc = _sp.Popen([sys.executable, "-u", str(server), str(ref)],
                         stdin=_sp.PIPE, stdout=_sp.PIPE,
                         stderr=_sp.PIPE, text=True, env=env)
        try:
            from ziggy_pc.app import _scan_protocol
            ready = _scan_protocol([proc.stdout.readline()], "ready")
            self.assertTrue(ready and ready["ready"])
            proc.stdin.write(_json.dumps(
                {"text": "hi", "out": str(out_wav)}) + "\n")
            proc.stdin.flush()
            reply = _scan_protocol([proc.stdout.readline()], "ok")
            self.assertTrue(reply and reply["ok"])
            self.assertGreater(out_wav.stat().st_size, 1000)
            proc.stdin.write('{"quit": true}\n')
            proc.stdin.flush()
            self.assertEqual(proc.wait(timeout=10), 0)
        finally:
            if proc.poll() is None:
                proc.kill()

    def test_server_perth_none_names_itself(self):
        # Upstream bug (chatterbox#198): perth swallows its ImportError
        # (pkg_resources dropped by setuptools>=81) and sets
        # PerthImplicitWatermarker=None; Turbo then calls None ->
        # "TypeError: 'NoneType' object is not callable". The server must
        # name perth/pkg_resources + the repair, with traceback on stderr.
        import json as _json
        import subprocess as _sp
        root = Path(tempfile.mkdtemp(prefix="cb_perth_"))
        (root / "chatterbox").mkdir()
        (root / "torch.py").write_text(
            "class _C:\n"
            "    @staticmethod\n"
            "    def is_available(): return False\n"
            "cuda = _C()\n")
        (root / "torchaudio.py").write_text("def save(*a): pass\n")
        (root / "perth.py").write_text("PerthImplicitWatermarker = None\n")
        (root / "chatterbox" / "__init__.py").write_text("")
        (root / "chatterbox" / "tts_turbo.py").write_text(
            "class ChatterboxTurboTTS:\n"
            "    @classmethod\n"
            "    def from_pretrained(cls, device=None):\n"
            "        raise AssertionError('must not reach model load')\n")
        server = (Path(__file__).resolve().parent.parent
                  / "ziggy_pc" / "chatterbox_server.py")
        env = dict(os.environ, PYTHONPATH=str(root))
        proc = _sp.Popen([sys.executable, "-u", str(server), ""],
                         stdin=_sp.PIPE, stdout=_sp.PIPE,
                         stderr=_sp.PIPE, text=True, env=env)
        try:
            out, err = proc.communicate(input='{"quit": true}\n',
                                        timeout=30)
        finally:
            if proc.poll() is None:
                proc.kill()
        ready = _json.loads(out.strip().splitlines()[0])
        self.assertFalse(ready["ready"])
        self.assertIn("perth watermarker is None", ready["error"])
        self.assertIn("install expressive voice", ready["error"])
        self.assertNotIn("NoneType", ready["error"].split("[")[0])
        self.assertIn("Traceback", err)
        from ziggy_pc.app import _plain_voice_error
        plain = _plain_voice_error(ready["error"])
        self.assertIn("watermarker", plain)
        self.assertIn("install expressive voice", plain)


class SelfUpgradeSearchTests(unittest.TestCase):
    """Cat: 'search through github to find anything that you think
    would make you better' -> canned non-search reply, repeated
    verbatim on 'to enhance you'. Must route to a real search over
    her own stack, cache picks, and never repeat herself."""

    def _stub_search(self, calls):
        def fake(query, limit=5):
            calls.append(query)
            area = ("memory" if "memory" in query else
                    "voice" if "tts" in query else
                    "vision" if "vision" in query else
                    "blender" if "blender" in query else
                    "desktop" if "desktop" in query else "persona")
            return [{"name": f"acme/{area}-kit", "stars": 1200,
                     "desc": f"{area} toolkit",
                     "url": f"https://github.com/acme/{area}-kit",
                     "license": "MIT", "pushed_at": "2026-12-01",
                     "language": "Python", "archived": False,
                     "fork": False}]
        return fake

    def test_self_upgrade_routes_to_real_search_not_chat(self):
        import ziggy_pc.agent as A
        brain = Brain(Memory(Path(os.environ["ZIGGY_PC_HOME"]) / "mu.json"))
        brain.llm = lambda *a, **k: "scan the galaxy canned reply"
        calls = []
        orig = A.github_search
        A.github_search = self._stub_search(calls)
        try:
            reply = brain.handle(
                "search through github to find anything that you "
                "think would make you better")
        finally:
            A.github_search = orig
        self.assertEqual(len(calls), len(A.SELF_UPGRADE_AREAS))
        self.assertNotIn("canned", reply.text)
        self.assertIn("acme/memory-kit", reply.text)
        self.assertIn("Kokoro/Chatterbox voice", reply.text)
        self.assertIn("My pick is #1", reply.text)
        # Follow-up clarification resolves from cache, no re-search,
        # and is not the same reply again.
        reply2 = brain.handle("to enhance you")
        self.assertNotEqual(reply2.text, reply.text)
        self.assertIn("enhance *me*", reply2.text)
        self.assertEqual(len(calls), len(A.SELF_UPGRADE_AREAS))
        # Ordinal picks resolve to the cached shortlist.
        second = brain._upgrade_picks[1]
        reply3 = brain.handle("clone the second one")
        self.assertTrue(reply3.confirm)
        self.assertEqual(reply3.action["kind"], "git_clone")
        self.assertEqual(reply3.action["target"], second["name"])
        reply4 = brain.handle("the first one")
        self.assertIn(brain._upgrade_picks[0]["name"], reply4.text)

    def test_intent_detection(self):
        from ziggy_pc.agent import _is_self_upgrade_intent
        for yes in ("make you better", "enhance yourself",
                    "search github for tools for you",
                    "what would make you smarter",
                    "find anything to improve you"):
            self.assertTrue(_is_self_upgrade_intent(yes), yes)
        for no in ("make a blender dino", "github search godot ai",
                   "make the game better", "search web for raptors"):
            self.assertFalse(_is_self_upgrade_intent(no), no)

    def test_ranking_dedupe_license_recency_archived(self):
        from ziggy_pc.agent import rank_upgrade_picks
        base = {"desc": "", "url": "https://github.com/x/y",
                "language": "Python", "fork": False}
        cands = [
            {**base, "name": "old/huge", "stars": 10000,
             "license": "no license", "pushed_at": "2019-01-01",
             "archived": False, "area": "Memory", "gives": "x"},
            {**base, "name": "fresh/mit", "stars": 500,
             "license": "MIT", "pushed_at": "2026-12-01",
             "archived": False, "area": "Memory", "gives": "x"},
            {**base, "name": "fresh/mit", "stars": 500,
             "license": "MIT", "pushed_at": "2026-12-01",
             "archived": False, "area": "Voice", "gives": "x"},
            {**base, "name": "dead/repo", "stars": 99999,
             "license": "MIT", "pushed_at": "2026-12-01",
             "archived": True, "area": "Vision", "gives": "x"},
        ]
        picks = rank_upgrade_picks(cands)
        names = [p["name"] for p in picks]
        self.assertEqual(names[0], "fresh/mit")
        self.assertEqual(names.count("fresh/mit"), 1)
        self.assertNotIn("dead/repo", names)

    def _brain_with_picks(self, name="picks.json"):
        brain = Brain(Memory(Path(os.environ["ZIGGY_PC_HOME"]) / name))
        brain._upgrade_picks = [
            {"name": f"acme/{area}-kit", "stars": 100, "desc": "",
             "url": f"https://github.com/acme/{area}-kit",
             "license": "MIT", "pushed_at": "2026-12-01",
             "area": area.title(), "gives": f"better {area}"}
            for area in ("hands", "persona", "memory", "vision",
                         "voice", "blender")]
        return brain

    def test_number_picks_comma_list_in_cat_order(self):
        # Cat answered the ranked list with "1, 5, 3, 2" and Nova
        # replied "you're speaking in code". Picks resolve by name,
        # in his order, behind one batch confirm.
        brain = self._brain_with_picks()
        reply = brain.handle("1, 5, 3, 2")
        self.assertTrue(reply.confirm)
        self.assertEqual(reply.action["kind"], "git_clone_batch")
        self.assertEqual(reply.action["target"],
                         ["acme/hands-kit", "acme/voice-kit",
                          "acme/memory-kit", "acme/persona-kit"])
        for name in reply.action["target"]:
            self.assertIn(name, reply.text)
        self.assertNotIn("speaking in code", reply.text)

    def test_number_pick_variants(self):
        from ziggy_pc.agent import _parse_number_picks
        self.assertEqual(_parse_number_picks("1, 5, 3, 2"),
                         ("clone", [1, 5, 3, 2]))
        self.assertEqual(_parse_number_picks("1 5 3"),
                         ("clone", [1, 5, 3]))
        self.assertEqual(_parse_number_picks("numbers 1 and 3"),
                         ("clone", [1, 3]))
        self.assertEqual(_parse_number_picks("clone 1,3"),
                         ("clone", [1, 3]))
        self.assertEqual(_parse_number_picks("2"), ("clone", [2]))
        self.assertEqual(_parse_number_picks("all of them"),
                         ("clone", "all"))
        self.assertEqual(_parse_number_picks("#4"), ("clone", [4]))
        brain = self._brain_with_picks("picks2.json")
        single = brain.handle("2")
        self.assertEqual(single.action["kind"], "git_clone")
        self.assertEqual(single.action["target"], "acme/persona-kit")
        every = brain.handle("all of them")
        self.assertEqual(len(every.action["target"]), 6)
        # Out-of-range picks are named and skipped, valid ones queue.
        mixed = brain.handle("1, 9, 3")
        self.assertEqual(mixed.action["target"],
                         ["acme/hands-kit", "acme/memory-kit"])
        self.assertIn("#9", mixed.text)

    def test_number_picks_no_shortlist_explains(self):
        brain = self._brain_with_picks("picks3.json")
        brain._upgrade_picks = []
        reply = brain.handle("1, 5, 3, 2")
        self.assertIsNone(reply.action)
        self.assertIn("search github", reply.text)
        self.assertIn("1, 5, 3, 2", reply.text)

    def test_numbers_in_normal_chat_not_hijacked(self):
        from ziggy_pc.agent import _parse_number_picks
        for text in ("build 3 trees", "remind me in 20 minutes",
                     "make 2 blender dinos", "level 5 please"):
            self.assertIsNone(_parse_number_picks(text), text)
        brain = self._brain_with_picks("picks4.json")
        brain.llm = lambda *a, **k: "chat answer"
        reply = brain.handle("build 3 trees")
        self.assertNotIn("git_clone", str(reply.action))

    def test_batch_clone_reports_each_repo(self):
        import ziggy_pc.agent as A
        brain = self._brain_with_picks("picks5.json")
        results = {
            "acme/hands-kit": A.Reply("Cloned acme/hands-kit to X"),
            "acme/voice-kit": A.Reply("Clone failed:\nboom"),
            "acme/memory-kit": A.Reply("Already have it: Y"),
        }
        orig = A.git_clone
        A.git_clone = lambda repo, memory: results[repo]
        try:
            reply = A.execute_action(
                {"kind": "git_clone_batch",
                 "target": list(results)}, brain.memory)
        finally:
            A.git_clone = orig
        self.assertIn("2 of 3", reply.text)
        self.assertIn("✅ acme/hands-kit", reply.text)
        self.assertIn("❌ acme/voice-kit", reply.text)

    def test_shortlist_persists_across_restart(self):
        brain = self._brain_with_picks("picks6.json")
        brain._save_upgrade_picks()
        reloaded = Brain(Memory(
            Path(os.environ["ZIGGY_PC_HOME"]) / "picks6.json"))
        reply = reloaded.handle("1, 5, 3, 2")
        self.assertEqual(reply.action["target"],
                         ["acme/hands-kit", "acme/voice-kit",
                          "acme/memory-kit", "acme/persona-kit"])

    def test_anti_repeat_regenerates_then_acknowledges(self):
        brain = Brain(Memory(Path(os.environ["ZIGGY_PC_HOME"]) / "mr.json"))
        answers = iter(["same canned line", "same canned line",
                        "a fresh direct answer"])
        brain.llm = lambda *a, **k: next(answers)
        first = brain.handle("tell me something")
        second = brain.handle("no, really, tell me")
        self.assertEqual(first.text, "same canned line")
        self.assertEqual(second.text, "a fresh direct answer")
        # Deterministic replies repeated verbatim get acknowledged.
        brain2 = Brain(Memory(Path(os.environ["ZIGGY_PC_HOME"]) / "mr2.json"))
        brain2.handle("help")
        again = brain2.handle("help")
        self.assertTrue(again.text.startswith("Heard you"))
