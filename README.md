# Nova PC — GalaxyWrites' AI host, living on your PC

Nova is a female alien now — teal skin, violet almond eyes, crescent pendant — built in Blender from Cat's `blender/alien_avatar.py` generator (`blender/build_alien_nova.py` renders her sprites, idle/talk loops, portrait/full-body, `assets/alien_nova.blend/.glb`). The Skin button cycles Alien Nova -> human Nova -> Ziggy the robot cat. Nova is an AI-generated persona.

A small robot-cat agent with a body built in **Blender**, source kept on
**GitHub**, running entirely on your Windows PC. No cloud, no account,
no pip installs — just Python 3 (already on the machine).

![Ziggy](assets/avatar_idle.png)

## Start it

1. Unzip anywhere (Desktop or Documents is fine).
2. Double-click **`START_ZIGGY.pyw`**.
3. Drag him by the picture. Double-click him for help. Type and hit Enter.

Click **Autostart** in his window and he'll wake up with Windows.
(Remove `ZiggyPC.bat` from your Startup folder to undo.)

## What he can do offline (v1)

| Say | He does |
|---|---|
| `help` | lists his tricks |
| `open chrome / steam / discord / notepad…` | opens the app (asks first) |
| `open github / youtube / payhip` | opens the site (asks first) |
| `open owner/repo` | opens that GitHub repo |
| `github search godot ai` | live GitHub repo search, top matches |
| `find files called hatchling` | searches Documents/Desktop/Downloads/Pictures |
| `remember that …` / `what do you remember` | local memory file in `Documents\ZiggyPC` |
| `make a blender dino` | writes a Blender Python script (dino/tree/rock/house/character) |
| `blender status` / `install blender` | finds Blender, or opens the official download |
| `install git` / `install ollama` | opens the official download — never installs behind your back |
| `system info`, `time`, `sleep` | the basics |

## Give him a real brain (optional, still 100% local)

1. Say `install ollama`, run the official installer.
2. In a terminal: `ollama pull llama3.2` (~2 GB, one time).
3. Restart Ziggy — he detects Ollama and open-ended chat switches on,
   thinking entirely on your PC.

Model/endpoint live in `Documents\ZiggyPC\config.json`
(`ollama_model`, `ollama_endpoint`). Bigger model = smarter + slower.

## His body (Blender)

- `assets/ziggy_avatar.blend` — open in Blender and remodel him.
- `assets/ziggy_avatar.glb` — drop him into Godot/Unity/web.
- `blender/build_avatar.py` — the script that built him; re-run it to
  re-render all six moods (idle/blink/talk/think/happy/sleep):
  `blender -b --python blender/build_avatar.py -- assets`

## Safety rules baked in

- Chat can never run shell commands. Opening apps/sites asks first.
- Installs are only ever *opened* for you to run yourself.
- Memory and config are plain JSON in `Documents\ZiggyPC` — read or
  delete them any time. `forget everything` clears memory in-chat.
- Voice (button) uses Windows' built-in speech, off by default.

## v2: all three upgrades

1. **Live Blender control** — “make a red blender dino”, “build a village
   in blender”: he runs Blender headless, shows a rendered preview in his
   window, saves `scene.blend` under `Documents\ZiggyPC\blender_builds`.
   Kinds: dino, tree, rock, house, character, forest, village + colours.
   “open builds” opens the folder, “open blender” launches Blender.
2. **Voice** — 🎙 Mic button: push-to-talk (Windows speech recognition),
   he answers out loud. Needs mic permission for desktop apps in
   Windows Settings > Privacy > Microphone.
3. **GitHub + PC tools** — “clone owner/repo”, “what changed”,
   “commit and push …” (always asks first), “remind me in 20 minutes
   to …”, “open project <name>”, “copy … to clipboard”,
   “what's on my clipboard”.

## v3: imagination, routing, memory, eyes, self-update

Pull the extra local models once (sizes approximate):
`ollama pull qwen2.5-coder` · `ollama pull moondream` ·
`ollama pull nomic-embed-text`

