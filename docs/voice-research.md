# Making Nova sound more real — expressive TTS research (v4.9.0)

Cat's ask: search GitHub for something that helps Nova sound more real in
how she talks/reads; experimental builds OK. Hardware: Windows 10,
RTX 2080 SUPER 8 GB (Turing, sm_75), Ollama qwen3 also using the GPU.
Current voice: Kokoro-82M `af_nova` (Cat: "finally a voice that fits
you") with Piper/SAPI fallback. Identity must survive any upgrade.

## Candidates

| Engine | License | Size / VRAM | Expression | Windows fit | Verdict |
|---|---|---|---|---|---|
| **Chatterbox-Turbo** (Resemble AI) | **MIT** code+weights | 350M, ~4 GB weights, ~3–4 GB VRAM | Paralinguistic tags `[laugh] [chuckle] [sigh] [cough]…`, zero-shot clone from ~10 s | `pip install chatterbox-tts`, torch 2.6 cu126 supports sm_75 | **Picked** |
| Chatterbox original | MIT | 500M | `exaggeration`/`cfg_weight` dials, no tags | same | Turbo is faster + tags |
| Orpheus 3B (Canopy) | Apache-2.0 | 3B, Q4 GGUF ~6–7 GB VRAM | `<laugh> <sigh>` tags, streaming ~200 ms | Official path is vLLM (Linux-first); GGUF+llama.cpp+SNAC glue on Windows | Great tags, heavy + fiddly; fills the whole card next to Ollama |
| Dia 1.6B (Nari) | Apache-2.0 | ~4.4 GB VRAM fp16 | `(laughs) (sighs)` nonverbals, dialogue-first | GPU-only, short inputs sound unnatural per README | Dialogue model, weak for one-line replies |
| Sesame CSM-1B | Apache-2.0 | 1B, ~3.1 GB weights | Conversational prosody from audio context, no explicit tags | Transformers; needs reference context, voice drifts without it | Most "conversational", least controllable identity |
| CosyVoice 2/3 (Alibaba) | Apache-2.0 | 0.5B, ~4 GB VRAM | Instruction emotion + `[laughter] [breath]`, 150 ms streaming | Repo/submodule install, sox deps, English secondary | Strong runner-up; install friction on Windows |
| Fish Speech S1-mini | Code Apache-2.0, **weights CC-BY-NC-SA** | 0.5B, ~5 GB VRAM | `(laughing)` emotion markers, cloning | Heavier setup, gated weights | NC weights + setup weight |
| F5-TTS | Code MIT, **weights CC-BY-NC** | 336M, ~2–3 GB VRAM | Prosody from reference only, no emotion control | pip, easy | Clone quality high, expression low, NC |
| IndexTTS2 (Bilibili) | Apache-2.0 (commercial contact note) | ~6 GB VRAM | Emotion vector/text, timbre/emotion disentangled | CUDA repo install | Interesting; big + newer |
| XTTS v2 (Coqui) | MPL code, CPML weights (NC-ish) | ~2 GB VRAM | Cloning, mild prosody | pip, aging | Superseded |
| StyleTTS2 | MIT | ~2–3 GB | Style diffusion, no tags | Research code | Kokoro already descends from this |

## Why Chatterbox-Turbo

1. **Identity**: it clones from a reference clip — we generate that clip
   with Kokoro `af_nova` itself, so Nova keeps the exact voice Cat
   picked and gains laughs/sighs/prosody on top.
2. **License**: MIT weights, commercial-safe, no gating. (Upstream is
   archived/retired research as of 2026 — code and weights stay MIT;
   experimental is fine per Cat, and Kokoro remains the fallback.)
3. **Fit**: 350M, one-step decoder, built for low-latency voice agents;
   fits 8 GB alongside Ollama far better than Orpheus/CSM. Output
   carries Resemble's inaudible Perth watermark (disclosed, not removed).
4. **Install**: one pip package in its own venv, same pattern as Kokoro.

## How it's wired

- `install expressive voice` (confirm first): uv venv Python 3.11 →
  torch/torchaudio 2.6.0 cu126 → `chatterbox-tts==0.1.7`; records
  `nova_ref.wav` via Kokoro; warm-up run downloads ~4 GB model into
  `Documents\ZiggyPC\tools\chatterbox\hf` and proves it loads.
  Total download roughly 7 GB one time.
- `ziggy_pc/chatterbox_server.py`: resident process, model + reference
  prepared once, JSON-lines per sentence. First line after a restart
  waits for model load; after that synthesis is per-sentence.
- `ziggy_pc/voice_text.py`: reply → expressive text. Spelled-out
  laughter/`*sigh*` become tags; mood adds at most one sparing tag
  (happy→chuckle sometimes, sleep→yawn, think→sigh rarely);
  temperature by mood. Deterministic per line.
- `app.speak`: sentence streaming (synthesize i+1 while i plays),
  fallback chain Chatterbox → Kokoro → Piper → SAPI, remainder-only
  fallback (never repeats a sentence), one speech pipeline at a time.
- `voice engine auto|chatterbox|kokoro|piper|sapi`, `voice status`.

## Honest limits

- Not ear-verified: synthesis quality/latency on the 2080 SUPER and
  whether the af_nova clone still sounds like Nova need Cat's ears.
- GPU contention: qwen3 via Ollama + Chatterbox can exceed 8 GB; on
  CUDA OOM the line falls back to Kokoro and the engine rests for the
  session (voice.log records why).
- Tags are a seasoning, not a script: over-tagging was deliberately
  avoided; tune in `voice_text.py` after listening.
