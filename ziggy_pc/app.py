"""Ziggy PC desktop window: Blender avatar + chat + local tools.

Pure standard library (tkinter). Run via START_ZIGGY.pyw.
"""
from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

import tkinter as tk
from tkinter import messagebox

from .agent import (Brain, Memory, Reply, choose_model, data_dir,
                    execute_action, find_blender, find_git, ollama_alive,
                    ollama_embed, ollama_llm, ollama_models,
                    switchable_brain_llm, vision_ask)
from .presence import (BlinkScheduler, animation_enabled,
                       breathing_offset, face_for, frame_index)
from .status import STATUS

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
NAVY, TEAL, GOLD, CREAM = "#0a1830", "#14b8a6", "#d99a2b", "#f3ead8"


def load_config() -> dict:
    cfg = {"ollama_model": "qwen3:8b", "brain_choice": "qwen",
           "qwen_model": "qwen3:8b",
           "gemma_model": "gemma4:12b-it-qat",
           "coder_model": "qwen2.5-coder",
           "vision_model": "qwen3-vl:4b-instruct", "embed_model": "nomic-embed-text",
           "update_repo": "ziggy-builds/ziggy-pc-agent",
           "ollama_endpoint": "http://localhost:11434",
           "voice": False, "voice_engine": "auto",
           "voice_latency": "balanced",
           "always_on_top": True, "skin": "alien",
           "animation": True}
    path = data_dir() / "config.json"
    try:
        cfg.update(json.loads(path.read_text(encoding="utf-8")))
    except Exception:
        pass
    return cfg


def save_config(cfg: dict) -> None:
    path = data_dir() / "config.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")


def _speech_clean(text: str) -> str:
    """Strip anything a voice would read aloud literally."""
    import re as _re
    text = _re.sub(r"\*[^*]*\*", "", text)          # *actions*
    text = _re.sub(r"\([^)]*\)", "", text)          # (asides)
    text = _re.sub(r"[*#`_~>|\\[\]{}]", "", text)   # markdown
    text = _re.sub(r"[^\w\s.,?!'’\-]", "", text)    # emoji/symbols
    text = text.replace("...", ". ").replace("..", ".")
    text = _re.sub(r"\s+", " ", text).strip()
    return text[:600]


_SPEECH_LOCK = threading.Lock()

# Voice latency instrumentation (v5.3.1): last time-to-first-audio
# and per-engine synth time, persisted for 'voice status' so Cat
# can relay real numbers instead of "it feels slow".
_TIMINGS: dict = {"synth_ms": {}}
_TIMINGS_LOCK = threading.Lock()


def _record_timing(**kw) -> None:
    with _TIMINGS_LOCK:
        _TIMINGS.update(kw)
        try:
            path = data_dir() / "voice_timings.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(_TIMINGS), encoding="utf-8")
        except Exception:
            pass


def _timed_synth(engine: str, fn):
    def wrapped(text, *args):
        started = time.time()
        STATUS.heartbeat(f"{engine} synthesizing")
        result = fn(text, *args)
        STATUS.heartbeat(f"{engine} speaking")
        ms = int((time.time() - started) * 1000)
        with _TIMINGS_LOCK:
            synth = dict(_TIMINGS.get("synth_ms") or {})
            prev = synth.get(engine)
            # EMA so one cold load doesn't poison routing forever.
            synth[engine] = ms if prev is None else int(
                prev * 0.5 + ms * 0.5)
            _TIMINGS["synth_ms"] = synth
        _record_timing()
        return result
    return wrapped


def _synth_ms(engine: str):
    with _TIMINGS_LOCK:
        return (_TIMINGS.get("synth_ms") or {}).get(engine)


def _play_wav(wav: str) -> None:
    import winsound
    winsound.PlaySound(wav, winsound.SND_FILENAME)


def _scan_protocol(lines, want: str) -> dict | None:
    """First JSON object in `lines` that has key `want`, else None.

    Library chatter (download bars, warnings) can precede protocol
    lines; v4.9.0 parsed only line 1 and reported 'no response'."""
    for line in lines:
        line = (line or "").strip()
        if not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
        except Exception:
            continue
        if isinstance(obj, dict) and want in obj:
            return obj
    return None


def _plain_voice_error(raw: str) -> str:
    """Turn a raw engine error into words Cat can act on."""
    low = (raw or "").lower()
    if "out of memory" in low or "cuda oom" in low:
        return ("your GPU ran out of memory (Ollama may be holding it) "
                f"[{raw[:160]}]")
    if "no cuda" in low or "cuda driver" in low or "nvidia" in low:
        return f"the GPU/driver didn't answer [{raw[:160]}]"
    if any(w in low for w in ("connection", "timed out", "timeout",
                              "name resolution", "ssl", "http")):
        return f"the model download hit a network problem [{raw[:160]}]"
    if "perth" in low or "pkg_resources" in low:
        return ("the watermarker piece failed to load (pkg_resources/"
                "setuptools) — say 'install expressive voice' to repair "
                f"[{raw[:200]}]")
    if "install qwen voice" in low or "install expressive voice" in low:
        return raw[:300]  # server already named the repair command
    if "no module" in low or "modulenotfound" in low:
        return ("a piece of the install is missing — re-run its "
                f"install command to repair [{raw[:160]}]")
    return raw[:300] or "no response from the voice engine"


def _chatterbox_spec():
    """(venv python, server args, HF_HOME, installed?) for Chatterbox."""
    try:
        from .agent import chatterbox_paths
    except ImportError:
        from agent import chatterbox_paths
    py, ref = chatterbox_paths()
    return py, [str(ref)], ref.parent / "hf", py.exists() and ref.exists()


def _qwen_spec():
    """(venv python, server args, HF_HOME, installed?) for Qwen3-TTS."""
    try:
        from .agent import qwen_paths
    except ImportError:
        from agent import qwen_paths
    py, ref, ref_text = qwen_paths()
    return (py, [str(ref), str(ref_text)], ref.parent / "hf",
            py.exists() and ref.exists() and ref_text.exists())


