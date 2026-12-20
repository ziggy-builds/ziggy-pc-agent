"""Nova's inner life: Eva01-style drives/journal + PersonalityAI facets.

Native, zero-dependency. Drives drift with time and interaction, persist
in Documents/ZiggyPC/drives.json, and colour the system prompt. Facets
(Builder / Promo / Companion) are selected per message by a lightweight
referee (keyword scoring) and injected into one LLM call — no multi-call
referee latency.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

DRIVES = ("curiosity", "creativity", "social", "energy", "focus")
BASELINE = {"curiosity": 0.55, "creativity": 0.55, "social": 0.45,
            "energy": 0.65, "focus": 0.55}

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


def facet_for(text: str) -> str:
    t = text.lower()
    scores = {name: sum(w in t for w in words)
              for name, words in _FACET_WORDS.items()}
    best = max(scores, key=scores.get)
    return best if scores[best] > 0 else "companion"


class Mind:
    def __init__(self, folder: Path):
        self.path = folder / "drives.json"
        self.drives = dict(BASELINE)
        self.last_seen = time.time()
        self.interactions = 0
        self.load()

    def load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            for k in DRIVES:
                if k in data.get("drives", {}):
                    self.drives[k] = float(data["drives"][k])
            self.last_seen = float(data.get("last_seen", time.time()))
            self.interactions = int(data.get("interactions", 0))
        except Exception:
            pass
        self._decay()

    def save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps({
                "drives": self.drives, "last_seen": time.time(),
                "interactions": self.interactions}), encoding="utf-8")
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
        self._clamp()

    def _clamp(self) -> None:
        for k in DRIVES:
            self.drives[k] = max(0.0, min(1.0, self.drives[k]))

    def interact(self, text: str) -> str:
        facet = facet_for(text)
        self.interactions += 1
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
        self.save()
        return facet

    def dominant(self) -> str:
        return max(self.drives, key=self.drives.get)

    def mood_label(self) -> str:
        d = self.dominant()
        return {"curiosity": "curious", "creativity": "inspired",
                "social": "chatty", "energy": "bright",
                "focus": "locked-in"}[d]

    def describe(self) -> str:
        bars = "\n".join(
            f"• {k}: {'█' * round(v * 10)}{'░' * (10 - round(v * 10))} "
            f"{v:.0%}" for k, v in self.drives.items())
        return (f"I'm feeling {self.mood_label()} right now.\n{bars}\n"
                f"({self.interactions} chats logged in my drives.)")

    def prompt_suffix(self, facet: str) -> str:
        return (f"\n{FACETS[facet]}\n"
                f"Inner state: you feel {self.mood_label()} "
                f"(curiosity {self.drives['curiosity']:.0%}, creativity "
                f"{self.drives['creativity']:.0%}, social "
                f"{self.drives['social']:.0%}, energy "
                f"{self.drives['energy']:.0%}, focus "
                f"{self.drives['focus']:.0%}). Let it colour your tone "
                "naturally; never recite these numbers.")

    def idle_thought(self) -> str:
        d = self.dominant()
        return {
            "curiosity": "Been wondering what Cat's building next. "
                         "The store? A game? Both?",
            "creativity": "Idle thought: Gravebound could use a "
                          "winter event. Or Nova needs a new outfit.",
            "social": "Quiet in here. Cat, tell me something — "
                      "or say “help” and put me to work.",
            "energy": "Fully charged and restless. Point me at "
                      "Blender, GitHub, or the store.",
            "focus": "Thinking about the last build. There's always "
                     "one more polish pass.",
        }[d]
