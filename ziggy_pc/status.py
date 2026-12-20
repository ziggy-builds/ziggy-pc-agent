"""Working/idle status: one state machine Cat can actually see.

Born from a plain complaint: "i need a way to tell when its
working or just idle". Before this, long operations (LLM stream,
Blender render, clone, install) looked exactly like a frozen or
idle window, and Nova narrating "Working on it…" was the only
signal — the same narration she used to fake.

Design:
- Every long operation runs inside ``STATUS.task(state, label)``;
  try/finally guarantees the state resets to Idle even on crash.
- Tasks stack (speech can overlap thinking, a check-in can land
  mid-build). The pill shows the highest-priority task; the
  ``status`` command lists all of them.
- Each task heartbeats (LLM tokens, synth chunks, steps). If no
  heartbeat lands within the state's budget, the snapshot reports
  STALLED with the last step instead of spinning forever.
- Errors flash as their own state for a few seconds, then Idle.
- Pure logic + injectable clock: unit-testable without the GUI.
  The window polls ``snapshot()`` and renders pill/ring/title.
"""
from __future__ import annotations

import threading
import time
from contextlib import contextmanager

# state -> (pill label, colour, priority, stall budget seconds)
# Priority: higher wins the pill when tasks overlap. Waiting and
# Error outrank everything — they need Cat, not patience.
STATES = {
    "idle":       ("Idle", "#22c55e", 0, None),
    "speaking":   ("Speaking", "#d99a2b", 10, 90),
    "thinking":   ("Thinking", "#14b8a6", 20, 60),
    "searching":  ("Searching GitHub", "#38bdf8", 30, 90),
    "checking":   ("Checking for updates", "#38bdf8", 30, 120),
    "testing":    ("Self-testing", "#a3e635", 35, 180),
    "listening":  ("Listening", "#c084fc", 40, 30),
    "working":    ("Working", "#14b8a6", 45, 180),
    "desktop":    ("Desktop action", "#f472b6", 50, 120),
    "cloning":    ("Cloning", "#22d3ee", 55, 180),
    "installing": ("Installing", "#a78bfa", 60, 300),
    "building":   ("Building in Blender", "#fb923c", 65, 240),
    "waiting":    ("Waiting for your confirm", "#fbbf24", 90, None),
    "error":      ("Error", "#ef4444", 100, None),
}

ERROR_FLASH_SECONDS = 8.0
SPINNER_FRAMES = ("◐", "◓", "◑", "◒")


def state_label(state: str) -> str:
    return STATES.get(state, STATES["working"])[0]


def state_color(state: str) -> str:
    return STATES.get(state, STATES["working"])[1]


def format_elapsed(seconds: float) -> str:
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f"{seconds}s"
    minutes, secs = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes}m {secs:02d}s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes:02d}m"


class _Task:
    __slots__ = ("id", "state", "label", "started", "heartbeat_at",
                 "step")

    def __init__(self, tid, state, label, now):
        self.id = tid
        self.state = state if state in STATES else "working"
        self.label = (label or state_label(self.state))[:90]
        self.started = now
        self.heartbeat_at = now
        self.step = ""