class _ResidentVoiceClient:
    """Resident GPU voice process: model loads once, then each sentence
    is a JSON line. Any failure -> caller falls back down the chain.
    stderr goes to a per-engine server log so failures are diagnosable.

    Chatterbox (~3-4 GB VRAM) and Qwen3-TTS (~5.6 GB) cannot both be
    resident on the 8 GB card next to Ollama, so starting one stops
    the other (see _stop_other_gpu_voices). The stopped engine simply
    reloads next time it is picked."""

    LOAD_TIMEOUT = 900      # first load may finish a model download
    SYNTH_TIMEOUT = 240

    def __init__(self, name: str, server_file: str, spec_fn,
                 server_log: str, error_log: str, popen=None) -> None:
        self.name = name
        self.server_file = server_file
        self.spec_fn = spec_fn
        self.server_log = server_log
        self.error_log = error_log
        self._popen = popen  # injectable for tests
        self.proc = None
        self.lock = threading.Lock()
        self.dead = False
        self.retried = False
        self.last_error = ""
        self.device = ""
        self.warmed = False
        self._lines = None  # queue of stdout lines from reader thread
        self._log_fh = None

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def state(self) -> dict:
        return {"running": self.running, "dead": self.dead,
                "device": self.device, "last_error": self.last_error}

    def _reader(self, stream, queue) -> None:
        try:
            for line in stream:
                queue.put(line)
        except Exception:
            pass
        queue.put(None)  # EOF

    def _await(self, want: str, timeout: float) -> dict:
        """Wait for a protocol line with key `want`, skipping chatter."""
        import queue as _queue
        deadline = time.time() + timeout
        seen: list[str] = []
        while True:
            remaining = deadline - time.time()
            if remaining <= 0:
                raise RuntimeError(
                    f"{self.name} voice engine didn't answer within "
                    f"{int(timeout)}s (last output: "
                    f"{' | '.join(seen[-3:])[:200] or 'none'})")
            try:
                line = self._lines.get(timeout=min(remaining, 5))
            except _queue.Empty:
                if self.proc is not None and self.proc.poll() is not None:
                    raise RuntimeError(
                        f"{self.name} voice engine exited while loading "
                        f"(code {self.proc.returncode}); see voice status")
                continue
            if line is None:
                raise RuntimeError(
                    f"{self.name} voice engine closed its output while "
                    "loading; see voice status for the log tail")
            seen.append(line.strip())
            obj = _scan_protocol([line], want)
            if obj is not None:
                return obj

    def _start(self) -> bool:
        py, args, hf_home, installed = self.spec_fn()
        if not installed:
            # Never evict the other GPU engine for an engine that
            # isn't even installed; the caller falls back instead.
            return False
        _stop_other_gpu_voices(self.name)
        server = Path(__file__).parent / self.server_file
        env = dict(os.environ, HF_HOME=str(hf_home),
                   HF_HUB_DISABLE_PROGRESS_BARS="1",
                   TRANSFORMERS_VERBOSITY="error",
                   TOKENIZERS_PARALLELISM="false",
                   PYTHONUNBUFFERED="1")
        log_path = data_dir() / self.server_log
        log_path.parent.mkdir(parents=True, exist_ok=True)
        self._log_fh = open(log_path, "ab")
        self._log_fh.write(
            f"\n--- {self.name} start "
            f"{time.strftime('%Y-%m-%d %H:%M:%S')} ---\n".encode())
        self._log_fh.flush()
        popen = self._popen or subprocess.Popen
        self.proc = popen(
            [str(py), "-u", str(server), *args],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=self._log_fh, text=True, env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        import queue as _queue
        self._lines = _queue.Queue()
        threading.Thread(target=self._reader,
                         args=(self.proc.stdout, self._lines),
                         daemon=True).start()
        ready = self._await("ready", self.LOAD_TIMEOUT)
        if not ready.get("ready"):
            raise RuntimeError(_plain_voice_error(
                str(ready.get("error", "voice server failed"))))
        self.device = str(ready.get("device", ""))
        return True

    def warm(self) -> bool:
        """Load the model now (and run one tiny synth so CUDA/ONNX
        kernels are hot) instead of inside Cat's next reply."""
        if self.warmed and self.running:
            return True   # already hot: never synth on every send
        with self.lock:
            if self.dead:
                return False
            try:
                if self.proc is None or self.proc.poll() is not None:
                    if not self._start():
                        return False
            except Exception as exc:
                self.last_error = str(exc)
                self.stop()
                return False
        # Tiny synth outside the start lock path: synth() re-locks.
        ok = self.synth("Hi.") is not None
        self.warmed = ok
        return ok

    def stop(self) -> None:
        """Kill the resident process (frees its VRAM). Not a failure:
        the engine reloads on its next synth."""
        self.warmed = False
        if self.proc is not None:
            try:
                self.proc.kill()
            except Exception:
                pass
            self.proc = None
        if self._log_fh is not None:
            try:
                self._log_fh.close()
            except Exception:
                pass
            self._log_fh = None

    _kill = stop

    def synth(self, text: str, temperature: float | None = None) -> str | None:
        """Synthesize one sentence; return wav path or None on failure.
        One fresh-process retry, then rest for the session. CUDA OOM
        rests immediately: reloading several GB into a full card only
        fails slower, and the fallback voice should start now."""
        import tempfile
        with self.lock:
            if self.dead:
                return None
            for attempt in (1, 2):
                try:
                    if self.proc is None or self.proc.poll() is not None:
                        if not self._start():
                            return None
                    with tempfile.NamedTemporaryFile(
                            suffix=".wav", delete=False) as fh:
                        wav = fh.name
                    assert self.proc.stdin
                    payload = {"text": text, "out": wav}
                    if temperature is not None:
                        payload["temperature"] = temperature
                    self.proc.stdin.write(json.dumps(payload) + "\n")
                    self.proc.stdin.flush()
                    reply = self._await("ok", self.SYNTH_TIMEOUT)
                    if reply.get("ok") and os.path.exists(wav) \
                            and os.path.getsize(wav) > 1000:
                        self.retried = False
                        self.warmed = True
                        return wav
                    raise RuntimeError(_plain_voice_error(
                        str(reply.get("error", "synth failed"))))
                except Exception as exc:
                    self.last_error = str(exc)
                    try:
                        (data_dir() / self.error_log).write_text(
                            f"{self.name}: {exc}", encoding="utf-8")
                    except Exception:
                        pass
                    self.stop()
                    if "out of memory" in str(exc).lower():
                        self.dead = True
                        return None
                    if attempt == 1 and not self.retried:
                        self.retried = True
                        continue  # one retry with a fresh process
                    self.dead = True
                    return None
            return None


class _ChatterboxClient(_ResidentVoiceClient):
    """Back-compat constructor (tests/tools may import it)."""

    def __init__(self, **kwargs) -> None:
        kwargs.setdefault("spec_fn", _chatterbox_spec)
        super().__init__("chatterbox", "chatterbox_server.py",
                         server_log="voice_server.log",
                         error_log="voice.log", **kwargs)


class _QwenClient(_ResidentVoiceClient):
    def __init__(self, **kwargs) -> None:
        kwargs.setdefault("spec_fn", _qwen_spec)
        super().__init__("qwen", "qwen_server.py",
                         server_log="qwen_server.log",
                         error_log="qwen_voice.log", **kwargs)


def _kokoro_spec():
    try:
        from .agent import kokoro_paths
    except ImportError:
        from agent import kokoro_paths
    py, model, voices = kokoro_paths()
    return (py, [str(model), str(voices)], model.parent,
            py.exists() and model.exists() and voices.exists())


class _KokoroClient(_ResidentVoiceClient):
    """Resident Kokoro: the old path spawned Python and reloaded
    the ONNX model for every sentence (seconds per chunk)."""

    def __init__(self, **kwargs) -> None:
        kwargs.setdefault("spec_fn", _kokoro_spec)
        super().__init__("kokoro", "kokoro_server.py",
                         server_log="kokoro_server.log",
                         error_log="voice.log", **kwargs)


def _make_chatterbox_client() -> _ResidentVoiceClient:
    return _ChatterboxClient()


def _make_qwen_client() -> _ResidentVoiceClient:
    return _QwenClient()


_CHATTERBOX = _make_chatterbox_client()
_QWEN = _make_qwen_client()
_KOKORO = _KokoroClient()
# GPU voice engines are mutually exclusive on the 8 GB card.
_GPU_VOICE_CLIENTS = {"chatterbox": _CHATTERBOX, "qwen": _QWEN}


def _stop_other_gpu_voices(name: str) -> None:
    for other_name, client in _GPU_VOICE_CLIENTS.items():
        if other_name != name:
            client.stop()


def voice_engine_state() -> dict:
    state = {name: client.state()
             for name, client in _GPU_VOICE_CLIENTS.items()}
    state["kokoro"] = _KOKORO.state()
    return state


def _effective_voice_mode(cfg: dict) -> str:
    """Latency mode actually used for speech. While Gemma is the
    brain, force fast (Kokoro-only): balanced still runs the GPU
    expressive engine (Chatterbox/Qwen TTS) for everything after
    the first clause, which does not fit beside Gemma (~7.2 GB)
    on an 8 GB card — the v5.4.0 guard downgraded expressive to
    balanced and left that load in place."""
    mode = str(cfg.get("voice_latency", "balanced")).lower()
    if str(cfg.get("brain_choice", "qwen")).lower() == "gemma":
        return "fast"
    return mode


def _gpu_voice_to_warm(cfg: dict) -> str | None:
    """GPU expressive engine prewarm should load, or None. While
    Gemma is the brain, warming Chatterbox/Qwen TTS would claim
    the VRAM Gemma needs before she even speaks."""
    if str(cfg.get("brain_choice", "qwen")).lower() == "gemma":
        return None
    engine = str(cfg.get("voice_engine", "auto")).lower()
    return {"auto": "chatterbox", "chatterbox": "chatterbox",
            "qwen": "qwen"}.get(engine)


def _evict_gpu_voices_for_gemma(cfg: dict | None = None) -> list[str]:
    """Stop resident GPU voice engines while Gemma is the brain.

    The v5.4.1 guard stopped *starting* Chatterbox/Qwen TTS under
    Gemma, but an engine already resident from the Qwen-brain
    session (voice on at startup prewarms it) kept holding its
    3-5.6 GB: speech routed Kokoro-fast and never touched it, so
    Gemma's first load landed beside it on the 8 GB card and
    spilled/OOMed. Ollama can evict its own models; it cannot
    evict these separate processes. stop() is not a failure —
    the engine reloads on its next warm/synth after 'brain qwen'.
    Synchronous on purpose: callers run it before the LLM load."""
    if cfg is None:
        cfg = load_config()
    if str(cfg.get("brain_choice", "qwen")).lower() != "gemma":
        return []
    evicted = []
    for name, client in _GPU_VOICE_CLIENTS.items():
        if getattr(client, "running", False):
            client.stop()
            evicted.append(name)
    return evicted


def prewarm_voice() -> None:
    """Warm Kokoro + the selected expressive engine in the
    background. Called at startup (voice on), on Voice toggle,
    and when Cat sends a message, so model loading overlaps
    thinking instead of landing after the text appears."""
    if sys.platform != "win32":
        return
    # Evict before the busy check: a warm already in flight under
    # the old brain must not leave a GPU engine resident either.
    _evict_gpu_voices_for_gemma()
    if getattr(prewarm_voice, "_busy", False):
        return
    prewarm_voice._busy = True

    def work() -> None:
        try:
            warm = []
            if _KOKORO.warm():
                warm.append("kokoro")
            # Re-read config: 'brain gemma' may have landed while
            # Kokoro warmed; the cfg from call time is stale.
            cfg = load_config()
            _evict_gpu_voices_for_gemma(cfg)
            gpu = _gpu_voice_to_warm(cfg)
            if gpu and _GPU_VOICE_CLIENTS[gpu].warm():
                warm.append(gpu)
            if warm:
                _record_timing(warm=warm)
        finally:
            # A failed warm must not disable prewarm forever.
            prewarm_voice._busy = False

    threading.Thread(target=work, daemon=True).start()


def _reset_voice_client(name: str) -> None:
    """Re-arm an engine after a successful (re)install: a client that
    rested after a failure must not stay dead until app restart."""
    client = _GPU_VOICE_CLIENTS.get(name) or (
        _KOKORO if name == "kokoro" else None)
    if client is not None:
        client.stop()
        client.dead = False
        client.retried = False
        client.last_error = ""


def _synth_kokoro(text: str) -> str | None:
    wav = _KOKORO.synth(text)
    if wav:
        return wav
    # Resident server failed/resting: one-shot subprocess fallback
    # (slow, but she still talks in af_nova).
    try:
        from .agent import kokoro_paths
    except ImportError:
        from agent import kokoro_paths
    kpy, kmodel, kvoices = kokoro_paths()
    if not (kpy.exists() and kmodel.exists() and kvoices.exists()):
        return None
    import tempfile
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as fh:
        wav = fh.name
    helper = Path(__file__).parent / "kokoro_speak.py"
    result = subprocess.run(
        [str(kpy), str(helper), str(kmodel), str(kvoices), wav],
        input=text[:400].encode("utf-8"), timeout=120,
        capture_output=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode != 0 or not os.path.exists(wav) \
            or os.path.getsize(wav) < 1000:
        raise RuntimeError(result.stderr.decode("utf-8", "ignore")[:300])
    return wav


def _speak_sentences(sentences: list[str], synth, play=None,
                     cancelled=None) -> int:
    """Pipeline: synthesize sentence i+1 while i plays. Returns how many
    sentences were spoken; caller falls back for the remainder only.
    cancelled() (barge-in) stops production and playback between
    chunks; the playing chunk is purged by stop_speech()."""
    import queue as _queue
    ready: _queue.Queue = _queue.Queue(maxsize=2)
    failed: list[bool] = []

    def produce() -> None:
        for sentence in sentences:
            if cancelled is not None and cancelled():
                ready.put(None)
                return
            try:
                wav = synth(sentence)
            except Exception:
                wav = None
            if wav is None:
                failed.append(True)
                ready.put(None)
                return
            ready.put(wav)
        ready.put(None)

    threading.Thread(target=produce, daemon=True).start()
    spoke = 0
    while True:
        wav = ready.get()
        if wav is None:
            break
        if cancelled is not None and cancelled():
            break
        (play or _play_wav)(wav)
        spoke += 1
    return spoke


def _voice_chain(engine: str) -> list[str]:
    """Fallback order per engine pick. Auto stays Chatterbox-first and
    does not load Qwen at all until Cat picks it explicitly and gives
    a verdict; picking qwen falls back qwen -> chatterbox -> kokoro
    -> piper -> SAPI."""
    chains = {
        "auto": ["chatterbox", "kokoro", "piper", "sapi"],
        "chatterbox": ["chatterbox", "kokoro", "piper", "sapi"],
        "qwen": ["qwen", "chatterbox", "kokoro", "piper", "sapi"],
        "kokoro": ["kokoro", "piper", "sapi"],
        "piper": ["piper", "sapi"],
        "sapi": ["sapi"],
    }
    return chains.get((engine or "auto").lower(), chains["auto"])


def _speak_chain(text: str, engine: str = "auto", mood: str = "idle",
                 female: bool = False, clients: dict | None = None,
                 kokoro_synth=None, piper_fn=None, sapi_fn=None,
                 play=None, latency: str = "expressive",
                 cancelled=None, first_audio=None) -> str:
    """Blocking speech with remainder-only fallback (never repeats a
    sentence). Returns the engine that finished the line. Injectable
    synth/play functions keep routing unit-testable off Windows.

    Latency modes (v5.3.1): fast = Kokoro speaks everything;
    balanced = Kokoro (resident, instant) speaks the first clause,
    the expressive engine takes the remainder — same af_nova voice,
    expression without the wait; expressive = selected engine
    speaks everything. If measured Chatterbox synth is slow
    (>3s/chunk EMA) balanced degrades to fast for this reply.
    first_audio(engine) fires just before the first chunk plays.
    """
    try:
        from .voice_text import (clean_reply, expressive_text,
                                 mood_temperature, split_sentences,
                                 strip_tags)
    except ImportError:
        from voice_text import (clean_reply, expressive_text,
                                mood_temperature, split_sentences,
                                strip_tags)
    clients = clients or _GPU_VOICE_CLIENTS
    plain = _speech_clean(text)
    if not plain:
        return "none"
    mode = (latency or "expressive").lower()
    if mode not in ("fast", "balanced", "expressive"):
        mode = "balanced"
    chain = _voice_chain(engine)
    if mode == "fast" and engine not in ("piper", "sapi"):
        chain = ["kokoro", "piper", "sapi"]
    if mode == "balanced" and (_synth_ms("chatterbox") or 0) > 3000 \
            and engine in ("auto", "chatterbox"):
        chain = ["kokoro", "piper", "sapi"]
        mode = "fast"

    played = {"done": False}

    def play_tracked(wav, eng):
        if not played["done"]:
            played["done"] = True
            if first_audio is not None:
                first_audio(eng)
        (play or _play_wav)(wav)

    # Balanced: instant first clause via Kokoro, expressive rest.
    if mode == "balanced" and chain[0] in ("chatterbox", "qwen"):
        chunks = split_sentences(plain, first_limit=64)
        if chunks:
            first, rest = chunks[0], " ".join(chunks[1:])
            synth = _timed_synth("kokoro",
                                 kokoro_synth or _synth_kokoro)
            done = _speak_sentences(
                [first], synth,
                play=lambda w: play_tracked(w, "kokoro"),
                cancelled=cancelled)
            if done and rest:
                finisher = _speak_chain(
                    rest, engine=engine, mood=mood, female=female,
                    clients=clients, kokoro_synth=kokoro_synth,
                    piper_fn=piper_fn, sapi_fn=sapi_fn, play=play,
                    latency="expressive", cancelled=cancelled,
                    first_audio=None if played["done"]
                    else first_audio)
                return f"kokoro+{finisher}"
            if done:
                return "kokoro"
            # Kokoro failed: fall through, expressive speaks all.

    for step in chain:
        if cancelled is not None and cancelled():
            return "interrupted"
        if step == "qwen":
            source = (strip_tags(clean_reply(text)) or plain)[:900]
            sentences = split_sentences(source, first_limit=48)
            if sentences:
                done = _speak_sentences(
                    sentences,
                    _timed_synth("qwen",
                                 lambda s_: clients["qwen"].synth(s_)),
                    play=lambda w: play_tracked(w, "qwen"),
                    cancelled=cancelled)
                if done >= len(sentences):
                    return "qwen"
                plain = " ".join(sentences[done:])
                text = plain
        elif step == "chatterbox":
            expressive = expressive_text(clean_reply(text), mood)
            sentences = split_sentences(expressive, first_limit=56)
            temp = mood_temperature(mood)
            if sentences:
                done = _speak_sentences(
                    sentences,
                    _timed_synth(
                        "chatterbox",
                        lambda s_: clients["chatterbox"].synth(
                            s_, temp)),
                    play=lambda w: play_tracked(w, "chatterbox"),
                    cancelled=cancelled)
                if done >= len(sentences):
                    return "chatterbox"
                plain = " ".join(strip_tags(s_) for s_ in sentences[done:])
                text = plain
        elif step == "kokoro":
            sentences = split_sentences(plain, first_limit=72)
            if sentences:
                done = _speak_sentences(
                    sentences,
                    _timed_synth("kokoro",
                                 kokoro_synth or _synth_kokoro),
                    play=lambda w: play_tracked(w, "kokoro"),
                    cancelled=cancelled)
                if done >= len(sentences):
                    return "kokoro"
                plain = " ".join(sentences[done:])
                text = plain
        elif step == "piper":
            if first_audio is not None and not played["done"]:
                first_audio("piper")
            if (piper_fn or _speak_piper)(plain, female):
                return "piper"
        elif step == "sapi":
            if first_audio is not None and not played["done"]:
                first_audio("sapi")
            (sapi_fn or _speak_sapi)(plain, female)
            return "sapi"
    return "sapi"


# --- speech queue with barge-in -----------------------------------------
# One worker, generation-tagged utterances. A new message (or a new
# reply) bumps the generation: queued stale speech is dropped and
# the playing chunk is purged, instead of Nova finishing a backlog
# of old sentences while Cat waits (the old _SPEECH_LOCK queue).
_SPEECH_GEN = {"n": 0}
_TTFA_RECORDED = {"gen": -1}  # first audio only, once per reply
_SPEECH_QUEUE = None
_SAPI_PROC = {"proc": None}


def _speech_worker() -> None:
    while True:
        item = _SPEECH_QUEUE.get()
        gen, text, female, mood, sent_at = item[:5]
        # Brain that actually answered (v5.4.1): a Gemma pick that
        # fell back to Qwen must not log its timing as Gemma's.
        queued_brain = item[5] if len(item) > 5 else None
        if gen != _SPEECH_GEN["n"]:
            continue  # stale: Cat already moved on
        cfg = load_config()
        engine = str(cfg.get("voice_engine", "auto")).lower()
        mode = _effective_voice_mode(cfg)
        brain = str(queued_brain or cfg.get(
            "brain_choice", "qwen")).lower()

        heard = {"done": False}

        def first_audio(eng, _gen=gen, _at=sent_at, _mode=mode):
            # Once per reply, from when Cat sent the message --
            # not per clause from when it queued, which hid the
            # LLM wait and let later clauses overwrite the number.
            if (_gen == _SPEECH_GEN["n"] and not heard["done"]
                    and _TTFA_RECORDED["gen"] != _gen):
                heard["done"] = True
                _TTFA_RECORDED["gen"] = _gen
                ms = int((time.time() - _at) * 1000)
                with _TIMINGS_LOCK:
                    by_brain = dict(
                        _TIMINGS.get("ttfa_by_brain") or {})
                    by_brain[brain] = ms
                _record_timing(ttfa_ms=ms, engine=eng,
                               mode=_mode, brain=brain,
                               ttfa_by_brain=by_brain)

        try:
            with STATUS.task("speaking", text.strip()[:60]):
                _speak_chain(
                    text, engine=engine, mood=mood, female=female,
                    latency=mode,
                    cancelled=lambda: gen != _SPEECH_GEN["n"],
                    first_audio=first_audio)
        except Exception:
            pass


def _ensure_speech_worker() -> None:
    global _SPEECH_QUEUE
    if _SPEECH_QUEUE is None:
        import queue as _queue
        _SPEECH_QUEUE = _queue.Queue()
        threading.Thread(target=_speech_worker, daemon=True).start()


def stop_speech() -> None:
    """Barge-in: drop queued speech and purge what's playing."""
    _SPEECH_GEN["n"] += 1
    if sys.platform == "win32":
        try:
            import winsound
            winsound.PlaySound(None, winsound.SND_PURGE)
        except Exception:
            pass
    proc = _SAPI_PROC.get("proc")
    if proc is not None and proc.poll() is None:
        try:
            proc.kill()
        except Exception:
            pass
    _SAPI_PROC["proc"] = None


def begin_speech() -> int:
    """Start a new spoken reply: interrupts whatever came before
    and returns the generation its clauses belong to."""
    stop_speech()
    return _SPEECH_GEN["n"]


def speak(text: str, female: bool = False, mood: str = "idle",
          gen: int | None = None,
          sent_at: float | None = None,
          brain: str | None = None) -> None:
    """Queue speech (a clause or a whole reply). Without gen, this
    is a new reply and interrupts previous speech; streamed
    clauses pass their reply's gen so they queue in order."""
    if sys.platform != "win32":
        return
    plain = _speech_clean(text)
    if not plain:
        return
    # Spoken cap: the bubble keeps the full text; her voice reads
    # the first ~500 chars instead of monologuing behind it.
    if len(plain) > 520:
        cut = plain.rfind(". ", 0, 520)
        plain = plain[:cut + 1] if cut > 200 else plain[:520]
        text = plain
    if gen is None:
        gen = begin_speech()
    _ensure_speech_worker()
    _SPEECH_QUEUE.put((gen, text, female, mood,
                       sent_at if sent_at is not None
                       else time.time(), brain))


def _speak_piper(text: str, female: bool = False) -> bool:
    """Blocking Piper synthesis+playback. True if it spoke."""
    try:
        from .agent import piper_paths
    except ImportError:
        from agent import piper_paths
    exe, model = piper_paths()
    if not (exe.exists() and model.exists()):
        return False
    try:
        import tempfile
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as fh:
            wav = fh.name
        result = subprocess.run(
            [str(exe), "--model", str(model), "--output_file", wav],
            input=text[:400].encode("utf-8"), timeout=60,
            capture_output=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if result.returncode != 0 or not os.path.exists(wav) \
                or os.path.getsize(wav) < 1000:
            raise RuntimeError(
                result.stderr.decode("utf-8", "ignore")[:300])
        _play_wav(wav)
        return True
    except Exception as exc:
        try:
            (data_dir() / "voice.log").write_text(
                f"piper: {exc}", encoding="utf-8")
        except Exception:
            pass
        return False


def _speak_sapi(text: str, female: bool = False) -> None:
    clean = text.replace("'", "''")[:400]
    pick = ("$v = $s.GetInstalledVoices() | Where-Object { "
            "$_.VoiceInfo.Gender -eq 'Female' } | Select-Object -First 1; "
            "if ($v) { $s.SelectVoice($v.VoiceInfo.Name) }; "
            if female else "")
    script = ("Add-Type -AssemblyName System.Speech; "
              "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer; "
              + pick + f"$s.Speak('{clean}')")
    try:
        _SAPI_PROC["proc"] = subprocess.Popen(
            ["powershell", "-NoProfile", "-Command", script],
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        _SAPI_PROC["proc"].wait()
    except Exception:
        pass


class ZiggyWindow:
    def __init__(self) -> None:
        self.cfg = load_config()
        self.brain = Brain(Memory(), config=self.cfg)
        # Absence check-in grace hour after launch: the greeting
        # covers Cat's return (see proactive.note_startup).
        self.brain.proactive.note_startup()
        self.mood = "idle"
        self.mood_until = 0.0
        self._blinks = BlinkScheduler(start=time.time())
        self._drag = (0, 0)
        self._previews = []

        self.root = tk.Tk()
        self.root.title("Ziggy PC" if self.cfg.get('skin') == 'ziggy' else "Nova PC")
        self.root.configure(bg=NAVY)
        self.root.geometry("360x720+40+40")
        self.root.minsize(320, 480)
        self.root.attributes("-topmost", bool(self.cfg["always_on_top"]))

        self.skins = {}
        for skin, prefix in (("ziggy", "avatar"), ("nova", "nova"),
                             ("alien", "alien")):
            frames = {}
            for state in ("idle", "blink", "talk", "think", "happy",
                          "sleep"):
                path = ASSETS / f"{prefix}_{state}.png"
                if path.exists():
                    img = tk.PhotoImage(file=str(path))
                    frames[state] = img.subsample(3, 3)  # 512 -> ~170px
            if frames:
                self.skins[skin] = frames
        if (self.cfg.get("skin") == "nova" and "alien" in self.skins
                and not self.cfg.get("alien_v1")):
            self.cfg["skin"] = "alien"
            self.cfg["alien_v1"] = True
            save_config(self.cfg)
        if self.cfg.get("skin") not in self.skins:
            self.cfg["skin"] = "ziggy" if "ziggy" in self.skins else "nova"
        self.images = self.skins[self.cfg["skin"]]
        import zipfile
        for pack in ("anim", "anim2d", "anim_alien"):
            if (ASSETS / f"{pack}.zip").exists() and (
                    not (ASSETS / pack).exists() or
                    (ASSETS / f"{pack}.zip").stat().st_mtime >
                    (ASSETS / pack).stat().st_mtime):
                with zipfile.ZipFile(ASSETS / f"{pack}.zip") as zf:
                    zf.extractall(ASSETS)
        self._load_anim()

        self.canvas = tk.Canvas(self.root, width=360, height=350, bg=NAVY,
                                highlightthickness=0)
        self.canvas.pack(fill="x")
        # Status ring around the avatar: colour = state (v5.3.5).
        self._ring = self.canvas.create_oval(
            82, 77, 278, 273, outline="#22c55e", width=4)
        self.sprite = self.canvas.create_image(180, 175, image=self.images.get("idle"))
        self.canvas.bind("<ButtonPress-1>", self._drag_start)
        self.canvas.bind("<B1-Motion>", self._drag_move)
        self.canvas.bind("<Double-Button-1>", lambda e: self._send("help"))

        # Unmissable status pill: Idle vs Thinking/Speaking/
        # Building/... with spinner + elapsed (v5.3.5).
        self._status_frame = tk.Frame(self.root, bg="#10233f")
        self._status_frame.pack(fill="x", padx=10, pady=(0, 8))
        self._status_label = tk.Label(
            self._status_frame, text="● Idle", bg="#10233f",
            fg="#22c55e", font=("Segoe UI", 11, "bold"),
            anchor="w", padx=10, pady=5)
        self._status_label.pack(fill="x")
        self._status_shown = ""
        self._title_shown = ""

        self.bubble = tk.Text(self.root, height=9, wrap="word", bg="#10233f",
                              fg=CREAM, font=("Segoe UI", 10), relief="flat",
                              padx=10, pady=8)
        self.bubble.pack(fill="both", expand=True, padx=10, pady=(0, 8))
        self.bubble.bind("<Key>", self._bubble_key)
        self._add_context_menu(self.bubble, editable=False)

        row = tk.Frame(self.root, bg=NAVY)
        row.pack(fill="x", padx=10, pady=(0, 6))
        self.entry = tk.Entry(row, font=("Segoe UI", 11), bg="#10233f",
                              fg=CREAM, insertbackground=TEAL, relief="flat")
        self.entry.pack(side="left", fill="x", expand=True, ipady=6)
        self.entry.bind("<Return>", lambda e: self._send())
        self._add_context_menu(self.entry, editable=True)
        tk.Button(row, text="Send", command=self._send, bg=TEAL, fg=NAVY,
                  font=("Segoe UI", 10, "bold"), relief="flat",
                  padx=12).pack(side="left", padx=(6, 0))

        bar = tk.Frame(self.root, bg=NAVY)
        bar.pack(fill="x", padx=10, pady=(0, 10))
        for label, fn in (("📎 File", self._attach),
                          ("Help", lambda: self._send("help")),
                          ("🎙 Mic", self._listen),
                          ("👁 Look", self._look),
                          ("Voice", self._toggle_voice),
                          ("Autostart", self._autostart),
                          ("Skin", self._toggle_skin),
                          ("Brain", self._brain_status),
                          ("Quit", self.root.destroy)):
            tk.Button(bar, text=label, command=fn, bg="#10233f", fg=CREAM,
                      font=("Segoe UI", 9), relief="flat",
                      padx=8, pady=4).pack(side="left", padx=2)

        # Bond-coloured greeting (stage from drives.json v2);
        # warm at every stage, never guilt about absence.
        if self.cfg.get("voice"):
            prewarm_voice()
        self._say(self.name, self.brain.greeting())
        threading.Thread(target=self._wire_llm, daemon=True).start()
        self._last_chat = __import__("time").time()
        self.root.after(600_000, self._idle_thought)
        self.root.after(5_000, self._jobs_tick)
        self._proactive_busy = False
        self.root.after(20_000, self._proactive_tick)
        self._animate()
        self.entry.focus_set()

    def _idle_thought(self) -> None:
        import time as _t
        if _t.time() - self._last_chat >= 590:
            thought = self.brain.idle_thought()
            self.brain.journal(f"Idle thought: {thought}")
            self._say(self.name, thought, mood="think")
            self._last_chat = _t.time()
        self.root.after(600_000, self._idle_thought)

    def _jobs_tick(self) -> None:
        """Scheduled jobs: checked every minute, delivered locally;
        quiet hours hold, acting jobs ask first (Brain.tick_jobs)."""
        try:
            for reply in self.brain.tick_jobs():
                self._deliver(reply)
        except Exception:
            pass
        self.root.after(60_000, self._jobs_tick)

    def _proactive_tick(self) -> None:
        """Proactive check-ins (v5.1.0): checked every minute on a
        thread (public-page fetches must never freeze the window);
        the engine itself polls each source at most every 30 min
        and enforces quiet hours/caps. Delivery back on GUI thread."""
        if not self._proactive_busy:
            self._proactive_busy = True

            def work() -> None:
                try:
                    replies = self.brain.tick_proactive()
                except Exception:
                    replies = []
                self._proactive_busy = False
                for reply in replies:
                    self.root.after(
                        0, lambda r=reply: self._deliver_proactive(r))

            threading.Thread(target=work, daemon=True).start()
        self.root.after(60_000, self._proactive_tick)

    def _deliver_proactive(self, reply) -> None:
        self._last_chat = time.time()   # she just spoke; no idle
        self._deliver(reply)            # thought right behind it

    def _load_anim(self) -> None:
        self.anim = {}
        pack = ("anim_alien" if self.cfg.get("skin") == "alien"
                else "anim2d" if self.cfg.get("anim2d") else "anim")
        for state in ("idle", "talk"):
            frames = [tk.PhotoImage(file=str(f)).subsample(2, 2)
                      for f in sorted((ASSETS / pack).glob(
                          f"{state}_*.png"))]
            if frames:
                self.anim[state] = frames

    @property
    def name(self) -> str:
        return "Ziggy" if self.cfg.get("skin") == "ziggy" else "Nova"

    def _toggle_skin(self) -> None:
        order = [k for k in ("alien", "nova", "ziggy") if k in self.skins]
        cur = self.cfg.get("skin")
        self.cfg["skin"] = order[(order.index(cur) + 1) % len(order)] \
            if cur in order else order[0]
        save_config(self.cfg)
        self.images = self.skins[self.cfg["skin"]]
        self._load_anim()
        self.root.title(f"{self.name} PC")
        if getattr(self, "_chat_model", None):
            self.brain.llm = switchable_brain_llm(
                self.cfg, self.cfg["ollama_endpoint"],
                persona="ziggy" if self.cfg["skin"] == "ziggy" else "nova")
        self._say(self.name,
                  "Hey Cat — Nova here, GalaxyWrites' AI-generated host, "
                  "now living on your PC. Ask me to build, recall, or "
                  "grab a tool from GitHub."
                  if self.name == "Nova" else
                  "Ziggy back on duty. Robot cat, reporting.",
                  mood="happy")

    # -- wiring -------------------------------------------------------------
    def _wire_llm(self) -> None:
        with STATUS.task("thinking", "connecting local brain"):
            self._wire_llm_inner()

    def _wire_llm_inner(self) -> None:
        endpoint = self.cfg["ollama_endpoint"]
        if not ollama_alive(endpoint):
            return
        models = ollama_models(endpoint)
        chat_model = choose_model(models, "chat", self.cfg)
        code_model = choose_model(models, "code", self.cfg)
        embed_model = choose_model(models, "embed", self.cfg)
        self._chat_model, self._code_model = chat_model, code_model
        if chat_model:
            # Switchable: follows 'brain gemma/qwen' live, falls
            # back to Qwen with a spoken notice (v5.4.0).
            self.brain.llm = switchable_brain_llm(
                self.cfg, endpoint,
                persona="ziggy" if self.cfg.get("skin") == "ziggy"
                else "nova")
        if code_model:
            self.brain.llm_code = ollama_llm(code_model, endpoint,
                                             num_predict=1500)
        if embed_model and embed_model.split(":")[0] == \
                self.cfg["embed_model"].split(":")[0]:
            self.brain.embedder = lambda text: ollama_embed(
                text, embed_model, endpoint)
        missing = [name for name, key in
                   (("coder", "coder_model"), ("vision", "vision_model"),
                    ("memory", "embed_model"))
                   if self.cfg[key].split(":")[0]
                   not in [m.split(":")[0] for m in models]]
        note = (f"Local brain connected: chat={chat_model}, "
                f"code={code_model}.")
        if missing:
            note += (" Missing models for " + ", ".join(missing)
                     + " — pull: "
                     + ", ".join("ollama pull " + self.cfg[k] for k in
                                 ("coder_model", "vision_model",
                                  "embed_model")
                                 if self.cfg[k].split(":")[0]
                                 not in [m.split(":")[0] for m in models]))
        self.root.after(0, lambda: self._say(self.name, note, mood="happy"))

    def _look(self) -> None:
        """Screenshot the primary display, describe it with local vision."""
        if sys.platform != "win32":
            self._say(self.name, "Screen look is Windows-only in v3.",
                      mood="think")
            return
        models = ollama_models(self.cfg["ollama_endpoint"])
        vision = choose_model(models, "vision", self.cfg)
        if not vision or vision.split(":")[0] != \
                self.cfg["vision_model"].split(":")[0]:
            self._say(self.name,
                      "I need a vision model first: run "
                      f"`ollama pull {self.cfg['vision_model']}` "
                      "(~1.7 GB), then tap Look again.", mood="think")
            return
        self._say(self.name, "Looking at your screen… (stays on this PC)",
                  mood="think")
        shot_dir = data_dir() / "screenshots"
        shot_dir.mkdir(parents=True, exist_ok=True)
        shot = shot_dir / "latest.png"
        script = (
            "Add-Type -AssemblyName System.Windows.Forms,System.Drawing; "
            "$b = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds; "
            "$bmp = New-Object System.Drawing.Bitmap($b.Width, $b.Height); "
            "$g = [System.Drawing.Graphics]::FromImage($bmp); "
            "$g.CopyFromScreen($b.Location, [System.Drawing.Point]::Empty, "
            "$b.Size); "
            f"$bmp.Save('{shot}', "
            "[System.Drawing.Imaging.ImageFormat]::Png)")

        def work() -> None:
            try:
                with STATUS.task("thinking",
                                 "looking at your screen"):
                    subprocess.run(
                        ["powershell", "-NoProfile", "-Command",
                         script],
                        capture_output=True, text=True, timeout=30,
                        creationflags=getattr(
                            subprocess, "CREATE_NO_WINDOW", 0))
                    answer = vision_ask(
                        str(shot),
                        "Describe this Windows screen for its "
                        "owner: what app is open, any errors or "
                        "dialogs, and anything that needs "
                        "attention. Be brief and specific.",
                        vision, self.cfg["ollama_endpoint"])
                    self.brain.journal("Looked at the screen")
            except Exception as exc:
                answer = f"Couldn't look: {exc}"
            self.root.after(0, lambda: self._say(
                self.name, answer, mood="talk", preview=str(shot)))

        threading.Thread(target=work, daemon=True).start()

    def _brain_status(self) -> None:
        alive = ollama_alive(self.cfg["ollama_endpoint"])
        models = ollama_models(self.cfg["ollama_endpoint"]) if alive else []
        blender = find_blender() or "not installed yet"
        git = find_git() or "not installed yet"
        self._say(self.name,
                  f"Offline tools: on. Ollama: "
                  f"{'running, models: ' + (', '.join(models) or 'NONE — run: ollama pull ' + self.cfg['ollama_model']) if alive else 'not running'}. "
                  f"Blender: {blender}. Git: {git}. Voice: "
                  f"{'on' if self.cfg['voice'] else 'off'}.",
                  mood="happy" if models and blender != "not installed yet" else "think")

    def _toggle_voice(self) -> None:
        self.cfg["voice"] = not self.cfg["voice"]
        save_config(self.cfg)
        if not self.cfg["voice"]:
            stop_speech()
        self._say(self.name, f"Voice {'on' if self.cfg['voice'] else 'off'}.",
                  mood="happy", speak_it=False)
        if self.cfg["voice"]:
            prewarm_voice()
            speak("Voice on.", female=(self.name == "Nova"),
                  mood="happy")

    def _autostart(self) -> None:
        if sys.platform != "win32":
            self._say(self.name, "Autostart is Windows-only in v1.", mood="think")
            return
        startup = (Path(os.environ.get("APPDATA", Path.home()))
                   / "Microsoft/Windows/Start Menu/Programs/Startup")
        launcher = ROOT / "START_ZIGGY.pyw"
        bat = startup / "ZiggyPC.bat"
        try:
            startup.mkdir(parents=True, exist_ok=True)
            bat.write_text(f'@echo off\r\nstart "" "{sys.executable}" '
                           f'"{launcher}"\r\n', encoding="utf-8")
            self._say(self.name, "Done — I'll wake up when Windows starts. "
                               f"(Remove {bat.name} from your Startup folder "
                               "to undo.)", mood="happy")
        except Exception as exc:
            self._say(self.name, f"Autostart failed: {exc}", mood="think")

    # -- chat ---------------------------------------------------------------
    def _bubble_key(self, event):
        # read-only chat, but copy/select-all still work
        if event.state & 0x4 and event.keysym.lower() in ("c", "a", "x"):
            if event.keysym.lower() == "a":
                self.bubble.tag_add("sel", "1.0", "end")
                return "break"
            return None  # let Ctrl+C copy the selection
        if event.keysym in ("Left", "Right", "Up", "Down", "Prior",
                             "Next", "Home", "End"):
            return None
        return "break"

    def _add_context_menu(self, widget, editable: bool) -> None:
        menu = tk.Menu(widget, tearoff=0)

        def copy():
            try:
                text = widget.get("sel.first", "sel.last") \
                    if isinstance(widget, tk.Text) else \
                    widget.selection_get()
            except tk.TclError:
                return
            self.root.clipboard_clear()
            self.root.clipboard_append(text)

        def paste():
            try:
                text = self.root.clipboard_get()
            except tk.TclError:
                return
            if isinstance(widget, tk.Text):
                widget.insert("insert", text)
            else:
                widget.insert("insert", text)

        def select_all():
            if isinstance(widget, tk.Text):
                widget.tag_add("sel", "1.0", "end")
            else:
                widget.select_range(0, "end")

        menu.add_command(label="Copy", command=copy)
        if editable:
            menu.add_command(label="Paste", command=paste)
            menu.add_command(
                label="Cut",
                command=lambda: (copy(),
                                 widget.delete("sel.first", "sel.last")))
        menu.add_command(label="Select all", command=select_all)
        widget.bind("<Button-3>",
                    lambda e: menu.tk_popup(e.x_root, e.y_root))

    def _say(self, who: str, text: str, mood: str = "idle",
             preview: str | None = None,
             speak_it: bool = True,
             brain: str | None = None) -> None:
        self.bubble.configure(state="normal")
        self.bubble.insert("end", f"{who}: {text}\n")
        if preview:
            try:
                img = tk.PhotoImage(file=preview)
                img = img.subsample(2, 2)
                self._previews.append(img)
                self.bubble.image_create("end", image=img)
                self.bubble.insert("end", "\n")
            except Exception:
                pass
        self.bubble.insert("end", "\n")
        self.bubble.see("end")
        self.mood = mood
        self.mood_until = time.time() + 4.0
        if speak_it and who == self.name and self.cfg.get("voice"):
            speak(text, female=(self.name == "Nova"), mood=mood,
                  brain=brain)

    def _attach(self) -> None:
        from tkinter import filedialog
        path = filedialog.askopenfilename(
            title="Send Nova a file or photo")
        if not path:
            return
        self._say("Cat", f"[sent {Path(path).name}]")
        self._say(self.name, "Reading it…", mood="think")

        def work() -> None:
            try:
                reply = self.brain.attach(path)
            except Exception as exc:
                STATUS.flash_error(f"reading file: {exc}")
                self.root.after(0, lambda: self._say(
                    self.name, f"Couldn't read that: {exc}",
                    mood="think"))
                return
            self.root.after(0, lambda: self._deliver(reply))

        threading.Thread(target=work, daemon=True).start()

    def _listen(self) -> None:
        """Push-to-talk: Windows speech recognition, one utterance."""
        if sys.platform != "win32":
            self._say(self.name, "Mic is Windows-only in v2.", mood="think")
            return
        self._say(self.name, "Listening… speak now.", mood="think")
        script = (
            "Add-Type -AssemblyName System.Speech; "
            "$r = New-Object System.Speech.Recognition.SpeechRecognitionEngine; "
            "$r.LoadGrammar((New-Object System.Speech.Recognition.DictationGrammar)); "
            "$r.SetInputToDefaultAudioDevice(); "
            "$r.BabbleTimeout = [TimeSpan]::FromSeconds(2); "
            "$r.InitialSilenceTimeout = [TimeSpan]::FromSeconds(6); "
            "try { $res = $r.Recognize([TimeSpan]::FromSeconds(15)); "
            "if ($res) { Write-Output $res.Text } } "
            "catch { Write-Output ('ERR:' + $_.Exception.Message) }")

        def work() -> None:
            try:
                with STATUS.task("listening", "speak now"):
                    proc = subprocess.run(
                        ["powershell", "-NoProfile", "-Command", script],
                        capture_output=True, text=True, timeout=25,
                        creationflags=getattr(
                            subprocess, "CREATE_NO_WINDOW", 0))
                heard = (proc.stdout or "").strip().splitlines()
                heard = heard[-1].strip() if heard else ""
            except Exception as exc:
                heard = f"ERR:{exc}"
            self.root.after(0, lambda: self._heard(heard))

        threading.Thread(target=work, daemon=True).start()

    def _heard(self, heard: str) -> None:
        if not heard or heard.startswith("ERR:"):
            self._say(self.name,
                      "I didn't catch that. Check Windows Settings > "
                      "Privacy > Microphone is on for desktop apps, "
                      "then tap Mic and speak right away."
                      + (f" ({heard[4:]})" if heard.startswith("ERR:")
                         else ""),
                      mood="think")
            return
        if not self.cfg.get("voice"):
            self.cfg["voice"] = True
            save_config(self.cfg)
        self._send(heard)

    def _send(self, preset: str | None = None) -> None:
        text = preset or self.entry.get().strip()
        if not text:
            return
        self.entry.delete(0, "end")
        self._last_chat = time.time()
        self._say("Cat", text)
        self.mood = "think"
        self.mood_until = time.time() + 30
        # Barge-in + prewarm overlap: stop old speech now, warm
        # the voice while the brain thinks, stream clauses to
        # speech as the LLM produces them.
        gen = begin_speech()
        sent_at = time.time()
        self._send_seq = getattr(self, "_send_seq", 0) + 1
        seq = self._send_seq
        voice_on = bool(self.cfg.get("voice"))
        self.brain.spoken_mode = voice_on
        # Before the brain thread loads Gemma: free any GPU voice
        # engine resident from the Qwen session, even if voice was
        # toggled off since (prewarm alone would miss that case).
        _evict_gpu_voices_for_gemma()
        if voice_on:
            prewarm_voice()
        streamed = {"any": False}

        def sink(clause: str) -> None:
            if voice_on and _speech_clean(clause):
                streamed["any"] = True
                speak(clause, female=(self.name == "Nova"),
                      mood="talk", gen=gen, sent_at=sent_at,
                      brain=getattr(self.brain.llm,
                                    "active_brain", None))

        def work() -> None:
            try:
                reply = self.brain.handle(
                    text, on_chunk=sink if voice_on else None,
                    cancelled=lambda: seq != getattr(
                        self, "_send_seq", seq))
            except Exception as exc:
                STATUS.flash_error(f"reply failed: {exc}")
                self.root.after(0, lambda: self._say(
                    self.name, f"That blew up on my side: {exc}",
                    mood="think"))
                return
            if seq != getattr(self, "_send_seq", seq):
                return  # Cat already sent the next message
            self.root.after(
                0, lambda: self._deliver(
                    reply, streamed=streamed["any"], gen=gen))

        threading.Thread(target=work, daemon=True).start()

    def _deliver(self, reply: Reply, streamed: bool = False,
                 gen: int | None = None) -> None:
        # Streamed clauses already spoke during generation; the
        # bubble still gets the full text, voice doesn't repeat it.
        self._say(self.name, reply.text, mood=reply.mood,
                  preview=reply.preview, speak_it=not streamed,
                  brain=getattr(self.brain.llm,
                                "active_brain", None))
        if not reply.action:
            return
        action = reply.action
        kind = action["kind"]
        if kind == "timer":
            def fire() -> None:
                self.brain.complete_job(action.get("job_id", ""))
                self.root.bell()
                self._say(self.name, f"⏰ {action['text']}", mood="happy")
                if self.cfg.get("voice"):
                    speak(action["text"], female=(self.name == "Nova"),
                          mood="happy")
            timer = threading.Timer(
                action["seconds"],
                lambda: self.root.after(0, fire))
            timer.daemon = True
            timer.start()
            return
        if kind == "clipboard_write":
            self.root.clipboard_clear()
            self.root.clipboard_append(action["text"])
            return
        if kind == "clipboard_read":
            try:
                text = self.root.clipboard_get()
            except Exception:
                text = ""
            self._say(self.name,
                      f"Clipboard: {text[:300]}" if text
                      else "Clipboard is empty (or holds a picture).",
                      mood="idle")
            return
        confirmed = True
        if reply.confirm:
            with STATUS.task("waiting", action.get("label", "")):
                confirmed = messagebox.askyesno(
                    "Ziggy PC", f"{action['label']} — go?")
        if reply.confirm and not confirmed:
            # Self-improvement loop: a declined stage is journaled
            # and the stage stays exactly where it was (v5.2.0).
            if kind in ("upgrade_clone", "upgrade_install",
                        "upgrade_skip_setup", "upgrade_keep",
                        "upgrade_rollback"):
                self.brain.note_upgrade_declined(kind)
                self._say(self.name,
                          "Okay — that upgrade stage stays put. "
                          "“upgrade status” shows where we are.",
                          mood="idle")
            else:
                self._say(self.name, "Okay, staying put.",
                          mood="idle")
            return
        if kind in ("blender_build", "git_clone", "git_clone_batch",
                    "git_commit",
                    "blender_freeform", "self_update", "tool_install",
                    "render_anim", "create_repo", "github_login", "upgrade_brain", "hunyuan", "install_voice",
                    "install_expressive_voice", "install_qwen_voice",
                    "install_gemma_brain",
                    "install_memvid", "desktop_install",
                    "upgrade_clone", "upgrade_install",
                    "upgrade_skip_setup", "upgrade_keep",
                    "upgrade_rollback",
                    "desktop_step", "desktop_plan"):
            self._say(self.name, "Working on it…", mood="think")
            self.mood, self.mood_until = "think", time.time() + 900

            def work() -> None:
                if kind in ("install_expressive_voice",
                            "install_qwen_voice"):
                    # Warm-up loads the model in a fresh process;
                    # resident engines must free their VRAM first.
                    for client in _GPU_VOICE_CLIENTS.values():
                        client.stop()
                result = execute_action(
                    action, self.brain.memory,
                    embedder=self.brain.embedder,
                    upgrade_loop=self.brain.upgrade_loop(),
                    brain=self.brain)
                if kind in ("upgrade_clone", "upgrade_install",
                        "upgrade_skip_setup", "upgrade_keep",
                        "upgrade_rollback"):
                    # Rollback may have restored config/state
                    # files; reload in-memory copies so they
                    # can't overwrite the restore.
                    self.brain.refresh_state()
                if result is not None and result.mood == "happy":
                    if kind == "install_qwen_voice":
                        _reset_voice_client("qwen")
                    elif kind == "install_expressive_voice":
                        _reset_voice_client("chatterbox")
                    elif kind == "install_memvid":
                        self.brain.reset_memvid()
                self.brain.appraise_result(
                    kind, result,
                    label=action.get("label", kind))
                self.brain.journal(f"Ran: {action.get('label', kind)}")
                if result is not None:
                    self.root.after(0, lambda: self._deliver(result))

            threading.Thread(target=work, daemon=True).start()
            return
        target = action["target"]
        try:
            if kind == "open_chrome":
                chrome = None
                for cand in (
                        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
                        str(Path.home() / "AppData/Local/Google/Chrome"
                            "/Application/chrome.exe")):
                    if Path(cand).exists():
                        chrome = cand
                        break
                if chrome:
                    subprocess.Popen([chrome, target])
                else:
                    webbrowser.open(target)
            elif kind == "open_url":
                webbrowser.open(target)
            elif kind in ("open_path", "open_app"):
                if sys.platform == "win32":
                    os.startfile(target)  # noqa: S606 - user-confirmed
                else:
                    subprocess.Popen(["xdg-open", target])
        except Exception as exc:
            self._say(self.name, f"Couldn't open that: {exc}", mood="think")

    # -- animation / dragging ------------------------------------------------
    def _animate(self) -> None:
        """Animated presence (v5.3.0): irregular blinks, slow
        breathing, mood faces from her drives; talk/idle frame
        packs per skin; reduced-motion opt-out; pauses minimized."""
        now = time.time()
        try:
            minimized = self.root.state() == "iconic"
        except Exception:
            minimized = False
        if minimized:
            self.root.after(500, self._animate)
            return
        animated = animation_enabled(self.cfg)
        reply_mood = self.mood if now < self.mood_until else "idle"
        mind = getattr(self.brain, "mind", None)
        hour = time.localtime(now).tm_hour
        state = face_for(
            reply_mood,
            valence=getattr(mind, "valence", 0.0),
            arousal=getattr(mind, "arousal", 0.3),
            energy=(mind.drives.get("energy", 0.6)
                    if mind is not None else 0.6),
            quiet_hours=hour >= 23 or hour < 8,
            idle_seconds=now - getattr(self, "_last_chat", now))
        if animated and state in ("idle", "happy") \
                and self._blinks.update(now):
            state = "blink"
        if animated and self.cfg.get("skin") in ("nova", "alien") \
                and state in self.anim:
            frames = self.anim[state]
            fps = 12 if state == "talk" else 8
            img = frames[frame_index(now, len(frames), fps)]
            self.canvas.itemconfigure(self.sprite, image=img)
        elif state in self.images:
            self.canvas.itemconfigure(self.sprite,
                                      image=self.images[state])
        elif "idle" in self.images:
            self.canvas.itemconfigure(self.sprite,
                                      image=self.images["idle"])
        bob = breathing_offset(
            now, getattr(mind, "arousal", 0.3)) if animated else 0.0
        self.canvas.coords(self.sprite, 180, 175 + bob)
        self._update_status(now)
        self.root.after(90 if animated else 500, self._animate)

    def _update_status(self, now: float) -> None:
        """Pill + avatar ring + window title from the tracker.
        Spinner frame advances with time; waiting pulses."""
        snap = STATUS.snapshot(now)
        text, color = STATUS.pill_text(
            now, frame=int(now * 4))
        if text != self._status_shown:
            self._status_shown = text
            self._status_label.configure(text=text, fg=color)
        active = snap["state"] != "idle"
        pulse = active and int(now * 2) % 2 == 0
        self.canvas.itemconfigure(
            self._ring, outline=color,
            width=6 if pulse else 4 if active else 3)
        title = f"{self.name} PC {snap['title']}"
        if title != self._title_shown:
            self._title_shown = title
            self.root.title(title)

    def _drag_start(self, event) -> None:
        self._drag = (event.x_root - self.root.winfo_x(),
                      event.y_root - self.root.winfo_y())

    def _drag_move(self, event) -> None:
        self.root.geometry(f"+{event.x_root - self._drag[0]}"
                           f"+{event.y_root - self._drag[1]}")

    def run(self) -> None:
        self.root.mainloop()


def main() -> None:
    ZiggyWindow().run()


if __name__ == "__main__":
    main()
