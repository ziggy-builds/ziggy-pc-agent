"""Proof-of-work: activity log, claim guard, blueprint spec parsing.

Born from a real failure: Cat sent a character blueprint, Nova
described it, then invented a "station blueprint", fake render
progress and a bracket-narrated preview window — no build ever ran.
Rules encoded here:
- every real action appends a timestamped activity entry with an
  artifact path/result ("what did you actually do" reads it back);
- past-tense action claims in a reply need a matching recent log
  entry/artifact, else the sentence is rewritten as not-done;
- bracket stage-direction fake UI ("[Blender preview window
  opens...]") is stripped, always;
- progress/preview answers come from job state + files on disk.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

# ---------------------------------------------------------------- log

class ActivityLog:
    """Append-only JSONL of things Nova actually did."""

    def __init__(self, path: Path):
        self.path = Path(path)

    def append(self, action: str, detail: str = "",
               artifact: str | None = None, ok: bool = True) -> dict:
        entry = {"at": time.time(), "action": action,
                 "detail": detail[:300], "artifact": artifact,
                 "ok": bool(ok)}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry) + "\n")
        except Exception:
            pass
        return entry

    def entries(self, limit: int = 12) -> list[dict]:
        try:
            lines = self.path.read_text(
                encoding="utf-8", errors="ignore").splitlines()
        except Exception:
            return []
        out = []
        for line in lines[-limit:]:
            try:
                out.append(json.loads(line))
            except Exception:
                continue
        return out

    def recent_actions(self, seconds: float = 300) -> set[str]:
        cutoff = time.time() - seconds
        return {e.get("action", "") for e in self.entries(60)
                if e.get("at", 0) >= cutoff and e.get("ok")}


def format_activity(entries: list[dict]) -> str:
    if not entries:
        return ("Nothing in my activity log yet — no builds, "
                "clones, installs or file writes have actually "
                "run. Say “prove it” and I'll run real checks "
                "with files to show for it.")
    lines = ["What I actually did (newest last):"]
    for e in entries:
        stamp = time.strftime("%m-%d %H:%M",
                              time.localtime(e.get("at", 0)))
        mark = "✅" if e.get("ok") else "❌"
        line = f"{mark} {stamp} {e.get('action', '?')}"
        if e.get("detail"):
            line += f" — {e['detail']}"
        if e.get("artifact"):
            line += f"\n    {e['artifact']}"
        lines.append(line)
    lines.append("“prove it” runs live checks; “pull up preview” "
                 "shows the newest real render.")
    return "\n".join(lines)


# ------------------------------------------------------- claim guard

_STAGE_RE = re.compile(
    r"\[[^\]]*\b(?:opens?|opening|shows?|showing|appears?|window|"
    r"preview|render(?:s|ing)?|screen|panel|dialog|image|picture|"
    r"photo|search bar|browser|chrome|blender)\b[^\]]*\]",
    re.I)

# verb -> activity actions that legitimise claiming it
_CLAIMS = {
    "built": {"blender_build", "blender_freeform", "build"},
    "rendered": {"blender_build", "blender_freeform", "render",
                  "proof_blender"},
    "cloned": {"git_clone", "git_clone_batch", "upgrade_clone",
               "clone"},
    "opened": {"open_path", "open_url", "open_app", "open_chrome",
               "open"},
    "installed": {"install_voice", "install_expressive_voice",
                  "install_qwen_voice", "install_memvid",
                  "desktop_install", "tool_install", "install"},
    "downloaded": {"self_update", "download", "install"},
    "created": {"create_repo", "file_write", "build",
                "blender_freeform"},
    "finished": {"blender_build", "blender_freeform", "build",
                 "desktop_plan"},
    "completed": {"blender_build", "blender_freeform", "build",
                  "desktop_plan"},
}
_CLAIM_RE = re.compile(
    r"\bI(?:'ve| have| just)?\s+(" + "|".join(_CLAIMS) + r")\b",
    re.I)
_PROGRESS_CLAIM_RE = re.compile(
    r"\b(?:blender(?:'s| is)?\s+(?:rendering|spinning up|building)|"
    r"render(?:ing)?\s+(?:is\s+)?(?:underway|in progress)|"
    r"it's rendering|now rendering)\b", re.I)


def strip_stage_directions(text: str) -> str:
    """Remove bracket-narrated fake UI. Real previews ride the
    Reply.preview image field, never stage directions."""
    cleaned = _STAGE_RE.sub("", text)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


# False-incapability denials: Nova HAS internet (Chrome
# show-me, picture/video search, web search/fetch, GitHub) and
# eyes (Look button on the screen). "I don't have internet
# access" / "I don't have a camera" as an excuse is rewritten
# with the truth. Narrow patterns only — "I can't access your
# bank online" is a real limit and must not be rewritten.
_DENIAL_RE = re.compile(
    r"\bI\s+(?:don't|do not|can't|cannot|can not|haven't got|"
    r"have no)\s+(?:have\s+|got\s+)?(?:access\s+to\s+)?"
    r"(?:the\s+|an\s+|a\s+)?"
    r"(?:internet|web|browser|chrome|camera|eyes)\b"
    r"|\bI\s+(?:don't|do not|can't|cannot)\s+"
    r"(?:browse(?:\s+the\s+(?:web|internet))?|"
    r"get online|go online|search online|use the internet)\b"
    r"|\bI(?:'m| am)\s+(?:offline|not connected)\b"
    r"|\bno internet access\b"
    r"|\bwithout internet access\b",
    re.I)

_DENIAL_CORRECTION = (
    "Correction: I do have internet — Chrome show-me with "
    "picture/video search, web search/fetch and GitHub — and "
    "my eyes are the 👁 Look button on your screen. Say "
    "“show me a picture of it” and I'll pull it up for real.")


def guard_capability_denials(text: str) -> str:
    """Rewrite false 'no internet/camera' sentences with the
    real capability. Show/search requests are routed to the
    actual tool before free chat; this catches the rest."""
    parts = re.split(r"(?<=[.!?])(\s+)", text)
    sentences = parts[::2]
    separators = parts[1::2]
    out = []
    for i, sentence in enumerate(sentences):
        if i:
            out.append(separators[i - 1])
        out.append(_DENIAL_CORRECTION
                   if _DENIAL_RE.search(sentence) else sentence)
    return "".join(out).strip()


def guard_claims(text: str, recent: set[str],
                 job_running: bool = False) -> str:
    """Past-tense action claims need a matching recent activity
    entry; progress claims need a running job. Unbacked claim
    sentences are replaced with an honest not-done line."""
    # Keep original separators so multi-line replies (lists,
    # memory summaries) keep their line breaks.
    parts = re.split(r"(?<=[.!?])(\s+)", text)
    sentences = parts[::2]
    separators = parts[1::2]
    out = []
    for i, sentence in enumerate(sentences):
        if i:
            out.append(separators[i - 1])
        m = _CLAIM_RE.search(sentence)
        if m and not (_CLAIMS[m.group(1).lower()] & recent):
            out.append(
                f"Honest check: I haven't actually "
                f"{m.group(1).lower()} that — no matching entry "
                "in my activity log. Say the word and I'll do "
                "it for real, or “activity” to see what has "
                "actually run.")
            continue
        if _PROGRESS_CLAIM_RE.search(sentence) and not job_running:
            out.append(
                "Honest check: nothing is rendering right now — "
                "no build job is running. “show progress” "
                "reports the real job state.")
            continue
        out.append(sentence)
    return "".join(out).strip()


# --------------------------------------------------- blueprint spec

_BLUEPRINT_WORDS = ("blueprint", "character sheet", "model sheet",
                    "turnaround", "front, side", "front/side",
                    "wireframe", "topology", "texture maps",
                    "reference sheet")


def is_blueprint_text(text: str) -> bool:
    low = (text or "").lower()
    return sum(w in low for w in _BLUEPRINT_WORDS) >= 2 \
        or "blueprint" in low


def is_blueprint_build_intent(t: str) -> bool:
    """'follow these blueprints exactly', 'build this', 'make it
    in blender' with an attached image. Plain chat about an image
    ('what is this') is not a build."""
    if re.search(r"\b(follow|use|build|make|create|model|sculpt|"
                 r"recreate|copy)\b", t) and re.search(
            r"\b(blueprint|blueprints|image|picture|photo|this|"
            r"that|it|exactly|reference)\b", t):
        return True
    return t in ("follow exactly", "build it", "make it",
                 "build this", "make this")


def is_progress_intent(t: str) -> bool:
    return t in ("show progress", "progress", "build progress",
                 "how's the build", "hows the build",
                 "build status", "status of the build",
                 "is it done", "is it finished", "done yet",
                 "how is it going", "how's it going",
                 "hows it going")


def is_preview_intent(t: str) -> bool:
    return bool(re.search(
        r"\b(pull up|show|open|see)\b.*\b(preview|render)\b", t)) \
        or t in ("preview", "latest render", "show me the render",
                 "show me the preview")


_SPEC_KEYS = ("subject", "features", "colors", "materials",
              "pose", "notes")


def parse_spec(text: str, fallback_seen: str = "") -> dict:
    """Parse SUBJECT:/FEATURES:/... lines from vision; fall back to
    mining the description. Subject is locked from here on."""
    spec = {k: "" for k in _SPEC_KEYS}
    for line in (text or "").splitlines():
        m = re.match(r"\s*(subject|features|colours?|colors|"
                     r"materials|pose|notes)\s*[:\-]\s*(.+)",
                     line, re.I)
        if m:
            key = m.group(1).lower()
            key = "colors" if key.startswith("colour") \
                or key == "colors" else key
            spec[key] = m.group(2).strip()[:400]
    if not spec["subject"]:
        seen = fallback_seen or text or ""
        m = re.search(
            r"(?:project|subject|character)\s*[:\-]\s*"
            r"([A-Za-z][^.\n]{2,80})", seen, re.I) or re.search(
            r"\b(alien female|female alien|alien woman|"
            r"robot|knight|dragon|dinosaur|character)\b[^.\n]{0,40}",
            seen, re.I)
        spec["subject"] = (m.group(1).strip(" .,-")
                           if m else "the subject in the image")
    if not spec["features"]:
        spec["features"] = (fallback_seen or "")[:400]
    return spec


def spec_summary(spec: dict) -> str:
    bits = [f"Subject: {spec['subject']}"]
    for key in ("features", "colors", "materials"):
        if spec.get(key):
            bits.append(f"{key.capitalize()}: {spec[key]}")
    return " · ".join(bits)[:700]


def latest_preview(builds_dir: Path) -> Path | None:
    """Newest real preview.png under blender_builds, or None."""
    try:
        candidates = [p for p in Path(builds_dir).glob(
            "*/preview.png") if p.is_file()
            and p.stat().st_size > 0]
    except Exception:
        return None
    if not candidates:
        return None
    return max(candidates, key=lambda p: p.stat().st_mtime)


# --------------------------------------------------------- job state

def write_job(path: Path, job: dict) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        job = dict(job, at=time.time())
        path.write_text(json.dumps(job, indent=2),
                        encoding="utf-8")
    except Exception:
        pass


def read_job(path: Path) -> dict | None:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return None
