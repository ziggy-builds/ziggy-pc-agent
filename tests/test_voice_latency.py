"""Voice latency (v5.3.1): clause streaming, latency routing,
barge-in, resident Kokoro protocol, timings in voice status."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("ZIGGY_PC_HOME",
                      tempfile.mkdtemp(prefix="ziggy_latency_test_"))

from ziggy_pc import agent as A  # noqa: E402
from ziggy_pc.agent import Brain, Memory  # noqa: E402


class ClauseStreamerTests(unittest.TestCase):
    def test_first_clause_emitted_before_stream_ends(self):
        from ziggy_pc.voice_text import ClauseStreamer
        streamer = ClauseStreamer()
        text = ("I checked the whole valley and the herd is calm, "
                "the lake is rising a little, and nothing is "
                "hunting us right now at all today.")
        emitted_at = []
        out = []
        words = text.split(" ")
        for i, word in enumerate(words):
            got = streamer.feed(word + " ")
            if got:
                emitted_at.append(i)
                out += got
        out += streamer.flush()
        # First clause leaves well before the last token arrives.
        self.assertLess(emitted_at[0], len(words) - 3)
        self.assertLessEqual(len(out[0]), 56)
        self.assertIn("herd is calm", out[0])
        self.assertIn("hunting us", " ".join(out))

    def test_short_sentence_flushes_whole(self):
        from ziggy_pc.voice_text import ClauseStreamer
        streamer = ClauseStreamer()
        self.assertEqual(streamer.feed("Hey Cat. "), ["Hey Cat."])
        self.assertEqual(streamer.flush(), [])


class _FakeClient:
    def __init__(self, results):
        self.results = list(results)
        self.calls = []

    def synth(self, text, temperature=None):
        self.calls.append(text)
        return self.results.pop(0) if self.results else None


class LatencyRoutingTests(unittest.TestCase):
    TEXT = ("Alpha sentence number one is speaking now today. "
            "Bravo sentence number two is speaking now today. "
            "Charlie sentence three is speaking now today.")

    def test_balanced_kokoro_first_then_expressive(self):
        from ziggy_pc.app import _speak_chain
        chatter = _FakeClient(["c.wav", "c2.wav", "c3.wav"])
        kokoro_calls, played, first = [], [], []
        done = _speak_chain(
            self.TEXT, engine="auto", latency="balanced",
            clients={"chatterbox": chatter,
                     "qwen": _FakeClient([])},
            kokoro_synth=lambda s: kokoro_calls.append(s) or "k.wav",
            play=played.append, first_audio=first.append)
        self.assertTrue(done.startswith("kokoro+"))
        self.assertEqual(len(kokoro_calls), 1)      # first clause only
        self.assertLessEqual(len(kokoro_calls[0]), 72)
        self.assertNotIn("Alpha", " ".join(chatter.calls))
        self.assertIn("Bravo", " ".join(chatter.calls))
        self.assertEqual(first, ["kokoro"])          # TTFA engine

    def test_fast_kokoro_only(self):
        from ziggy_pc.app import _speak_chain
        chatter = _FakeClient(["c.wav"])
        kokoro_calls = []
        done = _speak_chain(
            self.TEXT, engine="auto", latency="fast",
            clients={"chatterbox": chatter,
                     "qwen": _FakeClient([])},
            kokoro_synth=lambda s: kokoro_calls.append(s) or "k.wav",
            play=lambda w: None)
        self.assertEqual(done, "kokoro")
        self.assertEqual(chatter.calls, [])
        self.assertIn("Alpha", kokoro_calls[0])

    def test_cancelled_stops_between_chunks(self):
        from ziggy_pc.app import _speak_sentences
        played = []
        state = {"cancel": False}

        def play(wav):
            played.append(wav)
            state["cancel"] = True   # Cat barges in after chunk 1

        spoke = _speak_sentences(
            ["one", "two", "three"], lambda s: s + ".wav",
            play=play, cancelled=lambda: state["cancel"])
        self.assertEqual(spoke, 1)
        self.assertEqual(played, ["one.wav"])


class BrainStreamingTests(unittest.TestCase):
    def setUp(self):
        self.brain = Brain(Memory(
            Path(os.environ["ZIGGY_PC_HOME"]) / "lat.json"))
        self.brain.spoken_mode = True

    def test_free_chat_streams_clauses_and_caps(self):
        seen = {}

        def llm(prompt, system=None, history=None, num_predict=None):
            seen["cap"] = num_predict
            return "whole reply"

        def stream(prompt, system=None, history=None,
                   num_predict=None):
            seen["stream_cap"] = num_predict
            for tok in ("Hey Cat, the build is done and it looks ",
                        "great. Want me to open it, or keep ",
                        "going with the next pass?"):
                yield tok

        llm.stream = stream
        self.brain.llm = llm
        clauses, times = [], []
        started = time.time()
        reply = self.brain.handle(
            "how did the build go",
            on_chunk=lambda c: (clauses.append(c),
                                times.append(time.time() - started)))
        self.assertIn("build is done", reply.text)
        self.assertGreaterEqual(len(clauses), 2)
        self.assertIn("Hey Cat", clauses[0])
        self.assertEqual(seen["stream_cap"], 140)   # spoken cap

    def test_barge_in_stops_generation_and_closes_stream(self):
        # v5.3.2: a new message must stop the old LLM generation,
        # not let it finish in Ollama ahead of the new reply.
        state = {"cancel": False, "closed": False, "yielded": 0}

        def llm(prompt, system=None, history=None, num_predict=None):
            return "whole reply"

        def stream(prompt, system=None, history=None,
                   num_predict=None):
            try:
                for tok in ("First clause here, and more ",
                            "second part keeps going on. ",
                            "third part should never arrive."):
                    state["yielded"] += 1
                    yield tok
            finally:
                state["closed"] = True

        llm.stream = stream
        self.brain.llm = llm
        clauses = []

        def sink(clause):
            clauses.append(clause)
            state["cancel"] = True   # Cat sends the next message

        self.brain.handle("tell me everything",
                          on_chunk=sink,
                          cancelled=lambda: state["cancel"])
        self.assertTrue(state["closed"])
        self.assertLess(state["yielded"], 3)
        self.assertNotIn("third part", " ".join(clauses))

    def test_no_sink_uses_plain_call(self):
        self.brain.llm = lambda prompt, system=None, history=None, \
            num_predict=None: "plain answer"
        self.assertEqual(
            self.brain.handle("anything").text, "plain answer")


class OllamaStreamTests(unittest.TestCase):
    def test_ndjson_tokens_and_keep_alive(self):
        import urllib.request
        lines = [
            json.dumps({"message": {"content": "Hey "}}),
            json.dumps({"message": {"content": "Cat."},
                        "done": True}),
        ]
        captured = {}

        class FakeResp:
            def __enter__(self):
                return iter([ln.encode() + b"\n" for ln in lines])

            def __exit__(self, *a):
                return False

        orig = urllib.request.urlopen
        urllib.request.urlopen = lambda req, timeout=0: (
            captured.update(body=json.loads(req.data)) or FakeResp())
        try:
            chat = A.ollama_llm("qwen3:8b")
            tokens = list(chat.stream("hi", num_predict=140))
        finally:
            urllib.request.urlopen = orig
        self.assertEqual(tokens, ["Hey ", "Cat."])
        self.assertTrue(captured["body"]["stream"])
        self.assertEqual(captured["body"]["keep_alive"], "30m")
        self.assertEqual(
            captured["body"]["options"]["num_predict"], 140)


class KokoroServerTests(unittest.TestCase):
    def test_resident_protocol_loads_once(self):
        root = Path(tempfile.mkdtemp(prefix="kokoro_stub_"))
        (root / "soundfile.py").write_text(
            "def write(path, data, sr):\n"
            "    open(path, 'wb').write(b'x' * 2000)\n")
        (root / "kokoro_onnx.py").write_text(
            "import os\n"
            "class Kokoro:\n"
            "    def __init__(self, model, voices):\n"
            "        with open(os.environ['KOKORO_LOG'], 'a') as fh:\n"
            "            fh.write('load\\n')\n"
            "    def create(self, text, voice=None, speed=1.0,\n"
            "               lang=None):\n"
            "        print('synth chatter')\n"
            "        return [0.0] * 10, 24000\n")
        server = (Path(__file__).resolve().parent.parent
                  / "ziggy_pc" / "kokoro_server.py")
        env = dict(os.environ, PYTHONPATH=str(root),
                   KOKORO_LOG=str(root / "log.txt"))
        proc = subprocess.Popen(
            [sys.executable, "-u", str(server), "m.onnx", "v.bin"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, env=env)
        try:
            ready = json.loads(proc.stdout.readline())
            self.assertTrue(ready["ready"])
            for i in range(2):
                out = root / f"out{i}.wav"
                proc.stdin.write(json.dumps(
                    {"text": "hello", "out": str(out)}) + "\n")
                proc.stdin.flush()
                reply = json.loads(proc.stdout.readline())
                self.assertTrue(reply["ok"])
                self.assertTrue(out.exists())
            proc.stdin.write(json.dumps({"quit": True}) + "\n")
            proc.stdin.flush()
            proc.wait(timeout=10)
        finally:
            if proc.poll() is None:
                proc.kill()
        loads = (root / "log.txt").read_text().count("load")
        self.assertEqual(loads, 1)   # resident: one load, two synths


class LatencyCommandTests(unittest.TestCase):
    def setUp(self):
        self.brain = Brain(Memory(
            Path(os.environ["ZIGGY_PC_HOME"]) / "lat2.json"))

    def test_voice_latency_command_and_status_timings(self):
        reply = self.brain.handle("voice latency fast")
        self.assertIn("fast", reply.text)
        cfg = json.loads((A.data_dir() / "config.json").read_text())
        self.assertEqual(cfg["voice_latency"], "fast")
        (A.data_dir() / "voice_timings.json").write_text(json.dumps({
            "ttfa_ms": 900, "engine": "kokoro", "mode": "balanced",
            "synth_ms": {"kokoro": 400, "chatterbox": 2600},
            "warm": ["kokoro", "chatterbox"]}))
        status = self.brain.handle("voice status").text
        self.assertIn("Latency mode: fast", status)
        self.assertIn("first audio after 0.9s", status)
        self.assertIn("chatterbox 2.6s", status)
        self.assertIn("Warm engines: kokoro, chatterbox", status)

    def test_version(self):
        self.assertEqual(A.VERSION, "5.3.9")


if __name__ == "__main__":
    unittest.main()
