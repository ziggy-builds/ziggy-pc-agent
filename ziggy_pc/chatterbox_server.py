"""Persistent Chatterbox-Turbo voice server (runs in the voice venv).

Loading a 350M model per sentence would take longer than speaking it, so
this process loads once and stays resident: JSON lines in on stdin,
JSON lines out on stdout.

  in : {"text": "...", "out": "C:/.../line.wav", "temperature": 0.85}
  out: {"ok": true, "out": "...", "seconds": 1.23}
       {"ok": false, "error": "..."}

First line out is {"ready": true, "device": "cuda"|"cpu"} once the model
and Nova's reference voice are loaded, or {"ready": false, "error": ...}.

Usage: python chatterbox_server.py <nova_ref.wav>
The reference clip is Kokoro af_nova speaking, so Chatterbox clones the
voice Cat already picked and adds the expression Kokoro can't do.
"""
import json
import os
import sys
import time
import traceback


# Protocol channel: keep the real stdout for JSON lines only. Torch/HF
# print progress bars and warnings to stdout/stderr; if those interleave
# with protocol lines the client can't parse the ready message (that was
# the v4.9.0 "installed but didn't load: no response" bug). Everything
# else the libraries print goes to stderr, which the client logs.
_PROTOCOL = sys.stdout
sys.stdout = sys.stderr


def emit(obj) -> None:
    _PROTOCOL.write(json.dumps(obj) + "\n")
    _PROTOCOL.flush()


def main() -> int:
    ref = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        import torch
        import torchaudio as ta
        import perth
        from chatterbox.tts_turbo import ChatterboxTurboTTS

        # Perth (Resemble's watermarker) swallows its own ImportError and
        # sets PerthImplicitWatermarker = None; Turbo then calls that None
        # in __init__ -> "TypeError: 'NoneType' object is not callable"
        # (upstream resemble-ai/chatterbox#198). Root cause: perth_net
        # imports pkg_resources, which setuptools>=81 dropped. The install
        # pins setuptools<81; check here so any recurrence names itself
        # instead of surfacing as a bare TypeError.
        if getattr(perth, "PerthImplicitWatermarker", None) is None:
            try:
                import pkg_resources  # noqa: F401
                why = "perth watermarker import failed for another reason"
            except Exception as pkg_exc:
                why = f"pkg_resources missing ({pkg_exc})"
            raise RuntimeError(
                "perth watermarker is None: " + why +
                " — run 'install expressive voice' to repair "
                "(pins setuptools<81)")

        device = "cuda" if torch.cuda.is_available() else "cpu"
        model = ChatterboxTurboTTS.from_pretrained(device=device)
        if ref and os.path.exists(ref):
            # Prepare Nova's voice once; generate() then reuses it.
            model.prepare_conditionals(ref)
        emit({"ready": True, "device": device})
    except Exception as exc:  # install/driver problem: app falls back
        traceback.print_exc()  # stderr -> voice_server.log, full trace
        tail = " | ".join(
            traceback.format_exc().strip().splitlines()[-3:])
        emit({"ready": False,
              "error": f"{type(exc).__name__}: {exc} [{tail}]"[:900]})
        return 1

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except Exception:
            continue
        if req.get("quit"):
            break
        started = time.time()
        try:
            wav = model.generate(
                req["text"][:400],
                temperature=float(req.get("temperature", 0.8)))
            ta.save(req["out"], wav, model.sr)
            emit({"ok": True, "out": req["out"],
                  "seconds": round(time.time() - started, 2)})
        except Exception as exc:
            # e.g. CUDA OOM while Ollama holds the GPU: report, stay alive
            # if we can; the app speaks this line with Kokoro instead.
            try:
                import torch
                if torch.cuda.is_available():
                    torch.cuda.empty_cache()
            except Exception:
                pass
            traceback.print_exc()
            emit({"ok": False,
                  "error": f"{type(exc).__name__}: {exc}"[:500]})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
