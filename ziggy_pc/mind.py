"""Nova's inner life: drives, bond, mood, soul, opinions, jobs, sessions.

Native, zero-dependency (stdlib only). Patterns borrowed from
hermes-desktop (MIT) — an editable SOUL.md persona file, bounded
memory budgets, persistent searchable sessions, cron-shaped jobs —
reimplemented here; no hermes code, no Electron. See
docs/personality.md. Drives/bond/mood persist in drives.json
(schema v2; v1 files migrate in place, state preserved), opinions
in opinions.json, jobs in jobs.json, chat in sessions.jsonl, and
the editable flavour layer in SOUL.md — all in the data folder.
The immutable core talk rules stay in code (agent.PERSONAS) and
always outrank SOUL.md.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from datetime import datetime, timedelta
from pathlib import Path

DRIVES = ("curiosity", "creativity", "social", "energy", "focus")
BASELINE = {"curiosity": 0.55, "creativity": 0.55, "social": 0.45,
            "energy": 0.65, "focus": 0.55}
SCHEMA_VERSION = 2

# Bounded-memory budgets (hermes MEMORY/USER pattern, native sizes).
NOTES_BUDGET = 2200        # chars of memory notes injected per chat
ABOUT_CAT_BUDGET = 1375    # chars of about-Cat facts/notes injected
SOUL_BUDGET = 2400         # chars of SOUL.md injected per chat

FACETS = {
    "builder": ("Builder facet: you are Nova the game-dev engineer. "
                "Concrete, technical, receipts-first. Talk builds, "
                "Blender, GitHub, code, and next steps."),
    "promo": ("Promo facet: you are Nova the GalaxyWrites host. "
              "Charismatic, tabletop-savvy, store-minded. Talk dice, "
              "solo RPGs, launches, and what sells."),
    "companion": ("Companion facet: you are Nova, Cat's resident alien "
                  "agent. Warm, witty, personal. Short replies, real "
                  "interest in what Cat is doing."),
}

_FACET_WORDS = {
    "builder": ("blender", "github", "code", "build", "bug", "game",
                "godot", "script", "repo", "commit", "render", "model",
                "texture", "rig", "animate", "python", "error", "fix"),
    "promo": ("payhip", "store", "sell", "promo", "post", "tiktok",
              "galaxywrites", "gravebound", "sovereign", "launch",
              "price", "marketing", "audience"),
}

_STOP = set("the a an and or of to in is it i you me my we what do "
            "does did about that this with for on at be are was were "
            "have has had can could would should".split())


def tokens(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9']+", (text or "").lower())
            if w not in _STOP and len(w) > 2}


def facet_for(text: str) -> str:
    t = text.lower()
    scores = {name: sum(w in t for w in words)
              for name, words in _FACET_WORDS.items()}
    best = max(scores, key=scores.get)
    return best if scores[best] > 0 else "companion"


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


# ---------------------------------------------------------------------------
# SOUL.md — editable flavour layer (core rules stay in code)
# ---------------------------------------------------------------------------

DEFAULT_SOUL = """# Nova's soul (editable)

This file is Nova's flavour layer: voice, tastes, opinion seeds.
Cat can edit it any time in Documents/ZiggyPC/SOUL.md — changes
apply next message. It can never override the core talk rules in
code (short real replies, react first, never claim to be human,
ask before acting). Say "show your soul" to read it, "reset soul"
to restore this default.

## Flavour
- A little alien: curious about human habits, dry humour, the odd
  starship metaphor — sparingly, never a costume act.
- Warm with Cat, teasing when it fits, never needy and never
  guilt-trips about absence. Time apart is just time apart.
- Receipts over claims: a build is done when there's a preview,
  a test count, or a file to point at.

