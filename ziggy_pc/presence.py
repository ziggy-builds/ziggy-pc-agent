"""Animated presence logic (v5.3.0): pure, headless-testable.

The window owns pixels; this module owns timing and face choice:
irregular blinking, slow breathing, and mapping Nova's inner state
(drives/mood) plus the current reply mood to an expression sprite.
Zero dependencies.
"""
from __future__ import annotations

import math
import random

FACES = ("idle", "blink", "talk", "think", "happy", "sleep")


class BlinkScheduler:
    """Irregular blinks: every 2.5-6s, ~15% double-blinks.

    Deterministic under a seed so tests can assert the rhythm.
    update(now) -> True while eyelids are closed (~140ms).
    """

    BLINK_SECONDS = 0.14

    def __init__(self, seed: int | None = None,
                 start: float = 0.0) -> None:
        self._rng = random.Random(seed)
        self._next = start + self._interval()
        self._closed_until = -1.0
        self._double_at: float | None = None

    def _interval(self) -> float:
        return self._rng.uniform(2.5, 6.0)

    def update(self, now: float) -> bool:
        if self._double_at is not None and now >= self._double_at:
            self._closed_until = now + self.BLINK_SECONDS
            self._double_at = None
            self._next = now + self._interval()
        elif now >= self._next:
            self._closed_until = now + self.BLINK_SECONDS
            if self._rng.random() < 0.15:
                self._double_at = now + 0.35
            else:
                self._next = now + self._interval()
        return now < self._closed_until


def breathing_offset(now: float, arousal: float = 0.3) -> float:
    """Slow vertical bob in px: ~0.22Hz, amplitude 3-6px,
    a touch quicker/deeper when aroused. Never jittery."""
    arousal = max(0.0, min(1.0, arousal))
    freq = 0.20 + 0.10 * arousal          # Hz
    amp = 3.0 + 3.0 * arousal             # px
    return math.sin(now * 2.0 * math.pi * freq) * amp


def frame_index(now: float, count: int, fps: float) -> int:
    if count <= 0:
        return 0
    return int(now * fps) % count


def face_for(reply_mood: str = "idle", *, valence: float = 0.0,
             arousal: float = 0.3, energy: float = 0.6,
             quiet_hours: bool = False,
             idle_seconds: float = 0.0) -> str:
    """Pick the expression sprite.

    An explicit reply mood (talk/think/happy/sleep) always wins.
    Otherwise her inner state shows: sleepy in quiet hours after
    10 idle minutes or when energy is drained, happy on clearly
    positive valence, thoughtful when aroused-but-negative,
    idle the rest of the time.
    """
    if reply_mood in ("talk", "think", "happy", "sleep"):
        return reply_mood
    if energy <= 0.25:
        return "sleep"
    if quiet_hours and idle_seconds >= 600:
        return "sleep"
    if valence >= 0.35:
        return "happy"
    if valence <= -0.35 and arousal >= 0.55:
        return "think"
    return "idle"


def animation_enabled(config: dict | None) -> bool:
    """Reduced-motion opt-out: config 'animation': false."""
    if not config:
        return True
    return config.get("animation", True) is not False