1. **Free-form Blender** — “build in blender: a swamp with dead trees
   and a stone arch”. The coder model writes the bpy script, a safety
   scan rejects anything reaching outside the scene (no os/sys/network/
   file access), you confirm, he builds + previews. Script quality
   scales with the model.
2. **Routed brain** — chat model talks, coder model writes code,
   chosen automatically from what's installed; missing models are
   named at startup with the exact pull command.
3. **Semantic memory + journal** — notes get embeddings
   (nomic-embed-text); “recall raptor” finds meaning, not just words.
   “journal” reads today's log in `Documents\ZiggyPC\journal`.
4. **Screen-aware** — 👁 Look screenshots your primary display and a
   local vision model (moondream) describes it. Nothing leaves the PC.
5. **Self-update** — “check for updates” reads the GitHub repo in
   config (`update_repo`), downloads the release zip, backs up the
   current version, installs, asks for a restart. Needs the repo
   published with a release zip attached.

## v4: Nova + GitHub tool library

- **Nova skin** (default): expression portraits generated from Cat's
  Nova reference (idle/blink/talk/think/happy/sleep), Nova persona
  prompt, female Windows voice when she speaks. Skin button toggles
  Nova/Ziggy; choice persists in config.
- **GitHub tools**: “github tools” lists the curated library
  (blender-mcp, github-mcp, piper voice, faster-whisper, godot-mcp,
  whisper-cpp). “install tool piper” clones it into
  `Documents\ZiggyPC\tools` after confirm and shows setup steps —
  cloned code is never auto-run. “github tool search <topic>”
  searches GitHub for more candidates.

## Roadmap picks

Wake word · screen-aware help (local vision model) · smarter
coder model routing · semantic memory · desktop-pet mode ·
game-dev mode wired to the Hatchling project.

## v4.9: expressive voice (Chatterbox-Turbo)

Nova can laugh and sigh now. Say **"install expressive voice"** and,
after your confirm, she downloads Chatterbox-Turbo (Resemble AI, MIT,
~7 GB one time with PyTorch + model) into her own venv, records a
reference clip in her Kokoro `af_nova` voice, and clones *that* — same
Nova, with paralinguistic tags (`[laugh]`, `[chuckle]`, `[sigh]`…) and
natural prosody driven by her mood. Speech is sentence-streamed
(synthesizing the next line while speaking the current one) with a
fallback chain Chatterbox → Kokoro → Piper → Windows SAPI, so she never
goes silent if the GPU is busy. `voice status` shows what's installed;
`voice engine auto|chatterbox|kokoro|piper` picks. Research and
runner-ups (Orpheus, Dia, CSM, CosyVoice, Fish, F5): `docs/voice-research.md`.

### v4.9.1: expressive voice load fix

v4.9.0 could report "installed but didn't load: no response" even when
Chatterbox loaded fine: download/warning chatter merged into the output
stream broke the ready-message parse, and hid the real error when it
did fail. Protocol lines are now isolated and scanned, load/synth have
timeouts with one fresh-process retry, engine stderr is logged to
`voice_server.log`, and `voice status` shows the last error + log tail
in plain words. Re-running "install expressive voice" also repairs a
half-finished install.

### v4.9.2: perth watermarker TypeError fix

"Chatterbox installed but didn't load: TypeError: 'NoneType' object is
not callable" is a known upstream bug (resemble-ai/chatterbox#198):
Perth, Resemble's watermarker, swallows its own ImportError and sets
`PerthImplicitWatermarker = None`, and Turbo then calls that None. The
hidden import failure is `pkg_resources`, which setuptools≥81 dropped.
The install now pins `setuptools<81` in the voice venv, the repair
probe checks the watermarker itself (imports alone pass while broken),
the server names perth/pkg_resources if it ever recurs, and full
tracebacks land in `voice_server.log` / `voice status`. Say "install
expressive voice" again to repair an existing install.

### v4.9.3: self-enhancement GitHub search actually searches

