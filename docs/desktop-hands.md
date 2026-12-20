# Desktop hands (v4.10.0) — agent-desktop integration

Nova can now see and operate real Windows apps: list what's open,
read a window's controls, click buttons, type into fields, press
keys, and run small multi-step plans. The hands are
[vercel-labs/agent-desktop](https://github.com/vercel-labs/agent-desktop)
(Apache-2.0), a Rust CLI that drives apps through Windows UI
Automation. It snapshots the accessibility tree as JSON with
qualified refs (`@<snapshot_id>:eN`), then acts by ref. It is
**headless by default** — no cursor movement, no focus stealing —
and has **no approval layer of its own**. Nova supplies it: every
mutating action is confirm-first.

## Install

Say **"install desktop hands"**. After your confirm, Nova downloads
the pinned release and verifies it before anything runs:

- Pinned: **agent-desktop v1.4.1**, Windows x64 archive
  `agent-desktop-v1.4.1-x86_64-pc-windows-msvc.tar.gz`
  (2,068,172 bytes ≈ 2.1 MB) from the project's GitHub releases.
- SHA-256 verified against a hash pinned in
  `ziggy_pc/desktop_control.py`
  (`6eedf935…f8a0f7d`) and cross-checked against the project's
  published `checksums.txt`. A mismatch installs nothing.
- Only `agent-desktop.exe` (~4.5 MB) is extracted, into
  `Documents\ZiggyPC\tools\agent-desktop\`. No installer, no PATH
  changes, no admin.
- The exe is **unsigned**, so Windows SmartScreen may warn the
  first time it runs ("More info → Run anyway" if you trust it).
  Antivirus may also flag a fresh unsigned binary; the checksum
  above is how you know it's the real release.
- Install finishes with a `version` + `status` smoke test and
  reports the result honestly.
- Needs Windows 10 1809+ and an interactive desktop session.
  On non-Windows it politely does nothing.

## Commands

| Say | What happens |
|---|---|
| `install desktop hands` | confirm → pinned download, checksum, smoke test |
| `desktop status` | version + permission/health readout |
| `what's open` / `list apps` | running GUI apps |
| `look at <app>` | compact list of the window's controls (capped) |
| `click <element> in <app>` | resolves the control from a fresh snapshot, shows it, asks, clicks, re-checks |
| `type <text> into <element> in <app>` | same, text sent via stdin (never in the process args), value read back |
| `press <combo> in <app>` | e.g. `press ctrl+s in notepad` |
| `desktop task: click X in app; type Y into Z in app; press return in app` | whole plan shown, one confirm, step-by-step with a fresh snapshot before each step, stops on first error (max 10 steps) |
| `stop desktop` | halts a running plan before its next step; cancels a pending confirm |
| `confirm desktop` | the typed second confirm for destructive/headed actions |

Element names resolve by name and role: "click save button in
notepad" finds the Save button. Exact name beats prefix beats
substring; ambiguity is reported, never guessed.

## Safety model

- **Allow-list**: only `snapshot`, `list-apps`, `list-windows`,
  `click`, `type`, `press`, `launch`, `wait`, `is`, `screenshot`,
  `status`, `version` can ever run. `batch`, `mcp`, `sandbox`,
  clipboard reads, `close-app`, and physical-input commands
  (drag/hover/mouse) are not reachable from chat.
- **Never `--force`** — rejected in the wrapper, so dangerous
  shortcuts and force-close can't be sent.
- **Confirm-first**: every click/type/press/plan asks, naming the
  app, the exact control, and the value. Execution re-resolves the
  control from a fresh snapshot (refs go stale; Nova never reuses
  one blindly) and re-snapshots afterwards to verify.
- **Destructive double-confirm**: elements named like Delete /
  Send / Buy / Close / Discard… (and combos like alt+f4) need a
  typed `confirm desktop` *plus* the normal confirm dialog.
- **Headed is opt-in only**: add the word `headed`
  ("click Save in notepad headed") and Nova asks separately,
  because headed mode moves your real cursor and focus. She never
  switches to headed to recover from a failure.
- **Honest delivery**: agent-desktop reports a disposition
  (`delivered_verified`, `delivered_unverified`, …); Nova relays
  it and her own re-check instead of claiming success.
- **Environment scrub**: the tool runs with a minimal environment
  (no tokens/secrets from Nova's process) and its state under
  `tools\agent-desktop\state`.
- **Fallbacks**: if the exe is missing or unhealthy, or an app's
  accessibility tree is thin (games, custom-drawn UIs), Nova says
  so and points at the 👁 Look button (pixels) and `open <app>`.

## Notes / limits

- Some apps expose almost nothing to UI Automation; `look at`
  will say the tree is thin rather than pretending the window is
  empty.
- `press` with modifiers needs the target app in front on Windows;
  headless failures are reported, not retried headed.
- Typed text is inserted at the caret (it doesn't clear the field
  first). Check the read-back Nova reports.
- Snapshots can contain sensitive on-screen text; they stay on
  this PC and are only summarised back to you in chat.
- Tests: `tests/test_desktop.py` drives a stub exe emitting the
  real JSON envelopes (snapshot parse, ref resolution, confirm
  flows, allow-list, plan stop-on-error/stop-flag, install
  checksum). Real-device behaviour still needs Cat's PC verdict.
