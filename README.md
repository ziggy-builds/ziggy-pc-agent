# Ziggy PC — an AI agent that lives on your PC

A small robot-cat agent with a body built in **Blender**, source kept on
**GitHub**, running entirely on your Windows PC. No cloud, no account,
no pip installs — just Python 3 (already on the machine).

![Ziggy](assets/avatar_idle.png)

## Start it

1. Unzip anywhere (Desktop or Documents is fine).
2. Double-click **`START_ZIGGY.pyw`**.
3. Drag him by the picture. Double-click him for help. Type and hit Enter.

Click **Autostart** in his window and he'll wake up with Windows.
(Remove `ZiggyPC.bat` from your Startup folder to undo.)

## What he can do offline (v1)

| Say | He does |
|---|---|
| `help` | lists his tricks |
| `open chrome / steam / discord / notepad…` | opens the app (asks first) |
| `open github / youtube / payhip` | opens the site (asks first) |
| `open owner/repo` | opens that GitHub repo |
| `github search godot ai` | live GitHub repo search, top matches |
| `find files called hatchling` | searches Documents/Desktop/Downloads/Pictures |
| `remember that …` / `what do you remember` | local memory file in `Documents\ZiggyPC` |
| `make a blender dino` | writes a Blender Python script (dino/tree/rock/house/character) |
| `blender status` / `install blender` | finds Blender, or opens the official download |
| `install git` / `install ollama` | opens the official download — never installs behind your back |
| `system info`, `time`, `sleep` | the basics |

## Give him a real brain (optional, still 100% local)

1. Say `install ollama`, run the official installer.
2. In a terminal: `ollama pull llama3.2` (~2 GB, one time).
3. Restart Ziggy — he detects Ollama and open-ended chat switches on,
   thinking entirely on your PC.

Model/endpoint live in `Documents\ZiggyPC\config.json`
(`ollama_model`, `ollama_endpoint`). Bigger model = smarter + slower.

## His body (Blender)

- `assets/ziggy_avatar.blend` — open in Blender and remodel him.
- `assets/ziggy_avatar.glb` — drop him into Godot/Unity/web.
- `blender/build_avatar.py` — the script that built him; re-run it to
  re-render all six moods (idle/blink/talk/think/happy/sleep):
  `blender -b --python blender/build_avatar.py -- assets`

## Safety rules baked in

- Chat can never run shell commands. Opening apps/sites asks first.
- Installs are only ever *opened* for you to run yourself.
- Memory and config are plain JSON in `Documents\ZiggyPC` — read or
  delete them any time. `forget everything` clears memory in-chat.
- Voice (button) uses Windows' built-in speech, off by default.

## v2: all three upgrades

1. **Live Blender control** — “make a red blender dino”, “build a village
   in blender”: he runs Blender headless, shows a rendered preview in his
   window, saves `scene.blend` under `Documents\ZiggyPC\blender_builds`.
   Kinds: dino, tree, rock, house, character, forest, village + colours.
   “open builds” opens the folder, “open blender” launches Blender.
2. **Voice** — 🎙 Mic button: push-to-talk (Windows speech recognition),
   he answers out loud. Needs mic permission for desktop apps in
   Windows Settings > Privacy > Microphone.
3. **GitHub + PC tools** — “clone owner/repo”, “what changed”,
   “commit and push …” (always asks first), “remind me in 20 minutes
   to …”, “open project <name>”, “copy … to clipboard”,
   “what's on my clipboard”.

## Roadmap picks

Wake word · screen-aware help (local vision model) · smarter
coder model routing · semantic memory · desktop-pet mode ·
game-dev mode wired to the Hatchling project.
