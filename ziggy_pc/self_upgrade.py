"""Self-improvement loop (v5.2.0): one proposed upgrade, gated.

Nova proposes ONE upgrade from her self-enhancement shortlist and
then nothing happens without Cat at every stage:

    propose -> approve clone -> approve install/setup -> test gate
            -> keep / rollback

Each approval is two explicit acts in the GUI: Cat types the stage
command ("approve upgrade", "run setup", "keep upgrade",
"rollback upgrade") and then confirms the dialog. Declining the
dialog leaves the stage untouched and is journaled.

Cloned code never auto-runs. Setup steps are read from the cloned
README (plus the curated tool-library note when the pick matches
one) and shown to Cat first. Only a small allow-list of documented
commands may run, only after his confirm, with no shell:

- ``pip install ...`` / ``python -m pip install ...`` — rewritten
  into a dedicated venv inside the clone (``.nova-venv``), package
  specs and ``-r`` files inside the clone only; no index overrides,
  no URLs, no ``--target``.
- ``python -m venv ...`` — mapped to that same ``.nova-venv``.
- ``npm install`` / ``npm ci`` — always with ``--ignore-scripts``
  so lifecycle scripts in cloned code do not run.
- ``git submodule update --init [--recursive]`` — fetches only.

Everything else a README suggests (make, cargo, docker, curl,
``./setup.sh``, ``python setup.py``, conda, global installs, ...)
is listed as a manual step for Cat to run himself, or not at all.
A venv is isolation, not an OS sandbox: a confirmed ``pip install``
can still run package build code with Cat's privileges, which is
exactly why it needs his explicit confirm and is never silent.

Before any install command runs, Nova backs up her own config/state
files (``upgrade_backups/<id>/``). A test gate runs before install
(baseline) and after: an import smoke check of her own package plus
state-file JSON checks, and her unit suite too when
``upgrade_run_unit_tests`` is set in config.json and a tests folder
is present. A failing post-install gate auto-restores the config
backup immediately and offers rollback; rollback removes only the
artifacts this upgrade created (a clone that already existed via
number picks / the tool library is kept) and restores the backup.

State lives in ``upgrade_loop.json``; every proposal, decision and
outcome is appended to ``upgrade_proposals.jsonl`` in the data
folder. Zero dependencies; runner/git/test gate are injectable for
tests. See docs/self-improvement.md.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

STATE_FILE = "upgrade_loop.json"
JOURNAL_FILE = "upgrade_proposals.jsonl"
BACKUP_DIR = "upgrade_backups"
VENV_NAME = ".nova-venv"

# Her own config/state, backed up before install and restored on
# rollback. Diary files (journal/, sessions.jsonl) are deliberately
# excluded: rolling back an upgrade must not erase the record of it.
STATE_FILES = ("config.json", "memory.json", "upgrade_picks.json",
               "proactive.json", "drives.json", "opinions.json",
               "jobs.json", "SOUL.md", "last_build.json")

TERMINAL_STAGES = ("kept", "rolled_back", "rejected")

STAGE_LABELS = {
    "proposed": "proposed — waiting for Cat to approve the clone",
    "clone_failed": "clone failed — retry or reject",
    "cloned": "cloned — waiting for Cat to approve setup",
    "baseline_failed": "baseline test failed before install — "
                       "nothing was installed",
    "install_failed": "setup failed partway — config auto-restored, "
                      "waiting for rollback or retry",
    "awaiting_rollback": "post-install tests failed — config "
                         "auto-restored, waiting for rollback",
    "awaiting_keep": "installed and tests passed — waiting for "
                     "keep or rollback",
    "kept": "kept",
    "rolled_back": "rolled back",
    "rejected": "rejected",
}

_REPO_RE = re.compile(r"^[\w.-]+/[\w.-]+$")
_PACKAGE_RE = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9_.-]*(\[[A-Za-z0-9_,.\- ]+\])?"
    r"((===?|>=?|<=?|!=|~=)[A-Za-z0-9_.+!*-]+"
    r"(,(===?|>=?|<=?|!=|~=)[A-Za-z0-9_.+!*-]+)*)?$")
_SHELL_META = re.compile(r"[;&|><`$\\\n]|\$\(")
_MANUAL_HEADS = {
    "make", "cmake", "cargo", "go", "docker", "docker-compose",
    "curl", "wget", "sudo", "apt", "apt-get", "brew", "choco",
    "winget", "conda", "mamba", "yarn", "pnpm", "bun", "poetry",
    "uv", "python", "python3", "py", "node", "bash", "sh", "zsh",
    "powershell", "pwsh", "cmd", "setup.py", "install.sh",
    "export", "set", "env",
}


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _tail(log: str, lines: int = 5) -> str:
    return "\n".join(str(log or "").splitlines()[-lines:])


# ---------------------------------------------------------------------------
# Setup-command allow-list: documented commands only, argv, no shell
# ---------------------------------------------------------------------------

def _inside_clone(rel: str) -> bool:
    parts = Path(rel).parts
    return bool(parts) and ".." not in parts \
        and not Path(rel).is_absolute() \
        and not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", rel)


def _validate_pip_args(args: list[str]) -> list[str] | None:
    """pip install args -> safe args, or None if not allow-listed."""
    if not args:
        return None
    safe: list[str] = []
    i = 0
    while i < len(args):
        tok = args[i]
        if tok in ("-r", "--requirement"):
            if i + 1 >= len(args) or not _inside_clone(args[i + 1]):
                return None
            safe += [tok, args[i + 1]]
            i += 2
        elif tok in ("-U", "--upgrade", "--no-cache-dir"):
            safe.append(tok)
            i += 1
        elif tok in ("-e", "--editable"):
            if i + 1 >= len(args):
                return None
            target = args[i + 1]
            if target not in (".", "./") and not (
                    target.startswith("./")
                    and _inside_clone(target[2:])):
                return None
            safe += [tok, target]
            i += 2
        elif tok == "." or _PACKAGE_RE.match(tok):
            safe.append(tok)
            i += 1
        else:
            # URLs, git+, file:, --index-url, --target, anything
            # unrecognised: not run by Nova, ever.
            return None
    return safe


def classify_setup_command(raw: str) -> dict | None:
    """One README command line -> step dict, 'skip', 'manual', None.

    Returns {"raw", "kind", "args"} for allow-listed commands,
    {"raw", "kind": "skip"} for lines already handled (cd, clone,
    venv activation), {"raw", "kind": "manual"} for recognisable
    commands Nova will not run, and None for non-command lines.
    """
    line = raw.strip()
    if line.startswith("$ "):
        line = line[2:].strip()
    if not line or line.startswith("#"):
        return None
    if _SHELL_META.search(line):
        head = line.split()[0].lower() if line.split() else ""
        if head in _MANUAL_HEADS or head in ("pip", "pip3", "npm",
                                             "git") \
                or head.startswith(("./", ".\\")):
            return {"raw": line, "kind": "manual"}
        return None
    try:
        tokens = shlex.split(line)
    except ValueError:
        return None
    if not tokens:
        return None
    head = tokens[0].lower()
    base = Path(head).name
    if head == "cd" or line.startswith(("source ", ". ")):
        return {"raw": line, "kind": "skip"}
    if tokens[:2] == ["git", "clone"]:
        return {"raw": line, "kind": "skip"}  # already cloned
    if "activate" in line and base in ("source", ".", "activate",
                                       "activate.bat", "activate.ps1"):
        return {"raw": line, "kind": "skip"}
    if tokens[:4] in (["git", "submodule", "update", "--init"],):
        rest = tokens[4:]
        if all(t == "--recursive" for t in rest):
            return {"raw": line, "kind": "git_submodule",
                    "args": rest}
        return {"raw": line, "kind": "manual"}
    # python -m venv <name>  ->  her own .nova-venv in the clone
    if base in ("python", "python3", "py") \
            and tokens[1:3] == ["-m", "venv"]:
        return {"raw": line, "kind": "venv", "args": []}
    # pip install ... / python -m pip install ...
    pip_args = None
    if base in ("pip", "pip3") and tokens[1:2] == ["install"]:
        pip_args = tokens[2:]
    elif base in ("python", "python3", "py") \
            and tokens[1:4] == ["-m", "pip", "install"]:
        pip_args = tokens[4:]
    if pip_args is not None:
        safe = _validate_pip_args(pip_args)
        if safe is None:
            return {"raw": line, "kind": "manual"}
        return {"raw": line, "kind": "pip", "args": safe}
    if base == "npm" and tokens[1:2] in (["install"], ["ci"]):
        rest = tokens[2:]
        if all(_PACKAGE_RE.match(t) or t in ("-D", "--save-dev",
                                              "-S", "--save")
               for t in rest):
            return {"raw": line, "kind": "npm",
                    "args": [tokens[1]] + rest}
        return {"raw": line, "kind": "manual"}
    if base in _MANUAL_HEADS or head.startswith(("./", ".\\")) \
            or head.endswith((".sh", ".bat", ".ps1", ".exe")):
        return {"raw": line, "kind": "manual"}
    return None


def extract_setup_commands(readme_text: str) -> dict:
    """README -> {"allowed": [steps], "manual": [raw lines]}.

    Only fenced code blocks and ``$ `` prompt lines are considered —
    prose that merely mentions a command is not a setup step.
    """
    allowed: list[dict] = []
    manual: list[str] = []
    seen: set[str] = set()
    in_fence = False
    for raw_line in str(readme_text or "").splitlines():
        stripped = raw_line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            continue
        if not in_fence and not stripped.startswith("$ "):
            continue
        step = classify_setup_command(stripped)
        if step is None or step["kind"] == "skip":
            continue
        key = step["raw"].lower()
        if key in seen:
            continue
        seen.add(key)
        if step["kind"] == "manual":
            if len(manual) < 8:
                manual.append(step["raw"])
        elif len(allowed) < 6:
            step = dict(step, done=False)
            allowed.append(step)
    # One venv step is enough; pip steps create it on demand anyway.
    venvs = [s for s in allowed if s["kind"] == "venv"]
    for extra in venvs[1:]:
        allowed.remove(extra)
    return {"allowed": allowed, "manual": manual}


def find_readme(clone_dir: Path) -> Path | None:
    for name in ("README.md", "readme.md", "README.rst", "README.txt",
                 "README"):
        candidate = Path(clone_dir) / name
        if candidate.is_file():
            return candidate
    return None


# ---------------------------------------------------------------------------
# Default runner / test gate (injectable for tests)
# ---------------------------------------------------------------------------

def default_runner(cmd: list[str], cwd=None, timeout: int = 600):
    """argv-only subprocess, scrubbed env, no shell. (code, log)"""
    exe = shutil.which(cmd[0]) or cmd[0]
    env = {k: v for k, v in os.environ.items()
           if not re.search(r"TOKEN|SECRET|PASSWORD|API_KEY", k, re.I)}
    env["PIP_NO_INPUT"] = "1"
    env["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
    try:
        proc = subprocess.run([exe] + list(cmd[1:]), cwd=cwd,
                              capture_output=True, text=True,
                              timeout=timeout, env=env)
        return proc.returncode, (proc.stdout + proc.stderr).strip()
    except Exception as exc:
        return 1, str(exc)


def default_test_gate(folder: Path, app_root: Path, runner,
                      run_unit_tests: bool = False) -> dict:
    """Smoke gate: her package imports, her state files parse.

    Optionally her full unit suite (config opt-in, tests folder
    present). Returns {"ok", "lines", "at"}; never raises.
    """
    lines: list[str] = []
    ok = True
    code, log = runner(
        [sys.executable, "-c",
         "import ziggy_pc.agent as a; print(a.VERSION)"],
        cwd=str(app_root), timeout=120)
    if code == 0:
        lines.append(f"import smoke ok (v{log.splitlines()[-1]})"
                     if log.splitlines() else "import smoke ok")
    else:
        ok = False
        lines.append("import smoke FAILED: " + _tail(log, 3))
    bad = []
    for name in STATE_FILES:
        path = Path(folder) / name
        if path.is_file() and name.endswith(".json"):
            try:
                json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                bad.append(name)
    if bad:
        ok = False
        lines.append("state files not valid JSON: " + ", ".join(bad))
    else:
        lines.append("config/state JSON ok")
    tests_dir = Path(app_root) / "tests"
    if run_unit_tests and tests_dir.is_dir():
        code, log = runner(
            [sys.executable, "-m", "unittest", "discover",
             "-s", "tests"],
            cwd=str(app_root), timeout=900)
        if code == 0:
            lines.append("unit suite ok: " + _tail(log, 2))
        else:
            ok = False
            lines.append("unit suite FAILED: " + _tail(log, 6))
    return {"ok": ok, "lines": lines, "at": _now()}


# ---------------------------------------------------------------------------
# The loop
# ---------------------------------------------------------------------------

class SelfUpgradeLoop:
    """Persisted one-at-a-time proposal state machine."""

    def __init__(self, folder, runner=None, git_finder=None,
                 test_runner=None, app_root=None,
                 run_unit_tests: bool = False):
        self.folder = Path(folder)
        self.runner = runner or default_runner
        self.git_finder = git_finder or (lambda: shutil.which("git"))
        self.app_root = Path(app_root) if app_root else \
            Path(__file__).resolve().parent.parent
        self.run_unit_tests = bool(run_unit_tests)
        self.test_runner = test_runner or (
            lambda: default_test_gate(self.folder, self.app_root,
                                      self.runner,
                                      self.run_unit_tests))

    # -- persistence ---------------------------------------------------
    @property
    def state_path(self) -> Path:
        return self.folder / STATE_FILE

    @property
    def journal_path(self) -> Path:
        return self.folder / JOURNAL_FILE

    def load(self) -> dict | None:
        try:
            data = json.loads(self.state_path.read_text(
                encoding="utf-8"))
            return data if isinstance(data, dict) \
                and data.get("stage") else None
        except Exception:
            return None

    def _save(self, state: dict) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        state["updated_at"] = _now()
        tmp = self.state_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
        tmp.replace(self.state_path)

    def journal(self, event: str, detail: str = "",
                state: dict | None = None) -> None:
        state = state if state is not None else (self.load() or {})
        entry = {"at": _now(), "proposal_id": state.get("id"),
                 "repo": (state.get("pick") or {}).get("name"),
                 "event": event, "stage": state.get("stage"),
                 "detail": detail}
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            with self.journal_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry) + "\n")
        except Exception:
            pass

    def journal_entries(self, limit: int = 50) -> list[dict]:
        try:
            lines = self.journal_path.read_text(
                encoding="utf-8").splitlines()
        except Exception:
            return []
        entries = []
        for line in lines[-limit:]:
            try:
                entries.append(json.loads(line))
            except Exception:
                continue
        return entries

    def tried_repos(self) -> set[str]:
        """Repos already kept/rejected/rolled back (don't re-propose)."""
        tried = set()
        for entry in self.journal_entries(limit=500):
            if entry.get("event") in ("kept", "rejected",
                                      "rolled_back") \
                    and entry.get("repo"):
                tried.add(str(entry["repo"]).lower())
        return tried

    def active(self) -> dict | None:
        state = self.load()
        if state and state["stage"] not in TERMINAL_STAGES:
            return state
        return None

    # -- proposal --------------------------------------------------------
    def propose(self, pick: dict, tool_name: str | None = None,
                tool_setup: str | None = None) -> dict:
        """Record ONE proposal. Refuses while another is active."""
        current = self.active()
        if current is not None:
            return {"ok": False, "state": current,
                    "text": "I already have an upgrade in flight: "
                            + self._describe(current)
                            + "\nFinish or roll that one back "
                              "before I propose another."}
        name = str(pick.get("name") or "")
        if not _REPO_RE.match(name):
            return {"ok": False, "state": None,
                    "text": f"That pick ({name or '?'}) isn't an "
                            "owner/repo I can clone."}
        dest_rel = (f"tools/{tool_name}" if tool_name
                    else f"repos/{name.split('/')[-1]}")
        state = {
            "id": time.strftime("%Y%m%d-%H%M%S") + "-"
                  + re.sub(r"[^\w-]", "-", name.split("/")[-1]),
            "stage": "proposed",
            "created_at": _now(), "updated_at": _now(),
            "pick": {k: pick.get(k) for k in
                     ("name", "url", "area", "gives", "stars",
                      "license", "desc", "score", "pushed_at")},
            "tool_name": tool_name, "tool_setup": tool_setup,
            "clone_dir": str(self.folder / dest_rel),
            "pre_existing_clone": False,
            "setup": {"allowed": [], "manual": [], "readme": None},
            "backup_dir": None, "backup_files": [],
            "baseline_test": None, "post_test": None,
            "artifacts": [], "pre_existing_subdirs": [],
        }
        self._save(state)
        self.journal("proposed",
                     f"{name} for {pick.get('area') or 'my stack'}",
                     state)
        return {"ok": True, "state": state, "text": self._proposal_text(state)}

    def _describe(self, state: dict) -> str:
        pick = state.get("pick") or {}
        return (f"{pick.get('name')} "
                f"({STAGE_LABELS.get(state['stage'], state['stage'])})")

    def _proposal_text(self, state: dict) -> str:
        pick = state["pick"]
        lines = [
            f"My one upgrade proposal: {pick['name']}"
            + (f" (★{pick['stars']}, "
               f"{pick.get('license') or 'no license'})"
               if pick.get("stars") is not None else "")
            + (f" — for my {str(pick['area']).lower()}"
               if pick.get("area") else "") + ".",
        ]
        if pick.get("gives"):
            lines.append(f"It would give me {pick['gives']}.")
        if pick.get("desc"):
            lines.append(f"Repo says: {pick['desc']}")
        if pick.get("url"):
            lines.append(str(pick["url"]))
        if state.get("tool_name"):
            lines.append(
                f"It's also in my tool library as "
                f"“{state['tool_name']}”, so it would land in my "
                "tools folder with its curated setup note.")
        if str(pick.get("license") or "no license") in (
                "no license", "NOASSERTION"):
            lines.append("Honest flag: no clear license, so we'd "
                         "be adopting it on trust — your call.")
        lines.append(
            "Nothing happens without you at each stage: "
            "“approve upgrade” → I ask, then clone it (cloned code "
            "never runs) → I show its README setup steps → "
            "“run setup” (or one step at a time) → I back up my "
            "config, run my test gate before/after → you say "
            "“keep upgrade” or “rollback upgrade”. "
            "“reject upgrade” passes on it; “upgrade status” "
            "shows where we are.")
        return "\n".join(lines)

    def status_text(self) -> str:
        state = self.load()
        entries = self.journal_entries(limit=6)
        if state is None:
            text = ("No upgrade proposal yet. Say “propose an "
                    "upgrade” and I'll pick one from my shortlist "
                    "(searching GitHub first if I need to).")
        else:
            pick = state.get("pick") or {}
            text = (f"Upgrade: {pick.get('name')} — "
                    f"{STAGE_LABELS.get(state['stage'], state['stage'])}."
                    f"\nClone folder: {state.get('clone_dir')}")
            setup = state.get("setup") or {}
            allowed = setup.get("allowed") or []
            if allowed:
                done = sum(1 for s in allowed if s.get("done"))
                text += (f"\nSetup steps: {done}/{len(allowed)} run"
                         + (f", {len(setup.get('manual') or [])} "
                            "manual-only" if setup.get("manual")
                            else "") + ".")
            if state.get("backup_dir"):
                text += f"\nConfig backup: {state['backup_dir']}"
            for label, key in (("Baseline tests", "baseline_test"),
                               ("Post-install tests", "post_test")):
                result = state.get(key)
                if result:
                    text += (f"\n{label}: "
                             f"{'passed' if result.get('ok') else 'FAILED'}"
                             f" ({'; '.join(result.get('lines') or [])})")
            text += "\nNext: " + self._next_step(state)
        if entries:
            text += "\nRecent proposal journal:\n" + "\n".join(
                f"• {e.get('at', '')[:16]} {e.get('repo') or ''} "
                f"{e.get('event')}"
                + (f" — {e['detail']}" if e.get("detail") else "")
                for e in entries)
        return text

    def _next_step(self, state: dict) -> str:
        return {
            "proposed": "“approve upgrade” to clone it (I ask "
                        "first), or “reject upgrade”.",
            "clone_failed": "“approve upgrade” to retry the clone, "
                            "or “reject upgrade”.",
            "cloned": "“run setup”, “run setup step N”, or "
                      "“skip setup”; “rollback upgrade” undoes it.",
            "baseline_failed": "“keep upgrade” keeps the clone "
                               "uninstalled, or “rollback upgrade”.",
            "install_failed": "“run setup” retries the remaining "
                              "steps, or “rollback upgrade”.",
            "awaiting_rollback": "“rollback upgrade” removes it "
                                 "and restores my config.",
            "awaiting_keep": "“keep upgrade” or “rollback upgrade”.",
        }.get(state["stage"],
              "“propose an upgrade” starts the next one.")

    def note(self, event: str, detail: str = "") -> None:
        """Journal a decision that hasn't executed yet (typed
        approval, dialog decline) without changing stage."""
        self.journal(event, detail)

    # -- backup / restore --------------------------------------------------
    def _ensure_backup(self, state: dict) -> None:
        if state.get("backup_dir"):
            return
        backup = self.folder / BACKUP_DIR / state["id"]
        backup.mkdir(parents=True, exist_ok=True)
        saved, absent = [], []
        for name in STATE_FILES:
            source = self.folder / name
            if source.is_file():
                shutil.copy2(source, backup / name)
                saved.append(name)
            else:
                absent.append(name)
        (backup / "manifest.json").write_text(json.dumps(
            {"proposal_id": state["id"], "saved": saved,
             "absent": absent, "at": _now()}, indent=2),
            encoding="utf-8")
        state["backup_dir"] = str(backup)
        state["backup_files"] = saved
        state["backup_absent"] = absent
        self._save(state)
        self.journal("config_backed_up",
                     f"{len(saved)} files -> {backup}", state)

    def _restore_backup(self, state: dict) -> list[str]:
        backup = Path(state["backup_dir"]) \
            if state.get("backup_dir") else None
        if backup is None or not backup.is_dir():
            return []
        restored = []
        for name in state.get("backup_files") or []:
            source = backup / name
            if source.is_file():
                shutil.copy2(source, self.folder / name)
                restored.append(name)
        # Files absent before install but created during it go away.
        for name in state.get("backup_absent") or []:
            target = self.folder / name
            if target.is_file():
                target.unlink()
                restored.append(f"{name} (removed, was absent before)")
        return restored

    # -- stage: clone --------------------------------------------------------
    def clone(self) -> dict:
        state = self.load()
        if not state or state["stage"] not in ("proposed",
                                               "clone_failed"):
            return self._wrong_stage(state, "clone")
        dest = Path(state["clone_dir"])
        pick = state["pick"]
        if dest.is_dir() and any(dest.iterdir()):
            state["pre_existing_clone"] = True
            text = (f"Already have {pick['name']} at {dest} "
                    "(from an earlier pick), so no clone needed "
                    "and rollback won't delete it.")
        else:
            git = self.git_finder()
            if not git:
                return {"ok": False, "state": state,
                        "text": "Git isn't installed yet — say "
                                "“install git”, then “approve "
                                "upgrade” again."}
            dest.parent.mkdir(parents=True, exist_ok=True)
            code, log = self.runner(
                [git, "clone", "--depth", "1",
                 f"https://github.com/{pick['name']}.git", str(dest)],
                cwd=str(self.folder), timeout=600)
            if code != 0:
                if dest.exists():
                    shutil.rmtree(dest, ignore_errors=True)
                state["stage"] = "clone_failed"
                self._save(state)
                self.journal("clone_failed", _tail(log, 2), state)
                return {"ok": False, "state": state,
                        "text": f"Clone of {pick['name']} failed:\n"
                                + _tail(log)
                                + "\nNothing installed. “approve "
                                  "upgrade” retries, “reject "
                                  "upgrade” passes."}
            state["pre_existing_clone"] = False
            state["artifacts"] = [str(dest)]
            text = f"Cloned {pick['name']} to {dest}."
        readme = find_readme(dest)
        setup = extract_setup_commands(
            readme.read_text(encoding="utf-8", errors="ignore")
            if readme else "")
        setup["readme"] = str(readme) if readme else None
        state["setup"] = setup
        state["stage"] = "cloned"
        self._save(state)
        self.journal("cloned",
                     f"{len(setup['allowed'])} runnable setup "
                     f"steps, {len(setup['manual'])} manual",
                     state)
        return {"ok": True, "state": state,
                "text": text + "\nI have NOT run any of its code.\n"
                        + self._setup_text(state)}

    def _setup_text(self, state: dict) -> str:
        setup = state.get("setup") or {}
        lines = []
        if state.get("tool_setup"):
            lines.append("Tool-library setup note: "
                         + state["tool_setup"])
        allowed = setup.get("allowed") or []
        if allowed:
            lines.append("README setup steps I can run for you "
                         "(allow-listed, no shell, pip goes into "
                         f"a {VENV_NAME} venv inside the clone, "
                         "npm with --ignore-scripts):")
            for i, step in enumerate(allowed, 1):
                mark = "✅ done" if step.get("done") else "⬜"
                lines.append(f"{i}. {mark} {step['raw']}")
        else:
            lines.append("Its README has no setup steps I'm "
                         "allowed to run — this would be a "
                         "clone-only upgrade unless you run "
                         "setup yourself.")
        manual = setup.get("manual") or []
        if manual:
            lines.append("Steps I will NOT run (yours to run "
                         "manually if you want them):")
            lines += [f"• {raw}" for raw in manual]
        lines.append(
            "Next, only if you say so: “run setup” runs the "
            "allow-listed steps (I ask first, back up my config, "
            "and test before/after), “run setup step N” runs one, "
            "“skip setup” keeps it clone-only, “rollback "
            "upgrade” removes it.")
        return "\n".join(lines)

    # -- stage: install / setup ---------------------------------------------
    def _venv_python(self, clone_dir: Path) -> Path:
        if os.name == "nt":
            return clone_dir / VENV_NAME / "Scripts" / "python.exe"
        return clone_dir / VENV_NAME / "bin" / "python"

    def _snapshot_subdirs(self, state: dict) -> None:
        dest = Path(state["clone_dir"])
        state["pre_existing_subdirs"] = [
            name for name in (VENV_NAME, "node_modules", ".venv")
            if (dest / name).exists()]

    def _record_new_subdirs(self, state: dict) -> None:
        dest = Path(state["clone_dir"])
        for name in (VENV_NAME, "node_modules", ".venv"):
            path = dest / name
            if path.exists() \
                    and name not in state["pre_existing_subdirs"] \
                    and str(path) not in state["artifacts"] \
                    and str(dest) not in state["artifacts"]:
                state["artifacts"].append(str(path))

    def _run_step(self, state: dict, step: dict) -> tuple[int, str]:
        dest = Path(state["clone_dir"])
        kind = step["kind"]
        if kind == "venv":
            if self._venv_python(dest).exists():
                return 0, f"{VENV_NAME} already exists"
            return self.runner(
                [sys.executable, "-m", "venv", str(dest / VENV_NAME)],
                cwd=str(dest), timeout=300)
        if kind == "pip":
            venv_py = self._venv_python(dest)
            if not venv_py.exists():
                code, log = self._run_step(
                    state, {"kind": "venv", "raw": "venv", "args": []})
                if code != 0:
                    return code, "venv creation failed: " + _tail(log)
            return self.runner(
                [str(venv_py), "-m", "pip", "install"] + step["args"],
                cwd=str(dest), timeout=900)
        if kind == "npm":
            return self.runner(
                ["npm"] + step["args"] + ["--ignore-scripts"],
                cwd=str(dest), timeout=900)
        if kind == "git_submodule":
            git = self.git_finder() or "git"
            return self.runner(
                [git, "submodule", "update", "--init"] + step["args"],
                cwd=str(dest), timeout=600)
        return 1, f"step kind {kind} is not allow-listed"

    def install(self, step_numbers: list[int] | None = None) -> dict:
        """Run approved setup steps between baseline/post test gates.

        step_numbers None = all remaining; otherwise 1-based steps.
        """
        state = self.load()
        if not state or state["stage"] not in ("cloned",
                                               "install_failed"):
            return self._wrong_stage(state, "install")
        allowed = state["setup"]["allowed"]
        if step_numbers is None:
            chosen = [s for s in allowed if not s.get("done")]
        else:
            chosen = []
            for n in step_numbers:
                if not 1 <= n <= len(allowed):
                    return {"ok": False, "state": state,
                            "text": f"Setup only has {len(allowed)} "
                                    f"runnable steps — pick 1 to "
                                    f"{len(allowed)}."}
                if not allowed[n - 1].get("done"):
                    chosen.append(allowed[n - 1])
        if not chosen:
            return {"ok": False, "state": state,
                    "text": "No runnable setup steps left. "
                            "“skip setup” finishes clone-only, or "
                            "“rollback upgrade” removes it.\n"
                            + self._setup_text(state)}
        self._ensure_backup(state)
        self._snapshot_subdirs(state)
        if not state.get("baseline_test"):
            baseline = self.test_runner()
            state["baseline_test"] = baseline
            self._save(state)
            self.journal("baseline_test",
                         "passed" if baseline["ok"] else "FAILED",
                         state)
            if not baseline["ok"]:
                state["stage"] = "baseline_failed"
                self._save(state)
                return {"ok": False, "state": state,
                        "text": "Baseline test gate failed BEFORE "
                                "install, so I installed nothing — "
                                "this breakage predates the "
                                "upgrade:\n"
                                + "\n".join(baseline["lines"])
                                + "\n“keep upgrade” keeps the "
                                  "clone uninstalled, “rollback "
                                  "upgrade” removes it."}
        lines = [f"Config backed up to {state['backup_dir']}."]
        for step in chosen:
            code, log = self._run_step(state, step)
            self._record_new_subdirs(state)
            if code != 0:
                restored = self._restore_backup(state)
                state["stage"] = "install_failed"
                self._save(state)
                self.journal("install_failed",
                             f"{step['raw']}: {_tail(log, 2)}", state)
                return {"ok": False, "state": state,
                        "text": "\n".join(lines)
                                + f"\nSetup step failed: "
                                  f"{step['raw']}\n{_tail(log)}"
                                + "\nI auto-restored my config "
                                  f"backup ({len(restored)} files). "
                                  "“run setup” retries the "
                                  "remaining steps, “rollback "
                                  "upgrade” removes the clone and "
                                  "anything it installed."}
            step["done"] = True
            lines.append(f"✅ {step['raw']}")
            self._save(state)
            self.journal("setup_step_done", step["raw"], state)
        remaining = [s for s in allowed if not s.get("done")]
        if remaining:
            self._save(state)
            return {"ok": True, "state": state,
                    "text": "\n".join(lines)
                            + f"\n{len(remaining)} setup step(s) "
                              "left. “run setup” continues, "
                              "“rollback upgrade” undoes it."}
        return self._post_test(state, lines)

    def skip_setup(self) -> dict:
        state = self.load()
        if not state or state["stage"] not in ("cloned",
                                               "install_failed"):
            return self._wrong_stage(state, "skip setup")
        self._ensure_backup(state)
        self._snapshot_subdirs(state)
        if not state.get("baseline_test"):
            state["baseline_test"] = self.test_runner()
            self.journal("baseline_test",
                         "passed" if state["baseline_test"]["ok"]
                         else "FAILED", state)
            if not state["baseline_test"]["ok"]:
                state["stage"] = "baseline_failed"
                self._save(state)
                return {"ok": False, "state": state,
                        "text": "Baseline test gate failed, so I "
                                "changed nothing — this breakage "
                                "predates the upgrade:\n"
                                + "\n".join(
                                    state["baseline_test"]["lines"])
                                + "\n“keep upgrade” keeps the "
                                  "clone uninstalled, “rollback "
                                  "upgrade” removes it."}
        self.journal("setup_skipped", "clone-only", state)
        return self._post_test(
            state, ["Setup skipped — clone-only upgrade.",
                    f"Config backed up to {state['backup_dir']}."])

    def _post_test(self, state: dict, lines: list[str]) -> dict:
        post = self.test_runner()
        state["post_test"] = post
        baseline_ok = bool((state.get("baseline_test") or {})
                           .get("ok", True))
        self.journal("post_test",
                     "passed" if post["ok"] else "FAILED", state)
        if post["ok"] or not baseline_ok:
            # Baseline already broken + post no worse is reported
            # honestly rather than blamed on the upgrade; Cat
            # still decides keep/rollback.
            state["stage"] = "awaiting_keep"
            self._save(state)
            verdict = ("Test gate passed" if post["ok"] else
                       "Test gate still failing exactly as at "
                       "baseline (pre-existing, not caused by "
                       "this upgrade)")
            return {"ok": True, "state": state,
                    "text": "\n".join(lines)
                            + f"\n{verdict}: "
                            + "; ".join(post["lines"])
                            + "\nYour call: “keep upgrade” or "
                              "“rollback upgrade” (removes the "
                              "clone/artifacts, restores my "
                              "config backup)."}
        restored = self._restore_backup(state)
        state["stage"] = "awaiting_rollback"
        self._save(state)
        return {"ok": False, "state": state,
                "text": "\n".join(lines)
                        + "\nPost-install test gate FAILED: "
                        + "; ".join(post["lines"])
                        + f"\nI already auto-restored my config "
                          f"backup ({len(restored)} files). Say "
                          "“rollback upgrade” and I'll remove "
                          "the clone and anything it installed."}

    # -- stage: keep / rollback / reject --------------------------------------
    def keep(self) -> dict:
        state = self.load()
        if not state or state["stage"] not in ("awaiting_keep",
                                               "baseline_failed"):
            return self._wrong_stage(state, "keep")
        state["stage"] = "kept"
        self._save(state)
        self.journal("kept", state["clone_dir"], state)
        return {"ok": True, "state": state,
                "text": f"Kept {state['pick']['name']} at "
                        f"{state['clone_dir']}. "
                        + (f"My pre-install config backup stays "
                           f"at {state['backup_dir']} if we ever "
                           "need it. " if state.get("backup_dir")
                           else "")
                        + "“propose an upgrade” starts the next "
                          "one when you're ready."}

    def rollback(self) -> dict:
        state = self.load()
        if not state or state["stage"] in TERMINAL_STAGES:
            return self._wrong_stage(state, "rollback")
        removed, kept = [], []
        for raw_path in sorted(state.get("artifacts") or [],
                               key=len, reverse=True):
            path = Path(raw_path)
            # Only ever delete inside her own data folder's
            # repos/tools, and only paths this upgrade recorded.
            try:
                rel = path.resolve().relative_to(
                    self.folder.resolve())
            except Exception:
                kept.append(f"{path} (outside my folder — left alone)")
                continue
            if not rel.parts or rel.parts[0] not in ("repos", "tools"):
                kept.append(f"{path} (not a clone/tool path — "
                            "left alone)")
                continue
            if path.exists():
                shutil.rmtree(path, ignore_errors=True)
                removed.append(str(path))
        if state.get("pre_existing_clone"):
            kept.append(f"{state['clone_dir']} (existed before "
                        "this upgrade — kept)")
        restored = self._restore_backup(state)
        state["stage"] = "rolled_back"
        self._save(state)
        self.journal("rolled_back",
                     f"removed {len(removed)}, restored "
                     f"{len(restored)} config files", state)
        lines = [f"Rolled back {state['pick']['name']}."]
        lines.append("Removed: " + (", ".join(removed)
                                    if removed else "nothing "
                                    "this upgrade created"))
        if kept:
            lines.append("Kept: " + "; ".join(kept))
        lines.append("Config restored: "
                     + (", ".join(restored) if restored
                        else "no backup had been taken yet"))
        lines.append("“propose an upgrade” picks a different one "
                     "next time — this repo won't be re-proposed.")
        return {"ok": True, "state": state, "text": "\n".join(lines)}

    def reject(self) -> dict:
        state = self.load()
        if not state or state["stage"] not in ("proposed",
                                               "clone_failed"):
            if state and state["stage"] not in TERMINAL_STAGES:
                return {"ok": False, "state": state,
                        "text": "It's already cloned, so rejecting "
                                "isn't enough — say “rollback "
                                "upgrade” and I'll remove it and "
                                "restore my config."}
            return self._wrong_stage(state, "reject")
        state["stage"] = "rejected"
        self._save(state)
        self.journal("rejected", "", state)
        return {"ok": True, "state": state,
                "text": f"Passed on {state['pick']['name']} — "
                        "nothing cloned, nothing run. “propose "
                        "an upgrade” picks a different one."}

    def _wrong_stage(self, state: dict | None, verb: str) -> dict:
        if state is None:
            text = (f"Nothing to {verb} — no upgrade proposal "
                    "yet. Say “propose an upgrade”.")
        elif state["stage"] in TERMINAL_STAGES:
            text = (f"That upgrade is already "
                    f"{STAGE_LABELS[state['stage']]} "
                    f"({state['pick']['name']}). “propose an "
                    "upgrade” starts a new one.")
        else:
            text = (f"Can't {verb} yet — {self._describe(state)}. "
                    f"Next: {self._next_step(state)}")
        return {"ok": False, "state": state, "text": text}
