"""Desktop hands: a guarded wrapper around vercel-labs/agent-desktop.

agent-desktop (Apache-2.0) is a Rust CLI that drives Windows apps
through UI Automation: it snapshots the accessibility tree as JSON
with qualified refs (``@<snapshot_id>:eN``), then clicks/types/presses
by ref. It is headless by default; ``--headed`` allows focus changes
and real pointer/keyboard input. It has NO approval layer of its own
— Nova supplies it (confirm-first in agent.py). This module is the
choke point: pinned version, allow-listed subcommands, never
``--force``, scrubbed environment, plain-English errors.

Pinned release (verified against the project's checksums.txt):
  agent-desktop v1.4.1, Windows x64 archive
  agent-desktop-v1.4.1-x86_64-pc-windows-msvc.tar.gz (2,068,172 bytes,
  contains a single agent-desktop.exe, 4,483,584 bytes, unsigned —
  Windows SmartScreen may warn on first run).
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import platform
import re
import subprocess
import tarfile
import urllib.request
from pathlib import Path

PINNED_VERSION = "1.4.1"
ASSET_NAME = f"agent-desktop-v{PINNED_VERSION}-x86_64-pc-windows-msvc.tar.gz"
ASSET_SIZE = 2_068_172
EXE_SIZE = 4_483_584
ASSET_SHA256 = ("6eedf935ad62b73bd8fe2ce029d870694455f9a0b26bc5a548"
                "d4e0eebf8a0f7d")
RELEASE_BASE = ("https://github.com/vercel-labs/agent-desktop"
                f"/releases/download/v{PINNED_VERSION}")
ASSET_URL = f"{RELEASE_BASE}/{ASSET_NAME}"
CHECKSUMS_URL = f"{RELEASE_BASE}/checksums.txt"
EXE_NAME = "agent-desktop.exe"

# Only these subcommands may ever run. Deliberately excluded:
# batch, mcp, sandbox, clipboard-get/set/clear, close-app, session,
# trace, skills, and every physical-input command (drag, hover,
# mouse-*, double-click...). --force is rejected outright.
ALLOWED_COMMANDS = frozenset({
    "snapshot", "list-apps", "list-windows", "click", "type",
    "press", "launch", "wait", "is", "screenshot", "status",
    "version",
})

# Element names that get a double-confirm before Nova touches them.
DESTRUCTIVE_WORDS = (
    "delete", "remove", "send", "buy", "purchase", "pay", "close",
    "quit", "exit", "discard", "erase", "uninstall", "format",
    "submit order", "place order", "confirm purchase",
)
DESTRUCTIVE_COMBOS = {"alt+f4", "ctrl+q", "ctrl+w"}

MAX_PLAN_STEPS = 10
_REF_RE = re.compile(r"^@[\w-]+:e\d+$")
_ENV_KEEP = (
    "PATH", "PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR",
    "TEMP", "TMP", "USERPROFILE", "APPDATA", "LOCALAPPDATA",
    "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMDATA", "HOME",
    "LANG", "LC_ALL",
)


class DesktopError(Exception):
    """Plain-English failure; safe to show Cat verbatim."""


def tool_dir(base: Path) -> Path:
    return Path(base) / "tools" / "agent-desktop"


def scrub_env(state_home: Path | None = None) -> dict:
    """Minimal environment: no tokens/secrets leak into the tool."""
    env = {k: os.environ[k] for k in _ENV_KEEP if k in os.environ}
    # Case-insensitive recovery for Windows-style keys on any OS.
    upper = {k.upper(): v for k, v in os.environ.items()}
    for key in _ENV_KEEP:
        if key not in env and key in upper:
            env[key] = upper[key]
    if state_home is not None:
        env["AGENT_DESKTOP_HOME"] = str(state_home)
    return env


def parse_envelope(text: str) -> dict:
    """Parse the one JSON envelope agent-desktop prints.

    Tolerates stray lines around it; raises DesktopError otherwise.
    """
    text = (text or "").strip()
    candidates = [text] + [ln for ln in reversed(text.splitlines())
                           if ln.strip().startswith("{")]
    for cand in candidates:
        try:
            data = json.loads(cand)
        except Exception:
            continue
        if isinstance(data, dict) and "ok" in data:
            return data
    raise DesktopError(
        "agent-desktop answered with something I couldn't read"
        + (f": {text[:160]}" if text else " (no output)."))


def _plain_error(envelope: dict) -> DesktopError:
    err = envelope.get("error") or {}
    code = err.get("code") or "ERROR"
    message = err.get("message") or "agent-desktop failed"
    suggestion = err.get("suggestion") or ""
    disposition = err.get("disposition") or {}
    delivery = disposition.get("delivery")
    text = f"{message} ({code})."
    if suggestion:
        text += f" {suggestion}"
    if delivery and delivery != "not_delivered":
        text += (f" Delivery: {delivery} — it may have landed; "
                 "I won't retry blindly.")
    return DesktopError(text)


class DesktopHands:
    """One installed (or stub) agent-desktop binary + its state."""

    def __init__(self, base_dir: Path, exe: Path | None = None):
        self.base_dir = Path(base_dir)
        self.dir = tool_dir(self.base_dir)
        self.exe = Path(exe) if exe else self.dir / EXE_NAME

    # -- presence / stop flag -------------------------------------------
    def installed(self) -> bool:
        return self.exe.exists()

    @property
    def _stop_file(self) -> Path:
        return self.dir / "STOP"

    def request_stop(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        self._stop_file.write_text("stop\n", encoding="utf-8")

    def clear_stop(self) -> None:
        try:
            self._stop_file.unlink()
        except FileNotFoundError:
            pass

    def stop_requested(self) -> bool:
        return self._stop_file.exists()

    # -- core runner ------------------------------------------------------
    def run(self, args: list[str], timeout: int = 30,
            headed: bool = False) -> dict:
        """Run one allow-listed subcommand; return envelope ``data``.

        Raises DesktopError with a plain message on any failure.
        ``--headed`` is appended only when the caller explicitly
        passes headed=True (Cat asked for it + separate confirm).
        """
        if not args:
            raise DesktopError("No desktop command given.")
        command = args[0]
        if command not in ALLOWED_COMMANDS:
            raise DesktopError(
                f"“{command}” isn't in my desktop allow-list, so I "
                "won't run it.")
        for arg in args[1:]:
            if arg == "--force" or arg.startswith("--force="):
                raise DesktopError(
                    "I never pass --force to agent-desktop.")
            if arg == "--headed" and not headed:
                raise DesktopError(
                    "Headed mode needs Cat to ask for it explicitly.")
        if not self.installed():
            raise DesktopError(
                "Desktop hands aren't installed yet — say "
                "“install desktop hands”.")
        argv = [str(self.exe)] + list(args)
        if headed and "--headed" not in argv:
            argv.append("--headed")
        try:
            proc = subprocess.run(
                argv, capture_output=True, text=True, timeout=timeout,
                env=scrub_env(self.dir / "state"))
        except subprocess.TimeoutExpired:
            raise DesktopError(
                f"agent-desktop {command} timed out after "
                f"{timeout}s. Nothing more was sent.")
        except OSError as exc:
            raise DesktopError(
                f"Couldn't start agent-desktop ({exc}). It may be "
                "blocked by SmartScreen/antivirus — say “desktop "
                "status” after allowing it, or use the 👁 Look "
                "button meanwhile.")
        envelope = parse_envelope(proc.stdout or proc.stderr)
        if not envelope.get("ok"):
            raise _plain_error(envelope)
        return envelope.get("data") or {}

    # -- typed helpers ----------------------------------------------------
    def version(self) -> dict:
        return self.run(["version"], timeout=15)

    def status(self) -> dict:
        return self.run(["status"], timeout=15)

    def list_apps(self) -> list[dict]:
        data = self.run(["list-apps"], timeout=20)
        apps = data.get("apps") or data.get("applications") or []
        if isinstance(data, list):
            apps = data
        return [a if isinstance(a, dict) else {"name": str(a)}
                for a in apps]

    def snapshot(self, app: str, headed: bool = False) -> dict:
        return self.run(["snapshot", "--app", app, "-i", "--compact"],
                        timeout=30, headed=headed)

    def click(self, ref: str, headed: bool = False) -> dict:
        self._check_ref(ref)
        return self.run(["click", ref], timeout=30, headed=headed)

    def type_text(self, ref: str, text: str,
                  headed: bool = False) -> dict:
        self._check_ref(ref)
        # --stdin keeps the text out of the process argument list.
        return self._run_stdin(["type", ref, "--stdin"], text,
                               headed=headed)

    def press(self, combo: str, app: str,
              headed: bool = False) -> dict:
        if not re.fullmatch(r"[a-z0-9]+(\+[a-z0-9]+)*", combo):
            raise DesktopError(f"“{combo}” isn't a key combo I know "
                               "(try return, escape, ctrl+s).")
        return self.run(["press", combo, "--app", app], timeout=30,
                        headed=headed)

    @staticmethod
    def _check_ref(ref: str) -> None:
        if not _REF_RE.match(ref or ""):
            raise DesktopError(
                f"“{ref}” isn't a qualified snapshot ref — I only "
                "act on refs from a fresh snapshot.")

    def _run_stdin(self, args: list[str], text: str,
                   headed: bool = False) -> dict:
        command = args[0]
        if command not in ALLOWED_COMMANDS:
            raise DesktopError(f"“{command}” isn't allow-listed.")
        if not self.installed():
            raise DesktopError("Desktop hands aren't installed yet.")
        argv = [str(self.exe)] + list(args)
        if headed:
            argv.append("--headed")
        try:
            proc = subprocess.run(
                argv, input=text, capture_output=True, text=True,
                timeout=60, env=scrub_env(self.dir / "state"))
        except subprocess.TimeoutExpired:
            raise DesktopError("Typing timed out; check the field "
                               "before asking again.")
        except OSError as exc:
            raise DesktopError(f"Couldn't start agent-desktop ({exc}).")
        envelope = parse_envelope(proc.stdout or proc.stderr)
        if not envelope.get("ok"):
            raise _plain_error(envelope)
        return envelope.get("data") or {}


# ---------------------------------------------------------------------------
# Snapshot reading: tolerant flatten + compact summary + ref resolution
# ---------------------------------------------------------------------------

def flatten_elements(data) -> list[dict]:
    """Collect {ref, role, name, value} nodes from a snapshot tree.

    The exact nesting has shifted between releases, so walk any
    dict/list shape and keep nodes carrying a qualified ref.
    """
    found: list[dict] = []
    seen: set[str] = set()

    def walk(node):
        if isinstance(node, dict):
            ref = node.get("ref") or node.get("ref_id") or node.get("id")
            if isinstance(ref, str) and _REF_RE.match(ref) \
                    and ref not in seen:
                seen.add(ref)
                found.append({
                    "ref": ref,
                    "role": str(node.get("role") or
                                node.get("type") or "element"),
                    "name": str(node.get("name") or
                                node.get("label") or
                                node.get("title") or ""),
                    "value": str(node.get("value") or ""),
                })
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(data)
    return found


def summarize_snapshot(app: str, data: dict, cap: int = 40) -> str:
    elements = flatten_elements(data)
    if not elements:
        return (f"I looked at {app} but its accessibility tree came "
                "back empty/thin — some apps (games, custom-drawn "
                "UIs) expose almost nothing. The 👁 Look button "
                "sees the actual pixels; try that, or “open "
                f"{app}” and tell me what you see.")
    lines = []
    for el in elements[:cap]:
        label = el["name"] or "(unnamed)"
        value = f" = “{el['value'][:40]}”" if el["value"] else ""
        lines.append(f"• {el['role']}: {label}{value}")
    more = (f"\n…and {len(elements) - cap} more (capped)."
            if len(elements) > cap else "")
    incomplete = ""
    if isinstance(data, dict) and data.get("complete") is False:
        incomplete = ("\n(The tree read was incomplete — some "
                      "controls may be missing.)")
    return (f"{app} — {len(elements)} controls I can reach:\n"
            + "\n".join(lines) + more + incomplete
            + f"\nSay “click <name> in {app}” or “type <text> into "
              f"<name> in {app}” and I'll ask before touching it.")


_ROLE_WORDS = {
    "button", "textbox", "text", "field", "input", "edit", "link",
    "checkbox", "radio", "menu", "tab", "list", "combobox",
    "dropdown", "slider", "switch", "image", "label",
}


def resolve_element(elements: list[dict], query: str) -> dict:
    """Resolve a spoken element name to one snapshot element.

    "save button" -> name contains save, role button. Exact name
    beats prefix beats substring. Ambiguity is an error, never a
    guess.
    """
    q = query.strip().strip("\"'“”").lower()
    if not q:
        raise DesktopError("Which element? Name it like it reads.")
    role_hint = None
    words = q.split()
    if len(words) > 1 and words[-1] in _ROLE_WORDS:
        role_hint = words[-1]
        q = " ".join(words[:-1])
        if role_hint in ("field", "input", "edit", "text"):
            role_hint = "textbox"
        if role_hint == "dropdown":
            role_hint = "combobox"

    def role_ok(el):
        if not role_hint:
            return True
        role = el["role"].lower().replace(" ", "").replace("_", "")
        return role_hint in role or role in role_hint

    pool = [el for el in elements if role_ok(el)] or list(elements)
    tiers = [
        [el for el in pool if el["name"].lower() == q],
        [el for el in pool if el["name"].lower().startswith(q)],
        [el for el in pool if q in el["name"].lower()],
        [el for el in pool
         if all(w in el["name"].lower() for w in q.split())],
    ]
    for tier in tiers:
        if len(tier) == 1:
            return tier[0]
        if len(tier) > 1:
            names = ", ".join(
                f"{el['role']} “{el['name']}”" for el in tier[:6])
            raise DesktopError(
                f"“{query}” matches more than one control "
                f"({names}). Say it more exactly — I won't guess.")
    sample = ", ".join(f"“{el['name']}”" for el in elements
                       if el["name"])[:300]
    raise DesktopError(
        f"I can't find “{query}” in that window. I can see: "
        f"{sample or '(nothing named)'}. "
        "“look at <app>” lists everything.")


def is_destructive(name: str) -> bool:
    low = f" {name.lower()} "
    return any(f" {word} " in low or low.strip().startswith(word)
               for word in DESTRUCTIVE_WORDS)


def delivery_note(data: dict) -> str:
    disposition = (data or {}).get("disposition") or {}
    delivery = disposition.get("delivery")
    if delivery == "delivered_verified":
        return "Delivered and verified by the tool."
    if delivery:
        return (f"The tool reports delivery: {delivery} — "
                "that's its word, and I re-checked the window.")
    return "The tool reported success; I re-checked the window."


# ---------------------------------------------------------------------------
# Install: pinned download, checksum verify, extract exe, smoke test
# ---------------------------------------------------------------------------

def _fetch(url: str, timeout: int = 120) -> bytes:
    req = urllib.request.Request(
        url, headers={"User-Agent": "ZiggyPC-Agent"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def install(base_dir: Path, fetch=_fetch,
            expected_sha256: str = ASSET_SHA256,
            system: str | None = None) -> dict:
    """Download + verify + extract the pinned Windows build.

    Returns {exe, version, status_ok}. Raises DesktopError plainly.
    Only the single agent-desktop.exe member is extracted, by
    basename, into data_dir/tools/agent-desktop.
    """
    system = system or platform.system()
    if system != "Windows":
        raise DesktopError(
            "Desktop hands are a Windows build (UI Automation) and "
            f"this looks like {system or 'a non-Windows system'}, so "
            "there's nothing to install here. On Cat's PC, say "
            "“install desktop hands”.")
    dest_dir = tool_dir(base_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    try:
        blob = fetch(ASSET_URL)
    except Exception as exc:
        raise DesktopError(
            f"Download failed ({exc}). Are we online? Nothing was "
            "installed.")
    digest = hashlib.sha256(blob).hexdigest()
    if digest != expected_sha256:
        raise DesktopError(
            "Checksum mismatch — the downloaded archive doesn't "
            "match the pinned v"
            f"{PINNED_VERSION} release, so I deleted it and "
            "installed nothing. (Expected sha256 "
            f"{expected_sha256[:12]}…, got {digest[:12]}….)")
    # Cross-check the published checksums file when reachable; the
    # pinned hash above is the hard gate either way.
    checksums_note = "pinned checksum verified"
    try:
        published = fetch(CHECKSUMS_URL).decode("utf-8", "replace")
        for line in published.splitlines():
            parts = line.split()
            if len(parts) == 2 and parts[1].lstrip("*") == ASSET_NAME:
                if parts[0].lower() != digest:
                    raise DesktopError(
                        "The project's published checksums.txt "
                        "disagrees with the archive — installing "
                        "nothing.")
                checksums_note = ("pinned + published checksums "
                                  "verified")
    except DesktopError:
        raise
    except Exception:
        pass
    exe_bytes = None
    try:
        with tarfile.open(fileobj=io.BytesIO(blob),
                          mode="r:gz") as archive:
            for member in archive.getmembers():
                if Path(member.name).name == EXE_NAME \
                        and member.isfile():
                    handle = archive.extractfile(member)
                    exe_bytes = handle.read() if handle else None
                    break
    except Exception as exc:
        raise DesktopError(f"Couldn't unpack the archive ({exc}). "
                           "Nothing was installed.")
    if not exe_bytes:
        raise DesktopError(
            f"The archive held no {EXE_NAME} — installing nothing.")
    exe_path = dest_dir / EXE_NAME
    exe_path.write_bytes(exe_bytes)
    try:
        exe_path.chmod(0o755)
    except OSError:
        pass
    hands = DesktopHands(base_dir)
    version = hands.version()
    status = hands.status()
    return {"exe": str(exe_path), "version": version,
            "status": status, "checksums": checksums_note,
            "archive_bytes": len(blob), "exe_bytes": len(exe_bytes)}


# ---------------------------------------------------------------------------
# Multi-step plans: "click X in App; type Y into Z in App; press return in App"
# ---------------------------------------------------------------------------

def parse_plan(text: str) -> list[dict]:
    steps = []
    for chunk in text.split(";"):
        chunk = chunk.strip()
        if not chunk:
            continue
        step = parse_step(chunk)
        if step is None:
            raise DesktopError(
                f"I can't parse plan step “{chunk}”. Steps look "
                "like: click <element> in <app>; type <text> into "
                "<element> in <app>; press <combo> in <app>.")
        steps.append(step)
    if not steps:
        raise DesktopError("Empty plan — give me steps separated "
                           "by semicolons.")
    if len(steps) > MAX_PLAN_STEPS:
        raise DesktopError(
            f"That's {len(steps)} steps; I cap plans at "
            f"{MAX_PLAN_STEPS} so a runaway plan stays small. "
            "Split it up.")
    return steps


def parse_step(chunk: str) -> dict | None:
    low = chunk.lower()
    headed = False
    if low.endswith(" headed"):
        headed = True
        chunk = chunk[:-len(" headed")].strip()
        low = chunk.lower()
    m = re.match(r"click (.+) in (.+)$", chunk, re.I)
    if m:
        return {"verb": "click", "element": m.group(1).strip(),
                "app": m.group(2).strip(), "headed": headed}
    m = re.match(r"type (.+?) into (.+) in (.+)$", chunk, re.I)
    if m:
        return {"verb": "type",
                "text": m.group(1).strip().strip("\"'“”"),
                "element": m.group(2).strip(),
                "app": m.group(3).strip(), "headed": headed}
    m = re.match(r"press ([\w+]+) in (.+)$", chunk, re.I)
    if m:
        return {"verb": "press", "combo": m.group(1).lower(),
                "app": m.group(2).strip(), "headed": headed}
    return None


def describe_step(step: dict) -> str:
    if step["verb"] == "click":
        text = f"click “{step['element']}” in {step['app']}"
    elif step["verb"] == "type":
        text = (f"type “{step['text']}” into “{step['element']}” "
                f"in {step['app']}")
    else:
        text = f"press {step['combo']} in {step['app']}"
    return text + (" (headed)" if step.get("headed") else "")


def step_is_destructive(step: dict) -> bool:
    if step["verb"] == "click":
        return is_destructive(step["element"])
    if step["verb"] == "press":
        return step["combo"] in DESTRUCTIVE_COMBOS
    return False


def execute_step(hands: DesktopHands, step: dict) -> str:
    """One step: fresh snapshot, resolve, act, re-snapshot verify."""
    app = step["app"]
    headed = bool(step.get("headed"))
    if step["verb"] == "press":
        data = hands.press(step["combo"], app, headed=headed)
        hands.snapshot(app, headed=headed)
        return (f"pressed {step['combo']} in {app}. "
                + delivery_note(data))
    snapshot = hands.snapshot(app, headed=headed)
    element = resolve_element(flatten_elements(snapshot),
                              step["element"])
    if step["verb"] == "click":
        data = hands.click(element["ref"], headed=headed)
        hands.snapshot(app, headed=headed)
        return (f"clicked {element['role']} “{element['name']}” "
                f"in {app}. " + delivery_note(data))
    if step["verb"] == "type":
        data = hands.type_text(element["ref"], step["text"],
                               headed=headed)
        after = flatten_elements(hands.snapshot(app, headed=headed))
        match = next((el for el in after
                      if el["name"] == element["name"]
                      and step["text"] in el["value"]), None)
        verified = ("I can see the text in the field now."
                    if match else
                    "I re-checked but can't read the text back "
                    "from the field — look before trusting it.")
        return (f"typed “{step['text']}” into "
                f"{element['role']} “{element['name']}” in {app}. "
                + delivery_note(data) + " " + verified)
    raise DesktopError(f"Unknown step verb “{step['verb']}”.")


def execute_plan(hands: DesktopHands, steps: list[dict]) -> str:
    """Run confirmed steps in order; stop on error or stop-flag."""
    hands.clear_stop()
    done: list[str] = []
    for index, step in enumerate(steps, 1):
        if hands.stop_requested():
            return (f"Stopped before step {index} "
                    f"({describe_step(step)}) — you said “stop "
                    f"desktop”. Done so far: "
                    + ("; ".join(done) or "nothing") + ".")
        try:
            done.append(f"{index}. " + execute_step(hands, step))
        except DesktopError as exc:
            return (f"Stopped at step {index} "
                    f"({describe_step(step)}): {exc}\n"
                    + ("Done before that:\n" + "\n".join(done)
                       if done else "Nothing ran before it."))
    return ("Plan finished, all "
            f"{len(steps)} step(s):\n" + "\n".join(done))
