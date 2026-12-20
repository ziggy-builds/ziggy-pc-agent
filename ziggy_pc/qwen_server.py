"""Persistent Qwen3-TTS voice server (runs in the qwen-tts venv).

Mirrors chatterbox_server.py: the 1.7B model loads once and stays
resident, JSON lines in on stdin, JSON lines out on stdout.

  in : {"text": "...", "out": "C:/.../line.wav"}
  out: {"ok": true, "out": "...", "seconds": 1.23}
       {"ok": false, "error": "..."}

First line out is {"ready": true, "device": "cuda"|"cpu", ...} once the
model and Nova's clone prompt are loaded, or {"ready": false, ...}.

Usage: python qwen_server.py <nova_ref_long.wav> <nova_ref_long.txt>
The reference clip is Kokoro af_nova speaking the exact transcript in
the .txt file, so Qwen clones the voice Cat already picked. The Base
model has no emotion-tag or instruction control, so paralinguistic
tags ([laugh], [sigh], ...) are stripped here as well as in the app —
punctuation and wording carry the expression instead.

Hardware notes (RTX 2080 SUPER, Turing sm_75): FlashAttention-2 needs
Ampere+, so attn_implementation="sdpa". fp16 on CUDA (Turing has no
native bf16; bf16 would be emulated/slow), float32 on CPU. The
official qwen-tts package has no true streaming generation, and on
this card synthesis can run slower than real time — the app keeps the
first chunk short and falls back if a line fails.
"""
import json
import os
import re
import sys
import time
import traceback

MODEL_ID = "Qwen/Qwen3-TTS-12Hz-1.7B-Base"

_TAG_RE = re.compile(
    r"\[(?:laugh|chuckle|sigh|cough|gasp|sniff|groan|yawn)\]\s?", re.I)

# Protocol channel: keep the real stdout for JSON lines only, exactly
# like chatterbox_server.py. Torch/transformers/HF print progress bars
# and warnings to stdout/stderr; if those interleave with protocol
# lines the client can't parse the ready message. Everything else the
# libraries print goes to stderr, which the client logs.
_PROTOCOL = sys.stdout
sys.stdout = sys.stderr


def emit(obj) -> None:
    _PROTOCOL.write(json.dumps(obj) + "\n")
    _PROTOCOL.flush()


def strip_tags(text: str) -> str:
    """Base has no paralinguistic tags; never read them aloud."""
    return re.sub(r"\s+", " ", _TAG_RE.sub("", text or "")).strip()


def _load_model(torch):
    from qwen_tts import Qwen3TTSModel

    cuda = torch.cuda.is_available()
    kwargs = {
        "device_map": "cuda:0" if cuda else "cpu",
        # fp16 is native on Turing; bf16 is not (emulated, slow) and
        # is unverified for this checkpoint on sm_75. CPU wants fp32.
        "dtype": torch.float16 if cuda else torch.float32,
        # FlashAttention-2 requires Ampere+; sdpa is the Turing path.
        "attn_implementation": "sdpa",
    }
    try:
        return Qwen3TTSModel.from_pretrained(MODEL_ID, **kwargs), cuda
    except (TypeError, ValueError) as exc:
        if "attn" not in str(exc).lower() and "sdpa" not in str(exc).lower():
            raise
        # Older/newer qwen-tts that rejects the attn kwarg: retry with
        # the library default rather than failing the whole engine.
        kwargs.pop("attn_implementation")
        return Qwen3TTSModel.from_pretrained(MODEL_ID, **kwargs), cuda


def main() -> int:
    ref = sys.argv[1] if len(sys.argv) > 1 else ""
    ref_text_path = sys.argv[2] if len(sys.argv) > 2 else ""
    try:
        if not ref or not os.path.exists(ref):
            raise RuntimeError(
                "Qwen reference clip missing — run 'install qwen voice' "
                "to record Nova's af_nova reference")
        ref_text = ""
        if ref_text_path and os.path.exists(ref_text_path):
            with open(ref_text_path, encoding="utf-8") as fh:
                ref_text = fh.read().strip()
        if not ref_text:
            raise RuntimeError(
                "Qwen reference transcript missing/empty — run "
                "'install qwen voice' to repair (clone quality needs "
                "the exact words the reference clip speaks)")

        import soundfile as sf
        import torch

        model, cuda = _load_model(torch)
        # Build Nova's clone prompt once; every sentence reuses it
        # instead of re-extracting reference features per line.
        # x_vector_only_mode=False = full in-context clone (needs the
        # transcript), better identity than speaker-embedding only.
        prompt = model.create_voice_clone_prompt(
            ref_audio=ref, ref_text=ref_text, x_vector_only_mode=False)
        emit({"ready": True, "device": "cuda" if cuda else "cpu",
              "model": MODEL_ID,
              "dtype": "float16" if cuda else "float32"})
    except Exception as exc:  # install/driver/OOM: app falls back
        traceback.print_exc()  # stderr -> qwen_server.log, full trace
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
            text = strip_tags(str(req.get("text", "")))[:400]
            if not text:
                raise RuntimeError("empty text after stripping tags")
            # Bound generation so a missed EOS can't run away until
            # the client timeout: ~12.5 codec tokens/sec of speech,
            # normal speech is ~15 chars/sec, so this is several
            # times the tokens the line should ever need.
            max_new_tokens = min(1024, max(192, len(text) * 2 + 64))
            wavs, sr = model.generate_voice_clone(
                text=text, language="English",
                voice_clone_prompt=prompt,
                max_new_tokens=max_new_tokens)
            if not wavs:
                raise RuntimeError("Qwen returned no audio")
            sf.write(req["out"], wavs[0], sr)
            emit({"ok": True, "out": req["out"],
                  "seconds": round(time.time() - started, 2)})
        except Exception as exc:
            # e.g. CUDA OOM while Ollama holds the GPU (~5.6 GB for
            # this model on an 8 GB card leaves little room): report,
            # free what cache we can, stay alive if possible; the app
            # speaks this line with Chatterbox/Kokoro instead and
            # kills this process, returning the VRAM.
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
