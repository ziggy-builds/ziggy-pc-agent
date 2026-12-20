# Personality layer (v5.0.0) — hermes-desktop patterns, native

Nova's inner life stops being five drives and five canned lines.
Everything here is native, stdlib-only Python in
`ziggy_pc/mind.py` + wiring in `agent.py`/`app.py` — no new
dependencies, no downloads, works offline with or without Ollama.

## Credit / research verdict

Patterns borrowed from **hermes-desktop (MIT)** — credited, no
code taken. Research verdict: hermes-desktop is an Electron shell
with **no personality engine** to port, so only its shapes were
borrowed: an editable `SOUL.md` persona file, bounded
MEMORY/USER-style budgets, persistent searchable sessions, and
cron-shaped proactive jobs. The personality itself (drives, bond,
mood appraisal, opinions) is native Nova code.

## Files (all in `Documents\ZiggyPC`, plain text/JSON)

| File | What |
|---|---|
| `drives.json` | Schema **v2**: drives, bond + bond days, valence/arousal, mood band/label, recent idle thoughts. v1 files migrate in place — drives and interaction count preserved, bond seeded from history (`0.10 + interactions × 0.0015`, capped 0.60) so an existing relationship isn't reset to stranger. |
| `SOUL.md` | Editable flavour/opinion seeds. Created once, never overwritten except by confirmed `reset soul`. |
| `opinions.json` | Settled opinions, seeded from canon (alien Nova, GalaxyWrites/dice, local-first, receipts-first building, dinosaurs, af_nova voice, ask-before-acting, short real talk). |
| `sessions.jsonl` | Append-only chat log (trimmed past 1 MB to the last 1000 lines). Tail restored on restart. |
| `jobs.json` | Scheduled jobs + quiet hours. |
| `memory.json` | Unchanged source of truth for notes (memvid index stays derived, v4.12.0). |

## 1. Memory actually reaches the chat prompt

Free chat previously never saw memory. Now every free-chat system
prompt is assembled in a fixed order:

**core talk rules (code) → SOUL.md → facet → inner state
(drives/bond/mood) → bounded memory → settled opinions**
(attached file content still last).

Memory is relevance-scored (existing Ollama embeddings when a
note has one, keyword overlap otherwise), relevant first, then
most-recent fill — inside hard budgets, headers included:
**notes ≤ 2200 chars, about-Cat ≤ 1375 chars** (facts plus notes
about Cat; internal facts like `last_repo` never inject).
`memory status` reports stored vs budget vs injected for both
pools and warns when over budget — nothing is deleted, only the
most relevant slice rides into each prompt.

## 2. SOUL.md — editable flavour, immutable core

Cat can edit `SOUL.md` any time; changes apply next message
(first 2400 chars inject). It holds voice/tastes/opinion seeds
only: the core talk rules (react first, short real replies, never
claim human, ask before acting) stay in `agent.PERSONAS` and the
prompt states they outrank SOUL.md on any conflict.

- `show your soul` / `soul` — read it back with its path.
- `reset soul` — asks first (`yes` confirms, anything else
  keeps the edit), restores the default.

## 3. Bond / attachment

A persistent 0–1 bond grows **slowly**: ~0.12% of the remaining
distance per interaction, plus a distinct-day bonus (~0.8%) the
first chat of each day — days together matter more than message
spam. It **never decays**; absence settles mood, not attachment.
Stages colour the greeting and the prompt's familiarity guidance:
*getting to know you* (<20%) → *familiar* (<45%) → *close*
(<70%) → *bonded*. No guilt language at any stage, ever —
`mood`/`drives` shows bond %, stage, distinct days, chat count.

## 4. Mood = drives × valence/arousal, with hysteresis

Mood is no longer just the loudest drive. Valence (−1…1) and
arousal (0…1) are appraised from events: praise and frustration
in plain chat, build/tool success and failure (the GUI reports
action results back), all decaying toward neutral over hours.
The label is dominant-drive × valence band (focus: *scattered /
locked-in / in the flow*; social: *quiet / chatty / warm*; …)
with a deadband — entering positive takes valence ≥ +0.35,
leaving it takes < +0.15 — plus dominant-drive hysteresis, so
one lukewarm message doesn't flip her mood.

## 5. Settled opinions, stored not improvised

`opinions.json` seeds eight canon stances with strengths and
topic keywords. Topic-matched opinions (max 3, keyword/strength
scored) inject into free chat so Nova stays consistent instead
of improvising a new take each time.

- `your opinions` — the full list with settled %.
- `change your mind about <topic> to <stance>` — shows current
  vs new, `yes` stores it at 60% settled; without `to …` she
  asks for the stance first. Unknown topics become new opinions.

## 6. Idle thoughts are generated, anti-repeat

Idle thoughts compose from dominant drive × bond stage ×
time of day × the latest journal line (e.g. still turning over
yesterday's decision), rotated deterministically. Recently said
thoughts persist in `drives.json`, so restarts don't replay the
same line. Honest limit: this is combinatorial generation, not
an LLM — varied and contextual, not profound.

## 7. Persistent, searchable sessions

Every exchange appends to `sessions.jsonl`; on restart the last
16 messages restore as conversation history (the old
"history lost on restart" gap). `recall …` now searches notes
(memvid hybrid when installed, else cosine/keyword) **plus**
journal lines **plus** the session log, deduped and
source-labelled `(journal)` / `(session)`. A simple token scan
was chosen over SQLite FTS5: no database file to corrupt, and
the corpus is one person's chat. Note echoes (`remember that…`,
`Saved to my memory…`, past recall replies) are excluded so
notes never duplicate — and `forget everything` purges notes
**and** the session log, so forgotten things stay forgotten
(journal diary lines remain, as before).

## 8. Scheduled jobs (cron-shaped, local, quiet hours)

`jobs.json` jobs carry hermes-shaped fields: `id`, `name`,
`prompt`, `kind` (reminder/task), `schedule`
(`once`/`daily`/`interval` + `next_run`), `enabled`,
`delivery: "local"`, per-job `quiet_hours` (default
**23:00–08:00**), `confirm_first`, `last_run`, `run_count`.
The GUI checks every minute on its idle tick (and shortly after
launch, so overdue jobs deliver then — jobs only fire while
Nova's window is running; there is no background service).
Quiet hours **hold** delivery until morning rather than dropping
it. Acting jobs (task prompts starting open/build/clone/click/…)
**ask first**: the tick announces them and waits for
`run job <id>`; the action's own confirm still applies after.

- `remind me daily at 9am to check the store`
- `every 2 hours remind me to stretch`
- `remind me at 6pm to feed the hatchlings`
- `schedule a job daily at 9 to open github` (acting → asks)
- `jobs` / `cancel job 1` / `run job 1`
- `remind me in 20 minutes to …` works exactly as before (GUI
  timer) and also persists as a once-job, so a restart before it
  fires still delivers via the tick — the timer retires the job
  when it fires first, so it never double-delivers.

## Tests

`tests/test_personality.py` (16 tests): budgets/relevance/order,
embedding ranking + capacity in `memory status`, SOUL
create/edit/reset-confirm, bond growth/distinct-days/no-decay/
stages/no-guilt, appraisal + hysteresis, opinions
seed/match/change-mind, idle anti-repeat across restart,
session restore + journal/session recall, forget-purges-sessions,
job add/list/cancel, tick delivery + quiet hours + daily
advance, acting-job confirm-first, clock parsing, v1→v2
migration, version. Full suite: 109 tests.
