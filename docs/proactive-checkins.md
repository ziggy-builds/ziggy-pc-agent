# Proactive check-ins (v5.1.0) — Nova messages first, sparingly

Nova can now start a conversation, but only when something
*actually changed*. Every check-in needs a real trigger measured
against a persisted baseline; the first successful look at any
source just sets that baseline, silently. No trigger, no message.
Numbers are never invented: if a public page doesn't clearly say
it, she doesn't either.

## What she watches

| Source | Signal | How |
|---|---|---|
| Primal Frontier | plays count rising (likes mentioned if they rose too) | public page `playtreehouse.com/game/primal-frontier-G9X7xp3t`, parsed defensively (JSON field or "N plays" text; page must actually be Primal Frontier's) |
| GalaxyWrites store | product added/removed, price change, shelf count | public storefront `payhip.com/GalaxyWrites`; products are `/b/<id>` links, price/title from the card around each link |
| Build finishing | `last_build.json` flipping to `finished` | a build request records `finished: false`; completion (via the action result) flips it with ok/failed. Announced only if Cat hasn't chatted in the last 15 minutes — a build he watched land needs no announcement |
| Watched files | a file appearing/changing/disappearing | "watch file <path>"; announced once the file *settles* (mtime quiet 20s = writer finished), so a half-written render doesn't count |
| Long absence | 48h since the last chat | once per absence episode, no guilt language; chatting resets the clock and drops any queued absence note |

A plays count that goes *down* is treated as parser noise or a
reset, not news: the baseline is kept so recovery can't fake a
surge. A store parse that momentarily loses a title/price carries
the old value over instead of announcing phantom changes.

## Anti-spam, structurally

- **Quiet hours 23:00–08:00** hold delivery (same window as jobs).
- **Max 2 check-ins per day**, **at least 4 hours apart**.
- **Per-source cooldowns** on top: Treehouse/store 12h,
  build/file 2h, absence 24h.
- Simultaneous changes **combine into one message**.
- Held changes wait in a pending queue and **expire after 48h** —
  stale news is dropped, not announced late.
- Tone is coloured by her drives/mood (social = warm, focus =
  receipts, high valence = bright); the facts stay exact.

## Commands

- `check-in status` — on/off, baselines (plays, shelf count, last
  build), sent-today count, anything waiting, last check errors.
- `check-ins off` / `check-ins on` — off stops polling entirely
  (baselines freeze; turning back on catches up once, caps still
  apply).
- `check now` — Cat asking, so it polls immediately and reports
  past quiet hours/caps, even if check-ins are off. Still only
  real changes; otherwise it says nothing is new and shows the
  baselines.
- `watch file <path>` / `stop watching <name>`.

## Mechanics and honesty limits

- Network checks run **only on the app tick** (every minute, on a
  thread so the window never freezes), at most **every 30 minutes
  per source**, 8s timeout, 1.5 MB cap, public pages only, no
  login, nothing posted anywhere.
- Fetch/parse failures are **silent**: logged in `proactive.json`
  (`last_error`, shown by `check-in status`), baseline kept, no
  message. If Payhip/Treehouse render their numbers only via
  JavaScript, the parse fails and she simply never claims a
  number — the status line says no baseline yet.
- State lives in `Documents\ZiggyPC\proactive.json` (baselines,
  pending queue, sent log, last interaction, watched files) —
  plain JSON, delete it to reset baselines.
- `config.json` can override via a `"proactive"` object
  (`max_per_day`, `min_gap_hours`, `poll_minutes`,
  `absence_hours`, `quiet_hours`, `cooldown_hours`, `urls`) and
  `"proactive_watch_files": [paths]`.
- Confirm-first safety is unchanged: check-ins only *report*.
  Nothing is clicked, cloned, posted, or run; cloned code still
  never auto-runs.
