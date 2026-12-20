# Qwen3-TTS expressive voice (v4.11.0)

Second expressive engine next to Chatterbox-Turbo (see
`docs/voice-research.md`). Qwen3-TTS 1.7B-Base clones Nova's Kokoro
`af_nova` voice from a longer, more varied reference clip. It is
**opt-in only**: `voice engine auto` stays Chatterbox-first and never
loads Qwen until Cat picks `voice engine qwen` and gives a verdict on
identity, quality and latency.

## Research summary

| Fact | Value |
|---|---|
| Model | `Qwen/Qwen3-TTS-12Hz-1.7B-Base`, Apache-2.0 (code + weights) |
| Clone source | Existing Kokoro `af_nova` identity; new ~25–30 s varied reference (`QWEN_REF_TEXT`, 73 words) with exact transcript, falling back to the shorter Chatterbox `nova_ref.wav` + `NOVA_REF_TEXT` if the long clip can't be recorded |
| Model download | 4.54 GB into `Documents\ZiggyPC\tools\qwen-tts\hf` (`HF_HOME`) |
| Total install | Roughly 5–7.5 GB one time (model + torch 2.6 cu126 + packages; less when uv's cache already holds torch from Chatterbox) |
| VRAM | ~5.6 GB on the RTX 2080 SUPER (8 GB) — mutually exclusive with Chatterbox and tight next to Ollama |
| Package | Official `qwen-tts==0.1.1`, own venv `tools\qwen-tts\venv`, Python 3.11 via uv; pins `transformers==4.57.3`, `accelerate==1.12.0`, `soundfile`. The package also drags in gradio/sox baggage we never use; the isolated venv contains it |
| Streaming | No true streaming in the official package; research RTF ~1.35, i.e. synthesis can be **slower than real time** on this card |
| Expression | Base has no emotion tags and no instruction control. `[laugh]`/`[sigh]`-style tags and `*sigh*` cues are stripped before synthesis (app and server both); punctuation and wording carry prosody |
| Attention/dtype | `attn_implementation="sdpa"` (FlashAttention-2 needs Ampere+; 2080 SUPER is Turing sm_75), fp16 on CUDA (no native bf16 on Turing; bf16 unverified for this checkpoint here), float32 on CPU |

## Commands

- `install qwen voice` — confirm first; the confirm states the
  download size, VRAM exclusivity and slower-than-realtime honesty.
  Installs the venv + pinned packages, records the long `af_nova`
  reference (or reuses the Chatterbox one), then warm-up loads the
  model once to download weights and prove it runs. Re-running
  repairs: non-importing venv → pinned packages reinstalled;
  missing/short reference → re-recorded; warm-up re-proves the load.
  Installing does **not** switch the selected engine.
  (Bare `install qwen` is still the Ollama brain upgrade.)
- `voice engine qwen` — pick Qwen. Fallback chain:
  **qwen → chatterbox → kokoro → piper → SAPI**, remainder-only
  (a sentence is never repeated by the fallback engine).
- `voice engine auto` — back to Chatterbox-first; Qwen not loaded.
- `voice status` — selected engine, installed state for both GPU
  engines, last Qwen error (`qwen_voice.log`) and Qwen log tail
  (`qwen_server.log`), alongside the Chatterbox equivalents.

## How it's wired

- `ziggy_pc/qwen_server.py`: resident process mirroring
  `chatterbox_server.py` — protocol-isolated stdout (library chatter
  goes to stderr/`qwen_server.log`), one `{"ready": ...}` line,
  clone prompt built **once** via
  `create_voice_clone_prompt(ref_audio, ref_text,
  x_vector_only_mode=False)`, per-sentence
  `generate_voice_clone(text, language="English",
  voice_clone_prompt=..., max_new_tokens=<bounded>)`, wav written
  with soundfile. CUDA OOM is caught per sentence, reported, and the
  app kills the process so VRAM returns to the fallback/Ollama.
- `ziggy_pc/app.py`: `_ResidentVoiceClient` generalizes the old
  Chatterbox client (same retry-once-then-rest behavior; OOM rests
  immediately instead of reloading into a full card). Starting one
  GPU engine stops the other, both ways; an uninstalled engine never
  evicts the running one. Qwen sentences use a short first chunk
  (~60 chars vs 140) so first words are cheap, then synthesize-ahead
  pipelining covers later sentences as far as RTF allows.
- `ziggy_pc/agent.py`: `install_qwen_voice`, `qwen_paths`,
  `_make_qwen_ref`, shared `_install_gpu_venv` /
  `_warm_up_voice_server` helpers (Chatterbox install uses them too,
  behavior unchanged).

## Honest limits / Cat verdict checklist

- Not ear-verified: clone identity vs Chatterbox, prosody, and real
  latency/pauses on the 2080 SUPER need Cat's ears. That verdict
  decides whether auto ever becomes Qwen-first.
- Slower-than-realtime is possible: long replies may pause between
  sentences despite the short first chunk and synthesize-ahead.
- GPU contention: Qwen (~5.6 GB) + Ollama qwen3 can exceed 8 GB.
  On OOM the line falls back (Chatterbox reloads, else Kokoro) and
  Qwen rests for the session; `voice status` shows why. Restarting
  Nova re-arms it.
- No laugh/sigh tags on Base — if Cat misses performed laughter,
  that's Chatterbox's edge; Qwen's bet is overall prosody/identity.
- First line after picking Qwen (or after Chatterbox ran) waits for
  the 1.7B model load; the resident process makes later lines cheap
  to start, VRAM permitting.
