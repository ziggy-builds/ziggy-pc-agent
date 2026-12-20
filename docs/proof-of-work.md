# Proof of work + blueprint builds (v5.3.3)

Cat, 2026-12-20: sent an Alien Female character blueprint,
"follow these blueprints exactly". Nova essay-described it, then
invented a "station blueprint", fake render progress and a
bracket-narrated "[Blender preview window opens...]" — no build
ever ran. Then: "i dont think she acutally does anything".

## Fixes

- **Blueprint routing**: attached image + build/follow instruction
  routes to a real build task. Vision extracts a spec
  (SUBJECT/FEATURES/COLORS/MATERIALS/POSE), the subject is locked
  into the coder prompt ("do NOT build a station/room/scene"),
  script is syntax/safety-checked (one regeneration), written to
  `blender_scripts/blueprint_*.py`, and Cat confirms before
  Blender runs headless and renders `preview.png` + `scene.blend`
  into `blender_builds/`. The real preview shows in the chat.
- **Self-check**: after rendering, vision compares the preview
  against the spec and reports present/missing features bluntly;
  one fix iteration regenerates + re-renders if something is
  missing (original kept).
- **Honest progress/preview**: `show progress` reads
  `build_job.json` (stage, script/preview/blend existence, log
  tail) or says no job exists. `pull up preview` shows the
  newest real `preview.png` or says none exists yet.
- **Claim guard**: bracket stage-direction fake UI is stripped
  from every reply; past-tense claims ("I built/rendered/
  cloned/opened/installed…") need a matching recent activity-log
  entry or the sentence is rewritten as not-done; render-progress
  claims need a running job. Persona prompt says the same.
- **Vision brevity**: blueprint attach replies are a short spec
  summary, not an essay.

## Proof-of-work

- **Activity log** (`Documents\ZiggyPC\activity.jsonl`): every
  real action — confirmed execute_action kinds (builds, clones,
  installs, desktop steps, commits…), file reads/writes, memory
  writes, GitHub searches, proof checks — appends a timestamped
  entry with artifact path/result. `what did you actually do` /
  `activity` reads back the last 12 with paths.
- **`prove it` / `self test`**: live checks, each with a file:
  write+read a proof file, render a small Blender cube preview
  PNG, desktop-hands status (if installed), Kokoro voice synth
  timing to a real .wav (if installed), memory recall
  round-trip. Pass/fail/skip with reasons, proof folder opened,
  preview shown. Skips are honest (not installed), never faked.

## Honest capability audit

Really does (most confirm-first, all logged):
open apps/sites/folders; find + read files (text/code/photo/PDF/
zip); memory + journal + recall; GitHub search/clone/commit/
push/create repo/tool library; Blender template, free-form and
blueprint builds with rendered previews; web search/read;
timers + scheduled jobs; self-update from GitHub releases;
guarded self-improvement loop; proactive check-ins on real
changes; screen description (Look); desktop clicks/typing IF
desktop hands installed; expressive voice IF Chatterbox/Qwen
installed and loading (Kokoro af_nova is the proven voice).

Chat-only / limits, plainly:
- Free chat is a local qwen model — it can still say dumb things;
  the claim guard catches action lies, not opinions.
- Character builds are primitive blockouts with correct colours/
  features as shapes — NOT high-fidelity sculpting like the
  blueprint render. The self-check says so.
- Mic push-to-talk, desktop hands, Qwen voice and memvid are
  installed-by-command and not yet verdict-verified on Cat's PC.
- Nothing runs cloned code or installs without Cat's confirm.
