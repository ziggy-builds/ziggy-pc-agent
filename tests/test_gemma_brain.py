"""v5.4.0 switchable Gemma brain.

Cat approved Gemma 4 12B as a switchable brain beside qwen3:8b:
install confirm-first (~7.2 GB QAT), brain gemma/qwen/status,
memory/personality unchanged, coder+vision stay Qwen, 8K context,
per-brain TTFA, auto-fallback to Qwen with a spoken notice,
VRAM guard against expressive voice on the 8 GB card.
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["ZIGGY_PC_HOME"] = tempfile.mkdtemp(prefix="ziggy_gemma_")

import ziggy_pc.agent as A  # noqa: E402
from ziggy_pc.agent import Brain, Memory  # noqa: E402

HOME = Path(os.environ["ZIGGY_PC_HOME"])


class GemmaBrainTests(unittest.TestCase):
    def _brain(self, name, config=None):
        home = HOME / name
        home.mkdir(parents=True, exist_ok=True)
        os.environ["ZIGGY_PC_HOME"] = str(home)
        brain = Brain(Memory(home / "memory.json"),
                      config=config or {})
        brain.llm = lambda *a, **k: "generic chat"
        return brain, home

    def test_install_confirm_first_states_costs(self):
        brain, _ = self._brain("install1")
        reply = brain.handle("install gemma brain")
        self.assertTrue(reply.confirm)
        self.assertEqual(reply.action["kind"], "install_gemma_brain")
        self.assertIn("7.2 GB", reply.text)
        self.assertIn("8 GB", reply.text)
        self.assertIn("brain gemma", reply.text)
        self.assertIn("Coder", reply.text)

    def test_switch_persists_and_warns_when_missing(self):
        brain, home = self._brain("switch1")
        with mock.patch.object(A, "ollama_models",
                               return_value=["qwen3:8b"]):
            reply = brain.handle("brain gemma")
        self.assertIn("Gemma 4 12B", reply.text)
        self.assertIn("fall back", reply.text)
        cfg = json.loads((home / "config.json").read_text())
        self.assertEqual(cfg["brain_choice"], "gemma")
        self.assertEqual(brain.config["brain_choice"], "gemma")
        with mock.patch.object(
                A, "ollama_models",
                return_value=["qwen3:8b", A.GEMMA_MODEL]):
            reply = brain.handle("brain qwen")
        self.assertIn("Qwen3 8B", reply.text)
        cfg = json.loads((home / "config.json").read_text())
        self.assertEqual(cfg["brain_choice"], "qwen")

    def test_brain_status_lists_both_and_ttfa(self):
        brain, home = self._brain(
            "status1", config={"brain_choice": "gemma"})
        (home / "voice_timings.json").write_text(json.dumps(
            {"ttfa_by_brain": {"qwen": 1400, "gemma": 2600}}))
        with mock.patch.object(A, "ollama_alive", return_value=True), \
                mock.patch.object(
                    A, "ollama_models",
                    return_value=["qwen3:8b", A.GEMMA_MODEL]):
            reply = brain.handle("brain status")
        self.assertIn("qwen3:8b", reply.text)
        self.assertIn(A.GEMMA_MODEL, reply.text)
        self.assertIn("active", reply.text)
        self.assertIn("qwen 1.4s", reply.text)
        self.assertIn("gemma 2.6s", reply.text)
        self.assertIn("qwen2.5-coder", reply.text)

    def test_vram_guard_warning_on_switch(self):
        brain, _ = self._brain(
            "guard1", config={"voice_latency": "expressive"})
        with mock.patch.object(
                A, "ollama_models", return_value=[A.GEMMA_MODEL]):
            reply = brain.handle("brain gemma")
        self.assertIn("VRAM guard", reply.text)
        self.assertIn("Kokoro-fast", reply.text)

    def _factory(self, calls, fail=()):
        def factory(model, endpoint, persona=None, num_ctx=None):
            calls.append((model, num_ctx))

            def chat(prompt, system=None, history=None,
                     num_predict=None):
                if model in fail:
                    raise RuntimeError("boom")
                return f"answer from {model}"

            def stream(prompt, system=None, history=None,
                       num_predict=None):
                if model in fail:
                    raise RuntimeError("boom")
                yield f"answer from {model}"
            chat.stream = stream
            return chat
        return factory

    def test_wrapper_uses_gemma_with_8k_ctx(self):
        brain, home = self._brain(
            "wrap1", config={"brain_choice": "gemma"})
        (home / "config.json").write_text(json.dumps(
            {"brain_choice": "gemma"}))
        calls = []
        llm = A.switchable_brain_llm(
            {"brain_choice": "gemma"},
            models_fn=lambda ep: [A.GEMMA_MODEL, "qwen3:8b"],
            llm_factory=self._factory(calls))
        self.assertEqual(llm("hi"), f"answer from {A.GEMMA_MODEL}")
        self.assertEqual(calls, [(A.GEMMA_MODEL, 8192)])
        self.assertIsNone(llm.last_fallback)
        self.assertEqual(llm.active_brain, "gemma")

    def test_wrapper_falls_back_when_gemma_missing(self):
        brain, home = self._brain("wrap2")
        (home / "config.json").write_text(json.dumps(
            {"brain_choice": "gemma"}))
        calls = []
        llm = A.switchable_brain_llm(
            {"brain_choice": "gemma"},
            models_fn=lambda ep: ["qwen3:8b"],
            llm_factory=self._factory(calls))
        self.assertEqual(llm("hi"), "answer from qwen3:8b")
        self.assertIn("isn't downloaded", llm.last_fallback)
        self.assertEqual(llm.active_brain, "qwen")

    def test_wrapper_falls_back_on_gemma_error_stream(self):
        brain, home = self._brain("wrap3")
        (home / "config.json").write_text(json.dumps(
            {"brain_choice": "gemma"}))
        calls = []
        llm = A.switchable_brain_llm(
            {"brain_choice": "gemma"},
            models_fn=lambda ep: [A.GEMMA_MODEL, "qwen3:8b"],
            llm_factory=self._factory(calls, fail=(A.GEMMA_MODEL,)))
        self.assertEqual("".join(llm.stream("hi")),
                         "answer from qwen3:8b")
        self.assertIn("errored", llm.last_fallback)

    def test_fallback_notice_reaches_reply(self):
        brain, home = self._brain("wrap4")
        (home / "config.json").write_text(json.dumps(
            {"brain_choice": "gemma"}))
        brain.llm = A.switchable_brain_llm(
            {"brain_choice": "gemma"},
            models_fn=lambda ep: ["qwen3:8b"],
            llm_factory=self._factory([]))
        reply = brain.handle("tell me something interesting")
        self.assertIn("answered with Qwen", reply.text)
        self.assertIn("answer from qwen3:8b", reply.text)

    def test_choose_model_exact_tag_and_fallback(self):
        cfg = {"brain_choice": "gemma"}
        # A different Gemma tag must not satisfy the QAT pick.
        self.assertEqual(
            A.choose_model(["gemma4:31b", "qwen3:8b"], "chat", cfg),
            "qwen3:8b")
        self.assertEqual(
            A.choose_model([A.GEMMA_MODEL, "qwen3:8b"], "chat", cfg),
            A.GEMMA_MODEL)
        # Coder/vision seats unchanged by brain choice.
        self.assertEqual(
            A.choose_model(["qwen2.5-coder:7b"], "code", cfg),
            "qwen2.5-coder:7b")

    def test_install_pull_streams_and_reports(self):
        brain, home = self._brain("pull1")

        class FakeProc:
            returncode = 0
            stdout = iter(["pulling manifest\n",
                           "downloading 50%\n", "success\n"])

            def wait(self, timeout=None):
                return 0
        with mock.patch.object(A.shutil, "which",
                               return_value="/usr/bin/ollama"), \
                mock.patch.object(A, "ollama_models",
                                  return_value=[]), \
                mock.patch.object(A.subprocess, "Popen",
                                  return_value=FakeProc()) as popen:
            reply = A.install_gemma_brain()
        self.assertIn("brain gemma", reply.text)
        self.assertEqual(popen.call_args[0][0],
                         ["/usr/bin/ollama", "pull", A.GEMMA_MODEL])

    def test_install_already_downloaded(self):
        brain, home = self._brain("pull2")
        with mock.patch.object(A.shutil, "which",
                               return_value="/usr/bin/ollama"), \
                mock.patch.object(A, "ollama_models",
                                  return_value=[A.GEMMA_MODEL]):
            reply = A.install_gemma_brain()
        self.assertIn("already downloaded", reply.text)

    def test_vram_guard_forces_kokoro_fast_not_balanced(self):
        # v5.4.1: balanced still runs the GPU expressive engine
        # after the first clause, so Gemma must force fast.
        from ziggy_pc.app import (_effective_voice_mode,
                                  _gpu_voice_to_warm)
        for mode in ("expressive", "balanced", "fast"):
            cfg = {"brain_choice": "gemma", "voice_latency": mode}
            self.assertEqual(_effective_voice_mode(cfg), "fast")
        cfg = {"brain_choice": "qwen", "voice_latency": "balanced"}
        self.assertEqual(_effective_voice_mode(cfg), "balanced")
        # Prewarm must not load GPU voice into Gemma's VRAM.
        self.assertIsNone(_gpu_voice_to_warm(
            {"brain_choice": "gemma", "voice_engine": "auto"}))
        self.assertIsNone(_gpu_voice_to_warm(
            {"brain_choice": "gemma", "voice_engine": "qwen"}))
        self.assertEqual(_gpu_voice_to_warm(
            {"brain_choice": "qwen", "voice_engine": "auto"}),
            "chatterbox")

    def test_guard_wording_matches_routing(self):
        brain, _ = self._brain("guard1")
        reply = brain.handle("install gemma brain")
        self.assertIn("Kokoro-fast", reply.text)
        self.assertNotIn("routes balanced", reply.text)
        with mock.patch.object(A, "ollama_models",
                               return_value=[A.GEMMA_MODEL]):
            reply = brain.handle("brain gemma")
        self.assertIn("Kokoro-fast", reply.text)

    def test_resident_gpu_voice_evicted_for_gemma(self):
        # v5.4.2: guard stopped *starting* GPU voice under Gemma
        # but a Chatterbox/Qwen-TTS resident from the Qwen session
        # kept its VRAM, so Gemma's first load landed beside it.
        import ziggy_pc.app as app

        class Fake:
            def __init__(self, running=True):
                self.running = running
                self.stopped = False
                self.dead = False

            def stop(self):
                self.stopped = True
                self.running = False

        chatter, qwen = Fake(), Fake()
        with mock.patch.object(
                app, "_GPU_VOICE_CLIENTS",
                {"chatterbox": chatter, "qwen": qwen}):
            # Qwen brain: resident engines stay.
            self.assertEqual(app._evict_gpu_voices_for_gemma(
                {"brain_choice": "qwen"}), [])
            self.assertFalse(chatter.stopped)
            # Gemma brain: both evicted, but not marked dead —
            # they must reload after 'brain qwen'.
            self.assertEqual(
                sorted(app._evict_gpu_voices_for_gemma(
                    {"brain_choice": "gemma"})),
                ["chatterbox", "qwen"])
            self.assertTrue(chatter.stopped and qwen.stopped)
            self.assertFalse(chatter.dead or qwen.dead)
            # Already-stopped engines are left alone.
            self.assertEqual(app._evict_gpu_voices_for_gemma(
                {"brain_choice": "gemma"}), [])

    def test_prewarm_evicts_even_when_busy(self):
        # A warm in flight under the old brain must not block
        # eviction after 'brain gemma'.
        import ziggy_pc.app as app

        class Fake:
            running = True
            stopped = False

            def stop(self):
                self.stopped = True
                self.running = False

        chatter = Fake()
        app.prewarm_voice._busy = True
        try:
            with mock.patch.object(app.sys, "platform", "win32"), \
                    mock.patch.object(
                        app, "_GPU_VOICE_CLIENTS",
                        {"chatterbox": chatter}), \
                    mock.patch.object(
                        app, "load_config",
                        return_value={"brain_choice": "gemma"}):
                app.prewarm_voice()
        finally:
            app.prewarm_voice._busy = False
        self.assertTrue(chatter.stopped)

    def test_version(self):
        self.assertEqual(A.VERSION, "5.4.2")


if __name__ == "__main__":
    unittest.main()