"Search through github to find anything that you think would make you
better" used to fall through to free chat, where the local model
invented a canned reply about imaginary projects — and sent it again
verbatim when Cat clarified "to enhance you". Now self-enhancement
intents route to a real GitHub search across Nova's own stack (memory,
Kokoro/Chatterbox voice, vision, Blender, desktop hands,
drives/personality), ranked by stars, recency and license, with what
each pick would give *her*. The shortlist is cached: "to enhance you"
summarises it instead of repeating, and "clone the second one" /
"open the first one" resolve by number through the usual
confirm-before-clone flow. An anti-repeat guard regenerates or
acknowledges any reply that would otherwise be sent twice verbatim.

### v4.9.4: number picks — "1, 5, 3, 2" just works

Cat answers ranked lists with numbers, and Nova replied "you're
speaking in code" to "1, 5, 3, 2". Number picks now resolve against
the cached self-upgrade shortlist in his order: "1, 5, 3, 2", "1 5 3",
"numbers 1 and 3", "clone 1,3", "all of them", or a bare "2". She
acknowledges each pick by name, asks once, then clones them
sequentially into her repos folder with a per-repo ✅/❌ report —
cloned code still never runs without Cat. Out-of-range numbers are
named and skipped; with no shortlist she explains and offers the
search. Numbers inside normal chat ("build 3 trees") are not picks.
The shortlist now persists to disk (`upgrade_picks.json`), so picks
still resolve after a restart or update. "Open repos" shows the
cloned folder.

### v4.10.0: desktop hands — real clicks and typing in your apps

