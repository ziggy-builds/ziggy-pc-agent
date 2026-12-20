"""Expressive speech text: turn a chat reply into something a voice can act.

Pure standard library, no engine imports, so it is unit-testable anywhere.
The Chatterbox-Turbo engine understands paralinguistic tags inline in the
text ([laugh], [chuckle], [sigh], [cough], [gasp], [sniff], [groan],
[yawn], [whisper] style cues); Kokoro/Piper/SAPI would read those tags
aloud, so tags are only added on the expressive path and stripped on the
plain path.

Design rule: tags come from what Nova actually wrote (laughter spelled
out, a sigh, an "oops") plus her current mood — sparingly. A tag in every
sentence reads as a cartoon; roughly one per reply is the ceiling unless
the text itself laughs more than once.
"""
from __future__ import annotations

import hashlib
import re

# Tags Chatterbox-Turbo was trained to perform (README: [cough], [laugh],
# [chuckle] "and more"). Keep to the well-supported set.
TAGS = ("laugh", "chuckle", "sigh", "cough", "gasp", "sniff", "groan",
        "yawn")

_TAG_RE = re.compile(r"\[(?:" + "|".join(TAGS) + r")\]\s?", re.I)


def clean_reply(text: str) -> str:
    """Strip markdown/emoji a voice would read aloud, but keep the cues
    expressive_text acts on: spelled-out laughter, *sigh*, ellipses, and
    any paralinguistic tags Nova wrote herself."""
    text = re.sub(r"\*([^*]*)\*",
                  lambda m: m.group(0) if re.search(
                      r"sigh|laugh|chuckle|gasp|yawn", m.group(1), re.I)
                  else "", text)                       # *actions*
    text = re.sub(r"\([^)]*\)", "", text)              # (asides)
    text = re.sub(r"[#`_~>|\\{}]", "", text)           # markdown
    text = re.sub(r"\[(?!(?:" + "|".join(TAGS) + r")\])", "", text,
                  flags=re.I)                          # stray brackets
    text = re.sub(r"[^\w\s.,?!'’\-…\[\]]", "", text)  # emoji/symbols
    return re.sub(r"\s+", " ", text).strip()


def strip_tags(text: str) -> str:
    """Remove paralinguistic tags for engines that would read them aloud.

    Also drops written cues (*sigh*, *laughs*) that clean_reply keeps
    for the expressive path: Qwen3-TTS Base and Kokoro have no tag
    control, so the cue must not be spoken as a word either.
    Spelled-out laughter (hahaha) stays — those engines can perform
    or at least read it as written."""
    text = _TAG_RE.sub("", text)
    text = re.sub(r"\*(?:sighs?|laughs?|chuckles?|gasps?|yawns?)\*",
                  "", text, flags=re.I)
    return re.sub(r"\s+", " ", text).strip()


def split_sentences(text: str, limit: int = 280,
                    first_limit: int = 140) -> list[str]:
    """Split a reply into speakable chunks for sentence streaming.

    First chunk is kept short so speech starts fast; later chunks can be
    longer. Tags stay attached to the sentence they were inserted into.
    Slower engines pass a smaller first_limit (Qwen3-TTS: ~60 chars,
    because it has no true streaming and can synthesize slower than
    real time, so the first words must be cheap).
    """
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return []
    parts = re.split(r"(?<=[.!?…])\s+", text)
    chunks: list[str] = []
    buf = ""
    for part in parts:
        if not part:
            continue
        cap = first_limit if not chunks else limit
        if buf and len(buf) + 1 + len(part) > cap:
            chunks.append(buf)
            buf = part
        else:
            buf = f"{buf} {part}".strip()
        while len(buf) > (first_limit if not chunks else limit):
            # One huge sentence: cut at a comma/space within the cap
            # for the chunk being built (first chunk gets first_limit).
            cap = first_limit if not chunks else limit
            cut = buf.rfind(", ", 0, cap)
            if cut < cap // 2:
                cut = buf.rfind(" ", 0, cap)
            if cut <= 0:
                break
            chunks.append(buf[:cut + 1].strip())
            buf = buf[cut + 1:].strip()
    if buf:
        chunks.append(buf)
    return [c for c in chunks if strip_tags(c)]


def _stable_roll(text: str, salt: str) -> float:
    """Deterministic 0..1 roll so the same line always sounds the same."""
    digest = hashlib.md5(f"{salt}:{text}".encode("utf-8")).hexdigest()
    return int(digest[:8], 16) / 0xFFFFFFFF