class StatusTracker:
    """Thread-safe stack of in-flight tasks + last outcome."""

    def __init__(self, clock=time.time):
        self._clock = clock
        self._lock = threading.Lock()
        self._tasks: dict[int, _Task] = {}
        self._next_id = 1
        self._error: tuple[str, float] | None = None  # (label, until)
        self.last_completed: dict | None = None

    # -- task lifecycle -------------------------------------------------
    def begin(self, state: str, label: str = "") -> int:
        now = self._clock()
        with self._lock:
            tid = self._next_id
            self._next_id += 1
            self._tasks[tid] = _Task(tid, state, label, now)
            return tid

    def heartbeat(self, step: str = "", tid: int | None = None) -> None:
        """Mark progress. Without tid, beats every live task —
        callers deep in a pipeline (LLM tokens, synth chunks)
        don't know which task they belong to, and any sign of
        life means the pipeline isn't stalled."""
        now = self._clock()
        with self._lock:
            targets = ([self._tasks[tid]] if tid in self._tasks
                       else list(self._tasks.values()))
            for task in targets:
                task.heartbeat_at = now
                if step:
                    task.step = step[:90]

    def end(self, tid: int, ok: bool = True,
            error: str = "") -> None:
        now = self._clock()
        with self._lock:
            task = self._tasks.pop(tid, None)
            if task is None:
                return
            self.last_completed = {
                "state": task.state, "label": task.label,
                "ok": bool(ok), "at": now,
                "seconds": round(now - task.started, 1),
            }
            if not ok:
                self._error = (
                    (error or task.label)[:90],
                    now + ERROR_FLASH_SECONDS)

    def flash_error(self, label: str) -> None:
        with self._lock:
            self._error = (label[:90],
                           self._clock() + ERROR_FLASH_SECONDS)
            self.last_completed = {
                "state": "error", "label": label[:90], "ok": False,
                "at": self._clock(), "seconds": 0}

    @contextmanager
    def task(self, state: str, label: str = ""):
        """Run a block as a visible task. Resets on success AND
        on exception (exception flashes Error, then re-raises)."""
        tid = self.begin(state, label)
        try:
            yield tid
        except BaseException as exc:
            self.end(tid, ok=False,
                     error=f"{label or state_label(state)}: {exc}")
            raise
        else:
            self.end(tid, ok=True)

    # -- reading ---------------------------------------------------------
    def _current_locked(self, now: float) -> _Task | None:
        if not self._tasks:
            return None
        return max(self._tasks.values(),
                   key=lambda t: (STATES[t.state][2], t.started))

    def snapshot(self, now: float | None = None) -> dict:
        """What the pill/ring/title render, right now."""
        now = self._clock() if now is None else now
        with self._lock:
            task = self._current_locked(now)
            error = self._error
            if error and now >= error[1]:
                self._error = None
                error = None
            last = dict(self.last_completed) \
                if self.last_completed else None
            active = len(self._tasks)
            if task is None and error:
                return {"state": "error", "label": error[0],
                        "step": "", "elapsed": 0.0, "stalled": False,
                        "active": 0, "last_completed": last,
                        "color": state_color("error"),
                        "title": f"[Error] {error[0]}"}
            if task is None:
                return {"state": "idle", "label": "Idle", "step": "",
                        "elapsed": 0.0, "stalled": False, "active": 0,
                        "last_completed": last,
                        "color": state_color("idle"),
                        "title": "[Idle]"}
            budget = STATES[task.state][3]
            stalled = budget is not None and \
                (now - task.heartbeat_at) > budget
            elapsed = now - task.started
            label = task.label
            title_state = state_label(task.state)
            title = (f"[Stalled: {title_state}] {label}"
                     if stalled else
                     f"[Working: {title_state}] {label}")
            return {"state": task.state, "label": label,
                    "step": task.step, "elapsed": elapsed,
                    "stalled": stalled, "active": active,
                    "last_completed": last,
                    "color": "#ef4444" if stalled
                    else state_color(task.state),
                    "title": title}

    def describe(self, now: float | None = None) -> str:
        """Plain-words status for the `status` command."""
        now = self._clock() if now is None else now
        snap = self.snapshot(now)
        with self._lock:
            tasks = sorted(self._tasks.values(),
                           key=lambda t: -STATES[t.state][2])
            rows = [(t.state, t.label, t.step,
                     now - t.started, now - t.heartbeat_at)
                    for t in tasks]
        if snap["state"] == "idle":
            line = "🟢 Idle — I'm not working on anything right now."
        elif snap["state"] == "error":
            line = f"🔴 Error — {snap['label']}"
        else:
            line = (f"{'⚠️ Stalled' if snap['stalled'] else '🔵 Working'}"
                    f" — {state_label(snap['state'])}: "
                    f"{snap['label']} "
                    f"({format_elapsed(snap['elapsed'])} so far"
                    + (f", last step: {snap['step']}"
                       if snap["step"] else "")
                    + (", no progress signal recently — it may be "
                       "stuck" if snap["stalled"] else "")
                    + ")")
            if len(rows) > 1:
                others = "; ".join(
                    f"{state_label(s)}: {lbl} "
                    f"({format_elapsed(el)})"
                    for s, lbl, _step, el, _hb in rows[1:])
                line += f"\nAlso running: {others}"
        last = snap["last_completed"]
        if last:
            ago = format_elapsed(now - last["at"])
            mark = "✅" if last["ok"] else "❌"
            line += (f"\nLast finished: {mark} {last['label']} "
                     f"({ago} ago"
                     + (f", took {format_elapsed(last['seconds'])}"
                        if last["seconds"] else "") + ")")
        return line

    def pill_text(self, now: float | None = None,
                  frame: int = 0) -> tuple[str, str]:
        """(text, colour) for the window status pill."""
        snap = self.snapshot(now)
        if snap["state"] == "idle":
            return "● Idle", snap["color"]
        if snap["state"] == "error":
            return f"● Error — {snap['label']}", snap["color"]
        spinner = SPINNER_FRAMES[frame % len(SPINNER_FRAMES)]
        text = (f"{spinner} {state_label(snap['state'])}: "
                f"{snap['label']} · "
                f"{format_elapsed(snap['elapsed'])}")
        if snap["step"]:
            text += f" · {snap['step']}"
        if snap["stalled"]:
            text = (f"⚠ Stalled — {state_label(snap['state'])}: "
                    f"{snap['label']} · "
                    f"{format_elapsed(snap['elapsed'])}"
                    + (f" · last step: {snap['step']}"
                       if snap["step"] else ""))
        if snap["active"] > 1:
            text += f" (+{snap['active'] - 1} more)"
        return text, snap["color"]


# The one tracker the whole app shares.
STATUS = StatusTracker()
