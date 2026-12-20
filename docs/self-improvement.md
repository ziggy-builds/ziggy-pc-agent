# Self-improvement loop (v5.2.0) — one upgrade, gated at every stage

Nova can now propose **one** upgrade to herself and, with Cat
approving each stage, clone it, run its documented setup, test
herself, and keep or roll it back. Nothing in the loop happens on
her own initiative beyond the proposal itself, and cloned code
never auto-runs.

## The stages

| Stage | Cat says | What happens |
|---|---|---|
| Propose | `propose an upgrade` (or `propose upgrade 2`) | She picks the top fresh candidate from her self-enhancement shortlist — searching GitHub across her stack first if there's no shortlist — skipping anything already kept/rejected/rolled back. If the pick is in her tool library, it will land in `tools\<name>` with its curated setup note; otherwise `repos\<repo>`. Proposal only: nothing cloned, nothing run. |
| Approve clone | `approve upgrade`, then confirm the dialog | `git clone --depth 1` into her folder (or "already have it" if an earlier number pick / tool install fetched it). She reads the README and presents its setup steps. **No cloned code runs.** |
| Approve install | `run setup`, `run setup step N`, or `skip setup`, then confirm | Config/state backup first, baseline test gate, then only the allow-listed steps (below), then the post-install test gate. |
| Keep / rollback | `keep upgrade` or `rollback upgrade`, then confirm | Keep records the outcome (backup stays on disk). Rollback removes only artifacts this upgrade created and restores the config backup. |

Every mutating stage needs **two** explicit yeses: the typed
command and the GUI confirm dialog. Declining the dialog leaves
the stage exactly where it was and is journaled. A stale action
can't skip a gate — the loop re-checks the stage before acting.
Only one upgrade is ever in flight; a second proposal is refused
until the first is kept, rejected (`reject upgrade`, pre-clone
only), or rolled back.

Other commands: `upgrade status` (stage, setup progress, backup,
test results, next step, recent journal) and `upgrade journal`
(the proposal log). Number picks (`1, 5, 3, 2`, `clone the second
one`) and the tool library work exactly as before.

## Setup steps: allow-list, no shell

Setup steps are extracted only from fenced code blocks and `$ `
prompt lines in the cloned README — prose mentioning a command is
not a step. Cat sees every step before anything runs.

**She may run, after confirm:**

- `pip install …` / `python -m pip install …` — rewritten into a
  dedicated `.nova-venv` venv inside the clone. Package specs,
  `-r <file inside the clone>`, `-e .`, `-U` only. No URLs, no
  `git+`, no `--index-url`, no `--target`, no paths escaping the
  clone.
- `python -m venv …` — mapped to that same `.nova-venv`.
- `npm install` / `npm ci` — always with `--ignore-scripts`, so
  lifecycle scripts in cloned code do not run. No `-g` globals.
- `git submodule update --init [--recursive]` — fetches only.

**She will not run** (listed as manual steps for Cat): make,
cmake, cargo, go, docker, curl/wget, shell scripts, `python
setup.py`, conda/poetry/uv/yarn/pnpm, sudo/apt/brew/choco/winget,
anything with shell chaining/redirection, and anything she
doesn't recognise. Commands run as argv with no shell, in the
clone folder, with token/secret-looking environment variables
scrubbed and a timeout.

Honest limit: a venv is **isolation, not an OS sandbox**. A
confirmed `pip install` can still execute package build code
with Cat's privileges. That is exactly why it requires his
explicit confirm per stage (or per step) and is never silent.

## Backup, test gate, rollback

- **Backup before install:** `config.json`, `memory.json`,
  `upgrade_picks.json`, `proactive.json`, `drives.json`,
  `opinions.json`, `jobs.json`, `SOUL.md`, `last_build.json`
  (whichever exist) are copied to
  `Documents\ZiggyPC\upgrade_backups\<proposal-id>\` with a
  manifest, including which files were absent. Diary files
  (journal, sessions) are deliberately excluded — rollback must
  not erase the record of itself.
- **Test gate before and after:** her package must import
  cleanly in a fresh process and her state files must parse as
  JSON. Setting `"upgrade_run_unit_tests": true` in
  `config.json` also runs her full unit suite when a `tests`
  folder is present (slower; off by default).
  - Baseline failure → **nothing is installed**; the breakage
    predates the upgrade. Cat can keep the clone uninstalled or
    roll back.
  - Post-install failure → her config backup is **auto-restored
    immediately**, and she offers rollback.
  - A setup step failing partway → same auto-restore; Cat can
    retry the remaining steps or roll back.
- **Rollback** removes only what this upgrade created: the clone
  (if she cloned it), the `.nova-venv` / `node_modules` it
  created inside a pre-existing clone, and restores the config
  backup (including deleting state files that were absent before
  install). A clone that already existed via number picks or the
  tool library is **kept**. Deletion is confined to recorded
  paths under her own `repos\` / `tools\` folders. After a
  rollback the app reloads her in-memory state so stale copies
  can't overwrite the restore.

## Journal and state

- `upgrade_loop.json` — the current/last proposal and its stage.
- `upgrade_proposals.jsonl` — append-only log of proposals,
  approval requests, confirm declines, clone/setup/test outcomes,
  and keep/reject/rollback decisions. Repos with a terminal
  outcome are not re-proposed (`propose upgrade N` can still
  retry one explicitly).

Both are plain files in `Documents\ZiggyPC` — read or delete them
any time (deleting the journal forgets what was already tried).

## Honest limits

- The loop installs an upgrade *alongside* Nova; it does not
  wire the new code into her brain by itself. Integration (using
  a new memory/voice/vision library in `agent.py`) is still a
  deliberate code change with Cat, not something the loop does
  silently.
- The default test gate is a smoke gate (import + state JSON),
  not proof the upgrade works or is safe; the unit-suite opt-in
  is stronger but slower.
- Rollback cannot undo things a confirmed setup step did outside
  the clone folder and her state files (e.g. a pip build script
  writing elsewhere) — the allow-list and venv keep that surface
  small, not zero.
- One upgrade at a time, by design.