def expressive_text(text: str, mood: str = "idle") -> str:
    """Add paralinguistic tags + breathing punctuation for Chatterbox.

    `mood` is Nova's current expression (idle/blink/talk/think/happy/
    sleep). The words themselves are never changed except spelled-out
    laughter, which becomes the performed sound it already describes.
    """
    out = re.sub(r"\s+", " ", text).strip()
    if not out:
        return out

    # Spelled-out laughter -> performed laughter.
    out = re.sub(r"\b(?:ha){2,}h?\b[!.]*", "[laugh]", out, flags=re.I)
    out = re.sub(r"\b(?:he){2,}h?\b[!.]*", "[chuckle]", out, flags=re.I)
    out = re.sub(r"\blol\b[!.]*", "[chuckle]", out, flags=re.I)
    # Written sighs/gasps.
    out = re.sub(r"\*?sighs?\*?[!.]*", "[sigh]", out, flags=re.I)
    out = re.sub(r"\bgasp\b[!.]*", "[gasp]", out, flags=re.I)

    # Ellipsis is a held breath, not three full stops.
    out = out.replace("...", ", ").replace("..", ", ")
    out = re.sub(r"\s+,", ",", out)

    tagged = bool(_TAG_RE.search(out))
    if not tagged:
        if mood == "happy" and "!" in out and _stable_roll(out, "happy") < 0.45:
            out = "[chuckle] " + out
        elif mood == "sleep" and _stable_roll(out, "sleep") < 0.6:
            out = "[yawn] " + out
        elif mood == "think" and _stable_roll(out, "think") < 0.3:
            # A thinking hum reads as a soft sigh at sentence start.
            out = "[sigh] " + out
        elif re.search(r"\boops\b", out, re.I):
            out = re.sub(r"\boops\b", "[chuckle] oops", out, count=1,
                         flags=re.I)

    # Cap runaway tags: keep the first two, drop the rest.
    seen = 0

    def _cap(match: re.Match) -> str:
        nonlocal seen
        seen += 1
        return match.group(0) if seen <= 2 else ""

    out = _TAG_RE.sub(_cap, out)
    return re.sub(r"\s+", " ", out).strip()


def mood_temperature(mood: str) -> float:
    """Sampling temperature per mood: calmer when sleepy/thinking,
    livelier when happy. Chatterbox default is 0.8."""
    return {"happy": 0.9, "talk": 0.85, "idle": 0.8, "blink": 0.8,
            "think": 0.7, "sleep": 0.6}.get(mood, 0.8)


class ClauseStreamer:
    """Turn a token stream into speakable clauses as early as possible.

    Feed LLM tokens as they arrive; each feed returns zero or more
    clauses ready to synthesize *now*, long before the full reply
    exists. A clause ends at sentence punctuation, at a comma once
    enough words have gathered, or at a hard length cap cut on a
    space. The first clause is deliberately tiny (~40 chars) so
    time-to-first-audio is dominated by one short synthesis, not by
    the whole reply.
    """

    def __init__(self, first_limit: int = 48, limit: int = 140,
                 comma_min: int = 36) -> None:
        self.first_limit = first_limit
        self.limit = limit
        self.comma_min = comma_min
        self._buf = ""
        self._emitted = 0

    @property
    def emitted(self) -> int:
        return self._emitted

    def _cap(self) -> int:
        return self.first_limit if self._emitted == 0 else self.limit

    def feed(self, token: str) -> list[str]:
        if token:
            self._buf += token
        out: list[str] = []
        while True:
            clause = self._take()
            if clause is None:
                break
            if clause:
                out.append(clause)
                self._emitted += 1
        return out

    def _take(self) -> str | None:
        buf = self._buf
        if not buf.strip():
            self._buf = ""
            return None
        cap = self._cap()
        # Sentence end: punctuation followed by space (or buffer end
        # once we already hold a full clause worth).
        m = re.search(r"[.!?…](?=\s)", buf)
        if m and m.end() <= cap + 40:
            self._buf = buf[m.end():].lstrip()
            return buf[:m.end()].strip()
        # Comma clause once enough words have gathered.
        comma_min = min(self.comma_min, cap)
        idx = buf.find(", ", comma_min)
        if idx != -1 and idx <= cap:
            self._buf = buf[idx + 1:].lstrip()
            return buf[:idx + 1].strip()
        # Hard cap: cut at last space within the cap.
        if len(buf) >= cap:
            cut = buf.rfind(" ", 0, cap)
            if cut >= cap // 2:
                self._buf = buf[cut + 1:].lstrip()
                return buf[:cut].strip()
            if len(buf) >= cap * 2:  # one giant word: force it out
                self._buf = buf[cap:].lstrip()
                return buf[:cap].strip()
        return None

    def flush(self) -> list[str]:
        rest = self._buf.strip()
        self._buf = ""
        if rest:
            self._emitted += 1
            return [rest]
        return []
