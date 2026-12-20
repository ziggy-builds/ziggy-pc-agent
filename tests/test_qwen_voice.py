"""Qwen3-TTS voice (v4.11.0): stub server protocol, routing/fallback,
GPU exclusivity, install pins/repair. No model, GPU or network."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("ZIGGY_PC_HOME",
                      tempfile.mkdtemp(prefix="ziggy_qwen_test_"))

from ziggy_pc import agent as A  # noqa: E402
from ziggy_pc.agent import Brain, Memory  # noqa: E402


def _write_stub_engine(root: Path) -> None:
    (root / "torch.py").write_text(
        "float16 = 'float16'\n"
        "bfloat16 = 'bfloat16'\n"
        "float32 = 'float32'\n"
        "class _C:\n"
        "    @staticmethod\n"
        "    def is_available(): return True\n"
        "    @staticmethod\n"
        "    def empty_cache(): pass\n"
        "cuda = _C()\n")
    (root / "soundfile.py").write_text(
        "def write(path, data, sr):\n"
        "    open(path, 'wb').write(b'x' * 2000)\n")
    (root / "qwen_tts.py").write_text(
        "import json, os\n"
        "def _log(obj):\n"
        "    with open(os.environ['QWEN_STUB_LOG'], 'a') as fh:\n"
        "        fh.write(json.dumps(obj) + '\\n')\n"
        "class Qwen3TTSModel:\n"
        "    @classmethod\n"
        "    def from_pretrained(cls, model_id, **kw):\n"
        "        print('Fetching 4 files: 100%')  # stdout chatter\n"
        "        _log({'event': 'load', 'model': model_id, 'kw': kw})\n"
        "        return cls()\n"
        "    def create_voice_clone_prompt(self, ref_audio, ref_text,\n"
        "                                  x_vector_only_mode=False):\n"
        "        _log({'event': 'prompt', 'ref_audio': ref_audio,\n"
        "              'ref_text': ref_text,\n"
        "              'x_vector_only_mode': x_vector_only_mode})\n"
        "        return {'prompt': 1}\n"
        "    def generate_voice_clone(self, text, language,\n"
        "                             voice_clone_prompt,\n"
        "                             max_new_tokens=None):\n"
        "        print('synthesizing...')\n"
        "        _log({'event': 'gen', 'text': text,\n"
        "              'language': language,\n"
        "              'max_new_tokens': max_new_tokens})\n"
        "        if 'OOM' in text:\n"
        "            raise RuntimeError(\n"
        "                'CUDA out of memory. Tried to allocate 2 GiB')\n"
        "        return [[0.0] * 100], 24000\n")


class QwenServerTests(unittest.TestCase):
    def _run_server(self, root, ref, txt):
        server = (Path(__file__).resolve().parent.parent
                  / "ziggy_pc" / "qwen_server.py")
        env = dict(os.environ, PYTHONPATH=str(root),
                   QWEN_STUB_LOG=str(root / "stub.log"))
        return subprocess.Popen(
            [sys.executable, "-u", str(server), str(ref), str(txt)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, env=env)

    def test_server_protocol_clone_once_tags_stripped_oom_caught(self):
        from ziggy_pc.app import _scan_protocol
        root = Path(tempfile.mkdtemp(prefix="qwen_stub_"))
        _write_stub_engine(root)
        ref = root / "nova_ref_long.wav"
        ref.write_bytes(b"x" * 2000)
        txt = root / "nova_ref_long.txt"
        txt.write_text(A.QWEN_REF_TEXT, encoding="utf-8")
        proc = self._run_server(root, ref, txt)
        try:
            ready = _scan_protocol([proc.stdout.readline()], "ready")
            self.assertTrue(ready and ready["ready"], ready)
            self.assertEqual(ready["device"], "cuda")
            self.assertEqual(ready["dtype"], "float16")
            self.assertEqual(ready["model"],
                             "Qwen/Qwen3-TTS-12Hz-1.7B-Base")
            out1, out2 = root / "o1.wav", root / "o2.wav"
            for text, out in (("[laugh] Hello there, Cat.", out1),
                              ("OOM please now.", out2),
                              ("Still alive after that.", out2)):
                proc.stdin.write(json.dumps(
                    {"text": text, "out": str(out)}) + "\n")
                proc.stdin.flush()
                reply = _scan_protocol([proc.stdout.readline()], "ok")
                self.assertIsNotNone(reply)
                if "OOM" in text:
                    self.assertFalse(reply["ok"])
                    self.assertIn("out of memory", reply["error"])
                else:
                    self.assertTrue(reply["ok"], reply)
            self.assertGreater(out1.stat().st_size, 1000)
            proc.stdin.write('{"quit": true}\n')
            proc.stdin.flush()
            self.assertEqual(proc.wait(timeout=10), 0)
        finally:
            if proc.poll() is None:
                proc.kill()
        events = [json.loads(ln) for ln in
                  (root / "stub.log").read_text().splitlines()]
        load = [e for e in events if e["event"] == "load"][0]
        # Turing: sdpa, never flash-attention; fp16, not bf16.
        self.assertEqual(load["kw"]["attn_implementation"], "sdpa")
        self.assertEqual(load["kw"]["dtype"], "float16")
        self.assertEqual(load["kw"]["device_map"], "cuda:0")
        prompts = [e for e in events if e["event"] == "prompt"]
        self.assertEqual(len(prompts), 1)  # clone prompt built once
        self.assertEqual(prompts[0]["ref_text"], A.QWEN_REF_TEXT)
        self.assertFalse(prompts[0]["x_vector_only_mode"])
        gens = [e for e in events if e["event"] == "gen"]
        self.assertEqual(gens[0]["text"], "Hello there, Cat.")
        self.assertEqual(gens[0]["language"], "English")
        self.assertLessEqual(gens[0]["max_new_tokens"], 1024)

    def test_server_missing_ref_or_transcript_names_repair(self):
        root = Path(tempfile.mkdtemp(prefix="qwen_missing_"))
        for ref, txt in ((root / "nope.wav", root / "nope.txt"),):
            proc = self._run_server(root, ref, txt)
            out, _err = proc.communicate(timeout=30)
            ready = json.loads(out.strip().splitlines()[0])
            self.assertFalse(ready["ready"])
            self.assertIn("install qwen voice", ready["error"])
            self.assertEqual(proc.returncode, 1)
        ref = root / "ref.wav"
        ref.write_bytes(b"x" * 2000)
        proc = self._run_server(root, ref, root / "missing.txt")
        out, _err = proc.communicate(timeout=30)
        ready = json.loads(out.strip().splitlines()[0])
        self.assertFalse(ready["ready"])
        self.assertIn("transcript", ready["error"])
        self.assertIn("install qwen voice", ready["error"])


class _FakeClient:
    def __init__(self, results):
        self.results = list(results)
        self.calls = []

    def synth(self, text, temperature=None):
        self.calls.append(text)
        result = self.results.pop(0) if self.results else None
        return result


class RoutingTests(unittest.TestCase):
    def test_voice_chains(self):
        from ziggy_pc.app import _voice_chain
        self.assertEqual(_voice_chain("qwen"),
                         ["qwen", "chatterbox", "kokoro", "piper", "sapi"])
        # Auto stays Chatterbox-first and never loads Qwen unpicked.
        self.assertEqual(_voice_chain("auto"),
                         ["chatterbox", "kokoro", "piper", "sapi"])
        self.assertNotIn("qwen", _voice_chain("auto"))
        self.assertEqual(_voice_chain("bogus"), _voice_chain("auto"))

    def test_qwen_first_chunk_short_and_tags_stripped(self):
        from ziggy_pc.app import _speak_chain
        qwen = _FakeClient(["a.wav", "b.wav", "c.wav", "d.wav"])
        played = []
        text = ("[laugh] *sigh* This opening sentence is deliberately "
                "made quite a bit longer than sixty characters so "
                "that it simply has to split. Second sentence here. "
                "Third one follows after that.")
        done = _speak_chain(
            text, engine="qwen",
            clients={"qwen": qwen, "chatterbox": _FakeClient([])},
            play=played.append)
        self.assertEqual(done, "qwen")
        self.assertLessEqual(len(qwen.calls[0]), 62)
        joined = " ".join(qwen.calls)
        self.assertNotIn("[laugh]", joined)
        self.assertNotIn("*sigh*", joined)
        self.assertIn("Second sentence", joined)
        self.assertEqual(len(played), len(qwen.calls))

    def test_qwen_failure_falls_back_without_repeat(self):
        from ziggy_pc.app import _speak_chain
        # Total failure: Chatterbox speaks everything, Kokoro untouched.
        qwen = _FakeClient([None])
        chatter = _FakeClient(["c.wav", "c2.wav"])
        kokoro_calls = []
        done = _speak_chain(
            "Hello there Cat. The build is done.",
            engine="qwen",
            clients={"qwen": qwen, "chatterbox": chatter},
            kokoro_synth=lambda s: kokoro_calls.append(s) or "k.wav",
            play=lambda wav: None)
        self.assertEqual(done, "chatterbox")
        self.assertTrue(chatter.calls)
        self.assertEqual(kokoro_calls, [])
        # Partial: Qwen speaks chunk 1, fails chunk 2; Chatterbox
        # gets only the remainder, never repeats chunk 1.
        qwen = _FakeClient(["a.wav", None])
        chatter = _FakeClient(["c.wav", "c2.wav"])
        text = ("Alpha sentence number one is speaking now today. "
                "Bravo sentence number two is speaking now today. "
                "Charlie sentence three is speaking now today.")
        done = _speak_chain(
            text, engine="qwen",
            clients={"qwen": qwen, "chatterbox": chatter},
            play=lambda wav: None)
        self.assertEqual(done, "chatterbox")
        self.assertIn("Alpha", qwen.calls[0])
        joined = " ".join(chatter.calls)
        self.assertNotIn("Alpha", joined)
        self.assertIn("Bravo", joined)

    def test_full_fallback_to_sapi_and_auto_skips_qwen(self):
        from ziggy_pc.app import _speak_chain
        qwen = _FakeClient(["q.wav"])
        chatter = _FakeClient(["c.wav"])
        done = _speak_chain(
            "Hello there Cat.", engine="auto",
            clients={"qwen": qwen, "chatterbox": chatter},
            play=lambda wav: None)
        self.assertEqual(done, "chatterbox")
        self.assertEqual(qwen.calls, [])
        order = []
        done = _speak_chain(
            "Hello there Cat.", engine="qwen",
            clients={"qwen": _FakeClient([None]),
                     "chatterbox": _FakeClient([None])},
            kokoro_synth=lambda s: order.append("kokoro") or None,
            piper_fn=lambda t, f: order.append("piper") or False,
            sapi_fn=lambda t, f: order.append("sapi"),
            play=lambda wav: None)
        self.assertEqual(done, "sapi")
        self.assertEqual(order, ["kokoro", "piper", "sapi"])

    def test_split_first_limit_and_strip_cues(self):
        from ziggy_pc.voice_text import split_sentences, strip_tags
        chunks = split_sentences(
            "One very long opening sentence that keeps going and "
            "going with plenty more words in it for good measure. "
            "Short tail.", first_limit=60)
        self.assertLessEqual(len(chunks[0]), 62)
        self.assertEqual(strip_tags("[sigh] *laughs* hi there"),
                         "hi there")


class _FakeProc:
    def __init__(self, lines=()):
        self.stdout = iter(lines)
        self.stdin = SimpleNamespace(write=lambda s: None,
                                     flush=lambda: None)
        self.killed = False
        self.returncode = None

    def poll(self):
        return 1 if self.killed else None

    def kill(self):
        self.killed = True


class ExclusivityTests(unittest.TestCase):
    def tearDown(self):
        from ziggy_pc import app
        app._CHATTERBOX.proc = None
        app._QWEN.proc = None

    def test_starting_one_stops_the_other_both_ways(self):
        from ziggy_pc import app
        chatter, qwen = _FakeProc(), _FakeProc()
        app._CHATTERBOX.proc, app._QWEN.proc = chatter, qwen
        app._stop_other_gpu_voices("qwen")
        self.assertTrue(chatter.killed)
        self.assertIsNone(app._CHATTERBOX.proc)
        self.assertFalse(qwen.killed)
        chatter2 = _FakeProc()
        app._CHATTERBOX.proc = chatter2
        app._stop_other_gpu_voices("chatterbox")
        self.assertTrue(qwen.killed)
        self.assertFalse(chatter2.killed)
        state = app.voice_engine_state()
        self.assertIn("qwen", state)
        self.assertIn("last_error", state["qwen"])

    def test_uninstalled_qwen_does_not_evict_chatterbox(self):
        from ziggy_pc import app
        chatter = _FakeProc()
        app._CHATTERBOX.proc = chatter
        client = app._QwenClient(
            spec_fn=lambda: (Path("nope.exe"), [], Path("hf"), False))
        self.assertFalse(client._start())
        self.assertFalse(chatter.killed)

    def test_qwen_start_evicts_and_parses_ready(self):
        from ziggy_pc import app
        chatter = _FakeProc()
        app._CHATTERBOX.proc = chatter
        seen = {}

        def fake_popen(cmd, **kw):
            seen["cmd"], seen["env"] = cmd, kw["env"]
            return _FakeProc(["Downloading model...\n",
                              '{"ready": true, "device": "cuda"}\n'])

        root = Path(tempfile.mkdtemp(prefix="qwen_client_"))
        client = app._QwenClient(
            spec_fn=lambda: (Path(sys.executable),
                             ["ref.wav", "ref.txt"], root / "hf", True),
            popen=fake_popen)
        self.assertTrue(client._start())
        self.assertTrue(chatter.killed)
        self.assertEqual(client.device, "cuda")
        self.assertTrue(seen["cmd"][2].endswith("qwen_server.py"))
        self.assertEqual(seen["cmd"][3:], ["ref.wav", "ref.txt"])
        self.assertTrue(seen["env"]["HF_HOME"].endswith("hf"))
        client.stop()

    def test_oom_rests_without_retry(self):
        from ziggy_pc import app
        client = app._QwenClient()
        calls = []

        def oom():
            calls.append(1)
            raise RuntimeError(
                "your GPU ran out of memory (Ollama may be holding it)")
        client._start = oom
        self.assertIsNone(client.synth("hello"))
        self.assertEqual(len(calls), 1)
        self.assertTrue(client.dead)
        self.assertIn("out of memory", client.last_error)


class CommandTests(unittest.TestCase):
    def setUp(self):
        self.brain = Brain(Memory(
            Path(os.environ["ZIGGY_PC_HOME"]) / "mq.json"))

    def test_install_qwen_voice_confirm_honest(self):
        reply = self.brain.handle("install qwen voice")
        self.assertTrue(reply.confirm)
        self.assertEqual(reply.action["kind"], "install_qwen_voice")
        self.assertIn("5-7.5 GB", reply.text)
        self.assertIn("4.54 GB", reply.text)
        self.assertIn("slower than real time", reply.text)
        self.assertIn("Chatterbox-first", reply.text)
        # Bare 'install qwen' is still the brain upgrade, not voice.
        reply = self.brain.handle("install qwen")
        self.assertEqual(reply.action["kind"], "upgrade_brain")

    def test_voice_engine_qwen_and_status(self):
        reply = self.brain.handle("voice engine qwen")
        self.assertIn("qwen", reply.text.lower())
        self.assertIn("fall back to Chatterbox", reply.text)
        reply = self.brain.handle("voice status")
        self.assertIn("Qwen3-TTS", reply.text)
        self.assertIn("install qwen voice", reply.text)
        self.assertIn("Selected: qwen", reply.text)
        self.assertIn("Chatterbox", reply.text)
        reply = self.brain.handle("voice engine auto")
        self.assertIn("Chatterbox first", reply.text)

    def test_execute_action_routes_install_qwen(self):
        original = A.install_qwen_voice
        A.install_qwen_voice = lambda: A.Reply("stubbed")
        try:
            reply = A.execute_action({"kind": "install_qwen_voice"},
                                     Memory())
        finally:
            A.install_qwen_voice = original
        self.assertEqual(reply.text, "stubbed")

    def test_version_and_ref_text(self):
        self.assertEqual(A.VERSION, "5.4.0")
        words = len(A.QWEN_REF_TEXT.split())
        self.assertTrue(60 <= words <= 85, words)  # ~25-30 s spoken
        self.assertIn("?", A.QWEN_REF_TEXT)


class InstallFlowTests(unittest.TestCase):
    def _run_install(self, importable, warm_ready):
        cmds, warm = [], {}
        saved = {name: getattr(A, name) for name in
                 ("_venv_importable", "_find_uv", "_make_qwen_ref",
                  "_warm_up_voice_server")}
        saved_run = A.subprocess.run
        A._venv_importable = lambda py, probe: importable
        A._find_uv = lambda root: Path("uv.exe")
        A._make_qwen_ref = lambda: True

        def fake_warm(name, py, server_file, args, root,
                      server_log, error_log):
            warm.update(name=name, server_file=server_file, args=args,
                        root=root, server_log=server_log,
                        error_log=error_log)
            return warm_ready

        A._warm_up_voice_server = fake_warm
        A.subprocess.run = lambda cmd, **kw: (
            cmds.append([str(c) for c in cmd])
            or SimpleNamespace(returncode=0))
        try:
            reply = A.install_qwen_voice()
        finally:
            for name, value in saved.items():
                setattr(A, name, value)
            A.subprocess.run = saved_run
        return reply, cmds, warm

    def test_install_pins_venv_torch_packages_warmup(self):
        reply, cmds, warm = self._run_install(
            importable=False,
            warm_ready=({"ready": True, "device": "cuda"}, ""))
        flat = [" ".join(c) for c in cmds]
        self.assertTrue(any("venv --python 3.11" in c
                            and "qwen-tts" in c for c in flat), flat)
        self.assertTrue(any("torch==2.6.0" in c and "cu126" in c
                            for c in flat), flat)
        self.assertFalse(any("torchaudio" in c for c in flat), flat)
        self.assertTrue(any(
            "qwen-tts==0.1.1" in c and "transformers==4.57.3" in c
            and "accelerate==1.12.0" in c and "soundfile" in c
            for c in flat), flat)
        self.assertEqual(warm["name"], "qwen")
        self.assertEqual(warm["server_file"], "qwen_server.py")
        self.assertTrue(warm["args"][0].endswith("nova_ref_long.wav"))
        self.assertTrue(warm["args"][1].endswith("nova_ref_long.txt"))
        self.assertEqual(warm["server_log"], "qwen_server.log")
        self.assertIn("voice engine qwen", reply.text)
        self.assertIn("slower than real", reply.text)
        self.assertIn("auto still uses Chatterbox first", reply.text)

    def test_repair_rerun_skips_packages_but_reproves(self):
        reply, cmds, warm = self._run_install(
            importable=True,
            warm_ready=({"ready": True, "device": "cuda"}, ""))
        self.assertEqual(cmds, [])
        self.assertEqual(warm["name"], "qwen")
        self.assertIn("Qwen voice ready", reply.text)

    def test_warmup_failure_is_honest(self):
        reply, _cmds, _warm = self._run_install(
            importable=True,
            warm_ready=({"ready": False}, "CUDA out of memory boom"))
        self.assertIn("didn't load", reply.text)
        self.assertIn("boom", reply.text)
        self.assertIn("voice status", reply.text)


class RefGenerationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="qwen_ref_"))
        self.saved = {name: getattr(A, name) for name in
                      ("qwen_paths", "chatterbox_paths", "_make_nova_ref")}
        qroot = self.root / "qwen-tts"
        croot = self.root / "chatterbox"
        A.qwen_paths = lambda: (qroot / "venv/Scripts/python.exe",
                                qroot / "nova_ref_long.wav",
                                qroot / "nova_ref_long.txt")
        A.chatterbox_paths = lambda: (
            croot / "venv/Scripts/python.exe", croot / "nova_ref.wav")
        self.qroot, self.croot = qroot, croot

    def tearDown(self):
        for name, value in self.saved.items():
            setattr(A, name, value)

    def test_long_reference_with_exact_transcript(self):
        def fake_make(ref, text=A.NOVA_REF_TEXT):
            ref.parent.mkdir(parents=True, exist_ok=True)
            ref.write_bytes(b"x" * 20000)
            self.assertEqual(text, A.QWEN_REF_TEXT)
            return True
        A._make_nova_ref = fake_make
        self.assertTrue(A._make_qwen_ref())
        txt = (self.qroot / "nova_ref_long.txt").read_text()
        self.assertEqual(txt, A.QWEN_REF_TEXT)
        # Second run: pair exists, no regeneration.
        A._make_nova_ref = lambda *a, **k: (_ for _ in ()).throw(
            AssertionError("must not regenerate"))
        self.assertTrue(A._make_qwen_ref())

    def test_fallback_reuses_chatterbox_reference(self):
        self.croot.mkdir(parents=True)
        (self.croot / "nova_ref.wav").write_bytes(b"y" * 20000)
        A._make_nova_ref = lambda ref, text=A.NOVA_REF_TEXT: False
        self.assertTrue(A._make_qwen_ref())
        self.assertEqual(
            (self.qroot / "nova_ref_long.wav").read_bytes(),
            b"y" * 20000)
        self.assertEqual(
            (self.qroot / "nova_ref_long.txt").read_text(),
            A.NOVA_REF_TEXT)


if __name__ == "__main__":
    unittest.main()


class ResetTests(unittest.TestCase):
    def test_reset_rearms_rested_engine(self):
        from ziggy_pc import app
        app._QWEN.dead = True
        app._QWEN.retried = True
        app._QWEN.last_error = "boom"
        app._reset_voice_client("qwen")
        self.assertFalse(app._QWEN.dead)
        self.assertFalse(app._QWEN.retried)
        self.assertEqual(app._QWEN.last_error, "")