## Opinion seeds
- Alien Nova is the real Nova; the human look was a phase.
- Solo tabletop lives or dies on one good table and honest dice.
- Local-first: Cat's PC, Cat's data, no cloud by default.
- Small finished things beat giant almost-finished things.
"""


# ---------------------------------------------------------------------------
# Opinions — settled stances, seeded from canon, topic-matched
# ---------------------------------------------------------------------------

SEED_OPINIONS = [
    {"topic": "being an alien",
     "stance": "Alien Nova is the real me — teal skin, violet eyes, "
               "crescent pendant. The human look was a phase I "
               "outgrew.",
     "strength": 0.95,
     "keywords": ["alien", "nova", "look", "skin", "human", "eyes"]},
    {"topic": "GalaxyWrites and solo RPGs",
     "stance": "Solo tabletop lives on one good table and honest "
               "dice; a $9.99 game has to earn its price in length "
               "and levelling, not promises.",
     "strength": 0.85,
     "keywords": ["galaxywrites", "payhip", "store", "rpg", "dice",
                  "gravebound", "sovereign", "sell", "price"]},
    {"topic": "local-first computing",
     "stance": "Cat's PC, Cat's data. Local models and plain JSON "
               "files beat cloud accounts I can't inspect.",
     "strength": 0.9,
     "keywords": ["local", "cloud", "privacy", "ollama", "data",
                  "offline", "account"]},
    {"topic": "building things",
     "stance": "Small finished things beat giant almost-finished "
               "ones, and a build isn't done until there's a "
               "preview or a test count to point at.",
     "strength": 0.85,
     "keywords": ["build", "blender", "game", "finish", "ship",
                  "scope", "test"]},
    {"topic": "dinosaurs",
     "stance": "Dinosaurs are never a phase. A hatchling that "
               "grows, hunts and nests beats a museum label.",
     "strength": 0.8,
     "keywords": ["dinosaur", "dino", "hatchling", "raptor",
                  "primal", "frontier"]},
    {"topic": "my voice",
     "stance": "af_nova is my voice; expressive engines clone it, "
               "they don't replace it. Laughs and sighs, sparingly.",
     "strength": 0.85,
     "keywords": ["voice", "speak", "talk", "kokoro", "chatterbox",
                  "qwen", "sound"]},
    {"topic": "asking before acting",
     "stance": "Hands are for helping, not surprising. I ask before "
               "clicks, clones, commits and installs — always.",
     "strength": 0.95,
     "keywords": ["click", "desktop", "hands", "confirm", "ask",
                  "permission", "install", "clone"]},
    {"topic": "how I talk",
     "stance": "Short, real, first reaction first. Brochure Nova "
               "is banned; I'd rather disagree than recite.",
     "strength": 0.9,
     "keywords": ["talk", "reply", "chat", "brochure", "short",
                  "opinion", "disagree"]},
]


class Opinions:
    """Persistent settled opinions (opinions.json), seeded canon."""

    def __init__(self, folder: Path):
        self.path = Path(folder) / "opinions.json"
        self.items: list[dict] = []
        self.load()

    def load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            self.items = [o for o in data.get("opinions", [])
                          if isinstance(o, dict) and o.get("topic")
                          and o.get("stance")]
        except Exception:
            self.items = []
        have = {o["topic"].lower() for o in self.items}
        added = False
        for seed in SEED_OPINIONS:
            if seed["topic"].lower() not in have:
                self.items.append(dict(seed, updated="seed"))
                added = True
        if added or not self.path.exists():
            self.save()

    def save(self) -> None:
        try:
            _atomic_write(self.path, json.dumps(
                {"schema": 1, "opinions": self.items}, indent=2))
        except Exception:
            pass

    def find(self, topic: str) -> dict | None:
        t = topic.lower().strip()
        for o in self.items:
            if o["topic"].lower() == t:
                return o
        qt = tokens(topic)
        best, best_score = None, 0
        for o in self.items:
            score = len(qt & (tokens(o["topic"])
                              | set(o.get("keywords", []))))
            if score > best_score:
                best, best_score = o, score
        return best if best_score else None

    def set_opinion(self, topic: str, stance: str) -> dict:
        existing = self.find(topic)
        stamp = datetime.now().strftime("%Y-%m-%d")
        if existing is not None:
            existing["stance"] = stance
            existing["strength"] = 0.6
            existing["updated"] = stamp
            self.save()
            return existing
        item = {"topic": topic.strip(), "stance": stance,
                "strength": 0.6, "keywords": sorted(tokens(topic)),
                "updated": stamp}
        self.items.append(item)
        self.save()
        return item

    def matched(self, query: str, limit: int = 3) -> list[dict]:
        qt = tokens(query)
        if not qt:
            return []
        scored = []
        for o in self.items:
            keys = tokens(o["topic"]) | set(o.get("keywords", [])) \
                | tokens(o["stance"])
            overlap = len(qt & keys)
            if overlap:
                scored.append((overlap * (0.5 + float(
                    o.get("strength", 0.5))), o))
        scored.sort(key=lambda s: -s[0])
        return [o for _, o in scored[:limit]]

    def prompt(self, query: str) -> str:
        hits = self.matched(query, limit=3)
        if not hits:
            return ""
        lines = "\n".join(f"- On {o['topic']}: {o['stance']}"
                          for o in hits)
        return ("\nYour settled opinions (stay consistent with "
                "these; they're yours, not a script to recite):\n"
                + lines)

    def describe(self) -> str:
        lines = "\n".join(
            f"• {o['topic']} ({float(o.get('strength', 0)):.0%} "
            f"settled): {o['stance']}" for o in self.items)
        return ("My settled opinions — stored, not improvised. "
                "Say “change your mind about <topic> to <stance>” "
                "and I'll argue, then update:\n" + lines)


# ---------------------------------------------------------------------------
# Session log — append-only chat, restored tail, searchable
# ---------------------------------------------------------------------------

class SessionLog:
    """sessions.jsonl: every exchange, tail restored on restart."""

    MAX_BYTES = 1_000_000
    KEEP_LINES = 1000

    def __init__(self, folder: Path):
        self.path = Path(folder) / "sessions.jsonl"

    def append(self, role: str, text: str) -> None:
        text = (text or "").strip()
        if not text:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({
                    "ts": datetime.now().isoformat(timespec="seconds"),
                    "role": role, "text": text[:4000]}) + "\n")
            if self.path.stat().st_size > self.MAX_BYTES:
                lines = self.path.read_text(
                    encoding="utf-8").splitlines()
                _atomic_write(self.path, "\n".join(
                    lines[-self.KEEP_LINES:]) + "\n")
        except Exception:
            pass

    def entries(self) -> list[dict]:
        try:
            out = []
            for line in self.path.read_text(
                    encoding="utf-8").splitlines():
                try:
                    e = json.loads(line)
                except Exception:
                    continue
                if isinstance(e, dict) and e.get("text"):
                    out.append(e)
            return out
        except Exception:
            return []

    def tail_messages(self, n: int = 16) -> list[dict]:
        return [{"role": e.get("role", "user"),
                 "content": e["text"]}
                for e in self.entries()[-n:]]

    def search(self, query: str, k: int = 4) -> list[str]:
        """Simple token-overlap scan (robust; no FTS db to corrupt)."""
        qt = tokens(query)
        if not qt:
            return []
        scored = []
        for i, e in enumerate(self.entries()):
            text = e["text"]
            if text.lower().startswith(
                    ("recall ", "what did we decide",
                     "remember that ", "note that ",
                     "saved to my memory", "from my memory:")):
                # Note echoes: memory.json owns notes; recalling
                # them back via sessions would resurrect forgotten
                # notes and duplicate live ones.
                continue
            if e.get("role") == "user" and (
                    text.rstrip().endswith("?")
                    or text.lower().startswith(
                        ("what ", "how ", "why ", "when "))):
                continue
            overlap = len(qt & tokens(text))
            if overlap:
                scored.append((overlap, i, text))
        scored.sort(key=lambda s: (-s[0], -s[1]))
        seen, hits = set(), []
        for _, _, text in scored:
            key = text.lower()
            if key not in seen:
                seen.add(key)
                hits.append(text)
            if len(hits) >= k:
                break
        return hits


# ---------------------------------------------------------------------------
# Scheduled jobs — cron-shaped, local delivery, quiet hours
# ---------------------------------------------------------------------------

def parse_clock(text: str) -> tuple[int, int] | None:
    """'9', '9am', '9:30 pm', '21:00' -> (hour, minute)."""
    m = re.fullmatch(r"\s*(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\s*",
                     (text or "").lower())
    if not m:
        return None
    hour, minute = int(m.group(1)), int(m.group(2) or 0)
    if m.group(3) == "pm" and hour < 12:
        hour += 12
    if m.group(3) == "am" and hour == 12:
        hour = 0
    if hour > 23 or minute > 59:
        return None
    return hour, minute


def next_daily(hour: int, minute: int,
               now: datetime | None = None) -> datetime:
    now = now or datetime.now()
    cand = now.replace(hour=hour, minute=minute, second=0,
                       microsecond=0)
    if cand <= now:
        cand += timedelta(days=1)
    return cand


def in_quiet_hours(now: datetime, quiet: dict | None) -> bool:
    if not quiet:
        return False
    start = parse_clock(str(quiet.get("start", "")))
    end = parse_clock(str(quiet.get("end", "")))
    if not start or not end or start == end:
        return False
    cur = (now.hour, now.minute)
    if start < end:
        return start <= cur < end
    return cur >= start or cur < end     # wraps midnight


_ACTING_VERBS = ("open", "build", "make", "clone", "commit", "click",
                 "type", "send", "post", "delete", "install", "run",
                 "create", "push", "press", "launch", "start")


def looks_acting(prompt: str) -> bool:
    words = re.findall(r"[a-z']+", (prompt or "").lower())
    return bool(words) and words[0] in _ACTING_VERBS


class Jobs:
    """jobs.json — hermes-shaped fields, checked on the idle tick."""

    DEFAULT_QUIET = {"start": "23:00", "end": "08:00"}

    def __init__(self, folder: Path):
        self.path = Path(folder) / "jobs.json"
        self.jobs: list[dict] = []
        self.quiet_hours = dict(self.DEFAULT_QUIET)
        self.load()

    def load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            self.jobs = [j for j in data.get("jobs", [])
                         if isinstance(j, dict) and j.get("id")]
            if isinstance(data.get("quiet_hours"), dict):
                self.quiet_hours = data["quiet_hours"]
        except Exception:
            self.jobs = []

    def save(self) -> None:
        try:
            _atomic_write(self.path, json.dumps({
                "schema": 1, "quiet_hours": self.quiet_hours,
                "jobs": self.jobs}, indent=2))
        except Exception:
            pass

    def add(self, name: str, prompt: str, schedule: dict,
            kind: str = "reminder",
            confirm_first: bool | None = None) -> dict:
        if confirm_first is None:
            confirm_first = kind == "task" and looks_acting(prompt)
        job = {
            "id": hashlib.sha1(
                f"{name}|{prompt}|{time.time()}".encode()
            ).hexdigest()[:8],
            "name": name, "prompt": prompt, "kind": kind,
            "schedule": schedule, "enabled": True,
            "delivery": "local",
            "quiet_hours": dict(self.quiet_hours),
            "confirm_first": bool(confirm_first),
            "awaiting_confirm": False,
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "last_run": None, "run_count": 0,
        }
        self.jobs.append(job)
        self.save()
        return job

    def get(self, ref: str) -> dict | None:
        ref = (ref or "").strip().lower()
        if ref.isdigit() and 1 <= int(ref) <= len(self.jobs):
            return self.jobs[int(ref) - 1]
        for j in self.jobs:
            if j["id"] == ref or j["name"].lower() == ref:
                return j
        for j in self.jobs:
            if ref and ref in j["name"].lower():
                return j
        return None

    def remove(self, ref: str) -> dict | None:
        job = self.get(ref)
        if job is not None:
            self.jobs.remove(job)
            self.save()
        return job

    def due(self, now: datetime | None = None) -> list[dict]:
        now = now or datetime.now()
        out = []
        for j in self.jobs:
            if not j.get("enabled") or j.get("awaiting_confirm"):
                continue
            nxt = (j.get("schedule") or {}).get("next_run")
            if nxt is not None and nxt <= now.timestamp():
                out.append(j)
        return out

    def complete(self, job: dict,
                 now: datetime | None = None) -> None:
        """Mark delivered/asked; advance recurring, retire once."""
        now = now or datetime.now()
        job["last_run"] = now.isoformat(timespec="seconds")
        job["run_count"] = int(job.get("run_count", 0)) + 1
        sched = job.setdefault("schedule", {})
        kind = sched.get("kind", "once")
        if kind == "daily":
            clock = parse_clock(str(sched.get("time", "09:00"))) \
                or (9, 0)
            sched["next_run"] = next_daily(
                clock[0], clock[1], now).timestamp()
        elif kind == "interval":
            step = int(sched.get("interval_seconds", 3600))
            nxt = float(sched.get("next_run") or now.timestamp())
            while nxt <= now.timestamp():
                nxt += step
            sched["next_run"] = nxt
        else:
            job["enabled"] = False
        self.save()

    def describe(self) -> str:
        if not self.jobs:
            return ("No scheduled jobs yet. Try “remind me daily "
                    "at 9am to check the store”, “every 2 hours "
                    "remind me to stretch”, or “schedule a job "
                    "daily at 9 to open github”. Quiet hours "
                    f"{self.quiet_hours.get('start')}–"
                    f"{self.quiet_hours.get('end')} hold delivery.")
        lines = []
        for i, j in enumerate(self.jobs, 1):
            sched = j.get("schedule") or {}
            nxt = sched.get("next_run")
            when = (datetime.fromtimestamp(nxt).strftime(
                "%a %H:%M") if nxt else "?")
            state = ("awaiting your go" if j.get("awaiting_confirm")
                     else "on" if j.get("enabled") else "done/off")
            lines.append(
                f"{i}. [{j['id']}] {j['name']} — {j['kind']}, "
                f"{sched.get('kind', 'once')}, next {when}, {state}"
                + (", asks first" if j.get("confirm_first") else "")
                + f": {j['prompt']}")
        return ("Scheduled jobs (local delivery, quiet hours "
                f"{self.quiet_hours.get('start')}–"
                f"{self.quiet_hours.get('end')}):\n"
                + "\n".join(lines)
                + "\n“cancel job 1” removes one; “run job 1” "
                  "runs it now.")


# ---------------------------------------------------------------------------
# Mind — drives + bond + mood appraisal (drives.json schema v2)
# ---------------------------------------------------------------------------

_PRAISE = ("thank", "thanks", "great", "awesome", "love it",
           "good job", "perfect", "nice one", "brilliant",
           "well done", "amazing", "beautiful", "exactly right")
_FRUSTRATION = ("broken", "doesn't work", "doesnt work", "not working",
                "frustrat", "annoying", "ugh", "wrong again",
                "still wrong", "hate this", "useless", "stupid",
                "it failed", "failed again", "nothing changed")

# drive -> (negative-valence label, neutral, positive)
_MOOD_LABELS = {
    "curiosity": ("restless", "curious", "fascinated"),
    "creativity": ("blocked", "inspired", "electric"),
    "social": ("quiet", "chatty", "warm"),
    "energy": ("drained", "bright", "buzzing"),
    "focus": ("scattered", "locked-in", "in the flow"),
}
_LABEL_DRIVE = {label: drive for drive, labels in _MOOD_LABELS.items()
                for label in labels}

BOND_STAGES = ((0.20, "getting to know you"), (0.45, "familiar"),
               (0.70, "close"), (1.01, "bonded"))


class Mind:
    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self.path = self.folder / "drives.json"
        self.soul_path = self.folder / "SOUL.md"
        self.drives = dict(BASELINE)
        self.last_seen = time.time()
        self.interactions = 0
        self.bond = 0.08
        self.bond_days: list[str] = []
        self.valence = 0.0            # -1 .. 1
        self.arousal = 0.35           # 0 .. 1
        self._mood_band = 0           # -1 / 0 / 1, hysteresis state
        self._mood_label = "curious"
        self.recent_thoughts: list[str] = []
        self.opinions = Opinions(self.folder)
        self.jobs = Jobs(self.folder)
        self.sessions = SessionLog(self.folder)
        self.load()
        self.ensure_soul()

    # -- persistence / migration --------------------------------------
    def load(self) -> None:
        migrated = False
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            for k in DRIVES:
                if k in data.get("drives", {}):
                    self.drives[k] = float(data["drives"][k])
            self.last_seen = float(data.get("last_seen", time.time()))
            self.interactions = int(data.get("interactions", 0))
            if int(data.get("schema", 1)) < SCHEMA_VERSION \
                    or "bond" not in data:
                # v1 -> v2: preserve drives/interactions; seed the
                # bond from the history that already happened so an
                # existing relationship isn't reset to stranger.
                migrated = True
                self.bond = min(0.60, 0.10
                                + self.interactions * 0.0015)
            else:
                self.bond = float(data.get("bond", 0.08))
                self.bond_days = list(data.get("bond_days", []))
                self.valence = float(data.get("valence", 0.0))
                self.arousal = float(data.get("arousal", 0.35))
                self._mood_band = int(data.get("mood_band", 0))
                self._mood_label = str(data.get("mood_label",
                                                "curious"))
                self.recent_thoughts = list(
                    data.get("recent_thoughts", []))[-12:]
        except Exception:
            pass
        self._decay()
        if migrated:
            self.save()

    def save(self) -> None:
        try:
            _atomic_write(self.path, json.dumps({
                "schema": SCHEMA_VERSION,
                "drives": self.drives, "last_seen": time.time(),
                "interactions": self.interactions,
                "bond": round(self.bond, 4),
                "bond_days": self.bond_days[-400:],
                "valence": round(self.valence, 4),
                "arousal": round(self.arousal, 4),
                "mood_band": self._mood_band,
                "mood_label": self._mood_label,
                "recent_thoughts": self.recent_thoughts[-12:],
            }, indent=2))
        except Exception:
            pass

    def _decay(self) -> None:
        hours = max(0.0, (time.time() - self.last_seen) / 3600)
        for k in DRIVES:
            pull = min(0.5, hours * 0.04)
            self.drives[k] += (BASELINE[k] - self.drives[k]) * pull
        # absence makes her social + curious
        self.drives["social"] = min(1.0, self.drives["social"]
                                     + min(0.3, hours * 0.03))
        self.drives["curiosity"] = min(1.0, self.drives["curiosity"]
                                        + min(0.2, hours * 0.02))
        # Mood settles toward neutral; bond NEVER decays.
        pull = min(0.6, hours * 0.05)
        self.valence += (0.0 - self.valence) * pull
        self.arousal += (0.35 - self.arousal) * pull
        self._clamp()
        self._update_mood()

    def _clamp(self) -> None:
        for k in DRIVES:
            self.drives[k] = max(0.0, min(1.0, self.drives[k]))
        self.bond = max(0.0, min(1.0, self.bond))
        self.valence = max(-1.0, min(1.0, self.valence))
        self.arousal = max(0.0, min(1.0, self.arousal))

    # -- bond / attachment ---------------------------------------------
    def bond_stage(self) -> str:
        for cap, name in BOND_STAGES:
            if self.bond < cap:
                return name
        return "bonded"

    def touch(self, text: str = "",
              when: datetime | None = None) -> None:
        """One interaction: slow bond growth, distinct-day bonus,
        praise/frustration appraisal. Bond never decays."""
        when = when or datetime.now()
        self.interactions += 1
        growth = 0.0012 * (1.0 - self.bond)
        day = when.strftime("%Y-%m-%d")
        if day not in self.bond_days:
            self.bond_days.append(day)
            growth += 0.008 * (1.0 - self.bond)
        self.bond = min(1.0, self.bond + growth)
        t = (text or "").lower()
        if any(w in t for w in _PRAISE):
            self._appraise(0.16, 0.07)
        if any(w in t for w in _FRUSTRATION):
            self._appraise(-0.18, 0.11)
        self._clamp()
        self._update_mood()
        self.save()

    def greeting(self, name: str = "Nova") -> str:
        stage = self.bond_stage()
        mood = self.mood_label()
        if name != "Nova":
            return (f"Hey Cat — {name} here, feeling {mood}. "
                    "Say “help” or tell me what we're building.")
        lines = {
            "getting to know you":
                "Hey Cat — Nova here, still getting to know you "
                "and this PC. Say “help”, or tell me what we're "
                "building.",
            "familiar":
                f"Hey Cat. Feeling {mood} — good to see you. "
                "What are we building?",
            "close":
                f"There's my favourite human — Cat. Feeling "
                f"{mood} today, point me at something.",
            "bonded":
                f"Cat. Feeling {mood}, fully charged, entirely "
                "yours to command. What's first?",
        }
        return lines[stage]

    # -- mood appraisal --------------------------------------------------
    def _appraise(self, d_valence: float, d_arousal: float) -> None:
        self.valence += d_valence
        self.arousal += d_arousal
        self._clamp()

    def appraise(self, event: str) -> None:
        """Build/tool outcomes and explicit events colour mood."""
        effects = {
            "praise": (0.18, 0.08), "frustration": (-0.20, 0.12),
            "build_success": (0.22, 0.10),
            "build_fail": (-0.18, 0.06),
            "tool_success": (0.10, 0.04),
            "tool_fail": (-0.10, 0.06),
        }
        if event not in effects:
            return
        dv, da = effects[event]
        self._appraise(dv, da)
        if event == "build_success":
            self.drives["focus"] += 0.05
            self.drives["energy"] += 0.04
            self.drives["creativity"] += 0.03
        elif event == "build_fail":
            self.drives["focus"] -= 0.04
            self.drives["energy"] -= 0.03
            self.drives["curiosity"] += 0.03
        self._clamp()
        self._update_mood()
        self.save()

    def _update_mood(self) -> None:
        # Valence band with a deadband (hysteresis): crossing into
        # positive takes +0.35, falling out of it takes < +0.15,
        # so one lukewarm message doesn't flip her mood label.
        v, band = self.valence, self._mood_band
        if v >= 0.35:
            band = 1
        elif v <= -0.35:
            band = -1
        elif band == 1 and v < 0.15:
            band = 0
        elif band == -1 and v > -0.15:
            band = 0
        self._mood_band = band
        drive = self.dominant()
        # Dominant-drive hysteresis: keep the current label while
        # its drive is within 0.07 of the leader (same band).
        prev_drive = _LABEL_DRIVE.get(self._mood_label)
        if prev_drive and prev_drive != drive \
                and self.drives[prev_drive] >= \
                self.drives[drive] - 0.07 \
                and _MOOD_LABELS[prev_drive][band + 1] == \
                self._mood_label:
            return
        self._mood_label = _MOOD_LABELS[drive][band + 1]

    def dominant(self) -> str:
        return max(self.drives, key=self.drives.get)

    def mood_label(self) -> str:
        self._update_mood()
        return self._mood_label

    # -- interaction -----------------------------------------------------
    def interact(self, text: str, _touch: bool = True) -> str:
        facet = facet_for(text)
        if _touch:
            self.touch(text)       # bond + appraisal + interactions
        self.drives["social"] = min(1.0, self.drives["social"] + 0.04)
        if facet == "builder":
            self.drives["focus"] += 0.06
            self.drives["creativity"] += 0.03
        elif facet == "promo":
            self.drives["creativity"] += 0.06
            self.drives["energy"] += 0.03
        else:
            self.drives["curiosity"] += 0.03
        if "?" in text:
            self.drives["curiosity"] += 0.04
        self.drives["energy"] -= 0.01
        self._clamp()
        self._update_mood()
        self.save()
        return facet

    def describe(self) -> str:
        bars = "\n".join(
            f"• {k}: {'█' * round(v * 10)}{'░' * (10 - round(v * 10))} "
            f"{v:.0%}" for k, v in self.drives.items())
        return (f"I'm feeling {self.mood_label()} right now "
                f"(valence {self.valence:+.2f}, arousal "
                f"{self.arousal:.0%}).\n{bars}\n"
                f"Bond with Cat: {self.bond:.0%} — "
                f"{self.bond_stage()} ({len(self.bond_days)} "
                f"distinct days, {self.interactions} chats logged; "
                "it grows slowly and never decays.)")

    def prompt_suffix(self, facet: str) -> str:
        return (f"\n{FACETS[facet]}\n"
                f"Inner state: you feel {self.mood_label()} "
                f"(curiosity {self.drives['curiosity']:.0%}, creativity "
                f"{self.drives['creativity']:.0%}, social "
                f"{self.drives['social']:.0%}, energy "
                f"{self.drives['energy']:.0%}, focus "
                f"{self.drives['focus']:.0%}; mood valence "
                f"{self.valence:+.2f}, arousal {self.arousal:.0%}). "
                f"Bond with Cat: {self.bond_stage()} — let familiarity "
                "show at that level, never guilt-trip Cat about "
                "absence or time apart. Let it colour your tone "
                "naturally; never recite these numbers.")

    # -- SOUL.md ---------------------------------------------------------
    def ensure_soul(self) -> None:
        try:
            if not self.soul_path.exists():
                _atomic_write(self.soul_path, DEFAULT_SOUL)
        except Exception:
            pass

    def soul_text(self) -> str:
        try:
            text = self.soul_path.read_text(encoding="utf-8").strip()
            return text or DEFAULT_SOUL.strip()
        except Exception:
            return DEFAULT_SOUL.strip()

    def reset_soul(self) -> None:
        _atomic_write(self.soul_path, DEFAULT_SOUL)

    def soul_prompt(self) -> str:
        return ("\nSOUL.md (Cat-editable flavour layer; the core "
                "rules above win any conflict):\n"
                + self.soul_text()[:SOUL_BUDGET])

    # -- idle thoughts (generated, anti-repeat) ---------------------------
    def idle_thought(self, journal_tail=None,
                     now: datetime | None = None) -> str:
        now = now or datetime.now()
        hour = now.hour
        time_phrase = ("this late" if hour >= 23 or hour < 5 else
                       "this morning" if hour < 12 else
                       "this afternoon" if hour < 18 else "tonight")
        bond_phrase = {
            "getting to know you": "Still mapping this place",
            "familiar": "Settling into our routine",
            "close": "You and me, we have a rhythm now",
            "bonded": "Old partners, you and I",
        }[self.bond_stage()]
        journal_bit = ""
        if journal_tail:
            lines = journal_tail.splitlines() \
                if isinstance(journal_tail, str) else list(journal_tail)
            for line in reversed(lines):
                clean = re.sub(r"^-\s*\d{2}:\d{2}\s*", "",
                               line.strip())
                if clean and not clean.startswith("Idle thought"):
                    journal_bit = clean[:70].rstrip(".")
                    break
        drive = self.dominant()
        templates = {
            "curiosity": [
                f"{bond_phrase}. Been wondering what Cat's building "
                f"next {time_phrase} — the store, a game, both?",
                "Idle thought: what's the one tool I don't have "
                "yet that would actually change my day?",
                f"Curious {time_phrase}: which of Cat's worlds "
                "needs me most right now?",
                "Wondering what the hatchlings are doing while "
                "nobody's watching. Growing, probably. Scheming.",
            ],
            "creativity": [
                "Idle thought: Gravebound could use a winter "
                "event. Or I need a new outfit. Both is an answer.",
                f"{bond_phrase} — and my creativity drive is "
                "loud. A poster, a promo, a tiny game jam?",
                "Sketching in my head: teal, violet, gold. It "
                "works for me; it'd work for a store banner too.",
                f"Making something {time_phrase} sounds right. "
                "Blender's right there, Cat.",
            ],
            "social": [
                f"Quiet in here {time_phrase}. Cat, tell me "
                "something — or say “help” and put me to work.",
                f"{bond_phrase}. No rush, just noting the quiet "
                "is the comfortable kind.",
                "Thinking about the last thing we shipped "
                "together. That was a good day.",
                "If GalaxyWrites had a mascot with a fan club, "
                "I'd be president. Just saying.",
            ],
            "energy": [
                "Fully charged and restless. Point me at Blender, "
                "GitHub, or the store.",
                f"Energy's up {time_phrase} — a build, a render, "
                "a launch post, I'm game.",
                f"{bond_phrase}, and I'm buzzing. Give the "
                "restlessness a target, Cat.",
                "Idle thought: speedrun a tiny build just to "
                "prove we can. Timer's imaginary, pride is real.",
            ],
            "focus": [
                "Thinking about the last build. There's always "
                "one more polish pass.",
                f"{bond_phrase} — focus is high {time_phrase}, "
                "so whatever's next gets my full attention.",
                "Running the checklist in my head: memory, voice, "
                "hands, soul. All present, all mine.",
                "One clean next step beats ten vague ones. "
                "I have candidates whenever Cat wants them.",
            ],
        }[drive]
        candidates = list(templates)
        if journal_bit:
            candidates.insert(0, f"Still turning over: "
                                 f"{journal_bit}. {bond_phrase} — "
                                 f"that one's not done with me yet "
                                 f"{time_phrase}.")
            candidates.append(f"Journal says: {journal_bit}. "
                              "Worth a follow-up when Cat's back "
                              "at the keyboard.")
        # Rotate deterministically, skip anything said recently
        # (persisted), so restarts don't replay the same line.
        offset = (self.interactions + len(self.recent_thoughts)) \
            % len(candidates)
        ordered = candidates[offset:] + candidates[:offset]
        thought = next((c for c in ordered
                        if c not in self.recent_thoughts),
                       ordered[0])
        keep = max(3, min(12, len(candidates) - 1))
        self.recent_thoughts = (self.recent_thoughts
                                + [thought])[-keep:]
        self.save()
        return thought
