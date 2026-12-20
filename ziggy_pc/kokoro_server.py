"""Persistent Kokoro-82M voice server (runs in the Kokoro venv).

Kokoro used to spawn a fresh Python process and reload the ONNX
model for *every sentence* — seconds of dead air before each chunk.
This process loads once and stays resident: JSON lines in on stdin,
JSON lines out on stdout, same protocol as the GPU voice servers.

  in : {"text": "...", "out": "C:/.../line.wav"}
  out: {"ok": true, "out": "...", "seconds": 0.42}
       {"ok": false, "error": "..."}

First line out is {"ready": true, "device": "cpu"} once loaded.

Usage: python kokoro_server.py <model.onnx> <voices.bin>
"""
import json
import sys
import time
import traceback

_PROTOCOL = sys.stdout
sys.stdout = sys.stderr


def emit(obj) -> None:
    _PROTOCOL.write(json.dumps(obj) + "\n")
    _PROTOCOL.flush()


def main() -> int:
    model_path, voices_path = sys.argv[1], sys.argv[2]
    try:
        import soundfile as sf
        from kokoro_onnx import Kokoro
        kokoro = Kokoro(model_path, voices_path)
        emit({"ready": True, "device": "cpu"})
    except Exception as exc:
        traceback.print_exc()
        emit({"ready": False,
              "error": f"{type(exc).__name__}: {exc}"[:500]})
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
            samples, rate = kokoro.create(
                req["text"][:400], voice="af_nova", speed=1.0,
                lang="en-us")
            sf.write(req["out"], samples, rate)
            emit({"ok": True, "out": req["out"],
                  "seconds": round(time.time() - started, 2)})
        except Exception as exc:
            traceback.print_exc()
            emit({"ok": False,
                  "error": f"{type(exc).__name__}: {exc}"[:500]})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
