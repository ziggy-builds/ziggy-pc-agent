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
    """Remove paralinguistic tags for engines that would read them aloud."""
    return re.sub(r"\s+", " ", _TAG_RE.sub("", text)).strip()


def split_sentences(text: str, limit: int = 280) -> list[str]:
    """Split a reply into speakable chunks for sentence streaming.

    First chunk is kept short so speech starts fast; later chunks can be
    longer. Tags stay attached to the sentence they were inserted into.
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
        cap = 140 if not chunks else limit
        if buf and len(buf) + 1 + len(part) > cap:
            chunks.append(buf)
            buf = part
        else:
            buf = f"{buf} {part}".strip()
        while len(buf) > limit:  # one huge sentence: cut at a comma/space
            cut = buf.rfind(", ", 0, limit)
            if cut < limit // 2:
                cut = buf.rfind(" ", 0, limit)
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
