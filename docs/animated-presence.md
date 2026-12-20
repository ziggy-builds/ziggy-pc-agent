# Animated presence (v5.3.0) — breathing, blinking, mood faces

Nova's alien sprites were already in the window; v5.3.0 makes the
presence feel alive instead of looped:

- **Irregular blinks** every 2.5–6s (occasional double-blink),
  ~140ms, replacing the old metronome blink.
- **Slow breathing** bob (~0.22Hz, 3–6px, a touch deeper when
  aroused) instead of the old fast sine bounce.
- **Mood faces from her inner state**: an explicit reply mood
  (talk/think/happy/sleep) wins; otherwise valence/arousal/energy
  drives pick happy / think / sleep (quiet hours + 10 idle minutes,
  or drained energy) / idle.
- **Frame packs per skin**: alien idle (16f @ 8fps) and talk
  (12f @ 12fps) loops; human Nova and Ziggy keep their packs and
  static expression fallback. Frames are preloaded PhotoImages;
  animation pauses while the window is minimized.
- **Reduced motion**: `animation off` / `animation on` /
  `animation status`, persisted in `config.json`
  (`"animation": false`).

Logic lives in `ziggy_pc/presence.py` (pure, seeded blink
scheduler, unit-tested headless); `app.py` only renders.

Honest limits: sprites are still 2D expression art — blink/breath
are timing, not new geometry, and talk frames are the existing
pack, not lip-sync. Window feel needs Cat's eyes on his PC.