Nova gets hands: [agent-desktop](https://github.com/vercel-labs/agent-desktop)
(vercel-labs, Apache-2.0), a Rust CLI that drives Windows apps
through UI Automation, headless by default. Say **"install desktop
hands"** — after your confirm she downloads the pinned v1.4.1
Windows build (~2.1 MB), verifies its SHA-256 against a pinned hash
and the project's published checksums before anything runs, and
unpacks `agent-desktop.exe` (~4.5 MB, unsigned — SmartScreen may
warn once) into `Documents\ZiggyPC\tools\agent-desktop`, then
smoke-tests it. Then: "what's open", "look at notepad" (its
controls, compact), "click Save in notepad", "type hello into
Search in chrome", "press ctrl+s in notepad", and multi-step plans
— "desktop task: click X in app; type Y into Z in app" — shown
whole, confirmed once, re-checked before every step, stopped on
the first error or by "stop desktop". agent-desktop has no
approval layer, so Nova supplies it: confirm-first on everything
mutating, a typed double-confirm for destructive-looking controls
(Delete/Send/Buy/Close…) and for headed mode (real cursor/focus,
only when you say "headed"), an allow-list of subcommands (no
batch/mcp/sandbox/clipboard/close), never `--force`, scrubbed
environment, and honest delivery reporting with a re-check after
each action. Missing/unhealthy/thin-tree cases fall back to the
👁 Look button and "open <app>". Full detail:
`docs/desktop-hands.md`.

### v4.11.0: Qwen3-TTS voice — second expressive engine, opt-in

Say **"install qwen voice"** and, after your confirm, Nova downloads
Qwen3-TTS 1.7B-Base (Apache-2.0, roughly 5–7.5 GB one time including
PyTorch; 4.54 GB model) into its own venv and clones her Kokoro
`af_nova` voice from a longer, more varied reference clip. Then
**"voice engine qwen"** tries it: fallback runs qwen → chatterbox →
kokoro → piper → SAPI, never repeating a sentence. Honest limits up
front: Qwen uses ~5.6 GB of GPU memory, so it and Chatterbox rest
each other (they can't both live on the 8 GB card next to Ollama),
the official package has no true streaming, and synthesis may run
slower than real time — replies can pause between sentences despite
a short first chunk. Base also has no `[laugh]`/`[sigh]` tags; those
are stripped and punctuation carries the expression. `voice engine
auto` stays Chatterbox-first and never loads Qwen until Cat's
verdict; `voice status` shows both engines' state and last errors.
Re-running "install qwen voice" repairs. Full detail:
`docs/qwen-voice.md`.

### v4.12.0: memvid long-term memory — hybrid recall, JSON stays truth

Say **"install memvid"** and, after your confirm, Nova adds a
memvid search index (`memory.mv2` in `Documents\ZiggyPC`) over her
notes and journal: "recall …" becomes hybrid — exact words (BM25)
plus meaning (vector) — instead of scanning `memory.json` alone.
**`memory.json` stays the source of truth**; the `.mv2` is a
derived index you can delete and rebuild ("rebuild memory index",
"memory status" shows engine/counts/size). Honest details up
front: memvid-sdk 2.0.160's core is Apache-2.0 but its Python
bindings ship closed as a compiled wheel (~7.5 MB on Windows, own
venv like the voices), its local embedder doesn't work on Windows
so embeddings stay local via Ollama `nomic-embed-text`, it runs
fully offline with no API key, and the free tier caps the index
file at 50 MB — Nova warns as it fills (year shards are the fix;
your JSON has no cap). If memvid is absent or ever hiccups, recall
falls back to the old JSON scan unchanged. Full detail:
`docs/memvid-memory.md`.

### v5.0.0: personality layer — all four integrations land

Desktop hands (v4.10), Qwen voice (v4.11), memvid memory (v4.12)
and now the personality layer: Nova's inner life is native and
persistent, borrowing *patterns* from hermes-desktop (MIT,
credited — it's an Electron shell with no personality engine, so
no code came with them). Memory finally reaches free chat,
relevance-scored inside hard budgets (notes ≤2200 chars, about
Cat ≤1375; "memory status" shows capacity). Her flavour lives in
an editable `SOUL.md` in `Documents\ZiggyPC` ("show your soul",
"reset soul" asks first) under core talk rules that stay in
code. A slow-growing bond (interactions + distinct days, never
decays, no guilt language) colours her greeting through
getting-to-know-you → familiar → close → bonded. Mood is
drives × valence/arousal appraised from praise, frustration and
build success/failure, with hysteresis so it doesn't flip on one
message. Opinions are settled and stored (`opinions.json`,
seeded with alien Nova and the rest of canon; "your opinions",
"change your mind about X to …" asks, then stores). Idle
thoughts generate from drive + bond + time of day + journal,
anti-repeat across restarts. Chat persists in `sessions.jsonl`
— restart resumes the conversation, and "recall …" searches
notes + journal + sessions ("forget everything" purges notes
and sessions). Scheduled jobs (`jobs.json`, quiet hours
23:00–08:00, local delivery, acting jobs ask first): "remind me
daily at 9am to …", "every 2 hours remind me to …", "jobs",
"cancel job 1" — and "remind me in 20 minutes" works as before,
now restart-proof. `drives.json` migrates v1→v2 preserving
state. Full detail: `docs/personality.md`.

### v5.1.0: proactive check-ins — she messages first, sparingly

Nova now notices real changes and speaks first, but only then:
Primal Frontier plays rising on its public Treehouse page, a
product/price/count change on the public GalaxyWrites Payhip
storefront, a build finishing while Cat's away (or a watched
output file settling — "watch file <path>"), or 48 hours without
a chat. Every check-in is measured against a persisted baseline
in `proactive.json`; the first look at each source sets the
baseline silently, and a page she can't parse means no message,
never an invented number. Anti-spam is structural: quiet hours
23:00–08:00, max 2 a day, at least 4 hours apart, per-source
cooldowns, simultaneous changes combined into one message, held
news expiring after 48h. Tone follows her drives/mood; facts stay
exact. "check-in status" shows baselines and anything waiting,
"check-ins off/on" is the switch (off stops polling entirely),
"check now" polls immediately on request. Network checks run
only on the app tick, at most every 30 minutes per source, public
pages only. Full detail: `docs/proactive-checkins.md`.

### v5.2.0: self-improvement loop — one upgrade, gated at every stage

Say **"propose an upgrade"** and Nova proposes ONE upgrade from her
self-enhancement shortlist (searching GitHub across her stack first
if she needs to; anything already kept/rejected/rolled back is
skipped, and a tool-library match lands in her tools folder). Then
nothing happens without Cat at each stage, and each stage takes two
explicit yeses — the typed command plus the confirm dialog:
**"approve upgrade"** clones it (cloned code never runs; she reads
the README and presents its setup steps), **"run setup"** (or
"run setup step N", or "skip setup" for clone-only) backs up her
config/state, runs her test gate, runs only allow-listed documented
steps — pip into a `.nova-venv` inside the clone, npm with
`--ignore-scripts`, venv creation, submodule fetch; make/cargo/
docker/curl/scripts/global installs are listed as manual steps she
will not run — then tests again. A failing post-install gate
auto-restores her config backup and offers rollback; **"keep
upgrade"** / **"rollback upgrade"** finishes it, rollback removing
only what the upgrade created (a pre-existing clone stays) and
restoring the backup. **"upgrade status"** / **"upgrade journal"**
show the stage and the persisted proposal log
(`upgrade_proposals.jsonl`). Number picks and the tool library are
unchanged. Honest limits: a venv is isolation, not an OS sandbox
(a confirmed pip install can run package build code), the default
gate is an import/state smoke test (`"upgrade_run_unit_tests": true`
in config also runs her unit suite), and the loop installs an
upgrade alongside her — wiring it into her brain stays a deliberate
code change. Full detail: `docs/self-improvement.md`.

### v5.3.0: animated alien presence — breathing, blinking, mood faces

Irregular blinks (2.5–6s, occasional double), slow breathing bob,
and expression faces driven by her drives/mood (sleepy in quiet
hours or drained, happy on positive valence, thoughtful when
aroused-negative), over the alien idle/talk frame packs; human
Nova/Ziggy skins keep their fallbacks, animation pauses minimized.
**"animation off/on"** / **"animation status"** is the
reduced-motion switch, persisted in config. Sprites stay 2D
expression art — timing, not lip-sync. Full detail:
`docs/animated-presence.md`.

### v5.3.1: voice latency — she starts talking with the text

Cat: "takes forever to hear her voice its way behind the text."
Root causes: the full LLM reply generated in silence before any
speech, a 140-char first chunk, Kokoro reloading its model in a
fresh subprocess per sentence, no engine prewarm, and utterances
queueing behind each other with no interrupt. Fixes: Ollama token
streaming into clause-sized speech (first clause ~48 chars, spoken
while the rest generates; brain kept resident with keep_alive),
resident Kokoro server (load once), prewarm at startup / Voice-on /
message-send (overlaps thinking), tiny first chunks per engine,
**"voice latency fast/balanced/expressive"** (default balanced:
Kokoro speaks the first clause instantly, Chatterbox the rest —
same af_nova voice; fast = Kokoro only; expressive = selected
engine throughout; slow measured Chatterbox auto-degrades),
barge-in (new message drops queued speech and purges playback),
spoken replies capped (~140 tokens / ~520 chars; bubble keeps full
text), and **"voice status"** now reports measured
time-to-first-audio, per-engine synth time and warm engines.

### v5.3.2: barge-in actually stops generation; honest TTFA

Audit of v5.3.1 before Cat's verdict: barge-in dropped queued
speech but the old LLM generation kept running in Ollama ahead of
the new message (and a cancelled-before-first-token stream fell
through to a fresh full generation); time-to-first-audio was
measured per clause from queue time, hiding the LLM wait and
letting later clauses overwrite it. Fixes: cancellation closes the
Ollama stream and skips the stale bubble, TTFA is once per reply
from Cat's send time, prewarm failure no longer disables prewarm,
and emoji-only clauses no longer count as spoken. Prepared
locally; publish only on Cat's word.

### v5.3.3: blueprint builds + proof of work — no more invented renders

Cat sent a character blueprint ("follow these blueprints
exactly"); Nova essay-described it, then invented a "station
blueprint", fake progress and a bracket-narrated preview window.
Fixed: attached image + build instruction extracts a vision spec
(subject locked — character, never station/scene), writes and
checks the Blender script, asks, renders a real preview, then
vision self-checks the render against the spec with one fix
iteration. "show progress" reports real job state/files or says
no job exists; "pull up preview" shows the newest real render or
says none exists. Bracket stage directions are stripped and
past-tense action claims need a matching activity-log entry.
Proof-of-work: every real action logs to activity.jsonl
("what did you actually do"), and "prove it" / "self test" runs
live checks (file, Blender cube render, desktop status, voice
synth timing, memory recall) with proof files. Honest capability
audit: docs/proof-of-work.md.

### v5.3.4: context routing — pictures, work mode, new options

Four transcript failures fixed. "find a picture of a car" invented
a bracket-narrated Blender search bar; it now routes to real
Chrome image search (claim guard also strips image/search-bar
stage directions). "stop the game. time to work" got a date/time
reply because the clock route matched the word "time" anywhere;
work mode now switches tone (direct, task-focused, in the system
prompt) and the clock only answers actual time questions.
"show me what you would install to make yourself better?" repeated
the six repos already cloned/integrated in v5.0.0; the
self-enhancement search now excludes integrated upgrades
(agent-desktop, Qwen3-TTS, memvid, hermes patterns, Chatterbox,
Kokoro), anything cloned in repos/ or tools/, and kept/rejected/
rolled-back journal entries, states what's already installed, and
searches a deeper pool (10/area) so runners-up exist. "we already
did these give new options" fell to generic chat; it now reruns
excluding the previous shortlist and presents NEW options only —
or says honestly that nothing new clears the bar.

### v5.3.5: working/idle status indicator

Cat: "i need a way to tell when its working or just idle." A
status pill under the avatar now always shows the state — Idle
(green), Thinking, Speaking, Listening, Building in Blender,
Searching GitHub, Installing, Cloning, Desktop action, Waiting
for your confirm, Error — with an animated spinner, elapsed
timer and current task. The avatar ring glows the state colour
and the window title reads `[Idle]` or `[Working: …]`. Every
long operation (LLM stream, speech, Blender builds, clones,
installs, searches, desktop tasks, check-ins, self-test) runs
inside the state machine with try/finally reset; tasks stack by
priority (waiting/error win). A heartbeat watchdog flips the
pill to ⚠ Stalled with the last step if progress signals stop.
Say `status` (or "are you working") for state + elapsed + last
finished/logged action.

### v5.3.6: memory recall reads every store

Cat: "what do you remember about our chats?" Nova: "Nothing
saved yet." False — that route checked only explicit
"remember that" notes while the session log, journal, opinions
and bond sat full. Generic memory questions ("what do you
remember about our chats/me", "recall our chats", "what have
we talked about", "memory") now return a grouped summary from
all stores: auto-saved chat count/span + recent topics, pinned
notes, journal highlights, settled opinions, bond/mood/drive,
last logged action, memvid status — with honest gaps (no
pinned notes, no session log). A genuinely fresh install says
so specifically (opinions are seeded canon, not memories) and
what she will remember. Specific topics ("what do you
remember about hatchling") route to topic recall. Every
exchange auto-saves to sessions.jsonl (verified; attach too)
plus a once-a-day journal chat marker. Claim guard now
preserves line breaks in multi-line replies.

### v5.3.7: Blender build self-heal

A free-form build died on Blender 5.3 with
`KeyError: key "Subsurface" not found` — the coder model emitted
the Blender 3.x Principled input name (renamed "Subsurface
Weight" in 4.0). Three layers now: the coder prompt teaches the
current 5.3 input names and bans unguarded `inputs[...]` /
`nodes[...]` indexing; a preflight pass auto-patches renamed
inputs (Subsurface/Specular/Transmission/Clearcoat/Sheen/
Emission) and injects guarded `set_input()` / `principled()`
helpers into every generated script — including scripts already
on disk; and a crashed build feeds its traceback + script back
to the coder and retries up to twice (status pill shows
"fix attempt N") before reporting failure.

### v5.3.8: internet denial fix

Cat asked about the deepest ocean creature, then "can you show
a picture", then "use the internet to show me it" — Nova
described the hadal snailfish, offered a Blender sketch, then
claimed "I don't have internet access". False: Chrome show-me,
picture search, web search/fetch and GitHub all exist.
Follow-up picture requests ("show a picture", "show me it",
"use the internet to show me it") now resolve the subject from
recent chat (hadal snailfish) and open real Chrome image
search; with no subject she asks instead of denying. The
persona prompt carries capability self-knowledge with live
desktop-hands state (internet, Chrome picture/video search,
web fetch, GitHub, Blender, Look-button eyes), and a
false-incapability guard rewrites "no internet/camera"
sentences in any reply — narrowly, so real limits ("can't
access your bank online") survive untouched.

### v5.3.9: Blender operator crash fix

A build died on Blender 5.3 with `AttributeError: Calling
operator "bpy.ops.object.shade_wire" error, could not be
found` — that operator does not exist in Blender 4.x/5.x —
and self-heal reported only 1 attempt: the coder produced no
valid fix, the loop broke, and the reason note was dropped
from the failure reply. Now: preflight rewrites banned /
hallucinated operators (object.shade_wire/shade_smooth/
shade_flat, mesh.shade_smooth/shade_flat, mesh.
merge_by_distance, mesh.triangulate, object.curve_add/
surface_add, all of bpy.ops.material.*) to context-free
equivalents (shade_object/shade_wireframe polygon helpers) or
drops them, wraps optional context-sensitive operators
(transform/view3d/uv/sculpt/pose) in the injected safe_op()
guard, and the coder prompt bans the dead operators outright.
Self-heal always uses both attempts: a coder failure
(timeout/empty/invalid/identical script) records its reason,
accumulates banned symbols from each traceback ("operator X
does not exist, do not use it") into the next prompt, and
every attempt's reason lands in the final reply.

### v5.4.0: switchable Gemma brain

Cat approved Gemma 4 12B as a second chat brain beside
qwen3:8b (the 31B needs ~21 GB VRAM — no fit for the 8 GB
2080 SUPER). `install gemma brain` confirms first, then pulls
`gemma4:12b-it-qat` (~7.2 GB) via Ollama with progress on the
status pill. `brain gemma` / `brain qwen` switch live (persisted
in config.json, no restart), `brain status` lists both brains,
install state and last first-audio timing per brain so the
comparison is measured. Chat, personality, drives and memory
carry over unchanged; coder stays qwen2.5-coder and vision
stays qwen3-vl (Gemma is multimodal and could take the vision
seat later). Both brains run an 8K context cap with keep_alive
residency and clause streaming. If Gemma is missing or errors
before producing anything, chat auto-falls-back to Qwen and
says so in the reply — never a silent swap. VRAM guard: while
Gemma is active, expressive voice latency routes balanced
(Kokoro first clause) so brain + voice fit the card.

### v5.4.1: Gemma VRAM guard, actually guarding

Audit of v5.4.0 before Cat's first Gemma install found the
guard incomplete: it downgraded expressive voice to balanced,
but balanced still runs the GPU expressive engine
(Chatterbox/Qwen TTS) for everything after the first clause,
and prewarm loaded that engine into VRAM on every message.
While Gemma is the brain, speech now routes fast
(Kokoro-only, af_nova) and prewarm skips the GPU voice
entirely. Per-brain first-audio timing also now records the
brain that actually answered, so a Gemma pick that fell back
to Qwen no longer logs Qwen's timing as Gemma's.

### v5.4.2: resident GPU voice evicted for Gemma

Second audit before Cat's first Gemma install: the v5.4.1 guard
stopped *starting* Chatterbox/Qwen TTS under Gemma and routed
speech Kokoro-fast, but an engine already resident from the
Qwen-brain session (voice on at startup prewarms it) was never
stopped — it kept holding 3-5.6 GB that speech no longer used,
so Gemma's first load landed beside it on the 8 GB card.
Ollama can evict its own models; it cannot evict these separate
processes. Sending a message (and prewarm, even mid-warm) now
stops resident GPU voice engines synchronously before Gemma
loads, without marking them dead, so they reload on the next
warm after `brain qwen`. Prewarm also re-reads config after
Kokoro warms, in case `brain gemma` landed mid-warm.
