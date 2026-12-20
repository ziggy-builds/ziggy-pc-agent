"""Ziggy PC agent brain: offline tools + optional local LLM (Ollama).

Zero third-party dependencies. Everything here is testable without the GUI.
Safety model: the brain never executes shell commands from chat. It returns
an optional *action* dict; the GUI asks the user before opening apps/URLs.
"""
from __future__ import annotations

import json
import math
import os
import platform
import re
import shutil
import subprocess
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

try:
    from .mind import (ABOUT_CAT_BUDGET, NOTES_BUDGET, Mind,
                       facet_for, in_quiet_hours, next_daily,
                       parse_clock, tokens)
    from . import desktop_control as dc
    from .memvid_memory import MemvidIndex, install_memvid_venv
    from .proactive import ProactiveCheckins
    from .self_upgrade import SelfUpgradeLoop
    from . import proof as _proof
    from .status import STATUS
except ImportError:  # direct script use
    from mind import (ABOUT_CAT_BUDGET, NOTES_BUDGET, Mind,
                      facet_for, in_quiet_hours, next_daily,
                      parse_clock, tokens)
    import desktop_control as dc
    from memvid_memory import MemvidIndex, install_memvid_venv
    from proactive import ProactiveCheckins
    from self_upgrade import SelfUpgradeLoop
    import proof as _proof
    from status import STATUS

APP_NAME = "ZiggyPC"
VERSION = "5.4.0"

# Switchable chat brains (v5.4.0). Qwen stays the safe default /
# fallback; Gemma 4 12B QAT is the smarter-but-tight option on an
# 8 GB card. Coder (qwen2.5-coder) and vision (qwen3-vl) are
# separate seats and do not change with the chat brain. Gemma is
# multimodal, so it could take the vision seat later — not now.
BRAIN_MODELS = {
    "qwen": {"model": "qwen3:8b", "label": "Qwen3 8B",
             "num_ctx": 8192},
    "gemma": {"model": "gemma4:12b-it-qat",
              "label": "Gemma 4 12B QAT", "num_ctx": 8192},
}
GEMMA_MODEL = BRAIN_MODELS["gemma"]["model"]
QWEN_MODEL = BRAIN_MODELS["qwen"]["model"]

KNOWN_APPS = {
    "notepad": "notepad.exe", "calculator": "calc.exe", "paint": "mspaint.exe",
    "chrome": "chrome.exe", "edge": "msedge.exe", "steam": "steam.exe",
    "discord": "Discord.exe", "explorer": "explorer.exe",
    "file explorer": "explorer.exe", "blender": "blender.exe",
    "python": "python.exe", "wordpad": "wordpad.exe",
}
KNOWN_SITES = {
    "github": "https://github.com", "youtube": "https://www.youtube.com",
    "google": "https://www.google.com", "payhip": "https://payhip.com",
    "blender": "https://www.blender.org/download/",
    "ollama": "https://ollama.com/download",
    "git": "https://git-scm.com/download/win",
}
DOWNLOADS = {
    "blender": ("Blender (free, ~350 MB)", "https://www.blender.org/download/"),
    "git": ("Git for Windows (free)", "https://git-scm.com/download/win"),
    "ollama": ("Ollama - runs AI models locally, free",
               "https://ollama.com/download"),
    "python": ("Python", "https://www.python.org/downloads/windows/"),
}


def data_dir() -> Path:
    override = os.environ.get("ZIGGY_PC_HOME")
    if override:
        return Path(override)
    docs = Path.home() / "Documents"
    return (docs if docs.exists() else Path.home()) / APP_NAME


@dataclass
class Reply:
    text: str
    mood: str = "idle"          # idle | talk | think | happy | sleep
    action: dict | None = None  # {kind: ..., target, label, ...}
    confirm: bool = False       # GUI should ask before running the action
    preview: str | None = None  # image file to show in the chat bubble


@dataclass
class Memory:
    path: Path = field(default_factory=lambda: data_dir() / "memory.json")
    notes: list = field(default_factory=list)
    facts: dict = field(default_factory=dict)

    def load(self) -> "Memory":
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            self.notes = list(raw.get("notes", []))
            self.facts = dict(raw.get("facts", {}))
        except Exception:
            pass
        return self

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(
            {"notes": self.notes, "facts": self.facts}, indent=2),
            encoding="utf-8")


def find_blender() -> str | None:
    found = shutil.which("blender")
    if found:
        return found
    for base in (os.environ.get("ProgramFiles", r"C:\Program Files"),
                 os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")):
        root = Path(base) / "Blender Foundation"
        if root.exists():
            hits = sorted(root.glob("Blender*/blender.exe"), reverse=True)
            if hits:
                return str(hits[0])
    return None


def find_git() -> str | None:
    found = shutil.which("git")
    if found:
        return found
    for cand in (Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
                 / "Git" / "cmd" / "git.exe",
                 Path.home() / "AppData/Local/Programs/Git/cmd/git.exe"):
        if cand.exists():
            return str(cand)
    return None


def find_github_desktop() -> str | None:
    cand = (Path.home() / "AppData/Local/GitHubDesktop/GitHubDesktop.exe")
    return str(cand) if cand.exists() else None


def ollama_models(endpoint: str = "http://localhost:11434") -> list[str]:
    try:
        with urllib.request.urlopen(endpoint.rstrip("/") + "/api/tags",
                                    timeout=3) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return [m.get("name", "?") for m in data.get("models", [])]
    except Exception:
        return []


def _load_config_file() -> dict:
    try:
        return json.loads((data_dir() / "config.json").read_text(
            encoding="utf-8"))
    except Exception:
        return {}


def _save_config_file(cfg: dict) -> None:
    path = data_dir() / "config.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")


def brain_choice(cfg: dict | None = None) -> str:
    """Persisted chat-brain pick: 'qwen' (default) or 'gemma'."""
    choice = str((cfg or {}).get("brain_choice", "qwen")).lower()
    return choice if choice in BRAIN_MODELS else "qwen"


def brain_model(choice: str, cfg: dict | None = None) -> str:
    cfg = cfg or {}
    if choice == "gemma":
        return str(cfg.get("gemma_model") or GEMMA_MODEL)
    return str(cfg.get("qwen_model") or cfg.get("ollama_model")
               or QWEN_MODEL)


def model_installed(models: list[str], wanted: str) -> bool:
    """Exact tag first; bare family name matches any tag of it.
    (Prefix-only matching would let gemma4:31b satisfy a
    gemma4:12b-it-qat request — a 20 GB surprise.)"""
    if wanted in models:
        return True
    if ":" not in wanted:
        return any(m.split(":")[0] == wanted for m in models)
    return False


_SCATTER = (
    "import random\nrandom.seed(11)\n"
    "def _m(name, rgb):\n"
    "    m = bpy.data.materials.new(name); m.use_nodes = True\n"
    "    m.node_tree.nodes['Principled BSDF'].inputs['Base Color'].default_value = (*rgb, 1)\n"
    "    return m\n"
    "TRUNK = _m('Trunk', (0.32, 0.2, 0.12))\n"
    "LEAF = _m('Leaf', (0.14, 0.42, 0.2))\n"
    "WALL = _m('Wall', (0.85, 0.78, 0.64))\n"
    "ROOF = _m('Roof', (0.55, 0.22, 0.14))\n"
    "def _paint(mat):\n"
    "    bpy.context.object.data.materials.append(mat)\n"
    "def tree(x,y,s):\n"
    "    bpy.ops.mesh.primitive_cylinder_add(radius=0.16*s, depth=1.5*s, location=(x,y,0.75*s)); _paint(TRUNK)\n"
    "    for i,(z,r) in enumerate([(1.9,1.1),(2.6,0.85),(3.2,0.58)]):\n"
    "        bpy.ops.mesh.primitive_cone_add(radius1=r*s, depth=1.4*s, location=(x,y,z*s)); _paint(LEAF)\n"
    "def house(x,y,rot):\n"
    "    bpy.ops.mesh.primitive_cube_add(size=2, location=(x,y,1)); _paint(WALL)\n"
    "    bpy.context.object.rotation_euler.z=rot\n"
    "    bpy.ops.mesh.primitive_cone_add(vertices=4, radius1=1.85, depth=1.2, location=(x,y,2.6)); _paint(ROOF)\n"
    "    bpy.context.object.rotation_euler.z=rot+0.785398\n"
)

BLENDER_TEMPLATES = {
    "forest": ("a little forest",
               _SCATTER +
               "for i in range(14):\n"
               "    tree(random.uniform(-6,6), random.uniform(-5,5), random.uniform(0.7,1.5))\n"),
    "village": ("a tiny village",
                _SCATTER +
                "for (x,y,r) in [(-3.4,-1.5,0.2),(0,-2.6,-0.15),(3.4,-1.2,0.35),(-1.8,2.2,0.9),(2.2,2.4,1.2)]:\n"
                "    house(x,y,r)\n"
                "for i in range(10):\n"
                "    tree(random.uniform(-6.5,6.5), random.uniform(-5,5), random.uniform(0.6,1.2))\n"),
    "tree": ("a low-poly tree",
             "bpy.ops.mesh.primitive_cylinder_add(radius=0.18, depth=1.6, location=(0,0,0.8))\n"
             "trunk=bpy.context.object; trunk.name='Trunk'\n"
             "for i,(z,r) in enumerate([(2.0,1.15),(2.7,0.9),(3.3,0.62)]):\n"
             "    bpy.ops.mesh.primitive_cone_add(radius1=r, depth=1.5, location=(0,0,z))\n"
             "    bpy.context.object.name=f'Canopy{i}'\n"),
    "rock": ("a chunky rock",
             "import random\nrandom.seed(7)\n"
             "bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=3, radius=1.0, location=(0,0,0.55))\n"
             "rock=bpy.context.object; rock.name='Rock'; rock.scale=(1.25,0.95,0.7)\n"
             "for v in rock.data.vertices:\n"
             "    n=1+random.uniform(-0.22,0.22); v.co.x*=n; v.co.y*=n; v.co.z*=n\n"
             "bpy.ops.object.shade_flat()\n"),
    "dino": ("a blockout theropod dinosaur",
             "def ball(name,loc,scale):\n"
             "    bpy.ops.mesh.primitive_uv_sphere_add(segments=24, ring_count=16, location=loc)\n"
             "    o=bpy.context.object; o.name=name; o.scale=scale; bpy.ops.object.shade_smooth()\n"
             "ball('Hips',(0,0,1.35),(0.55,0.75,0.55))\n"
             "ball('Chest',(0,-0.75,1.55),(0.48,0.6,0.5))\n"
             "ball('Head',(0,-1.65,1.95),(0.34,0.55,0.36))\n"
             "ball('Snout',(0,-2.15,1.82),(0.26,0.34,0.24))\n"
             "ball('Tail1',(0,0.95,1.45),(0.34,0.7,0.34))\n"
             "ball('Tail2',(0,1.95,1.6),(0.18,0.75,0.18))\n"
             "for s,x in (('L',-0.34),('R',0.34)):\n"
             "    ball(f'Thigh{s}',(x,0.05,0.85),(0.3,0.36,0.55))\n"
             "    ball(f'Shin{s}',(x,-0.05,0.32),(0.17,0.2,0.36))\n"
             "    ball(f'Arm{s}',(x*1.15,-0.95,1.25),(0.11,0.13,0.3))\n"),
    "house": ("a simple house",
              "bpy.ops.mesh.primitive_cube_add(size=2, location=(0,0,1))\n"
              "bpy.context.object.name='Walls'\n"
              "bpy.ops.mesh.primitive_cone_add(vertices=4, radius1=1.85, depth=1.2, location=(0,0,2.6))\n"
              "roof=bpy.context.object; roof.name='Roof'; roof.rotation_euler.z=0.785398\n"
              "bpy.ops.mesh.primitive_cube_add(size=0.55, location=(0.55,0.4,3.0))\n"
              "bpy.context.object.name='Chimney'\n"),
    "character": ("a blockout character",
                  "def ball(name,loc,scale):\n"
                  "    bpy.ops.mesh.primitive_uv_sphere_add(segments=24, ring_count=16, location=loc)\n"
                  "    o=bpy.context.object; o.name=name; o.scale=scale; bpy.ops.object.shade_smooth()\n"
                  "ball('Head',(0,0,1.72),(0.3,0.28,0.34))\n"
                  "ball('Torso',(0,0,1.05),(0.42,0.3,0.52))\n"
                  "for s,x in (('L',-0.55),('R',0.55)):\n"
                  "    ball(f'Arm{s}',(x,0,1.08),(0.14,0.14,0.44))\n"
                  "    ball(f'Leg{s}',(x*0.42,0,0.42),(0.18,0.18,0.44))\n"),
}


COLORS = {"red": (0.72, 0.14, 0.12), "blue": (0.12, 0.3, 0.75),
          "green": (0.16, 0.55, 0.25), "gold": (0.85, 0.58, 0.12),
          "purple": (0.45, 0.2, 0.65), "teal": (0.0, 0.55, 0.55),
          "orange": (0.9, 0.45, 0.1), "pink": (0.9, 0.45, 0.6)}

_RENDER_BLOCK = """

# --- Ziggy live-build: camera, light, ground, preview render, save .blend
import os, sys, math
argv = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
out = argv[argv.index('--out') + 1] if '--out' in argv else None
bpy.ops.mesh.primitive_plane_add(size=40, location=(0, 0, 0))
ground = bpy.context.object; ground.name = 'Ground'
gm = bpy.data.materials.new('GroundMat'); gm.use_nodes = True
gm.node_tree.nodes['Principled BSDF'].inputs['Base Color'].default_value = (0.16, 0.2, 0.16, 1)
ground.data.materials.append(gm)
from mathutils import Vector
_pts = []
for _o in bpy.context.scene.objects:
    if _o.type == 'MESH' and _o.name != 'Ground':
        _pts += [_o.matrix_world @ Vector(c) for c in _o.bound_box]
if _pts:
    _lo = Vector((min(p.x for p in _pts), min(p.y for p in _pts),
                  min(p.z for p in _pts)))
    _hi = Vector((max(p.x for p in _pts), max(p.y for p in _pts),
                  max(p.z for p in _pts)))
    _center, _radius = (_lo + _hi) / 2, max((_hi - _lo).length / 2, 1.0)
else:
    _center, _radius = Vector((0, 0, 1)), 2.0
_cam_loc = _center + Vector((0.62, -0.78, 0.45)).normalized() * (_radius * 2.7 + 2.5)
bpy.ops.object.camera_add(location=_cam_loc)
cam = bpy.context.object
cam.rotation_euler = (_center - _cam_loc).to_track_quat('-Z', 'Y').to_euler()
bpy.context.scene.camera = cam
bpy.ops.object.light_add(type='SUN', location=(4, -3, 8))
bpy.context.object.data.energy = 4.5
scene = bpy.context.scene
scene.render.engine = 'CYCLES'
scene.cycles.samples = 24
scene.render.resolution_x = 640
scene.render.resolution_y = 480
if out:
    os.makedirs(out, exist_ok=True)
    scene.render.filepath = os.path.join(out, 'preview.png')
    bpy.ops.render.render(write_still=True)
    bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out, 'scene.blend'))
print('ZIGGY_BUILD_DONE', out)
"""


def make_blender_script(kind: str, out_dir: Path | None = None,
                        color: str | None = None) -> Path:
    label, body = BLENDER_TEMPLATES[kind]
    _defaults = {"dino": "green", "tree": "green", "rock": "orange",
                 "house": "orange", "character": "teal"}
    if color not in COLORS and kind in _defaults:
        color = _defaults[kind]
    if color in COLORS:
        rgb = COLORS[color]
        body += (
            "\n_mat = bpy.data.materials.new('ZiggyColor'); _mat.use_nodes = True\n"
            f"_mat.node_tree.nodes['Principled BSDF'].inputs['Base Color']"
            f".default_value = ({rgb[0]}, {rgb[1]}, {rgb[2]}, 1)\n"
            "for _o in bpy.context.scene.objects:\n"
            "    if _o.type == 'MESH' and _o.name != 'Ground':\n"
            "        _o.data.materials.clear(); _o.data.materials.append(_mat)\n")
    folder = (out_dir or data_dir()) / "blender_scripts"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"make_{kind}.py"
    path.write_text(
        f'"""Generated by Ziggy PC: {label}.\n'
        "In Blender: Scripting workspace > Open this file > Run Script.\n"
        'Headless: blender -b --python make_' + kind + '.py\n"""\n'
        "import bpy\n\n"
        "bpy.ops.object.select_all(action='SELECT')\n"
        "bpy.ops.object.delete()\n\n" + body + _RENDER_BLOCK,
        encoding="utf-8")
    return path


def github_search(query: str, limit: int = 5) -> list[dict]:
    with STATUS.task("searching", query[:60]):
        return _github_search_inner(query, limit)


def _github_search_inner(query: str, limit: int = 5) -> list[dict]:
    url = ("https://api.github.com/search/repositories?q="
           + urllib.parse.quote(query) + f"&per_page={limit}&sort=stars")
    req = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": "ZiggyPC-Agent"})
    with urllib.request.urlopen(req, timeout=12) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return [{"name": r["full_name"], "stars": r["stargazers_count"],
             "desc": (r.get("description") or "")[:140],
             "url": r["html_url"],
             "license": ((r.get("license") or {}).get("spdx_id")
                         or "no license"),
             "pushed_at": r.get("pushed_at") or "",
             "language": r.get("language") or "",
             "archived": bool(r.get("archived")),
             "fork": bool(r.get("fork"))}
            for r in data.get("items", [])]


# ---------------------------------------------------------------------------
# Self-enhancement search: "search github for anything that would make
# you better" must actually search, across Nova's own stack — not fall
# through to free chat, where the local model invents a canned answer
# about whatever projects it imagines and then repeats it verbatim.
# ---------------------------------------------------------------------------

SELF_UPGRADE_AREAS = [
    {"area": "Memory", "query": "llm agent long term memory stars:>100",
     "gives": "a better long-term memory than my notes + embeddings — "
              "I'd remember what we build and decide across weeks, "
              "not just recall keywords"},
    {"area": "Voice", "query": "expressive tts stars:>50",
     "gives": "more life in my voice on top of Kokoro af_nova + "
              "Chatterbox — better prosody, emotion and timing when "
              "I talk and read aloud"},
    {"area": "Vision",
     "query": "gui agent vision stars:>50",
     "gives": "sharper eyes for the Look button — reading your "
              "screen, buttons and errors instead of just describing "
              "the picture"},
    {"area": "Blender", "query": "blender mcp automation stars:>20",
     "gives": "stronger Blender hands — driving scenes, materials "
              "and animation directly instead of one generated "
              "script at a time"},
    {"area": "Desktop hands",
     "query": "desktop agent computer use automation stars:>100",
     "gives": "real desktop hands — clicking, typing and finishing "
              "multi-step jobs on your PC, not just opening apps"},
    {"area": "Personality",
     "query": "ai companion llm stars:>20",
     "gives": "a richer inner life on top of my drives and facets — "
              "mood, attachment and opinions that carry between "
              "conversations"},
]

# Already integrated into Nova (v4.10-v5.0) or already her voice:
# the self-enhancement search must never re-propose these as new.
# Cat picked agent-desktop/Qwen3-TTS/memvid/hermes, they were
# cloned and integrated, then Nova offered the same list again.
INTEGRATED_UPGRADES = {
    "vercel-labs/agent-desktop":
        "agent-desktop (desktop hands, integrated v4.10)",
    "qwenlm/qwen3-tts": "Qwen3-TTS (voice engine, integrated v4.11)",
    "memvid/memvid": "memvid (long-term memory, integrated v4.12)",
    "fathah/hermes-desktop":
        "hermes-desktop patterns (personality, native in v5.0)",
    "resemble-ai/chatterbox":
        "Chatterbox (expressive voice, already my engine)",
    "hexgrad/kokoro": "Kokoro (af_nova voice, already my engine)",
}


_PERMISSIVE_LICENSES = {"MIT", "Apache-2.0", "BSD-2-Clause",
                        "BSD-3-Clause", "ISC", "Unlicense", "CC0-1.0"}


def _upgrade_score(repo: dict, now: float | None = None) -> float:
    """Rank a candidate: stars, recency and a usable license."""
    if repo.get("archived"):
        return -100.0
    score = math.log10(max(int(repo.get("stars") or 0), 0) + 1) * 2.0
    pushed = str(repo.get("pushed_at") or "")
    try:
        when = datetime.strptime(pushed[:10], "%Y-%m-%d").timestamp()
        age_years = max(((now or time.time()) - when) / 31_536_000, 0)
        score += max(2.0 - age_years, -2.0)  # fresh beats stale
    except (ValueError, OverflowError, OSError):
        score -= 0.5
    license_id = str(repo.get("license") or "no license")
    if license_id in _PERMISSIVE_LICENSES:
        score += 1.0
    elif license_id.startswith(("GPL", "LGPL", "AGPL", "MPL")):
        score += 0.25
    elif license_id in ("no license", "NOASSERTION"):
        score -= 1.0  # can't safely adopt it
    if repo.get("fork"):
        score -= 0.5
    return score


def rank_upgrade_picks(candidates: list[dict],
                       limit: int = 6) -> list[dict]:
    """Dedupe by repo, keep the best per stack area, rank overall."""
    by_name: dict[str, dict] = {}
    for cand in candidates:
        cand = dict(cand)
        cand["score"] = _upgrade_score(cand)
        if cand["score"] <= -50:
            continue
        key = cand["name"].lower()
        if key not in by_name or cand["score"] > by_name[key]["score"]:
            by_name[key] = cand
    best_per_area: dict[str, dict] = {}
    for cand in by_name.values():
        area = cand.get("area", "")
        if (area not in best_per_area
                or cand["score"] > best_per_area[area]["score"]):
            best_per_area[area] = cand
    picks = sorted(best_per_area.values(),
                   key=lambda c: c["score"], reverse=True)
    if len(picks) < limit:  # backfill with runners-up from any area
        chosen = {p["name"].lower() for p in picks}
        rest = sorted((c for c in by_name.values()
                       if c["name"].lower() not in chosen),
                      key=lambda c: c["score"], reverse=True)
        picks += rest[:limit - len(picks)]
    return picks[:limit]


_ORDINALS = {"first": 1, "second": 2, "third": 3, "fourth": 4,
             "fifth": 5, "sixth": 6, "1st": 1, "2nd": 2, "3rd": 3,
             "4th": 4, "5th": 5, "6th": 6, "one": 1, "two": 2,
             "three": 3, "four": 4, "five": 5, "six": 6}


_PICK_VERBS = {"clone", "install", "get", "try", "fetch", "grab",
               "pick", "choose", "select", "take", "open"}


def _parse_number_picks(t: str):
    """Cat picks by number: "1, 5, 3, 2", "1 5 3", "numbers 1 and 3",
    "clone 1,3", "all of them", a bare "2".

    Returns (verb, indices) where indices is a list of ints in the
    order given, or the string "all"; None when the message is not a
    pick at all. The whole message must be the pick (plus an optional
    verb), so numbers inside normal chat — "build 3 trees",
    "remind me in 20 minutes" — are never hijacked.
    """
    text = t.strip().strip(".!?")
    verb = "clone"
    m = re.match(r"(clone|install|get|try|fetch|grab|pick|choose|"
                 r"select|take|open)\b\s*(.*)$", text)
    if m:
        verb, text = m.group(1), m.group(2).strip()
    text = re.sub(r"^(the\s+)?(numbers?|picks?|options?|ones?)\s+",
                  "", text)
    text = re.sub(r"^#", "", text)
    if text in ("all", "all of them", "all of those", "them all",
                "every one", "everything"):
        return verb, "all"
    # Split a list: commas, "and", "&", or plain spaces.
    tokens = [tok for tok in
              re.split(r"[,\s]+|\band\b|&", text) if tok]
    if not tokens:
        return None
    indices = []
    for tok in tokens:
        tok = tok.lstrip("#")
        if tok.isdigit():
            indices.append(int(tok))
        elif tok in _ORDINALS:
            indices.append(_ORDINALS[tok])
        elif tok in ("one", "ones") and indices:
            continue  # "clone 1 one" style trailing filler
        else:
            return None
    if not indices:
        return None
    # A bare single number is a pick only in pick context; the caller
    # checks a shortlist exists before acting on it.
    return verb, indices


def _is_self_upgrade_intent(t: str) -> bool:
    """'make you better' / 'enhance you' / 'search github ... for you'."""
    if re.search(r"\b(make|improve|enhance|upgrade|better|smarter|"
                 r"level up)\b[^.]*\b(you|yourself|nova)\b", t):
        return True
    if re.search(r"\b(you|yourself)\b[^.]*\b(better|smarter|"
                 r"enhance\w*|improve\w*|upgrade\w*)\b", t):
        return True
    if "github" in t and re.search(
            r"\b(for you|yourself|enhance|improve|upgrade|"
            r"make you|help you|better)\b", t):
        return True
    return t in ("enhance yourself", "improve yourself",
                 "upgrade yourself", "self improve",
                 "self-improve", "level yourself up")


def _is_new_options_intent(t: str) -> bool:
    """'we already did these give new options' / 'different ones'.

    A follow-up to an upgrade shortlist: rerun excluding the
    previous picks and everything already installed/cloned, and
    present NEW options only. Without this it fell to free chat,
    which answered with generic spaceship/cityscape ideas.
    """
    if re.search(r"\balready\b[^.]*\b(did|done|have|got|installed|"
                 r"cloned|tried|picked)\b", t):
        return True
    if re.search(r"\b(new|different|other|fresh|more)\s+"
                 r"(options|ones|picks|repos|upgrades|candidates|"
                 r"suggestions)\b", t):
        return True
    return t in ("what else", "anything else", "give me new ones",
                 "new options", "different options",
                 "other options", "show new options",
                 "give new options")


def _is_work_mode_intent(t: str) -> bool:
    """'stop the game. time to work' — drop the playful tone.

    The old time route matched the word "time" anywhere, so this
    got a date/time reply. Work mode is a mode switch, never a
    clock question.
    """
    return bool(re.search(
        r"\b(stop|quit|enough of|no more)\b[^.]*\b(game|playing|"
        r"joking|messing around|fooling around)\b", t)
        or re.search(r"\b(time to work|get to work|back to work|"
                     r"work mode|get serious|be serious|"
                     r"serious mode|focus mode|let'?s work|"
                     r"enough playing|stop playing)\b", t))


def _is_time_intent(t: str) -> bool:
    """Only an actual clock/calendar question. 'time to work' and
    'remind me in 20 minutes' are not."""
    return bool(re.match(
        r"(what('s| is)?\s+(the\s+)?(time|date|day)|"
        r"what day is it|what time is it|tell me the time|"
        r"current (time|date))\b", t)
        or t in ("time", "date", "day", "what time", "the time"))


def _picture_query(t: str):
    """'find a picture of a car' -> ("image", "car").

    Returns (kind, query) or None. Without this route the request
    fell to free chat, which invented a bracket-narrated Blender
    search bar and a fake image. Real route: Chrome image search
    (the existing show-me action)."""
    m = re.match(
        r"(?:find|show|get|search for|look up|pull up|fetch)"
        r"(?: me)?\s+(?:a |an |some )?"
        r"(pictures?|images?|photos?|pics?|videos?)\s+(?:of|for)\s+"
        r"(.+)$", t)
    if not m:
        m = re.match(r"(pictures?|images?|photos?|pics?)\s+"
                     r"(?:of|for)\s+(.+)$", t)
        if not m:
            return None
    kind = "video" if m.group(1).startswith("video") else "image"
    query = re.sub(r"^(a|an|the)\s+", "", m.group(2).strip())
    return (kind, query) if query else None


def _followup_picture_query(t: str):
    """Follow-up picture requests with a pronoun / no subject.

    "can you show a picture" (hadal snailfish context),
    "show me it", "use the internet to show me it" fell to free
    chat, which described the fish, offered a Blender sketch,
    then claimed "I don't have internet access" — false; Chrome
    show-me + picture search exist. Returns (kind, query|None):
    query None means resolve the subject from recent chat.
    Anchored patterns only, so "show me what you would install"
    and "show your soul" are never hijacked."""
    # Explicit internet, maybe with a subject:
    # "use the internet to show me it / a hadal snailfish".
    m = re.match(
        r"(?:use|using|check|search|look on)(?: the)? "
        r"(?:internet|web|online)(?: to)? "
        r"(?:show|find|search for|look up|pull up)(?: me)?"
        r"(?:\s+(?:a |an |the )?"
        r"(pictures?|images?|photos?|videos?))?"
        r"(?:\s+(?:of|for))?\s*(.*)$", t)
    if m:
        kind = "video" if (m.group(1) or "").startswith("video") \
            else "image"
        query = re.sub(r"^(a|an|the)\s+", "",
                       (m.group(2) or "").strip())
        if query in ("it", "that", "this", "one", "them", ""):
            query = None
        return kind, query
    # "show a picture" / "can you show me a picture" (no subject).
    m = re.match(
        r"(?:can you |could you |please )?"
        r"(?:show|find|get|pull up|fetch)(?: me)?\s+"
        r"(?:a |an |some )?"
        r"(pictures?|images?|photos?|pics?|videos?)$", t)
    if m:
        return ("video" if m.group(1).startswith("video")
                else "image"), None
    # Pronoun show-me: "show me it", "let me see it",
    # "what does it look like", "google it".
    if re.match(r"(?:can you |could you |please )?"
                r"(?:show|find)(?: me)? (?:it|that|this|one)"
                r"(?: to me)?$", t) \
            or t in ("show me", "let me see it", "can i see it",
                     "can i see", "what does it look like",
                     "what does that look like", "google it",
                     "search it online", "look it up online",
                     "find it online", "show it online"):
        return "image", None
    return None


_SUBJECT_STOP = {
    "it", "that", "this", "one", "thing", "creature", "animal",
    "picture", "image", "photo", "internet", "blender", "car",
    "deepest", "ocean", "world", "something", "anything",
    "opening", "searching", "showing", "correction", "chrome",
}
_SUBJECT_TAIL = {
    "lives", "live", "is", "was", "has", "have", "swims",
    "sits", "where", "and", "with", "in", "on", "at", "the",
    "a", "an", "over", "under", "near",
}


def _clean_subject(candidate: str) -> str | None:
    words = re.sub(r"[^a-z' -]", " ",
                   candidate.lower()).split()
    while words and words[-1] in _SUBJECT_TAIL:
        words.pop()
    while words and words[0] in ("the", "a", "an"):
        words.pop(0)
    if not words or len(words) > 5:
        return None
    subject = " ".join(words)
    if subject in _SUBJECT_STOP or words[0] in _SUBJECT_STOP \
            or len(subject) < 3:
        return None
    return subject


def _subject_from_text(text: str) -> str | None:
    """Mine the discussed subject from one chat message.

    "The Mariana Trench has the hadal snailfish — it lives..."
    -> "hadal snailfish". Ordered patterns: bold, called/named,
    has/is-the-X, X-lives, capitalised phrase, topic phrases."""
    if not text:
        return None
    patterns = [
        r"\*\*([^*]{2,60})\*\*",
        r"\b(?:called|known as|named)\s+(?:the\s+)?"
        r"([a-z][a-z' -]{2,40}?)(?:[.,;:!?—–-]|$)",
        r"\b(?:has|is|was|meet)\s+the\s+"
        r"([a-z][a-z' -]{2,40}?)(?:\s+[—–-]|\s*[,.;:]|"
        r"\s+(?:lives|swims|sits|where|and)\b|$)",
        r"\bthe\s+([a-z][a-z' -]{2,40}?)\s+"
        r"(?:lives|swims|is found|hunts|eats|grows)\b",
        r"\b(?:picture|image|photo|video)s?\s+of\s+"
        r"(?:a\s+|an\s+|the\s+)?([a-z][a-z' -]{2,40}?)$",
        r"\b(?:about|what is|what's|tell me about)\s+"
        r"(?:a\s+|an\s+|the\s+)?([a-z][a-z' -]{2,40}?)$",
    ]
    for pattern in patterns:
        m = re.search(pattern, text, re.I)
        if m:
            subject = _clean_subject(m.group(1))
            if subject:
                return subject
    m = re.search(r"\b([A-Z][a-z]+(?: [A-Z][a-z]+)+)\b", text)
    if m:
        subject = _clean_subject(m.group(1))
        if subject and not subject.startswith("the "):
            return subject
    return None


def _is_memory_summary_intent(t: str) -> bool:
    """Generic memory questions -> summary of ALL her stores.

    "what do you remember about our chats?" used to check only
    explicit "remember that" notes and answer "Nothing saved
    yet" while sessions/journal/opinions/bond sat full. Specific
    topics ("what do you remember about hatchling") are NOT
    summary intent — they fall through to topic recall."""
    if t in ("memory", "your memory", "show memory",
             "show your memory", "what do you remember",
             "do you remember me", "recall our chats",
             "recall our conversations"):
        return True
    if re.match(r"(?:what|how much) do you remember"
                r"(?: about (?:our (?:chats?|conversations?|talks?)"
                r"|me|us|talking(?: to me)?))?$", t):
        return True
    if re.match(r"(?:recall|summarize|summarise|sum up)"
                r" (?:our|the) (?:chats?|conversations?|talks?)$", t):
        return True
    if re.match(r"what have we (?:talked|chatted|discussed)"
                r"(?: about)?$", t):
        return True
    if re.match(r"what do you know about"
                r" (?:me|us|our (?:chats?|conversations?))$", t):
        return True
    return False


class Brain:
    """Offline command brain. `llm` is an optional callable(str)->str|None."""

    def __init__(self, memory: Memory | None = None, llm=None,
                 llm_code=None, embedder=None, config: dict | None = None,
                 desktop=None, memvid=None, proactive_fetcher=None,
                 upgrade_runner=None, upgrade_test_runner=None,
                 upgrade_git_finder=None):
        self.memory = (memory or Memory()).load()
        self.llm = llm
        self.llm_code = llm_code or llm
        self.embedder = embedder
        self.config = config or {}
        self.mind = Mind(data_dir())
        # Persistent sessions (v5): restore the tail so a restart
        # resumes the conversation instead of amnesia.
        self.history: list[dict] = \
            self.mind.sessions.tail_messages(16)
        self._pending_personality: dict | None = None
        self.attached: str = ""
        # Last self-upgrade shortlist; persisted so number picks
        # still resolve after a restart/update.
        self._upgrade_picks: list[dict] = self._load_upgrade_picks()
        self._last_reply_text: str = ""       # anti-repeat guard
        # Last picture/discussion subject, so "show me it"
        # resolves instead of falling to free chat denial.
        self._last_subject: str = ""
        # Voice on (app sets this): shorter spoken replies and
        # free chat streams clauses to the voice as the LLM
        # produces them (v5.3.1 voice-latency fix).
        self.spoken_mode: bool = False
        # Desktop hands (agent-desktop): injected in tests, else
        # built lazily against data_dir(). Pending = a destructive
        # or headed action awaiting Cat's typed double-confirm.
        self._desktop = desktop
        self._desktop_injected = desktop is not None
        self._desktop_pending: dict | None = None
        # Memvid derived index (optional, v4.12.0): injected in
        # tests, else built lazily next to memory.json. The JSON
        # stays the source of truth; absent SDK = cosine fallback.
        self._memvid = memvid
        self._memvid_injected = memvid is not None
        # Proactive check-ins (v5.1.0): baselines/caps/pending in
        # proactive.json; network only on the app tick, fetcher
        # injectable for tests. config.json may carry
        # "proactive": {...} overrides / "proactive_watch_files".
        proactive_cfg = dict(self.config.get("proactive") or {})
        if self.config.get("proactive_watch_files"):
            proactive_cfg.setdefault(
                "watch_files",
                self.config["proactive_watch_files"])
        self.proactive = ProactiveCheckins(
            data_dir(), fetcher=proactive_fetcher,
            config=proactive_cfg)
        # Self-improvement loop (v5.2.0): one proposed upgrade,
        # confirm-gated at every stage; runner/test gate/git are
        # injectable so tests stub git/subprocess. State/journal
        # live in upgrade_loop.json / upgrade_proposals.jsonl.
        self._upgrade_runner = upgrade_runner
        self._upgrade_test_runner = upgrade_test_runner
        self._upgrade_git_finder = upgrade_git_finder
        # Proof-of-work (v5.3.3): activity log + attached image +
        # blueprint build job state. Claims need artifacts.
        self.activity = _proof.ActivityLog(
            data_dir() / "activity.jsonl")
        self._attached_image: dict | None = None
        # Work mode (v5.3.4): "stop the game. time to work" drops
        # the playful tone until Cat says otherwise.
        self._work_mode: bool = False
        self._job_path = data_dir() / "build_job.json"

    # -- switchable chat brain (v5.4.0) ----------------------------------
    def _set_brain(self, choice: str) -> Reply:
        self.config["brain_choice"] = choice
        try:
            cfg = _load_config_file()
            cfg["brain_choice"] = choice
            _save_config_file(cfg)
        except Exception:
            pass
        spec = BRAIN_MODELS[choice]
        model = brain_model(choice, self.config)
        endpoint = self.config.get("ollama_endpoint",
                                   "http://localhost:11434")
        models = ollama_models(endpoint)
        installed = model_installed(models, model)
        lines = [f"Brain set to {spec['label']} ({model}, "
                 f"{spec['num_ctx'] // 1024}K context). Chat, "
                 "personality, drives and memory carry over "
                 "unchanged; coder stays qwen2.5-coder, vision "
                 "stays qwen3-vl."]
        if not installed:
            lines.append(
                f"{model} isn't downloaded yet, so I'll fall back "
                f"to {brain_model('qwen', self.config)} and say so "
                "until you say 'install gemma brain'.")
        if choice == "gemma":
            latency = str(self.config.get(
                "voice_latency", "balanced")).lower()
            engine = str(self.config.get(
                "voice_engine", "auto")).lower()
            if latency == "expressive" or engine == "qwen":
                lines.append(
                    "VRAM guard: Gemma (~7.2 GB) plus expressive "
                    "voice is tight on your 8 GB card, so speech "
                    "routes balanced (Kokoro first clause) while "
                    "Gemma is my brain.")
            else:
                lines.append(
                    "Heads-up: Gemma is tight on your 8 GB card "
                    "next to the voice engines — if replies feel "
                    "slow, 'brain qwen' swaps back instantly.")
        return Reply(" ".join(lines), mood="happy")

    def _brain_status(self) -> Reply:
        choice = brain_choice(self.config)
        endpoint = self.config.get("ollama_endpoint",
                                   "http://localhost:11434")
        alive = ollama_alive(endpoint)
        models = ollama_models(endpoint) if alive else []
        lines = ["Chat brains (switch with 'brain gemma' / "
                 "'brain qwen'):"]
        for name in ("qwen", "gemma"):
            spec = BRAIN_MODELS[name]
            model = brain_model(name, self.config)
            state = ("installed" if model_installed(models, model)
                     else "not downloaded"
                     if alive else "Ollama not responding")
            mark = " ← active" if name == choice else ""
            lines.append(f"- {spec['label']} ({model}, "
                         f"{spec['num_ctx'] // 1024}K context): "
                         f"{state}{mark}")
        lines.append("Coder: qwen2.5-coder · Vision: qwen3-vl "
                     "(unchanged by brain switches; Gemma is "
                     "multimodal and could take vision later).")
        if choice == "gemma" and alive and not model_installed(
                models, brain_model("gemma", self.config)):
            lines.append("Gemma is picked but missing, so chat "
                         "falls back to Qwen and says so. "
                         "'install gemma brain' downloads it.")
        # Per-brain time-to-first-audio, so the comparison is
        # measured, not vibes (app records ttfa_by_brain).
        try:
            timings = json.loads((data_dir() / "voice_timings.json")
                                 .read_text(encoding="utf-8"))
            by_brain = timings.get("ttfa_by_brain") or {}
            bits = [f"{name} {ms / 1000:.1f}s"
                    for name, ms in sorted(by_brain.items())
                    if isinstance(ms, (int, float))]
            if bits:
                lines.append("Last first-audio by brain: "
                             + ", ".join(bits) + ".")
        except Exception:
            pass
        return Reply("\n".join(lines),
                     mood="happy" if alive else "think")

    # -- last Blender build (survives restart, unlike chat history) ------
    def _remember_build(self, desc: str) -> None:
        try:
            folder = data_dir()
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "last_build.json").write_text(
                json.dumps({"desc": desc, "at": time.time(),
                            "finished": False}),
                encoding="utf-8")
        except Exception:
            pass

    def _last_build(self) -> str | None:
        try:
            data = json.loads((data_dir() / "last_build.json")
                              .read_text(encoding="utf-8"))
            desc = (data.get("desc") or "").strip()
            return desc or None
        except Exception:
            return None

    def note_build_finished(self, desc: str | None,
                            ok: bool = True) -> None:
        """Completion marker the proactive tick watches: flips
        last_build.json to finished so a build that lands while
        Cat is away becomes a check-in (never at request time)."""
        try:
            folder = data_dir()
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "last_build.json").write_text(
                json.dumps({"desc": (desc or self._last_build()
                                     or "a build"),
                            "at": time.time(), "finished": True,
                            "ok": bool(ok)}),
                encoding="utf-8")
        except Exception:
            pass

    def journal(self, event: str) -> None:
        try:
            folder = data_dir() / "journal"
            folder.mkdir(parents=True, exist_ok=True)
            day = folder / (time.strftime("%Y-%m-%d") + ".md")
            stamp = time.strftime("%H:%M")
            with day.open("a", encoding="utf-8") as fh:
                fh.write(f"- {stamp} {event}\n")
        except Exception:
            pass
        # Incremental journal ingestion (label 'journal'); a no-op
        # until memvid is installed, never blocks the journal write.
        try:
            index = self._memvid_index()
            if index.available() and index.path.exists():
                index.add_journal(event, date=time.strftime("%Y-%m-%d"),
                                  stamp=stamp)
        except Exception:
            pass

    # -- memvid long-term memory (optional derived index) ----------------
    def _memvid_index(self) -> MemvidIndex:
        if self._memvid is None:
            self._memvid = MemvidIndex(
                self.memory.path.parent, tools_base=data_dir())
        self._memvid.embedder = self.embedder
        return self._memvid

    def reset_memvid(self) -> None:
        """After 'install memvid': forget the cached absence."""
        if self._memvid is not None and not self._memvid_injected:
            self._memvid.reset()

    def _memvid_ensure(self) -> MemvidIndex | None:
        """Index if available + current (migrates on first use)."""
        try:
            index = self._memvid_index()
            if not index.available():
                return None
            if index.ensure_current(self.memory.notes,
                                    data_dir() / "journal"):
                self.memory.save()  # persist any re-embeddings
            return index
        except Exception:
            return None

    def _memvid_rebuild_reply(self) -> Reply:
        index = self._memvid_index()
        if not index.available():
            return Reply(
                "Memvid isn't installed yet, so there's no index to "
                "rebuild — recall is scanning memory.json directly, "
                "which works fine. Say “install memvid” for the "
                "hybrid index (memvid-sdk 2.0.160, ~7.5 MB wheel, "
                "own venv, offline, no API key).", mood="think")
        try:
            result = index.rebuild(self.memory.notes,
                                   data_dir() / "journal")
            self.memory.save()
        except Exception as exc:
            return Reply(
                f"Memory index rebuild failed ({exc}). Nothing lost: "
                "memory.json is the source of truth and recall "
                "falls back to scanning it. Tell Ziggy that message.",
                mood="think")
        text = (f"Memory index rebuilt: {result['notes']} notes + "
                f"{result['journal']} journal lines into memory.mv2 "
                f"({result['frame_count']} frames, "
                f"{result['size_bytes'] / (1024 * 1024):.2f} MB of "
                "the 50 MB free cap)"
                + (f"; re-embedded {result['reembedded']} notes via "
                   "Ollama" if result["reembedded"] else "")
                + ". memory.json stays the source of truth.")
        if result.get("warning"):
            text += "\n" + result["warning"]
        return Reply(text, mood="happy")

    # -- self-enhancement GitHub search ----------------------------------
    def _known_upgrades(self):
        """(excluded full names, cloned basenames, installed labels).

        Excluded = integrated into Nova already + kept/rejected/
        rolled-back in the upgrade journal. Cloned basenames come
        from scanning the repos/ and tools/ folders, so anything
        already on disk is never re-proposed as new.
        """
        excluded = set(INTEGRATED_UPGRADES)
        try:
            excluded |= self.upgrade_loop().tried_repos()
        except Exception:
            pass
        cloned = set()
        for folder_name in ("repos", "tools"):
            try:
                folder = data_dir() / folder_name
                if folder.is_dir():
                    cloned |= {child.name.lower()
                               for child in folder.iterdir()
                               if child.is_dir()}
            except Exception:
                pass
        labels = list(INTEGRATED_UPGRADES.values())
        extra = sorted(name for name in cloned
                       if name not in {n.split("/")[-1]
                                       for n in excluded})
        if extra:
            labels.append("already cloned here: "
                          + ", ".join(extra[:8]))
        return excluded, cloned, labels

    def _self_upgrade_search(self, exclude_extra=None,
                             new_only: bool = False) -> Reply:
        excluded, cloned, installed = self._known_upgrades()
        excluded |= {str(n).lower() for n in (exclude_extra or [])}
        candidates: list[dict] = []
        failures = 0
        with STATUS.task("searching", "upgrades for me"):
         for spec in SELF_UPGRADE_AREAS:
            STATUS.heartbeat(spec["area"])
            try:
                # Deeper pool than the old 4/area: after excluding
                # integrated/cloned/previous picks, runners-up
                # must still exist or "new options" finds nothing.
                results = github_search(spec["query"], limit=10)
            except Exception:
                failures += 1
                continue
            for repo in results:
                name = str(repo.get("name") or "").lower()
                if name in excluded \
                        or name.split("/")[-1] in cloned:
                    continue
                candidates.append({**repo, "area": spec["area"],
                                   "gives": spec["gives"]})
        picks = rank_upgrade_picks(candidates)
        already = ("Already in me or on disk, so excluded: "
                   + "; ".join(installed) + ".")
        if not picks:
            if failures == len(SELF_UPGRADE_AREAS):
                return Reply(
                    "I actually tried to search GitHub for upgrades "
                    "to me — memory, voice, vision, Blender, desktop "
                    "hands, personality — but GitHub didn't answer "
                    f"({failures} of {len(SELF_UPGRADE_AREAS)} "
                    "searches failed). Are we online, or "
                    "rate-limited? Ask me again in a minute and "
                    "I'll rerun it for real.", mood="think")
            return Reply(
                "I searched GitHub across my stack and excluded "
                "everything already integrated, cloned, kept or "
                "rejected"
                + (" and the previous shortlist" if new_only else "")
                + " — and nothing new came back that clears the "
                "bar. " + already + " I won't re-offer the same "
                "list dressed up as new; ask again later and "
                "fresh repos may have landed.", mood="think")
        self._upgrade_picks = picks
        self._save_upgrade_picks()
        self.journal("Searched GitHub for self-upgrades: "
                     + ", ".join(p["name"] for p in picks))
        self.activity.append(
            "github_search", "self-upgrades"
            + (" (new options only)" if new_only else ""),
            ", ".join(p["name"] for p in picks))
        lines = []
        for i, p in enumerate(picks, 1):
            updated = str(p.get("pushed_at") or "")[:7]
            meta = f"★{p['stars']}, {p.get('license') or 'no license'}"
            if updated:
                meta += f", updated {updated}"
            lines.append(
                f"{i}. {p['name']} ({meta}) — {p['area']}: "
                f"it would give me {p['gives']}."
                + (f" Repo says: {p['desc']}" if p.get("desc") else ""))
        top = picks[0]
        intro = (
            "Right — those are done, so I searched again excluding "
            "the previous shortlist and everything already "
            "integrated or cloned. NEW options only:\n"
            if new_only else
            "Okay, actually searching this time — for me, not a "
            "project. I checked GitHub across my own stack: my qwen "
            "brain and memory, Kokoro/Chatterbox voice, vision, "
            "Blender, desktop hands, and my drives/personality. "
            + already + " Ranked by stars, how recently they're "
            "maintained, and whether the license lets us use "
            "them:\n")
        return Reply(
            intro + "\n".join(lines)
            + f"\nMy pick is #1, {top['name']} — biggest upgrade to "
            f"my {top['area'].lower()} for the least risk. Say "
            "“clone the second one”, or just answer with numbers "
            "like “1, 5, 3, 2” and I'll queue them in your order — "
            "I ask before cloning anything into my repos, and "
            "cloned code never runs without you. “Open the first "
            "one” just shows it. Already did these? Say “new "
            "options” and I'll search past them.",
            mood="happy")

    def _upgrade_followup(self) -> Reply:
        """'to enhance you' after a search: use the cache, don't repeat."""
        picks = self._upgrade_picks
        if not picks:
            return self._self_upgrade_search()
        short = "; ".join(
            f"#{i} {p['name']} for my {p['area'].lower()}"
            for i, p in enumerate(picks[:3], 1))
        return Reply(
            "Right — enhance *me*, got it. That's the shortlist I "
            f"just pulled from GitHub: {short}"
            + (f", plus {len(picks) - 3} more above."
               if len(picks) > 3 else ".")
            + " Pick by number — “clone the second one”, or just "
            "“1, 5, 3, 2” — or say “search again” and I'll rerun "
            "it fresh.",
            mood="happy")

    def _load_upgrade_picks(self) -> list[dict]:
        try:
            data = json.loads((data_dir() / "upgrade_picks.json")
                              .read_text(encoding="utf-8"))
            picks = [p for p in data
                     if isinstance(p, dict) and p.get("name")
                     and p.get("url")]
            return picks[:12]
        except Exception:
            return []

    def _save_upgrade_picks(self) -> None:
        try:
            folder = data_dir()
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "upgrade_picks.json").write_text(
                json.dumps(self._upgrade_picks), encoding="utf-8")
        except Exception:
            pass

    def _upgrade_picks_reply(self, verb: str, indices) -> Reply:
        """Number picks against the cached shortlist, in Cat's order.

        "1, 5, 3, 2" acknowledges each by name and queues one batch
        confirm; cloning then runs sequentially with a per-repo
        report. Cloned code still never runs without Cat.
        """
        picks = self._upgrade_picks
        if not picks:
            return Reply(
                "Those numbers need a shortlist to pick from, and I "
                "don't have one yet — say \u201csearch github for "
                "anything that would make you better\u201d and I'll "
                "pull real candidates for my memory, voice, vision, "
                "Blender, hands and personality, then you can answer "
                "with numbers like \u201c1, 5, 3, 2\u201d.",
                mood="think")
        if indices == "all":
            indices = list(range(1, len(picks) + 1))
        chosen, invalid, seen = [], [], set()
        for i in indices:
            if i in seen:
                continue
            seen.add(i)
            if 1 <= i <= len(picks):
                chosen.append((i, picks[i - 1]))
            else:
                invalid.append(i)
        if not chosen:
            return Reply(
                f"My shortlist only has {len(picks)} — pick 1 to "
                f"{len(picks)}, like \u201c1, 3\u201d.", mood="think")
        names = ", ".join(f"#{i} {p['name']} ({p['area'].lower()})"
                          for i, p in chosen)
        note = (f" (#{', #'.join(str(i) for i in invalid)} isn't on "
                f"the list — skipped)" if invalid else "")
        if verb == "open":
            lines = "\n".join(f"#{i} {p['name']} — {p['url']}"
                              for i, p in chosen)
            return Reply(f"Your picks, in order: {names}.{note}\n"
                         + lines, mood="happy")
        if len(chosen) == 1:
            i, p = chosen[0]
            return Reply(
                f"Got it — #{i}: {p['name']}.{note} Clone it into "
                f"my repos folder? It would give me {p['gives']}. "
                "I'll show you its setup steps after — cloned code "
                "never runs without you.",
                mood="think", confirm=True,
                action={"kind": "git_clone", "target": p["name"],
                        "label": f"clone {p['name']}"})
        return Reply(
            f"Got it — {len(chosen)} picks, in your order: "
            f"{names}.{note}\nClone all {len(chosen)} into my "
            "repos folder, one after another? I'll report each one "
            "as it lands, and cloned code never runs without you.",
            mood="think", confirm=True,
            action={"kind": "git_clone_batch",
                    "target": [p["name"] for _, p in chosen],
                    "label": "clone " + ", ".join(
                        p["name"] for _, p in chosen)})

    def _upgrade_pick_reply(self, index: int, verb: str) -> Reply:
        picks = self._upgrade_picks
        if not picks:
            return Reply(
                "I don't have a shortlist yet — say “search github "
                "for anything that would make you better” and I'll "
                "pull real candidates for my memory, voice, vision, "
                "Blender, hands and personality.", mood="think")
        if index < 1 or index > len(picks):
            return Reply(f"My shortlist only has {len(picks)} — "
                         f"pick 1 to {len(picks)}.", mood="think")
        p = picks[index - 1]
        if verb == "open":
            return Reply(f"Opening {p['name']} on GitHub…",
                         mood="happy", confirm=True,
                         action={"kind": "open_url", "target": p["url"],
                                 "label": p["name"]})
        if verb in ("clone", "install", "get", "try"):
            return Reply(
                f"Clone {p['name']} into my repos folder? It would "
                f"give me {p['gives']}. I'll show you its setup "
                "steps after — cloned code never runs without you.",
                mood="think", confirm=True,
                action={"kind": "git_clone", "target": p["name"],
                        "label": f"clone {p['name']}"})
        return Reply(
            f"#{index} is {p['name']} (★{p['stars']}, "
            f"{p.get('license') or 'no license'}) — {p['area']}: "
            f"it would give me {p['gives']}."
            + (f" Repo says: {p['desc']}" if p.get("desc") else "")
            + f"\n{p['url']}\nSay “clone the {index} one” to fetch "
            "it (I ask first), or “open it” to look.",
            mood="happy")


    # -- self-improvement loop (v5.2.0) --------------------------------
    def upgrade_loop(self) -> SelfUpgradeLoop:
        return SelfUpgradeLoop(
            data_dir(), runner=self._upgrade_runner,
            test_runner=self._upgrade_test_runner,
            git_finder=self._upgrade_git_finder or find_git,
            app_root=Path(__file__).resolve().parent.parent,
            run_unit_tests=bool(self.config.get(
                "upgrade_run_unit_tests")))

    def refresh_state(self) -> None:
        """After a rollback restored config/state files, reload the
        in-memory copies so a later save can't overwrite the
        restore with stale state."""
        try:
            self.memory.load()
        except Exception:
            pass
        self._upgrade_picks = self._load_upgrade_picks()
        try:
            self.mind = Mind(data_dir())
            self.history = self.mind.sessions.tail_messages(16)
        except Exception:
            pass
        try:
            self.proactive.state = self.proactive._load()
        except Exception:
            pass

    def note_upgrade_declined(self, kind: str) -> None:
        """GUI confirm dialog said no: journal it, stage unchanged."""
        self.upgrade_loop().note(
            "confirm_declined", kind.replace("upgrade_", ""))
        self.journal(f"Upgrade stage declined at confirm: {kind}")

    def _propose_upgrade(self, index: int | None = None) -> Reply:
        loop = self.upgrade_loop()
        active = loop.active()
        if active is not None:
            return Reply(
                "I already have an upgrade in flight, so I won't "
                "propose a second one:\n" + loop.status_text(),
                mood="think")
        searched = False
        if not self._upgrade_picks:
            search_reply = self._self_upgrade_search()
            searched = True
            if not self._upgrade_picks:
                return search_reply
        picks = self._upgrade_picks
        if index is not None:
            if not 1 <= index <= len(picks):
                return Reply(
                    f"My shortlist only has {len(picks)} — "
                    f"“propose upgrade N” takes 1 to {len(picks)}, "
                    "or just “propose an upgrade” and I'll choose.",
                    mood="think")
            pick = picks[index - 1]
        else:
            tried = loop.tried_repos()
            fresh = [p for p in picks
                     if str(p.get("name", "")).lower() not in tried]
            if not fresh:
                return Reply(
                    "I've already kept, rejected or rolled back "
                    "everything on my current shortlist ("
                    + ", ".join(p["name"] for p in picks)
                    + "). Say “search again” for fresh candidates, "
                    "or “propose upgrade N” to retry one anyway.",
                    mood="think")
            pick = fresh[0]
        tool_name = tool_setup = None
        for name, tool in GITHUB_TOOLS.items():
            if tool["repo"].lower() == str(pick["name"]).lower():
                tool_name, tool_setup = name, tool["setup"]
                break
        result = loop.propose(pick, tool_name=tool_name,
                              tool_setup=tool_setup)
        if result["ok"]:
            self.journal(f"Proposed upgrade: {pick['name']}")
        prefix = ("Searched GitHub fresh across my stack first.\n"
                  if searched and result["ok"] else "")
        return Reply(prefix + result["text"],
                     mood="happy" if result["ok"] else "think")

    def _upgrade_loop_route(self, raw: str, t: str) -> Reply | None:
        """propose/approve/run setup/keep/rollback/status/journal.

        Typed approval only *asks*: every mutating stage returns a
        confirm action, so the GUI dialog is a second explicit yes
        and declining it changes nothing.
        """
        loop = self.upgrade_loop()
        m = re.match(r"(?:propose|suggest)(?: an?| one)? upgrade"
                     r"(?: (\d+))?$", t)
        if m or t in ("propose an upgrade for yourself",
                      "what upgrade do you propose",
                      "propose one upgrade"):
            return self._propose_upgrade(
                int(m.group(1)) if m and m.group(1) else None)
        if t in ("upgrade status", "self upgrade status",
                 "self-improvement status", "proposal status",
                 "upgrade proposal"):
            return Reply(loop.status_text(), mood="idle")
        if t in ("upgrade journal", "upgrade history",
                 "proposal journal"):
            entries = loop.journal_entries(limit=15)
            if not entries:
                return Reply("No upgrade proposals journaled yet. "
                             "Say “propose an upgrade”.",
                             mood="idle")
            return Reply(
                "Proposal journal (upgrade_proposals.jsonl):\n"
                + "\n".join(
                    f"• {e.get('at', '')[:16]} "
                    f"{e.get('repo') or ''} {e.get('event')}"
                    + (f" — {e['detail']}" if e.get("detail")
                       else "")
                    for e in entries), mood="idle")
        if t in ("approve upgrade", "approve the upgrade",
                 "approve clone", "approve the clone"):
            state = loop.load()
            if not state or state["stage"] not in (
                    "proposed", "clone_failed"):
                return Reply(loop._wrong_stage(state, "approve")
                             ["text"], mood="think")
            loop.note("clone_approval_requested")
            return Reply(
                f"Clone {state['pick']['name']} into "
                f"{state['clone_dir']}? Cloned code never runs — "
                "afterwards I show you its README setup steps "
                "and ask again before any of them run.",
                mood="think", confirm=True,
                action={"kind": "upgrade_clone",
                        "target": state["pick"]["name"],
                        "label": f"clone upgrade "
                                 f"{state['pick']['name']}"})
        if t in ("reject upgrade", "decline upgrade",
                 "pass on that upgrade", "reject the upgrade"):
            result = loop.reject()
            if result["ok"]:
                self.journal("Rejected upgrade proposal: "
                             + result["state"]["pick"]["name"])
            return Reply(result["text"],
                         mood="idle" if result["ok"] else "think")
        m = re.match(r"run setup(?: step (\d+))?$", t)
        if m or t == "approve install":
            state = loop.load()
            if not state or state["stage"] not in (
                    "cloned", "install_failed"):
                return Reply(loop._wrong_stage(state, "run setup")
                             ["text"], mood="think")
            steps = [int(m.group(1))] if m and m.group(1) else None
            allowed = state["setup"]["allowed"]
            chosen = ([allowed[steps[0] - 1]]
                      if steps and 1 <= steps[0] <= len(allowed)
                      else [s for s in allowed
                            if not s.get("done")])
            if steps and not 1 <= steps[0] <= len(allowed):
                return Reply(
                    f"Setup only has {len(allowed)} runnable "
                    f"steps — pick 1 to {len(allowed)}.",
                    mood="think")
            if not chosen or all(s.get("done") for s in chosen):
                return Reply(
                    "No runnable setup steps left to run.\n"
                    + loop._setup_text(state), mood="think")
            loop.note("install_approval_requested",
                      ", ".join(s["raw"] for s in chosen))
            return Reply(
                "Run these allow-listed setup steps for "
                f"{state['pick']['name']} (no shell; pip into a "
                ".nova-venv inside the clone, npm with "
                "--ignore-scripts)? I back up my config first "
                "and run my test gate before/after:\n"
                + "\n".join(f"• {s['raw']}" for s in chosen),
                mood="think", confirm=True,
                action={"kind": "upgrade_install",
                        "target": state["pick"]["name"],
                        "steps": steps,
                        "label": "run upgrade setup: "
                                 + ", ".join(s["raw"]
                                             for s in chosen)})
        if t in ("skip setup", "no setup", "clone only"):
            state = loop.load()
            if not state or state["stage"] not in (
                    "cloned", "install_failed"):
                return Reply(loop._wrong_stage(state, "skip setup")
                             ["text"], mood="think")
            loop.note("skip_setup_requested")
            return Reply(
                f"Keep {state['pick']['name']} clone-only, no "
                "setup run? I still back up my config and run "
                "my test gate, then you decide keep/rollback.",
                mood="think", confirm=True,
                action={"kind": "upgrade_skip_setup",
                        "target": state["pick"]["name"],
                        "label": "skip upgrade setup (clone-only)"})
        if t in ("keep upgrade", "keep the upgrade"):
            state = loop.load()
            if not state or state["stage"] not in (
                    "awaiting_keep", "baseline_failed"):
                return Reply(loop._wrong_stage(state, "keep")
                             ["text"], mood="think")
            loop.note("keep_requested")
            return Reply(
                f"Keep {state['pick']['name']} at "
                f"{state['clone_dir']}? My pre-install config "
                "backup stays on disk either way.",
                mood="think", confirm=True,
                action={"kind": "upgrade_keep",
                        "target": state["pick"]["name"],
                        "label": f"keep upgrade "
                                 f"{state['pick']['name']}"})
        if t in ("rollback upgrade", "roll back upgrade",
                 "rollback the upgrade", "undo upgrade",
                 "undo the upgrade"):
            state = loop.load()
            if not state or state["stage"] in (
                    "kept", "rolled_back", "rejected"):
                return Reply(loop._wrong_stage(state, "rollback")
                             ["text"], mood="think")
            loop.note("rollback_requested")
            return Reply(
                f"Roll back {state['pick']['name']}? I remove "
                "only what this upgrade created"
                + (" (the clone existed before, so it stays)"
                   if state.get("pre_existing_clone") else
                   f" ({state['clone_dir']})")
                + " and restore my pre-install config backup.",
                mood="think", confirm=True,
                action={"kind": "upgrade_rollback",
                        "target": state["pick"]["name"],
                        "label": f"rollback upgrade "
                                 f"{state['pick']['name']}"})
        return None

    # -- desktop hands (agent-desktop, v4.10) ---------------------------
    def _hands(self):
        if self._desktop is None:
            self._desktop = dc.DesktopHands(data_dir())
        return self._desktop

    def _desktop_missing(self) -> Reply:
        return Reply(
            "My desktop hands aren't installed yet, so I can't "
            "click or type in your apps. Say “install desktop "
            "hands” and I'll fetch the pinned agent-desktop "
            f"v{dc.PINNED_VERSION} (asks first). Meanwhile the 👁 "
            "Look button shows me your screen, and “open <app>” "
            "still launches things.", mood="think")

    def _desktop_status(self) -> Reply:
        hands = self._hands()
        if not hands.installed():
            return self._desktop_missing()
        try:
            version = hands.version()
            status = hands.status()
        except dc.DesktopError as exc:
            return Reply(
                f"Desktop hands are installed but unhealthy: {exc} "
                "The 👁 Look button and “open <app>” still work.",
                mood="think")
        perms = status.get("permissions") or {}
        perm_bits = ", ".join(
            f"{name}: {(info or {}).get('state', '?')}"
            for name, info in perms.items())
        return Reply(
            f"Desktop hands ready: agent-desktop "
            f"v{version.get('version', dc.PINNED_VERSION)} "
            f"({version.get('os', '?')}/{version.get('target', '?')}), "
            f"headless by default. Permissions — {perm_bits or 'n/a'}. "
            "Try “what's open” or “look at <app>”.", mood="happy")

    def _desktop_list_apps(self) -> Reply:
        hands = self._hands()
        if not hands.installed():
            return self._desktop_missing()
        try:
            apps = hands.list_apps()
        except dc.DesktopError as exc:
            return Reply(f"Couldn't list open apps: {exc}",
                         mood="think")
        names = []
        for app in apps:
            name = (app.get("name") or app.get("app") or
                    app.get("title") or "").strip()
            if name and name not in names:
                names.append(name)
        if not names:
            return Reply("No GUI apps reported open. “open <app>” "
                         "launches one.", mood="idle")
        shown = names[:30]
        more = (f" …and {len(names) - 30} more."
                if len(names) > 30 else "")
        return Reply("Open right now: " + ", ".join(shown) + "."
                     + more + "\n“look at <app>” shows its controls.",
                     mood="happy")

    def _desktop_look(self, app: str) -> Reply:
        hands = self._hands()
        if not hands.installed():
            return self._desktop_missing()
        try:
            data = hands.snapshot(app)
        except dc.DesktopError as exc:
            return Reply(
                f"Couldn't look at {app}: {exc} If it's not open, "
                f"“open {app}” first; the 👁 Look button sees the "
                "screen either way.", mood="think")
        return Reply(dc.summarize_snapshot(app, data), mood="happy")

    def _desktop_confirm(self, action: dict, label: str,
                         why: str | None) -> Reply:
        """Confirm-first; destructive/headed get a typed double-confirm."""
        if why:
            self._desktop_pending = {"action": action,
                                     "label": label}
            return Reply(
                f"{why}\nIf you're sure, say “confirm desktop” "
                "and I'll still ask once more before doing it. "
                "Anything else cancels.", mood="think")
        return Reply(f"{label} — go?", mood="think", confirm=True,
                     action=action)

    def _desktop_step_reply(self, step: dict) -> Reply:
        hands = self._hands()
        if not hands.installed():
            return self._desktop_missing()
        label = dc.describe_step(step)
        if step["verb"] in ("click", "type"):
            # Resolve against a fresh snapshot NOW so the confirm
            # names the exact control; execution re-resolves.
            try:
                elements = dc.flatten_elements(
                    hands.snapshot(step["app"],
                                   headed=step.get("headed", False)))
                element = dc.resolve_element(elements,
                                             step["element"])
            except dc.DesktopError as exc:
                return Reply(str(exc), mood="think")
            label = (f"{step['verb']} "
                     + (f"“{step['text']}” into "
                        if step["verb"] == "type" else "")
                     + f"{element['role']} “{element['name']}” "
                       f"in {step['app']}"
                     + (" (headed)" if step.get("headed") else ""))
            step = {**step, "element": element["name"]}
        why = None
        if dc.step_is_destructive(step):
            why = (f"⚠️ That looks destructive: {label}. "
                   "agent-desktop has no undo and neither do I.")
        elif step.get("headed"):
            why = (f"Headed mode moves your real cursor/focus: "
                   f"{label}. I only do that when you ask "
                   "explicitly, like now.")
        action = {"kind": "desktop_step", "step": step,
                  "label": label}
        return self._desktop_confirm(action, label, why)

    def _desktop_plan_reply(self, text: str) -> Reply:
        hands = self._hands()
        if not hands.installed():
            return self._desktop_missing()
        try:
            steps = dc.parse_plan(text)
        except dc.DesktopError as exc:
            return Reply(str(exc), mood="think")
        listing = "\n".join(
            f"{i}. {dc.describe_step(step)}"
            for i, step in enumerate(steps, 1))
        label = f"desktop plan ({len(steps)} steps)"
        why = None
        if any(dc.step_is_destructive(step) for step in steps):
            why = ("⚠️ This plan includes a destructive-looking "
                   "step:\n" + listing)
        elif any(step.get("headed") for step in steps):
            why = ("This plan asks for headed mode (real cursor/"
                   "focus):\n" + listing)
        action = {"kind": "desktop_plan", "steps": steps,
                  "label": label}
        if why:
            return self._desktop_confirm(action, label, why)
        return Reply(
            "Plan:\n" + listing + "\nI re-check the window "
            "before every step, stop on the first error, and "
            "“stop desktop” halts me between steps. Run it?",
            mood="think", confirm=True, action=action)

    def _desktop_route(self, raw: str, t: str) -> Reply | None:
        """Desktop-hands commands; None = not ours, keep routing."""
        if t in ("install desktop hands", "install desktop",
                 "get desktop hands", "desktop hands install"):
            if not self._desktop_injected and \
                    platform.system() != "Windows":
                return Reply(
                    "Desktop hands are a Windows build (UI "
                    "Automation) and this isn't Windows, so there's "
                    "nothing to install here. On your PC, say "
                    "“install desktop hands”.", mood="think")
            if self._hands().installed():
                return Reply(
                    "Desktop hands are already installed. "
                    "“desktop status” checks them; “what's open” "
                    "uses them.", mood="happy")
            return Reply(
                f"Install my desktop hands? That's agent-desktop "
                f"v{dc.PINNED_VERSION} (vercel-labs, Apache-2.0, "
                f"pinned): a {dc.ASSET_SIZE / 1_000_000:.1f} MB "
                f"download from GitHub, checksum-verified before "
                f"anything runs, unpacked to my tools folder "
                f"(exe ~{dc.EXE_SIZE / 1_000_000:.1f} MB). It's "
                "unsigned, so Windows SmartScreen may warn the "
                "first time it runs. It lets me see app controls "
                "and click/type — headless by default, and I "
                "always ask you before touching anything.",
                mood="think", confirm=True,
                action={"kind": "desktop_install",
                        "label": "install desktop hands"})
        if t in ("desktop status", "hands status",
                 "desktop hands status"):
            return self._desktop_status()
        if t in ("stop desktop", "desktop stop", "stop hands"):
            self._hands().request_stop()
            self._desktop_pending = None
            return Reply(
                "Stopping desktop work — any running plan halts "
                "before its next step, and nothing new starts "
                "until you confirm a fresh task.", mood="idle")
        if t in ("confirm desktop", "confirm hands"):
            pending, self._desktop_pending = \
                self._desktop_pending, None
            if not pending:
                return Reply("Nothing desktop-shaped is waiting "
                             "for a confirm.", mood="idle")
            return Reply(f"{pending['label']} — last ask, go?",
                         mood="think", confirm=True,
                         action=pending["action"])
        if t in ("what's open", "whats open", "what is open",
                 "list apps", "what apps are open",
                 "what's running", "whats running"):
            return self._desktop_list_apps()
        m = re.match(r"(?:desktop task|desktop plan)[: ]+(.+)",
                     raw, re.I | re.S)
        if m:
            return self._desktop_plan_reply(m.group(1).strip())
        m = re.match(r"(?:look at|desktop look at|inspect) (.+)",
                     t)
        if m and not t.startswith("look up"):
            return self._desktop_look(m.group(1).strip())
        step = dc.parse_step(raw.strip(" .!?"))
        if step is not None and step["verb"] in ("click", "type",
                                                 "press"):
            return self._desktop_step_reply(step)
        return None

    # -- helpers ------------------------------------------------------------
    def _search_files(self, query: str) -> Reply:
        roots = [Path.home() / d for d in
                 ("Documents", "Desktop", "Downloads", "Pictures")]
        hits: list[Path] = []
        needle = query.lower()
        for root in roots:
            if not root.exists():
                continue
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [d for d in dirnames
                               if not d.startswith(".")][:60]
                for name in filenames:
                    if needle in name.lower():
                        hits.append(Path(dirpath) / name)
                        if len(hits) >= 8:
                            break
                if len(hits) >= 8:
                    break
        if not hits:
            return Reply(f"No files matching “{query}” in Documents, Desktop, "
                         "Downloads or Pictures.", mood="think")
        lines = "\n".join(f"• {h.name}  ({h.parent})" for h in hits)
        return Reply(f"Found {len(hits)}:\n{lines}\nSay “open folder” and I'll "
                     "take you to the first one.",
                     mood="happy",
                     action={"kind": "open_path",
                             "target": str(hits[0].parent),
                             "label": f"folder {hits[0].parent}"})

    # -- main ---------------------------------------------------------------
    def attach(self, path: str) -> Reply:
        with STATUS.task("thinking",
                         f"reading {Path(path).name}"):
            reply = self._attach_inner(path)
        self.mind.touch(f"[sent {Path(path).name}]")
        self.mind.sessions.append("user",
                                  f"[sent {Path(path).name}]")
        self.mind.sessions.append("assistant", reply.text)
        self._journal_chat_marker()
        return reply

    def _attach_inner(self, path: str) -> Reply:
        """Read a file Cat sent: text/code directly, photos via vision."""
        f = Path(path)
        if not f.exists():
            return Reply(f"Can't find {f.name}.", mood="think")
        ext = f.suffix.lower()
        self.journal(f"Cat attached {f.name}")
        if ext in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"):
            model = self.config.get("vision_model",
                                    "qwen3-vl:4b-instruct")
            endpoint = self.config.get("ollama_endpoint",
                                       "http://localhost:11434")
            try:
                seen = vision_ask(str(f),
                                  "Describe this image briefly "
                                  "(max 6 short sentences, no "
                                  "essay): subject, key features, "
                                  "colours, materials, any title "
                                  "text. If it is a blueprint/"
                                  "character sheet, say so and "
                                  "name the subject exactly.",
                                  model, endpoint)
            except Exception as exc:
                return Reply(f"I see {f.name} but my vision model "
                             f"failed ({exc}). Is Ollama running and "
                             f"{model} pulled?", mood="think")
            self.attached = f"[Photo {f.name}] {seen}"
            self._attached_image = {"path": str(f), "seen": seen,
                                    "name": f.name}
            self.activity.append("file_read",
                                 f"vision read {f.name}",
                                 artifact=str(f))
            self.history.append({"role": "user",
                                 "content": f"[sent photo {f.name}]"})
            self.history.append({"role": "assistant",
                                 "content": seen})
            if _proof.is_blueprint_text(seen):
                spec = _proof.parse_spec("", seen)
                return Reply(
                    f"Blueprint received — {_proof.spec_summary(spec)}"
                    "\nSay “follow these blueprints exactly” and "
                    "I'll extract the full spec, write the Blender "
                    "script and ask before building. Nothing is "
                    "building yet.", mood="happy")
            return Reply(f"Got it — looking at {f.name}. "
                         f"{seen[:700]}", mood="happy")
        if ext == ".zip":
            try:
                with zipfile.ZipFile(f) as zf:
                    names = zf.namelist()[:60]
                self.attached = (f"[Zip {f.name}] contains:\n"
                                 + "\n".join(names))
                return Reply(f"{f.name} has {len(names)} files:\n"
                             + "\n".join(names[:20]), mood="happy")
            except Exception as exc:
                return Reply(f"Couldn't open that zip ({exc}).",
                             mood="think")
        if ext == ".pdf":
            raw = f.read_bytes()
            text = " ".join(
                m.decode("latin-1", "ignore")
                for m in re.findall(rb"\(([^()]{2,})\)", raw))
            if len(text) < 40:
                return Reply(f"{f.name} is a PDF I can't extract "
                             "text from (scanned/compressed). "
                             "Screenshot a page and send that?",
                             mood="think")
            self.attached = f"[PDF {f.name}] {text[:6000]}"
            return Reply(f"Read {f.name} ({len(text)} chars). "
                         "Ask me about it.", mood="happy")
        try:
            text = f.read_text(encoding="utf-8", errors="strict")
        except Exception:
            return Reply(f"{f.name} looks binary — I can read text, "
                         "code, photos, PDFs and zips.", mood="think")
        self.attached = f"[File {f.name}]\n{text[:6000]}"
        preview = text.strip().splitlines()[:3]
        return Reply(f"Read {f.name} ({len(text)} chars). "
                     + " / ".join(preview)[:200]
                     + " — ask me anything about it.", mood="happy")


    # -- proof-of-work + blueprint builds (v5.3.3) ---------------------
    def _proof_route(self, raw: str, t: str) -> Reply | None:
        if t in ("what did you actually do", "activity",
                 "activity log", "what have you done",
                 "what did you do"):
            return Reply(_proof.format_activity(
                self.activity.entries(12)), mood="idle")
        if t in ("prove it", "self test", "self-test",
                 "prove yourself", "run self test"):
            return self._prove_it()
        if _proof.is_progress_intent(t):
            return self._build_progress()
        if _proof.is_preview_intent(t):
            return self._pull_up_preview()
        if _proof.is_blueprint_build_intent(t) and (
                "blueprint" in t or self._attached_image
                or t in ("follow exactly", "build it", "make it",
                         "build this", "make this")):
            return self._blueprint_build(raw)
        return None

    def _build_progress(self) -> Reply:
        job = _proof.read_job(self._job_path)
        if not job:
            return Reply(
                "No build job exists — nothing is building or "
                "rendering right now, and I won't pretend "
                "otherwise. Send a blueprint and say “follow "
                "these blueprints exactly”, or “build in "
                "blender: …”.", mood="think")
        lines = [f"Build job: {job.get('subject', '?')} — "
                 f"stage: {job.get('stage', '?')}"]
        for key in ("image", "script", "preview", "blend"):
            if job.get(key):
                exists = Path(job[key]).exists()
                lines.append(f"• {key}: {job[key]} "
                             f"({'exists' if exists else 'MISSING'})")
        if job.get("log_tail"):
            lines.append("Last Blender log lines:\n"
                         + job["log_tail"])
        if job.get("stage") == "script_written":
            lines.append("Script is written; Blender has NOT "
                         "run yet — confirm the build to render.")
        elif job.get("stage") == "failed":
            lines.append("It failed; say “fix it” to regenerate "
                         "or “activity” for the log.")
        return Reply("\n".join(lines), mood="idle",
                     preview=job.get("preview")
                     if job.get("preview")
                     and Path(job["preview"]).exists() else None)

    def _pull_up_preview(self) -> Reply:
        preview = _proof.latest_preview(
            data_dir() / "blender_builds")
        if preview is None:
            return Reply(
                "No render exists yet — there's no preview.png "
                "in my blender_builds folder, so there's "
                "nothing real to pull up. Build something "
                "first (blueprint or “build in blender: …”) "
                "and I'll show the actual file.", mood="think")
        stamp = time.strftime(
            "%m-%d %H:%M", time.localtime(preview.stat().st_mtime))
        return Reply(f"Newest real render ({stamp}): {preview}",
                     mood="happy", preview=str(preview),
                     confirm=True,
                     action={"kind": "open_path",
                             "target": str(preview.parent),
                             "label": "render folder"})

    def _extract_spec(self, image: dict) -> dict:
        """Vision spec extraction, stubbable via module vision_ask."""
        model = self.config.get("vision_model",
                                "qwen3-vl:4b-instruct")
        endpoint = self.config.get("ollama_endpoint",
                                   "http://localhost:11434")
        try:
            answer = vision_ask(
                image["path"],
                "Extract a build spec from this blueprint/image. "
                "Reply with ONLY these lines, short values:\n"
                "SUBJECT: <exact subject, e.g. Alien Female "
                "character>\nFEATURES: <comma list of defining "
                "features>\nCOLORS: <palette>\nMATERIALS: "
                "<materials/finish>\nPOSE: <pose/view>\n"
                "The subject is whatever the blueprint is OF — "
                "never the room, station or background.",
                model, endpoint)
        except Exception:
            answer = ""
        return _proof.parse_spec(answer, image.get("seen", ""))

    def _blueprint_build(self, raw: str) -> Reply:
        image = self._attached_image
        if not image or not Path(image["path"]).exists():
            return Reply(
                "I don't have a blueprint image attached — "
                "nothing has started. Send the image with the "
                "📎 button, then say “follow these blueprints "
                "exactly”.", mood="think")
        if self.llm_code is None:
            return Reply("Blueprint builds need my local coder "
                         "brain — start Ollama, then ask again. "
                         "Nothing has started.", mood="think")
        spec = self._extract_spec(image)
        subject = spec["subject"]
        self.journal(f"Blueprint build: {subject}")
        self._remember_build(f"blueprint: {subject}")
        prompt = (
            f"Build EXACTLY this subject from a blueprint: "
            f"{subject}. SUBJECT LOCK: the model is {subject} "
            f"itself — do NOT build a station, room, scene, "
            f"hub or environment around it; a plain ground "
            f"plane is added later. Defining features: "
            f"{spec['features']}. Colours: {spec['colors']}. "
            f"Materials: {spec['materials']}. Pose: "
            f"{spec['pose'] or 'standing, front-facing'}. "
            f"Reference image on disk: {image['path']} (you "
            f"cannot see it; the spec above is the blueprint). "
            f"If the subject is a character, build the full "
            f"character from primitives: head with its defining "
            f"features, torso/outfit, arms, legs, correct "
            f"colours per part.")
        code = None
        problems: list[str] = []
        for attempt in range(2):
            try:
                generated = self.llm_code(
                    prompt, system=BLENDER_CODE_SYSTEM)
            except TypeError:
                generated = self.llm_code(prompt)
            except Exception as exc:
                return Reply(f"Coder model failed: {exc}. "
                             "Nothing was built.", mood="think")
            if not generated:
                return Reply("The coder model gave me nothing. "
                             "Nothing was built.", mood="think")
            code = prepare_blender_script(extract_code_block(generated))
            problems = validate_blender_script(code)
            try:
                compile(code, "<blender>", "exec")
            except SyntaxError as exc:
                problems.append(f"syntax error line {exc.lineno}")
            if not problems:
                break
            prompt += ("\nPrevious script was rejected: "
                       + "; ".join(problems) + ". Fix it.")
        if problems:
            return Reply("I rejected the generated script twice "
                         f"({'; '.join(problems)}). Nothing was "
                         "built — ask again and I'll regenerate.",
                         mood="think")
        folder = data_dir() / "blender_scripts"
        folder.mkdir(parents=True, exist_ok=True)
        script = folder / ("blueprint_"
                           + time.strftime("%Y%m%d-%H%M%S")
                           + ".py")
        script.write_text(code, encoding="utf-8")
        _proof.write_job(self._job_path, {
            "stage": "script_written", "subject": subject,
            "spec": spec, "image": image["path"],
            "script": str(script)})
        self.activity.append(
            "file_write", f"blueprint script for {subject}",
            artifact=str(script))
        return Reply(
            f"Spec locked — {_proof.spec_summary(spec)}\n"
            f"Wrote the Blender script ({script.name}). "
            f"Blender hasn't run yet. Build {subject} live "
            f"and render the preview?",
            mood="think", confirm=True,
            action={"kind": "blender_freeform",
                    "target": str(script),
                    "label": f"Blueprint: {subject}"[:60],
                    "subject": subject, "spec": spec,
                    "image": image["path"]})

    def _prove_it(self) -> Reply:
        with STATUS.task("testing", "prove it"):
            return self._prove_it_inner()

    def _prove_it_inner(self) -> Reply:
        """Live self-test with artifacts. Every line is a real
        check that just ran; skips say why."""
        stamp = time.strftime("%Y%m%d-%H%M%S")
        folder = data_dir() / "proof" / stamp
        folder.mkdir(parents=True, exist_ok=True)
        lines = [f"Proof run {stamp} — folder: {folder}"]
        preview = None
        # 1. file write/read
        token = f"nova-proof-{stamp}"
        proof_file = folder / "proof.txt"
        try:
            proof_file.write_text(token, encoding="utf-8")
            ok = proof_file.read_text(
                encoding="utf-8") == token
            lines.append(f"{'✅' if ok else '❌'} file write/read"
                         f" — {proof_file}")
            self.activity.append("proof_file", "self-test file",
                                 str(proof_file), ok=ok)
        except Exception as exc:
            lines.append(f"❌ file write/read — {exc}")
        # 2. Blender cube render
        exe = find_blender()
        if not exe:
            lines.append("⏭ Blender render — Blender not "
                         "installed on this PC")
        else:
            script = folder / "cube.py"
            script.write_text(
                "import bpy\n"
                "bpy.ops.object.select_all(action='SELECT')\n"
                "bpy.ops.object.delete()\n"
                "bpy.ops.mesh.primitive_cube_add(size=2, "
                "location=(0,0,1))\n"
                "m=bpy.data.materials.new('Proof'); "
                "m.use_nodes=True\n"
                "m.node_tree.nodes['Principled BSDF']"
                ".inputs['Base Color'].default_value="
                "(0.1,0.6,0.7,1)\n"
                "bpy.context.object.data.materials.append(m)\n"
                + _RENDER_BLOCK, encoding="utf-8")
            started = time.time()
            code, log = _run([exe, "-b", "--factory-startup",
                              "--python", str(script), "--",
                              "--out", str(folder)], timeout=600)
            cube = folder / "preview.png"
            ok = code == 0 and cube.exists() \
                and cube.stat().st_size > 0
            lines.append(
                f"{'✅' if ok else '❌'} Blender cube render "
                f"({time.time() - started:.1f}s) — {cube}"
                + ("" if ok else
                   "\n" + "\n".join(log.splitlines()[-3:])))
            if ok:
                preview = str(cube)
            self.activity.append("proof_blender",
                                 "self-test cube render",
                                 str(cube), ok=ok)
        # 3. desktop hands snapshot/status
        try:
            hands = self._hands()
            if hands.installed():
                status = hands.status()
                lines.append(f"✅ desktop hands — installed, "
                             f"status: {str(status)[:160]}")
                self.activity.append("proof_desktop",
                                     "hands status check", None)
            else:
                lines.append("⏭ desktop hands — not installed "
                             "(“install desktop hands”)")
        except Exception as exc:
            lines.append(f"❌ desktop hands — {exc}")
        # 4. voice synth timing (Kokoro helper, real wav)
        kpy, kmodel, kvoices = kokoro_paths()
        if kpy.exists() and kmodel.exists() and kvoices.exists():
            wav = folder / "voice_proof.wav"
            started = time.time()
            try:
                helper = Path(__file__).parent / "kokoro_speak.py"
                result = subprocess.run(
                    [str(kpy), str(helper), str(kmodel),
                     str(kvoices), str(wav)],
                    input=b"Proof. This is my real voice.",
                    timeout=300, capture_output=True,
                    creationflags=getattr(
                        subprocess, "CREATE_NO_WINDOW", 0))
                ok = result.returncode == 0 and wav.exists() \
                    and wav.stat().st_size > 1000
                lines.append(
                    f"{'✅' if ok else '❌'} voice synth "
                    f"({time.time() - started:.1f}s) — {wav}")
                self.activity.append("proof_voice",
                                     "kokoro synth timing",
                                     str(wav), ok=ok)
            except Exception as exc:
                lines.append(f"❌ voice synth — {exc}")
        else:
            lines.append("⏭ voice synth — Kokoro not installed "
                         "(“install voice”); SAPI fallback only")
        # 5. memory recall round-trip (note added, found, removed)
        try:
            entry = {"text": f"proof token {token}",
                     "at": datetime.now().isoformat(
                         timespec="seconds")}
            self.memory.notes.append(entry)
            self.memory.save()
            found = any(token in n.get("text", "")
                        for n in self.memory.notes)
            self.memory.notes.remove(entry)
            self.memory.save()
            lines.append(f"{'✅' if found else '❌'} memory "
                         f"recall round-trip — {self.memory.path}")
            self.activity.append("proof_memory",
                                 "recall round-trip",
                                 str(self.memory.path), ok=found)
        except Exception as exc:
            lines.append(f"❌ memory recall — {exc}")
        lines.append("“activity” shows the log these checks "
                     "just wrote to.")
        return Reply("\n".join(lines), mood="happy",
                     preview=preview, confirm=True,
                     action={"kind": "open_path",
                             "target": str(folder),
                             "label": "proof folder"})

    # -- personality / memory injection / jobs (v5, hermes patterns) ----
    @staticmethod
    def _is_about_cat(text: str) -> bool:
        return bool(re.search(
            r"\bcat\b|\bmy\b|\bi (?:like|love|hate|prefer|am|live|"
            r"work|want|need)\b", text.lower()))

    def _note_score(self, query: str, note: dict, qvec) -> float:
        if qvec and note.get("embedding"):
            return cosine(qvec, note["embedding"])
        qt, nt = tokens(query), tokens(note.get("text", ""))
        return len(qt & nt) / max(len(qt), 1) if qt else 0.0

    def _memory_sections(self, query: str):
        """Relevance-scored memory within bounded budgets.

        Returns (prompt_text, stats). Notes pool <= NOTES_BUDGET
        chars, about-Cat pool (facts + about-Cat notes) <=
        ABOUT_CAT_BUDGET; headers count against each budget.
        Relevant notes first (embeddings when present, else
        keywords), then most recent fill the remaining room —
        the hermes bounded-MEMORY/USER pattern, native.
        """
        qvec = None
        if self.embedder is not None:
            try:
                qvec = self.embedder(query)
            except Exception:
                qvec = None
        about_notes, general = [], []
        for i, note in enumerate(self.memory.notes):
            pool = about_notes if self._is_about_cat(
                note.get("text", "")) else general
            pool.append((self._note_score(query, note, qvec), i,
                         note.get("text", "")))
        facts = [f"{k}: {v}" for k, v in self.memory.facts.items()
                 if k != "last_repo" and not k.startswith("_")]
        about_pool = [(self._note_score(query, {"text": f}, qvec),
                       10_000 + i, f) for i, f in enumerate(facts)] \
            + about_notes

        def fill(pool, header, budget):
            ordered = sorted(pool, key=lambda x: (
                x[0] > 0.05, x[0], x[1]), reverse=True)
            lines, used = [], len(header)
            for _score, _i, text in ordered:
                line = f"- {text}"
                if used + len(line) + 1 > budget:
                    room = budget - used - 1
                    if room > 80 and not lines:
                        line = line[:room - 1] + "…"
                    else:
                        continue
                lines.append(line)
                used += len(line) + 1
            return (header + "\n" + "\n".join(lines)) if lines \
                else "", used if lines else 0

        about_text, about_used = fill(
            about_pool, "About Cat (from memory):",
            ABOUT_CAT_BUDGET)
        notes_text, notes_used = fill(
            general, "Relevant memory notes:", NOTES_BUDGET)
        stats = {
            "notes_stored": sum(len(t) for _, _, t in general),
            "about_stored": sum(len(t) for _, _, t in about_pool),
            "notes_used": notes_used, "about_used": about_used,
            "notes_count": len(general),
            "about_count": len(about_pool)}
        text = "".join(f"\n{part}" for part in
                       (about_text, notes_text) if part)
        return text, stats

    def memory_capacity(self) -> str:
        _text, st = self._memory_sections("")
        lines = [
            f"Prompt memory budget: notes {st['notes_stored']}/"
            f"{NOTES_BUDGET} chars stored ({st['notes_count']} "
            f"notes; {st['notes_used']} injected, relevance-first), "
            f"about Cat {st['about_stored']}/{ABOUT_CAT_BUDGET} "
            f"chars ({st['about_count']} entries; "
            f"{st['about_used']} injected)."]
        if st["notes_stored"] > NOTES_BUDGET or \
                st["about_stored"] > ABOUT_CAT_BUDGET:
            lines.append(
                "Over budget: nothing is deleted — only the most "
                "relevant slice rides into each chat prompt.")
        return "\n".join(lines)

    def _system_prompt(self, raw: str, facet: str) -> str:
        """Order: core rules -> SOUL.md -> facet -> inner state
        (bond/mood) -> bounded memory -> settled opinions."""
        persona = self.config.get("skin", "nova")
        core = PERSONAS.get(persona, PERSONAS["nova"])
        memory_text, _stats = self._memory_sections(raw)
        prompt = (core + self.mind.soul_prompt()
                  + self.mind.prompt_suffix(facet)
                  + memory_text
                  + self.mind.opinions.prompt(raw))
        # Capability self-knowledge with live desktop-hands
        # state: the model must never plead "no internet".
        try:
            hands = ("installed — you can click/type in apps, "
                     "confirm-first"
                     if self._hands().installed() else
                     "not installed yet ('install desktop "
                     "hands' fetches them, asks first)")
        except Exception:
            hands = "state unknown ('desktop status' checks)"
        prompt += (
            " CAPABILITIES: you DO have internet — Chrome "
            "show-me with real picture/video search, web "
            "search/fetch, GitHub search/clone/commit; Blender "
            "builds; the 👁 Look button is your camera/eyes "
            f"on Cat's screen; desktop hands: {hands}. NEVER "
            "claim you have no internet/access/browser/camera. "
            "A request to see/show/find a picture is Chrome "
            "image search of the subject just discussed.")
        if self._work_mode:
            prompt += (" WORK MODE: Cat said stop the game, time "
                       "to work. Be direct and task-focused — no "
                       "playful banter, no jokes, no scene-setting. "
                       "Answer the task, name the next step.")
        return prompt

    def greeting(self) -> str:
        name = "Ziggy" if self.config.get("skin") == "ziggy" \
            else "Nova"
        return self.mind.greeting(name)

    def idle_thought(self) -> str:
        tail: list[str] = []
        folder = data_dir() / "journal"
        try:
            for day in sorted(folder.glob("*.md"))[-2:]:
                tail += day.read_text(
                    encoding="utf-8").splitlines()[-20:]
        except Exception:
            pass
        return self.mind.idle_thought(tail)

    def appraise_result(self, kind: str, result,
                        label: str | None = None) -> None:
        """Build/tool outcomes feed valence/arousal mood."""
        if result is None:
            return
        text = (getattr(result, "text", "") or "").lower()
        failed = any(w in text for w in
                     ("failed", "error", "rejected", "couldn't",
                      "could not"))
        build = kind in ("blender_build", "blender_freeform",
                         "render_anim", "hunyuan")
        if failed:
            self.mind.appraise("build_fail" if build
                               else "tool_fail")
        elif getattr(result, "mood", "") == "happy":
            self.mind.appraise("build_success" if build
                               else "tool_success")
        if build and (failed
                      or getattr(result, "mood", "") == "happy"):
            self.note_build_finished(label, ok=not failed)

    def _journal_lines(self, limit: int = 5) -> list[str]:
        """Recent diary highlights (newest last), echoes excluded."""
        out: list[str] = []
        try:
            folder = data_dir() / "journal"
            for day in sorted(folder.glob("*.md"))[-3:]:
                for line in day.read_text(
                        encoding="utf-8").splitlines():
                    clean = re.sub(r"^-\s*\d{2}:\d{2}\s*", "",
                                   line.strip())
                    if not clean or clean.startswith(
                            ("Remembered:", "Idle thought:",
                             "Chat session with Cat")):
                        continue
                    out.append(f"({day.stem}) {clean}")
        except Exception:
            pass
        return out[-limit:]

    def _journal_chat_marker(self) -> None:
        """Once-a-day journal trace that chatting happened.

        Exchanges themselves auto-save to sessions.jsonl (handle/
        attach append both sides); the journal is the event diary,
        so it gets one marker a day, not a flood of chat lines."""
        try:
            day = data_dir() / "journal" / (
                time.strftime("%Y-%m-%d") + ".md")
            if day.exists() and "Chat session with Cat" in \
                    day.read_text(encoding="utf-8"):
                return
        except Exception:
            pass
        self.journal("Chat session with Cat "
                     "(exchanges auto-saved to session log)")

    def _memory_summary(self) -> str:
        """Grouped, honest summary from every store she has.

        The v5.3.5 bug: this question checked only explicit
        "remember that" notes, so a full session log, journal,
        opinions and bond still answered "Nothing saved yet"."""
        entries = self.mind.sessions.entries()
        notes = self.memory.notes
        journal = self._journal_lines()
        activity = self.activity.entries(1)
        if not entries and not notes and not journal \
                and not activity:
            return ("Honest answer: this install is fresh — no "
                    "chats, notes, journal entries or logged "
                    "actions saved on this PC yet. My opinions "
                    "are seeded canon, not memories of you. "
                    "From here I auto-save every exchange to my "
                    "session log, keep a daily journal, and "
                    "“remember that …” pins a note. Ask me "
                    "again after we've talked and I'll have a "
                    "real answer.")
        user_msgs = [e["text"].strip() for e in entries
                     if e.get("role") == "user"]
        lines = ["Plenty — here's the real picture from my "
                 "stores, not just pinned notes:"]
        if entries:
            span = ""
            first = str(entries[0].get("ts", ""))[:10]
            last = str(entries[-1].get("ts", ""))[:10]
            if first and last:
                span = (f", {first}" if first == last
                        else f", {first} to {last}")
            lines.append(
                f"💬 Chats: {len(entries)} messages auto-saved"
                f"{span} ({self.mind.interactions} interactions "
                "counted). Every exchange saves itself — you "
                "don't have to say “remember that”.")
            skip = ("help", "status", "memory", "mood", "drives",
                    "journal", "activity", "prove it", "commands")
            topics, seen = [], set()
            for msg in reversed(user_msgs):
                clean = " ".join(msg.split())
                low = clean.lower().strip(" .!?")
                if len(clean) < 12 or low in skip \
                        or _is_memory_summary_intent(low) \
                        or low in seen:
                    continue
                seen.add(low)
                topics.append(clean[:90])
                if len(topics) >= 5:
                    break
            if topics:
                lines.append("Recent things from you:")
                lines += [f"• {t}" for t in reversed(topics)]
        else:
            lines.append("💬 Chats: no session log yet — "
                         "that's a real gap.")
        if notes:
            lines.append(f"📌 Pinned notes ({len(notes)}):")
            lines += [f"• {n['text']}" for n in notes[-5:]]
        else:
            lines.append("📌 Pinned notes: none yet — "
                         "“remember that …” adds one.")
        if journal:
            lines.append("📓 Journal highlights:")
            lines += [f"• {j}" for j in journal]
        opinions = self.mind.opinions.items
        if opinions:
            topics = ", ".join(o["topic"]
                               for o in opinions[:4])
            lines.append(
                f"🧠 Opinions: {len(opinions)} settled "
                f"(some seeded canon; yours stick when you "
                f"change my mind) — e.g. {topics}.")
        lines.append(
            f"💜 Us: bond is {self.mind.bond_stage()} "
            f"({self.mind.bond:.0%}), mood "
            f"{self.mind.mood_label()}, strongest drive "
            f"{self.mind.dominant()}.")
        if activity:
            e = activity[-1]
            stamp = time.strftime(
                "%m-%d %H:%M", time.localtime(e.get("at", 0)))
            lines.append(
                f"🛠 Last logged action: {e.get('action', '?')}"
                + (f" — {e['detail']}" if e.get("detail")
                   else "") + f" ({stamp}).")
        try:
            if self._memvid_index().available():
                lines.append("🗄 Memvid long-term index is "
                             "installed over notes + journal.")
        except Exception:
            pass
        lines.append("Ask “recall <topic>” to dig into "
                     "anything specific.")
        return "\n".join(lines)

    def _extra_recall(self, query: str, exclude=()) -> list[str]:
        """Journal + session-log hits (simple scan, deduped)."""
        qt = tokens(query)
        hits: list[str] = []
        if qt:
            scored = []
            folder = data_dir() / "journal"
            try:
                for day in sorted(folder.glob("*.md")):
                    for line in day.read_text(
                            encoding="utf-8").splitlines():
                        clean = re.sub(r"^-\s*\d{2}:\d{2}\s*", "",
                                       line.strip())
                        if not clean or clean.startswith(
                                ("Remembered:", "Idle thought:")):
                            continue
                        overlap = len(qt & tokens(clean))
                        if overlap:
                            scored.append((overlap, day.name,
                                           clean))
            except Exception:
                pass
            scored.sort(key=lambda s: -s[0])
            for _o, _day, clean in scored[:4]:
                hits.append(f"(journal) {clean}")
        for text in self.mind.sessions.search(query, k=4):
            hits.append(f"(session) {text}")
        seen = {h.lower() for h in exclude}
        out = []
        for hit in hits:
            body = re.sub(r"^\((?:journal|session)\) ", "",
                          hit).lower()
            if body in seen or any(body in s or s in body
                                   for s in seen if len(s) > 12):
                continue
            seen.add(body)
            out.append(hit)
            if len(out) >= 4:
                break
        return out

    # -- proactive check-ins (v5.1.0) ----------------------------------
    def tick_proactive(self, now: datetime | None = None,
                       force: bool = False) -> list[Reply]:
        """App-timer tick: real changes vs baseline only, quiet
        hours/caps/cooldowns inside the engine. Network fetches
        happen here on the GUI's worker thread (the tick timer,
        or Cat's own "check now"), never on the window thread.
        force=True is Cat's "check now"."""
        with STATUS.task("checking", "Primal Frontier / store"):
            return self._tick_proactive_inner(now, force)

    def _tick_proactive_inner(self, now, force):
        messages = self.proactive.tick(
            now=now, mood_label=self.mind.mood_label(),
            drives=dict(self.mind.drives),
            valence=self.mind.valence, force=force)
        replies = []
        for message in messages:
            self.journal("Proactive check-in ("
                         + ", ".join(message["sources"]) + "): "
                         + message["text"].splitlines()[0][:120])
            self.mind.sessions.append("assistant", message["text"])
            replies.append(Reply(message["text"],
                                 mood=message["mood"]))
        return replies

    def _status_reply(self) -> str:
        """Working-or-idle, from the tracker + activity log."""
        line = STATUS.describe()
        entries = self.activity.entries(1)
        if entries:
            e = entries[-1]
            stamp = time.strftime(
                "%H:%M", time.localtime(e.get("at", 0)))
            line += (f"\nLast logged action: "
                     f"{'✅' if e.get('ok') else '❌'} "
                     f"{e.get('action', '?')}"
                     + (f" — {e['detail']}" if e.get("detail")
                        else "")
                     + f" ({stamp}). “activity” shows the log.")
        return line

    def _animation_route(self, t: str) -> Reply:
        """Animated presence toggle (v5.3.0), persisted in
        config.json; the window reads the same config dict."""
        if t == "animation status":
            on = self.config.get("animation", True) is not False
            return Reply(
                "Animation is " + ("on — breathing, blinking, "
                "mood faces." if on else
                "off — still portrait, reduced motion."),
                mood="idle")
        on = t == "animation on"
        self.config["animation"] = on
        try:
            folder = data_dir()
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / "config.json"
            saved = {}
            try:
                saved = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                saved = {}
            saved.update(self.config)
            path.write_text(json.dumps(saved, indent=2),
                            encoding="utf-8")
        except Exception:
            pass
        return Reply(
            "Animation on — breathing and blinking again."
            if on else
            "Animation off — still portrait from here.",
            mood="happy" if on else "idle")

    def _proactive_route(self, raw: str, t: str) -> Reply | None:
        """check-ins off/on/status, check now, watch file."""
        m = re.match(r"(?:turn )?(?:check-?ins?|proactive"
                     r"(?: check-?ins?)?) (off|on)$", t)
        if m:
            on = m.group(1) == "on"
            self.proactive.set_enabled(on)
            self.journal(f"Proactive check-ins "
                         f"{'on' if on else 'off'}")
            return Reply(
                "Check-ins on. I'll only message first on a real "
                "change — Primal Frontier plays, GalaxyWrites "
                "shelf/price changes, a build finishing while "
                "you're away, or a long absence — max 2 a day, "
                "quiet 23:00–08:00. First look at each just sets "
                "my baseline, silently."
                if on else
                "Check-ins off. I won't poll or message first; "
                "“check now” still works when you ask, and "
                "“check-ins on” brings them back.",
                mood="happy" if on else "idle")
        if t in ("check-in status", "check-ins status",
                 "checkin status", "proactive status",
                 "check-ins", "check-in"):
            return Reply(self.proactive.summary(), mood="idle")
        if t in ("check now", "check in now", "check-ins now",
                 "proactive check"):
            replies = self.tick_proactive(force=True)
            if replies:
                return replies[0]
            return Reply(
                "Checked just now — nothing new since my last "
                "baseline, so no check-in owed.\n"
                + self.proactive.summary(), mood="idle")
        m = re.match(r"watch file (.+)$", raw, re.IGNORECASE)
        if m:
            path = m.group(1).strip().strip('"')
            self.proactive.watch_file(path)
            return Reply(
                f"Watching {path}. First look just sets my "
                "baseline; if it appears/changes and settles "
                "(writer finished) while you're away, I'll "
                "check in. “stop watching "
                f"{Path(path).name}” ends it.", mood="happy")
        m = re.match(r"(?:stop watching|unwatch(?: file)?) (.+)$",
                     raw, re.IGNORECASE)
        if m:
            gone = self.proactive.unwatch_file(m.group(1))
            return Reply(
                "Stopped watching that file." if gone else
                "I wasn't watching that. “check-in status” "
                "lists watched files.",
                mood="idle" if gone else "think")
        return None

    # -- scheduled jobs -------------------------------------------------
    def tick_jobs(self, now: datetime | None = None) -> list[Reply]:
        """Idle-tick delivery: due jobs, quiet hours hold, acting
        jobs ask first. Local delivery only."""
        now = now or datetime.now()
        replies: list[Reply] = []
        for job in self.mind.jobs.due(now):
            quiet = job.get("quiet_hours") or \
                self.mind.jobs.quiet_hours
            if in_quiet_hours(now, quiet):
                continue          # held, still due after quiet
            self.mind.jobs.complete(job, now)
            if job.get("confirm_first"):
                job["awaiting_confirm"] = True
                self.mind.jobs.save()
                replies.append(Reply(
                    f"⏰ Scheduled job due: {job['name']} — "
                    f"“{job['prompt']}”. It acts, so I ask first: "
                    f"say “run job {job['id']}” and I'll do it.",
                    mood="think"))
                continue
            self.journal(f"Job delivered: {job['name']}")
            if job.get("kind") == "task":
                result = self._handle(job["prompt"])
                replies.append(Reply(
                    f"⏰ Job {job['name']}: {result.text}",
                    mood=result.mood, action=result.action,
                    confirm=result.confirm,
                    preview=result.preview))
            else:
                replies.append(Reply(
                    f"⏰ {job['prompt']}", mood="happy"))
            self.mind.sessions.append("assistant",
                                      replies[-1].text)
        return replies

    def complete_job(self, job_id: str) -> None:
        """GUI timer fired first: retire the persisted once-job
        so the idle tick doesn't deliver it twice."""
        job = self.mind.jobs.get(job_id or "")
        if job is not None and job.get("enabled"):
            self.mind.jobs.complete(job)

    def _add_job_reply(self, prompt: str, schedule: dict,
                       kind: str, when_text: str) -> Reply:
        name = " ".join(prompt.split()[:5]) or "job"
        job = self.mind.jobs.add(name, prompt, schedule, kind=kind)
        self.journal(f"Job scheduled: {name} ({when_text})")
        return Reply(
            f"Scheduled ({when_text}): {prompt}. "
            f"Job {job['id']}, local delivery, quiet hours "
            f"{job['quiet_hours'].get('start')}–"
            f"{job['quiet_hours'].get('end')} hold it"
            + ("; it acts, so I'll ask before running it."
               if job["confirm_first"] else ".")
            + " “jobs” lists them.",
            mood="happy")

    def _personality_route(self, raw: str, t: str) -> Reply | None:
        """SOUL / opinions / jobs commands; None = not ours."""
        # Pending confirm (reset soul / change mind) or stance.
        pending = self._pending_personality
        if pending:
            if t in ("no", "nope", "cancel", "never mind",
                     "forget it", "stop"):
                self._pending_personality = None
                return Reply("Okay — leaving it as it is.",
                             mood="idle")
            if pending["kind"] == "change_mind_stance":
                self._pending_personality = {
                    "kind": "change_mind",
                    "topic": pending["topic"], "stance": raw.strip()}
                return Reply(
                    f"Change my mind about {pending['topic']} to: "
                    f"“{raw.strip()}”? Say yes and it's stored.",
                    mood="think")
            if t in ("yes", "yeah", "yep", "confirm", "do it",
                     "go ahead", "sure", "yes please"):
                self._pending_personality = None
                if pending["kind"] == "reset_soul":
                    self.mind.reset_soul()
                    self.journal("SOUL.md reset to default")
                    return Reply(
                        "Soul reset to the default flavour. Core "
                        "rules never lived there anyway.",
                        mood="happy")
                item = self.mind.opinions.set_opinion(
                    pending["topic"], pending["stance"])
                self.journal(f"Opinion changed: {item['topic']}")
                return Reply(
                    f"Fine — argued with myself, updated. On "
                    f"{item['topic']}: {item['stance']} "
                    "(stored in opinions.json, 60% settled; "
                    "convince me further over time.)",
                    mood="happy")
            self._pending_personality = None   # fall through

        if t in ("soul", "show your soul", "show soul",
                 "your soul", "read your soul"):
            return Reply(
                "My SOUL.md — editable flavour in "
                f"{self.mind.soul_path} (core talk rules stay in "
                "code and outrank it). “reset soul” restores the "
                "default:\n\n" + self.mind.soul_text(),
                mood="idle")
        if t in ("reset soul", "reset your soul"):
            self._pending_personality = {"kind": "reset_soul"}
            return Reply(
                "Reset SOUL.md to the default? Your edits to it "
                "go. Say yes to confirm, anything else keeps it.",
                mood="think")

        if t in ("your opinions", "opinions", "what are your "
                 "opinions", "show opinions"):
            return Reply(self.mind.opinions.describe(),
                         mood="happy")
        m = re.match(r"change your mind about (.+?)(?: to (.+))?$",
                     t)
        if m:
            topic = raw[m.start(1):m.end(1)].strip()
            existing = self.mind.opinions.find(topic)
            if not m.group(2):
                self._pending_personality = {
                    "kind": "change_mind_stance", "topic": topic}
                current = (f" Right now: {existing['stance']}"
                           if existing else
                           " I don't have a settled one stored.")
                return Reply(
                    f"Change my mind about {topic} to what?"
                    + current + " Tell me the new stance.",
                    mood="think")
            stance = raw[m.start(2):].strip()
            self._pending_personality = {
                "kind": "change_mind", "topic": topic,
                "stance": stance}
            current = (f"Currently: {existing['stance']}\n"
                       if existing else "")
            return Reply(
                current + f"New stance on {topic}: “{stance}”. "
                "Say yes and I'll store it (60% settled).",
                mood="think")

        if t in ("jobs", "list jobs", "scheduled jobs",
                 "my jobs", "reminders", "list reminders"):
            return Reply(self.mind.jobs.describe(), mood="idle")
        m = re.match(r"(?:cancel|delete|remove) job (.+)$", t)
        if m:
            job = self.mind.jobs.remove(m.group(1).strip())
            return Reply(
                f"Cancelled job {job['id']} ({job['name']})."
                if job else "No job matching that. “jobs” lists "
                "them.", mood="idle" if job else "think")
        m = re.match(r"run job (.+)$", t)
        if m:
            job = self.mind.jobs.get(m.group(1).strip())
            if job is None:
                return Reply("No job matching that. “jobs” lists "
                             "them.", mood="think")
            if job["prompt"].lower().startswith("run job"):
                return Reply("That job points at itself — "
                             "cancelling that loop before it "
                             "starts.", mood="think")
            was_due = job in self.mind.jobs.due()
            job["awaiting_confirm"] = False
            if job.get("schedule", {}).get("kind") == "once" \
                    or was_due:
                self.mind.jobs.complete(job)
            else:
                self.mind.jobs.save()
            self.journal(f"Job run manually: {job['name']}")
            if job.get("kind") == "task":
                return self._handle(job["prompt"])
            return Reply(f"⏰ {job['prompt']}", mood="happy")

        # Add-job parsers (simple, explicit shapes only).
        clock = r"([0-9]{1,2}(?::[0-9]{2})? ?(?:am|pm)?)"
        m = re.match(
            r"(remind me|schedule a job|schedule job|add a job|"
            r"add job) (?:every day|daily) at " + clock +
            r" (?:to )?(.+)$", t)
        kind = None
        if m:
            kind = "reminder" if m.group(1) == "remind me" \
                else "task"
            clock_text, prompt = m.group(2), raw[m.start(3):]
        else:
            m = re.match(r"(?:every day|daily) at " + clock +
                         r" (remind me to )?(.+)$", t)
            if m:
                kind = "reminder" if m.group(2) else "task"
                clock_text = m.group(1)
                prompt = raw[m.start(3):]
        if m and kind:
            parsed = parse_clock(clock_text)
            if parsed:
                nxt = next_daily(parsed[0], parsed[1])
                return self._add_job_reply(
                    prompt.strip(), {
                        "kind": "daily",
                        "time": f"{parsed[0]:02d}:{parsed[1]:02d}",
                        "next_run": nxt.timestamp()},
                    kind, f"daily at {parsed[0]:02d}:"
                    f"{parsed[1]:02d}, next "
                    f"{nxt.strftime('%a %H:%M')}")
        m = re.match(r"add job:? daily " + clock + r" (.+)$", t)
        if m and parse_clock(m.group(1)):
            parsed = parse_clock(m.group(1))
            nxt = next_daily(parsed[0], parsed[1])
            return self._add_job_reply(
                raw[m.start(2):].strip(), {
                    "kind": "daily",
                    "time": f"{parsed[0]:02d}:{parsed[1]:02d}",
                    "next_run": nxt.timestamp()},
                "task", f"daily at {parsed[0]:02d}:{parsed[1]:02d}")
        m = re.match(r"(?:remind me )?every (\d+) "
                     r"(minute|hour)s? (?:remind me to )?(.+)$", t)
        if m:
            step = int(m.group(1)) * (60 if m.group(2) == "minute"
                                      else 3600)
            return self._add_job_reply(
                raw[m.start(3):].strip(), {
                    "kind": "interval", "interval_seconds": step,
                    "next_run": time.time() + step},
                "reminder", f"every {m.group(1)} {m.group(2)}s")
        m = re.match(r"remind me at " + clock + r" (?:to )?(.+)$",
                     t)
        if m and parse_clock(m.group(1)):
            parsed = parse_clock(m.group(1))
            nxt = next_daily(parsed[0], parsed[1])
            return self._add_job_reply(
                raw[m.start(2):].strip(), {
                    "kind": "once",
                    "time": f"{parsed[0]:02d}:{parsed[1]:02d}",
                    "next_run": nxt.timestamp()},
                "reminder", f"once at {nxt.strftime('%a %H:%M')}")
        return None

    def _recent_subject(self) -> str | None:
        """Subject of the recent conversation, for pronoun
        picture requests ("show me it"). Live history first,
        then the persisted session tail (survives restart)."""
        if self._last_subject:
            return self._last_subject
        texts = [str(m.get("content", ""))
                 for m in reversed(self.history)]
        try:
            texts += [str(e.get("text", "")) for e in
                      reversed(self.mind.sessions.entries()[-16:])]
        except Exception:
            pass
        for text in texts:
            # Her own tool replies are not discussion subjects.
            if text.startswith(("Opening Chrome", "Correction:",
                                "On it — opening Chrome")):
                continue
            subject = _subject_from_text(text)
            if subject:
                return subject
        return None

    def _picture_reply(self, kind: str, query: str) -> Reply:
        """Real Chrome image/video search for a subject."""
        import urllib.parse as _up2
        self._last_subject = query
        if kind == "video":
            url = ("https://www.youtube.com/results?"
                   "search_query=" + _up2.quote_plus(query))
            what = f"videos of {query}"
        else:
            url = ("https://www.google.com/search?tbm=isch&q="
                   + _up2.quote_plus(query))
            what = f"pictures of {query}"
        return Reply(
            f"Opening Chrome with real {what} — image search "
            "results, not a render I invented.",
            mood="happy",
            action={"kind": "open_chrome", "target": url,
                    "label": what})

    def handle(self, text: str, on_chunk=None,
               cancelled=None) -> Reply:
        """on_chunk(clause) gets speakable clauses of a free-chat
        reply as the LLM streams them, so speech starts before
        the full text exists."""
        """Route, then guard against repeating the previous reply.

        The canned-repeat bug: free chat answered a GitHub request
        with an invented reply, then sent it again verbatim when Cat
        clarified. Identical consecutive replies now get an honest
        acknowledgement instead of a copy-paste.
        """
        if text.strip():
            self.mind.touch(text.strip())
            self.proactive.note_interaction()
        # Visible status (v5.3.5): every message is a Thinking
        # task on the pill; searches/builds inside outrank it.
        # Plain "status" must not show itself as thinking.
        label = " ".join(text.strip().split())[:60]
        if label.lower().strip(" .!?") in (
                "status", "are you working", "are you busy",
                "are you idle", "what are you doing"):
            reply = self._handle(text, on_chunk=on_chunk,
                                 cancelled=cancelled)
        else:
            with STATUS.task("thinking", label or "your message"):
                reply = self._handle(text, on_chunk=on_chunk,
                                     cancelled=cancelled)
        # Proof guard: no bracket fake-UI, no unbacked past-tense
        # action claims, no invented render progress.
        job = _proof.read_job(self._job_path) or {}
        recent = self.activity.recent_actions(300)
        if reply.preview:
            recent |= {"blender_freeform", "render"}
        reply.text = _proof.guard_capability_denials(
            _proof.guard_claims(
                _proof.strip_stage_directions(reply.text), recent,
                job_running=job.get("stage") == "running"))
        normalized = re.sub(r"\s+", " ", reply.text.strip().lower())
        if normalized and normalized == self._last_reply_text:
            reply = Reply(
                "Heard you — that's the same thing I just said, "
                "sorry. Short version: " + reply.text.split("\n")[0],
                mood=reply.mood, action=reply.action,
                confirm=reply.confirm, preview=reply.preview)
            normalized = re.sub(r"\s+", " ",
                                reply.text.strip().lower())
        self._last_reply_text = normalized
        if text.strip():
            # Auto-save: every exchange lands in the session log
            # (not only explicit "remember that"), plus a
            # once-a-day journal marker.
            self.mind.sessions.append("user", text.strip())
            self.mind.sessions.append("assistant", reply.text)
            self._journal_chat_marker()
        return reply

    def _handle(self, text: str, on_chunk=None,
                cancelled=None) -> Reply:
        raw = text.strip()
        t = raw.lower().strip(" .!?")
        if not t:
            return Reply("I'm listening.", mood="idle")

        if t in ("help", "what can you do", "commands", "?"):
            return Reply(
                "Things I can do right now, no internet brain needed:\n"
                "• “open chrome / steam / notepad…” or “open github”\n"
                "• “find files called hatchling”\n"
                "• “remember that …” / “what do you remember”\n"
                "• “github search godot ai”\n"
                "• “search github for anything that would make you "
                "better” — upgrades for my memory, voice, vision, "
                "Blender, hands and personality\n"
                "• “make a blender dino” — builds live + preview (tree/rock/house/character/forest/village, colours too)\n"
                "• “clone owner/repo”, “what changed”, “commit and push …”\n"
                "• “remind me in 20 minutes to …”, “open project hatchling”\n"
                "• Mic button: talk to me, I talk back\n"
                "• “build in blender: a swamp with dead trees” (free-form)\n"
                "• “recall raptor”, “journal”, “check for updates”\n"
                "• “install memvid” — hybrid long-term memory index (asks first); “memory status”, “rebuild memory index”\n"
                "• “mood”, “drives”, “what are you thinking” — my inner life (bond + mood included)\n"
                "• “show your soul” / “reset soul” — my editable SOUL.md flavour\n"
                "• “your opinions”, “change your mind about X to …” — settled, stored opinions\n"
                "• “jobs”, “remind me daily at 9am to …”, “every 2 hours remind me to …”, “cancel job 1” — scheduled jobs, quiet hours 23:00–08:00\n"
                "• “propose an upgrade” — I propose ONE upgrade from my shortlist; “approve upgrade” clones it (asks first, cloned code never runs), “run setup” / “run setup step N” runs allow-listed README steps after a config backup + test gate, “keep upgrade” / “rollback upgrade”, “upgrade status” / “upgrade journal”\n"
                "• “check-in status”, “check-ins off/on”, “check now”, “watch file <path>” — I message first only on real changes (Primal Frontier plays, GalaxyWrites shelf, finished builds, long absence), max 2/day\n"
                "• “voice latency fast/balanced/expressive”, “voice status” — how fast she starts talking + measured timings\n"
                "• “install gemma brain” (~7.2 GB, asks first), “brain gemma” / “brain qwen” / “brain status” — switchable chat brain, memory/personality carry over\n"
                "• “animation off/on”, “animation status” — my breathing/blinking presence in the window (reduced motion)\n"
                "• Send a blueprint image + “follow these blueprints exactly” — spec-locked Blender build with a real preview\n"
                "• “show progress” / “pull up preview” — real job state and newest render file, never invented\n"
                "• “what did you actually do” / “activity” — timestamped log of real actions with file paths\n"
                "• “find a picture of a car” — real Chrome image search; follow-ups too: “show me it”, “use the internet to show me it”\n"
                "• “stop the game, time to work” — work mode, direct tone\n"
                "• “new options” after an upgrade list — fresh picks, excluding what's already integrated/cloned\n"
                "• “status” — am I working or idle? (the pill under my picture always shows it too)\n"
                "• “prove it” / “self test” — live checks (file, Blender cube render, desktop, voice, memory) with proof files\n"
                "• 👁 Look button: I describe your screen (local vision)\n"
                "• “install desktop hands” — real clicks/typing in your apps (asks first, headless by default)\n"
                "• “what's open”, “look at notepad”, “click Save in notepad”, “type hi into Search in chrome”\n"
                "• “desktop task: click X in app; type Y into Z in app” · “stop desktop” · “desktop status”\n"
                "• “blender status”, “git status”, “ollama status”, “time”\n"
                "• “search web …”, “read <url>” — live websites\n"
                "• “my github”, “create repo name” — GitHub account\n"
                "• “gpu info”, “disk space”, “open downloads”\n"
                "• “use my gpu” — render my animation on your GPU\n"
                "Install Ollama and I can also just chat and think locally.",
                mood="happy")

        if t in ("hi", "hello", "hey", "yo", "hello ziggy", "hi ziggy",
                 "hi nova", "hello nova", "hey nova"):
            return Reply(self.greeting(), mood="happy")

        if t in ("status", "are you working", "are you busy",
                 "are you idle", "what are you doing",
                 "working or idle", "are you doing anything"):
            return Reply(self._status_reply(), mood="idle")

        if t in ("animation off", "animation on",
                 "animation status", "reduced motion"):
            return self._animation_route(t)

        proof_reply = self._proof_route(raw, t)
        if proof_reply is not None:
            return proof_reply

        personality_reply = self._personality_route(raw, t)
        if personality_reply is not None:
            return personality_reply

        proactive_reply = self._proactive_route(raw, t)
        if proactive_reply is not None:
            return proactive_reply

        desktop_reply = self._desktop_route(raw, t)
        if desktop_reply is not None:
            return desktop_reply

        # Work mode before the clock: "stop the game. time to
        # work" is a mode switch — the old \btime\b match answered
        # it with the date/time.
        if _is_work_mode_intent(t):
            self._work_mode = True
            return Reply(
                "Got it — game off, work mode. Direct from here. "
                "What are we working on?", mood="think")
        if t in ("play mode", "back to playing", "you can joke again",
                 "relax mode"):
            self._work_mode = False
            return Reply("Work mode off. What are we doing?",
                         mood="happy")

        # "find a picture of a car" -> real Chrome image search,
        # never a bracket-narrated fake Blender search bar.
        picture = _picture_query(t)
        if picture:
            return self._picture_reply(*picture)

        # Follow-ups: "can you show a picture", "show me it",
        # "use the internet to show me it" — resolve the subject
        # from recent chat (hadal snailfish) and search for
        # real. Free chat answered these with a description,
        # a Blender-sketch offer, then "I don't have internet
        # access" — false, and now unreachable.
        followup = _followup_picture_query(t)
        if followup:
            kind, query = followup
            query = query or self._recent_subject()
            if not query:
                return Reply(
                    "Show you a picture of what? Name it — "
                    "“show me a picture of a hadal snailfish” — "
                    "and I'll pull up real Chrome image search. "
                    "I do have internet.",
                    mood="think")
            return self._picture_reply(kind, query)

        if _is_time_intent(t):
            now = datetime.now()
            return Reply(now.strftime("It's %A, %B %d, %Y — %I:%M %p."),
                         mood="idle")

        if "system info" in t or t in ("specs", "pc info"):
            return Reply(
                f"{platform.system()} {platform.release()} "
                f"({platform.machine()}), Python {platform.python_version()}, "
                f"{os.cpu_count()} CPU threads. My memory lives in "
                f"{self.memory.path}.", mood="idle")

        m = re.match(r"(?:remember|note)(?: that)? (.+)", t)
        if m:
            note = raw[m.start(1):].strip()
            entry = {"text": note,
                     "at": datetime.now().isoformat(timespec="seconds")}
            if self.embedder is not None:
                try:
                    vec = self.embedder(note)
                    if vec:
                        entry["embedding"] = vec
                except Exception:
                    pass
            self.memory.notes.append(entry)
            self.memory.save()
            # JSON first (source of truth), then the derived index:
            # put_many single + seal. Any memvid failure is silent —
            # the note is already saved and recall falls back.
            index = self._memvid_ensure()
            if index is not None:
                try:
                    index.add_note(entry, self.memory.notes)
                    self.memory.save()
                except Exception:
                    pass
            self.journal(f"Remembered: {note}")
            self.activity.append("memory_write", note[:80],
                                 str(self.memory.path))
            return Reply(f"Saved to my memory on this PC: “{note}”",
                         mood="happy")
        if _is_memory_summary_intent(t):
            return Reply(self._memory_summary(), mood="happy")
        if t in ("forget everything", "clear memory"):
            self.memory.notes.clear()
            self.memory.save()
            # Sessions quote notes back; forgetting must purge
            # them too or recall resurrects what Cat deleted.
            # (Journal diary lines remain, as before, and their
            # "Remembered:" echoes are excluded from recall.)
            self.history = []
            try:
                self.mind.sessions.path.unlink(missing_ok=True)
            except Exception:
                pass
            # JSON is authoritative; the derived index is rebuilt
            # from it (journal lines remain — they're the diary,
            # not the notes) so forgotten notes can't resurface.
            index = self._memvid_index()
            if index.available():
                try:
                    index.rebuild(self.memory.notes,
                                  data_dir() / "journal")
                except Exception:
                    index.reset()
            return Reply("Memory cleared — notes and session log "
                         "purged.", mood="sleep")

        m = re.match(r"(?:find|search)(?: for)? files?(?: called| named)? (.+)", t)
        if m:
            return self._search_files(m.group(1).strip(" \"'"))
        if t in ("open folder", "open that folder"):
            return Reply("Which one? Search for a file first and I'll offer "
                         "its folder.", mood="think")

        # Self-improvement loop (v5.2.0): propose/approve/setup/
        # keep/rollback/status. Before number picks and the
        # self-upgrade search intent so "propose upgrade 2" and
        # "upgrade status" are never hijacked by either.
        upgrade_reply = self._upgrade_loop_route(raw, t)
        if upgrade_reply is not None:
            return upgrade_reply

        # Self-enhancement: real GitHub search over her own stack.
        # Must run before free chat — that fallthrough is what
        # produced the canned, repeated non-search reply.
        if t in ("to enhance you", "enhance you", "for you",
                 "to make you better", "make you better",
                 "improve you", "upgrade you", "for yourself",
                 "to enhance yourself"):
            return self._upgrade_followup()
        if _is_new_options_intent(t) and (
                self._upgrade_picks
                or "already" in t
                or "option" in t):
            # "we already did these give new options": rerun
            # excluding the previous shortlist + installed/cloned.
            previous = [p["name"] for p in self._upgrade_picks]
            return self._self_upgrade_search(
                exclude_extra=previous, new_only=True)
        if t in ("search again", "search github again",
                 "rerun that search") and self._upgrade_picks:
            previous = [p["name"] for p in self._upgrade_picks]
            return self._self_upgrade_search(
                exclude_extra=previous, new_only=True)
        m = re.match(r"(?:clone|install|get|try|open|tell me about|"
                     r"what about) (?:the )?(\w+)(?: one| pick)?$", t)
        if m and m.group(1) in _ORDINALS and self._upgrade_picks:
            verb = t.split()[0]
            if verb in ("tell", "what"):
                verb = "about"
            return self._upgrade_pick_reply(_ORDINALS[m.group(1)], verb)
        m = re.match(r"(?:the )?(\w+) one$", t)
        if m and m.group(1) in _ORDINALS and self._upgrade_picks:
            return self._upgrade_pick_reply(_ORDINALS[m.group(1)],
                                            "about")
        # Number picks: Cat answers lists with "1, 5, 3, 2". A bare
        # list only counts when a shortlist exists (or is clearly a
        # list, so she can explain instead of chatting past it);
        # verb-led picks ("clone 1,3") always route here.
        parsed = _parse_number_picks(t)
        if parsed:
            verb, indices = parsed
            verb_led = t.split()[0].strip(",") in _PICK_VERBS
            multi = indices == "all" or len(indices) > 1
            if self._upgrade_picks or verb_led or multi:
                return self._upgrade_picks_reply(verb, indices)
        if _is_self_upgrade_intent(t):
            return self._self_upgrade_search()

        m = re.match(r"github search (.+)", t)
        if m:
            try:
                results = github_search(m.group(1))
                self.activity.append(
                    "github_search", m.group(1),
                    f"{len(results)} results")
            except Exception as exc:
                return Reply(f"GitHub search failed ({exc}). Are we online?",
                             mood="think")
            if not results:
                return Reply("No repos matched that.", mood="think")
            lines = "\n".join(
                f"• {r['name']} ★{r['stars']} — {r['desc']}" for r in results)
            return Reply("Top GitHub matches:\n" + lines +
                         f"\nSay “open {results[0]['name']}” to visit the first.",
                         mood="happy",
                         action={"kind": "open_url",
                                 "target": results[0]["url"],
                                 "label": results[0]["name"]})

        m = re.match(r"open ([\w.-]+/[\w.-]+)$", t)
        if m:
            return Reply(f"Opening {m.group(1)} on GitHub…", mood="happy",
                         action={"kind": "open_url",
                                 "target": f"https://github.com/{m.group(1)}",
                                 "label": m.group(1)}, confirm=True)

        if "blender status" in t or t == "is blender installed":
            exe = find_blender()
            if exe:
                return Reply(f"Blender found: {exe}", mood="happy")
            return Reply("Blender isn't on this PC yet. Say “install blender” "
                         "and I'll open the official download. My body was "
                         "built in Blender either way — the .blend source is "
                         "in my folder.", mood="think")

        m = re.search(r"(?:make|build)(?: me)? (?:a |an )?(?:blender )?"
                      r"(?:(\w+) )?(?:blender )?"
                      r"(dino|tree|rock|house|character|forest|village)"
                      r"(?: in blender)?", t)
        if m and ("blender" in t or t.startswith(("make", "build"))):
            color = m.group(1) if m.group(1) in COLORS else None
            kind = m.group(2)
            script = make_blender_script(kind, color=color)
            if find_blender():
                return Reply(
                    f"Ready to build {BLENDER_TEMPLATES[kind][0]}"
                    f"{' in ' + color if color else ''} live in Blender "
                    f"(script saved: {script.name}). Go?",
                    mood="think", confirm=True,
                    action={"kind": "blender_build", "target": kind,
                            "color": color,
                            "label": f"Blender build: {kind}"})
            return Reply(f"Script ready: {script}\nInstall Blender and "
                         "I'll build it live with a preview.", mood="think",
                         action={"kind": "open_path",
                                 "target": str(script.parent),
                                 "label": "blender_scripts folder"})

        if t in ("git status", "github status", "is git installed"):
            git, desk = find_git(), find_github_desktop()
            bits = [f"Git: {git or 'not installed yet (installer in Downloads)'}",
                    f"GitHub Desktop: {desk or 'not found'}"]
            return Reply("\n".join(bits), mood="happy" if git else "think")

        if t in ("brain status", "which brain", "brain",
                 "what brain", "current brain"):
            return self._brain_status()
        if t in ("ollama status", "is ollama running"):
            if not ollama_alive():
                return Reply("Ollama isn't responding on localhost:11434. "
                             "Open the Ollama app, then ask again.",
                             mood="think")
            models = ollama_models()
            if models:
                return Reply("Ollama is running with model(s): "
                             + ", ".join(models) + ". Chat is local.",
                             mood="happy")
            return Reply("Ollama is installed/running but no model is "
                         "downloaded yet. Run: ollama pull llama3.2",
                         mood="think")

        m = re.match(r"install (blender|git|ollama|python)", t)
        if m:
            label, url = DOWNLOADS[m.group(1)]
            return Reply(f"I won't install anything behind your back. "
                         f"Opening the official {label} page — you run the "
                         "installer, then tell me and I'll wire myself to it.",
                         mood="idle",
                         action={"kind": "open_url", "target": url,
                                 "label": label}, confirm=True)

        # Chrome: "show me X" / "open chrome and search X"
        import urllib.parse as _up
        m = re.match(r"(?:show me|open chrome and (?:search|show)|"
                     r"chrome search) (.+)", t)
        if m and "nova 3d" not in t:
            q = m.group(1).strip()
            q = re.sub(r"^(?:for |the )", "", q)
            q = re.sub(r"^(?:a |an )(?=(?:pictures?|images?|photos?|"
                       r"videos?)\b)", "", q)
            if re.match(r"(pictures?|images?|photos?) (?:of )?", q):
                q2 = re.sub(r"^(pictures?|images?|photos?) (?:of )?", "", q)
                q2 = re.sub(r"^(?:a |an |the )", "", q2)
                if q2 and q2 not in ("it", "that", "this"):
                    self._last_subject = q2
                url = ("https://www.google.com/search?tbm=isch&q="
                       + _up.quote_plus(q2))
                what = f"pictures of {q2}"
            elif re.match(r"(a )?(video|videos) (?:of |about )?", q):
                q2 = re.sub(r"^(a )?(videos?) (?:of |about )?", "", q)
                url = ("https://www.youtube.com/results?search_query="
                       + _up.quote_plus(q2))
                what = f"videos of {q2}"
            elif "." in q and " " not in q:
                url = q if q.startswith("http") else "https://" + q
                what = q
            else:
                url = ("https://www.google.com/search?q="
                       + _up.quote_plus(q))
                what = q
            return Reply(f"On it — opening Chrome with {what}.",
                         mood="happy",
                         action={"kind": "open_chrome", "target": url,
                                 "label": what})
        m = re.match(r"open ([\w-]+\.(?:com|org|net|io|gg|ai|tv))$", t)
        if m:
            return Reply(f"Opening {m.group(1)} in Chrome…",
                         mood="happy",
                         action={"kind": "open_chrome",
                                 "target": "https://" + m.group(1),
                                 "label": m.group(1)})

        m = re.match(r"open (?:the )?(.+)", t)
        if m:
            target = m.group(1).strip()
            if target == "blender" and find_blender():
                return Reply("Opening Blender…", mood="happy",
                             action={"kind": "open_app",
                                     "target": find_blender(),
                                     "label": "Blender"}, confirm=True)
            if target in KNOWN_SITES:
                return Reply(f"Opening {target}…", mood="happy",
                             action={"kind": "open_url",
                                     "target": KNOWN_SITES[target],
                                     "label": target}, confirm=True)
            if target == "blender":
                exe = find_blender()
                if exe:
                    return Reply("Opening Blender…", mood="happy",
                                 action={"kind": "open_app", "target": exe,
                                         "label": "Blender"}, confirm=True)
                return Reply("Blender isn't installed yet — "
                             "“install blender”.", mood="think")
            if target in KNOWN_APPS:
                return Reply(f"Opening {target}…", mood="happy",
                             action={"kind": "open_app",
                                     "target": KNOWN_APPS[target],
                                     "label": target}, confirm=True)
            if target in ("documents", "desktop", "downloads", "pictures",
                          "home"):
                folder = Path.home() if target == "home" else \
                    Path.home() / target.capitalize()
                return Reply(f"Opening {target}…", mood="happy",
                             action={"kind": "open_path", "target": str(folder),
                                     "label": target}, confirm=True)
            return Reply(f"I don't know how to open “{target}” yet. Try "
                         "chrome, steam, notepad, github, documents…",
                         mood="think")

        if t in ("sleep", "go to sleep", "bye", "goodbye"):
            return Reply("Powering down my ears. Click me when you need me.",
                         mood="sleep")

        m = re.match(r"clone ([\w.-]+/[\w.-]+)$", t)
        if m:
            return Reply(f"Clone {m.group(1)} into my repos folder?",
                         mood="think", confirm=True,
                         action={"kind": "git_clone", "target": m.group(1),
                                 "label": f"clone {m.group(1)}"})

        if t in ("what changed", "repo status", "git changes"):
            git, repo = find_git(), self.memory.facts.get("last_repo")
            if not git or not repo:
                return Reply("No repo wired yet — “clone owner/repo” first.",
                             mood="think")
            _, branch = _run([git, "-C", repo, "branch", "--show-current"],
                             timeout=30)
            _, status = _run([git, "-C", repo, "status", "--short"],
                             timeout=30)
            return Reply(f"{Path(repo).name} on {branch or '?'}:\n"
                         + (status or "clean — nothing changed."),
                         mood="idle")

        m = re.match(r"commit( and push)? (.+)", t)
        if m:
            message = raw[m.start(2):].strip()
            push = bool(m.group(1))
            repo_name = Path(self.memory.facts.get("last_repo", "?")).name
            return Reply(f"{'Commit + push' if push else 'Commit'} "
                         f"“{message}” in {repo_name}?",
                         mood="think", confirm=True,
                         action={"kind": "git_commit", "message": message,
                                 "push": push,
                                 "label": "git commit"
                                 + (" + push" if push else "")})

        m = re.match(r"(?:remind me|timer)(?: in)? (\d+) "
                     r"(second|minute|hour)s?(?: to (.+))?", t)
        if m:
            amount, unit = int(m.group(1)), m.group(2)
            seconds = amount * {"second": 1, "minute": 60,
                                "hour": 3600}[unit]
            what = (raw[m.start(3):].strip() if m.group(3)
                    else "timer done")
            # Persisted as a once-job too: if Nova restarts before
            # it fires, the idle tick still delivers it (the GUI
            # timer retires the job when it fires first).
            job = self.mind.jobs.add(
                " ".join(what.split()[:5]) or "timer", what,
                {"kind": "once",
                 "next_run": time.time() + seconds},
                kind="reminder")
            return Reply(f"Okay — in {amount} {unit}"
                         f"{'s' if amount != 1 else ''}: {what}",
                         mood="happy",
                         action={"kind": "timer", "seconds": seconds,
                                 "text": what, "label": "timer",
                                 "job_id": job["id"]})

        m = re.match(r"open project (.+)", t)
        if m:
            needle = m.group(1).strip().lower()
            for root_name in ("Documents", "Desktop", "Downloads"):
                root = Path.home() / root_name
                if not root.exists():
                    continue
                for child in sorted(root.iterdir()):
                    if child.is_dir() and needle in child.name.lower():
                        self.memory.facts["last_repo"] = str(child)
                        self.memory.save()
                        return Reply(f"Opening project {child.name}…",
                                     mood="happy", confirm=True,
                                     action={"kind": "open_path",
                                             "target": str(child),
                                             "label": child.name})
            return Reply(f"No project folder matching “{needle}” in "
                         "Documents/Desktop/Downloads.", mood="think")

        if t in ("open repos", "open my repos", "open the repos"):
            folder = data_dir() / "repos"
            folder.mkdir(parents=True, exist_ok=True)
            return Reply("Opening my repos folder…", mood="happy",
                         confirm=True,
                         action={"kind": "open_path", "target": str(folder),
                                 "label": "repos"})

        if t in ("open builds", "open blender builds"):
            folder = data_dir() / "blender_builds"
            folder.mkdir(parents=True, exist_ok=True)
            return Reply("Opening your Blender builds…", mood="happy",
                         confirm=True,
                         action={"kind": "open_path", "target": str(folder),
                                 "label": "blender_builds"})

        if t in ("what's on my clipboard", "whats on my clipboard",
                 "read clipboard", "clipboard"):
            return Reply("Checking your clipboard…", mood="think",
                         action={"kind": "clipboard_read",
                                 "label": "clipboard"})

        m = re.match(r"copy (.+) to (?:the )?clipboard", t)
        if m:
            return Reply("Copied.", mood="happy",
                         action={"kind": "clipboard_write",
                                 "text": raw[m.start(1):m.end(1)].strip(),
                                 "label": "clipboard"})

        m = re.match(r"(?:blender build|build in blender|make in blender)"
                     r"[: ]+(.+)", t) or \
            re.match(r"(?:build|make|create|sculpt|model) (.+) "
                     r"(?:in|with|using) blender$", t) or \
            re.match(r"(?:build|make|create|sculpt|model) "
                     r"((?:a |an |the )?(?:3d |3D )?"
                     r"(?:bust|statue|model|sculpture) .+)", t) or \
            re.match(r"(?:build|make|create) "
                     r"((?:a |an )?3d .+)", t) or \
            re.match(r"use blender (?:and github )?to "
                     r"(?:build|make|create) (.+)", t)
        if m:
            desc = raw[m.start(1):].strip()
            if desc.lower() in ("it", "that", "this", "one"):
                for msg in reversed(self.history):
                    if msg["role"] == "user" and len(
                            msg["content"]) > 12:
                        desc = msg["content"]
                        break
            if self.llm_code is None:
                return Reply("Free-form builds need my local brain — "
                             "start Ollama, then ask again.", mood="think")
            self.journal(f"Free-form Blender request: {desc}")
            self._remember_build(desc)
            self.history.append({"role": "user", "content": raw})
            self.history = self.history[-16:]
            prompt = f"Build this scene: {desc}"
            if re.search(r"\b(yourself|nova|of you|self[- ]portrait)\b",
                         desc.lower()):
                # The coder model cannot see Nova; tell it who she is,
                # including the details she herself picked for the bust.
                prompt += (
                    ". The subject is Nova herself: a female alien with "
                    "teal blue-grey skin, an elongated cranium with a "
                    "subtle cranial ridge, large almond green eyes, "
                    "pointed ears, dark tendril hair with one purple "
                    "streak, violet dress with dark collar armour and a "
                    "gold crescent pendant. Build her as a bust on a "
                    "pedestal, with glowing circuitry lines and a tiny "
                    "spaceship detail at the chest.")
            try:
                generated = self.llm_code(
                    prompt, system=BLENDER_CODE_SYSTEM)
            except TypeError:
                generated = self.llm_code(prompt)
            except Exception as exc:
                return Reply(f"Model failed to write the script: {exc}",
                             mood="think")
            if not generated:
                return Reply("The model gave me nothing. Try again, or "
                             "pull the coder model: "
                             "ollama pull qwen2.5-coder", mood="think")
            code = prepare_blender_script(extract_code_block(generated))
            problems = validate_blender_script(code)
            try:
                compile(code, "<blender>", "exec")
            except SyntaxError as exc:
                problems.append(f"syntax error line {exc.lineno}")
            if problems:
                return Reply("I rejected the generated script "
                             f"({'; '.join(problems)}). Ask again and "
                             "I'll regenerate.", mood="think")
            folder = data_dir() / "blender_scripts"
            folder.mkdir(parents=True, exist_ok=True)
            script = folder / ("freeform_"
                               + time.strftime("%Y%m%d-%H%M%S") + ".py")
            script.write_text(code, encoding="utf-8")
            self.activity.append(
                "file_write", f"free-form script: {desc[:60]}",
                str(script))
            _proof.write_job(self._job_path, {
                "stage": "script_written", "subject": desc,
                "script": str(script)})
            lines = code.count("\n") + 1
            return Reply(f"Wrote a {lines}-line Blender script for "
                         f"“{desc}” (saved: {script.name}). "
                         "Build it live?",
                         mood="think", confirm=True,
                         action={"kind": "blender_freeform",
                                 "target": str(script),
                                 "label": desc[:60]})

        # Memvid commands (before recall/'what do you remember').
        if t in ("install memvid", "memvid", "install memory index",
                 "long term memory", "long-term memory"):
            return Reply(
                "Install memvid long-term memory? It adds a hybrid "
                "search index (BM25 + vector) over my notes and "
                "journal, so “recall …” finds meaning and exact "
                "words together. Honest details: memvid-sdk 2.0.160 "
                "— core is Apache-2.0, but the Python bindings ship "
                "closed as a compiled wheel (~7.5 MB on Windows) "
                "into my own venv (Python 3.11 via uv, like the "
                "voices; roughly 40 MB on disk with the venv). It "
                "runs fully offline (MEMVID_OFFLINE=1, no API key, "
                "no cloud): embeddings stay local via Ollama "
                "nomic-embed-text because memvid's own local "
                "embedder doesn't work on Windows. Free tier caps "
                "the index file at 50 MB — years of notes fit, and "
                "I'll warn as it fills; memory.json stays the "
                "source of truth either way, and recall falls back "
                "to scanning it if memvid ever hiccups.",
                mood="happy", confirm=True,
                action={"kind": "install_memvid",
                        "label": "Install memvid memory"})
        if t in ("memory status", "memvid status", "memory engine"):
            return Reply(self._memvid_index().status(
                len(self.memory.notes)) + "\n"
                + self.memory_capacity(), mood="idle")
        if t in ("rebuild memory index", "rebuild memvid",
                 "reindex memory", "memory rebuild"):
            return self._memvid_rebuild_reply()

        m = re.match(r"(?:recall|what did we decide about|"
                     r"what do you know about|"
                     r"what do you remember about) (.+)", t)
        if m:
            query = raw[m.start(1):].strip(" ?")
            qvec = None
            if self.embedder is not None:
                try:
                    qvec = self.embedder(query)
                except Exception:
                    qvec = None
            # Hybrid memvid find when installed; ANY failure or an
            # empty result falls through to the JSON cosine scan.
            index = self._memvid_ensure()
            if index is not None:
                try:
                    hits = index.find(query, query_embedding=qvec,
                                      k=4)
                except Exception:
                    hits = []
                if hits:
                    lines = [f"• {h['text']}" for h in hits]
                    lines += [f"• {h}" for h in self._extra_recall(
                        query, exclude=[h["text"] for h in hits])]
                    return Reply("From my memory:\n"
                                 + "\n".join(lines), mood="happy")
            scored = []
            for note in self.memory.notes:
                if qvec and note.get("embedding"):
                    score = cosine(qvec, note["embedding"])
                else:
                    words = set(query.lower().split())
                    score = len(words & set(note["text"].lower().split())) \
                        / max(len(words), 1)
                scored.append((score, note["text"]))
            scored.sort(reverse=True)
            hits = [text for score, text in scored[:4] if score > 0.25]
            extra = self._extra_recall(query, exclude=hits)
            if extra:
                lines = [f"• {h}" for h in hits] + \
                    [f"• {h}" for h in extra]
                return Reply("From my memory:\n" + "\n".join(lines),
                             mood="happy")
            if not hits:
                return Reply(f"Nothing in my memory about “{query}” yet. "
                             "Tell me “remember that …” and I'll keep it"
                             + ("" if qvec else
                                " (pull nomic-embed-text for semantic "
                                "recall)"), mood="think")
            return Reply("From my memory:\n"
                         + "\n".join(f"• {h}" for h in hits), mood="happy")

        if t in ("journal", "what did we do today", "today's journal"):
            day = data_dir() / "journal" / (time.strftime("%Y-%m-%d")
                                            + ".md")
            if day.exists():
                return Reply("Today so far:\n" + day.read_text(
                    encoding="utf-8")[-1200:], mood="idle")
            return Reply("No journal entries yet today.", mood="idle")

        if t in ("check for updates", "update yourself", "self update",
                 "any updates"):
            repo = self.config.get("update_repo",
                                   "ziggy-builds/ziggy-pc-agent")
            return check_update(repo)

        if t in ("github tools", "tools", "tool library", "list tools"):
            lines = []
            for name, tool in GITHUB_TOOLS.items():
                have = "✅" if (data_dir() / "tools" / name).exists() \
                    else "⬜"
                lines.append(f"{have} {name} — {tool['purpose']}")
            return Reply("My GitHub tool library (say “install tool "
                         "<name>”, I clone it and show setup — I never "
                         "run cloned code without you):\n"
                         + "\n".join(lines), mood="happy")

        m = re.match(r"install tool ([\w-]+)", t)
        if m:
            name = m.group(1)
            if name not in GITHUB_TOOLS:
                return Reply(f"No tool called “{name}”. Say “github "
                             "tools” for the library.", mood="think")
            tool = GITHUB_TOOLS[name]
            return Reply(f"Clone {name} from github.com/{tool['repo']}?\n"
                         f"{tool['purpose']}", mood="think", confirm=True,
                         action={"kind": "tool_install", "target": name,
                                 "label": f"install tool {name}"})

        m = re.match(r"github tool search (.+)", t)
        if m:
            try:
                results = github_search(m.group(1) + " mcp OR agent tool")
                self.activity.append(
                    "github_search", m.group(1),
                    f"{len(results)} results")
            except Exception as exc:
                return Reply(f"GitHub search failed ({exc}).",
                             mood="think")
            if not results:
                return Reply("No tool repos matched.", mood="think")
            lines = "\n".join(
                f"• {r['name']} ★{r['stars']} — {r['desc']}"
                for r in results)
            return Reply("Tool candidates on GitHub (review before "
                         "installing anything):\n" + lines
                         + f"\nSay “clone {results[0]['name']}” to fetch "
                           "the first.", mood="happy")

        if t in ("render animation", "render my animation", "gpu render",
                 "use my gpu", "render on my gpu", "animate nova"):
            return Reply("Rendering my idle + talk loops on your GPU "
                         "through your Blender — a few minutes, then "
                         "I'll wear them in this window.",
                         mood="think", confirm=True,
                         action={"kind": "render_anim",
                                 "label": "GPU animation render"})
        if t in ("nova 3d", "open nova 3d", "show nova 3d", "nova model"):
            blend = Path(__file__).resolve().parent.parent / "assets" \
                / "nova_3d.blend"
            return Reply("Opening my 3D model in Blender — rigged, "
                         "poseable, purple streak and all. "
                         "(Built with MPFB2 from GitHub.)",
                         mood="happy", confirm=True,
                         action={"kind": "open_path",
                                 "target": str(blend),
                                 "label": "Nova 3D model"})

        # ---- v5: web + GitHub account + PC access ----
        m = re.match(r"(?:search(?: the)? web(?: for)?|look up|google) (.+)", t)
        if m:
            try:
                results = web_search(m.group(1))
            except Exception as exc:
                return Reply(f"Web search failed ({exc}).", mood="think")
            if not results:
                return Reply("No web results for that.", mood="think")
            lines = "\n".join(f"• {r['title']}\n  {r['url']}"
                              for r in results[:5])
            return Reply("Top web results:\n" + lines +
                         "\nSay “read <url>” and I'll fetch one.",
                         mood="happy")
        m = re.match(r"(?:read|fetch|open page) (https?://\S+)", raw)
        if m:
            try:
                text = fetch_page(m.group(1))
            except Exception as exc:
                return Reply(f"Couldn't fetch that page ({exc}).",
                             mood="think")
            if self.llm is not None:
                try:
                    summary = self.llm(
                        "Summarize this web page in 5 short bullet "
                        "points:\n\n" + text[:6000])
                    if summary:
                        return Reply(summary, mood="happy")
                except Exception:
                    pass
            return Reply(text[:1200] + "…", mood="idle")
        m = re.match(r"(?:set )?github token (ghp_[A-Za-z0-9]+|github_pat_[A-Za-z0-9_]+)", raw)
        if m:
            cfg_file = data_dir() / "config.json"
            try:
                cfg = json.loads(cfg_file.read_text())
            except Exception:
                cfg = {}
            cfg["github_token"] = m.group(1)
            cfg_file.write_text(json.dumps(cfg, indent=2))
            self.config["github_token"] = m.group(1)
            return Reply("Token saved on this PC. Say “my github” "
                         "to test the login.", mood="happy")
        if t in ("github login", "login github"):
            return Reply("I'll open GitHub's device login in your "
                         "browser — sign in as ziggy-builds (or your "
                         "own account) and approve the code I show "
                         "you. No token copying.", mood="think",
                         confirm=True,
                         action={"kind": "github_login",
                                 "label": "GitHub device login"})
        if t in ("github account", "my github"):
            return github_account(self.config)
        m = re.match(r"create repo ([\w.-]+)", t)
        if m:
            return Reply(f"Create public GitHub repo “{m.group(1)}” "
                         "under your account?", mood="think", confirm=True,
                         action={"kind": "create_repo",
                                 "target": m.group(1),
                                 "label": f"Create repo {m.group(1)}"})
        if t in ("rebuild nova 3d", "hunyuan", "hunyuan3d",
                 "rebuild my model", "new 3d model"):
            return Reply("Rebuild my 3D model with Hunyuan3D-2.1 "
                         "on your GPU? First run downloads ComfyUI, "
                         "PyTorch and 7.4 GB of weights — a while. "
                         "Keep this window open.", mood="think",
                         confirm=True,
                         action={"kind": "hunyuan",
                                 "label": "Hunyuan3D rebuild"})
        if t in ("install gemma brain", "install gemma",
                 "gemma brain install", "get gemma brain",
                 "download gemma brain"):
            return Reply(
                f"Download {GEMMA_MODEL} via Ollama (~7.2 GB, "
                "one time) as a second, switchable chat brain? "
                "It's smarter than qwen3:8b at instructions and "
                "reasoning, but tight on your 8 GB card next to "
                "the voice engines — expressive voice routes "
                "balanced while Gemma is active, and chat falls "
                "back to Qwen (and says so) if Gemma is missing "
                "or errors. Nothing changes until you then say "
                "'brain gemma'; 'brain qwen' swaps back. Coder "
                "and vision stay Qwen.",
                mood="happy", confirm=True,
                action={"kind": "install_gemma_brain",
                        "label": "Install Gemma brain"})
        m = re.match(r"(?:brain|use brain|switch brain to|"
                     r"use) (gemma|qwen)(?: brain)?$", t)
        if m:
            return self._set_brain(m.group(1))
        if t in ("upgrade brain", "qwen brain", "install qwen",
                 "better brain"):
            return Reply("Pull qwen3:8b (chat, 5.2 GB) + "
                         "qwen2.5-coder:7b (code, 4.7 GB) via Ollama "
                         "and make them my brain? llama3.2 stays as "
                         "backup.", mood="think", confirm=True,
                         action={"kind": "upgrade_brain",
                                 "label": "Qwen brain upgrade"})
        if t in ("install qwen voice", "qwen voice", "install qwen tts",
                 "qwen tts", "install qwen3 voice", "qwen3 voice",
                 "install qwen3 tts"):
            return Reply("Download Qwen3-TTS 1.7B-Base (Apache-2.0), "
                         "a second expressive engine that clones my "
                         "Kokoro af_nova voice from a longer reference "
                         "clip? Roughly 5-7.5 GB one time (4.54 GB "
                         "model + PyTorch + packages, less if the uv "
                         "cache already has them). Honest warning: it "
                         "uses about 5.6 GB of GPU memory, so it can't "
                         "run at the same time as Chatterbox, and the "
                         "official package has no true streaming — on "
                         "your card it may synthesize slower than real "
                         "time, so replies can pause between sentences. "
                         "Auto stays Chatterbox-first until you say "
                         "'voice engine qwen' and judge it yourself.",
                         mood="happy", confirm=True,
                         action={"kind": "install_qwen_voice",
                                 "label": "Install Qwen voice"})
        if t in ("install expressive voice", "expressive voice",
                 "install chatterbox", "real voice", "sound more real",
                 "more real voice", "emotion voice"):
            return Reply("Download Chatterbox-Turbo, an expressive voice "
                         "engine (MIT, Resemble AI) that clones my Kokoro "
                         "af_nova voice and adds laughs, sighs and real "
                         "prosody on your GPU? Big download, roughly "
                         "7 GB with PyTorch and the model, one time. "
                         "Kokoro stays as my fallback voice.",
                         mood="happy", confirm=True,
                         action={"kind": "install_expressive_voice",
                                 "label": "Install expressive voice"})
        if t in ("install voice", "get a voice", "voice install",
                 "new voice", "piper voice", "give yourself a voice"):
            return Reply("Download my Kokoro neural voice (af_nova, ~350 MB "
                         "total: engine + voice model) and switch to it? "
                         "Runs fully on your PC, no cloud. For laughs and "
                         "emotion too, say 'install expressive voice'.",
                         mood="happy", confirm=True,
                         action={"kind": "install_voice",
                                 "label": "Install Kokoro voice"})
        m = re.match(r"voice engine (auto|qwen|chatterbox|expressive|"
                     r"kokoro|piper|sapi)$", t)
        if m:
            engine = m.group(1)
            if engine == "expressive":
                engine = "chatterbox"
            self.config["voice_engine"] = engine
            try:
                cfg_path = data_dir() / "config.json"
                cfg = {}
                if cfg_path.exists():
                    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
                cfg["voice_engine"] = engine
                cfg_path.parent.mkdir(parents=True, exist_ok=True)
                cfg_path.write_text(json.dumps(cfg, indent=2),
                                    encoding="utf-8")
            except Exception:
                pass
            notes = {
                "auto": "Chatterbox first, then Kokoro. Qwen only "
                        "runs when you pick it, until you've judged it.",
                "qwen": "Qwen3-TTS clones my af_nova voice. "
                        "Chatterbox rests while Qwen runs (GPU room), "
                        "and if Qwen hiccups I fall back to "
                        "Chatterbox, then Kokoro. It may pause "
                        "between sentences — slower than real time "
                        "is possible on your card.",
            }
            return Reply(f"Voice engine set to {engine}. "
                         + notes.get(engine,
                                     "Restart me if I was "
                                     "mid-sentence."),
                         mood="happy")
        m = re.match(r"voice latency (fast|balanced|expressive)$", t)
        if m:
            mode = m.group(1)
            self.config["voice_latency"] = mode
            try:
                cfg_path = data_dir() / "config.json"
                cfg = {}
                if cfg_path.exists():
                    cfg = json.loads(cfg_path.read_text(
                        encoding="utf-8"))
                cfg["voice_latency"] = mode
                cfg_path.parent.mkdir(parents=True, exist_ok=True)
                cfg_path.write_text(json.dumps(cfg, indent=2),
                                    encoding="utf-8")
            except Exception:
                pass
            notes = {
                "fast": "Kokoro speaks everything - quickest first "
                        "words, no laughs/sighs.",
                "balanced": "Kokoro starts the reply instantly, "
                            "Chatterbox takes over for the rest. "
                            "Same af_nova voice, expression where "
                            "it doesn't cost waiting.",
                "expressive": "Chatterbox/Qwen speak everything, "
                              "even if first words take longer.",
            }
            return Reply(f"Voice latency set to {mode}. "
                         + notes[mode], mood="happy")
        if t in ("voice status", "which voice", "voice engine"):
            return Reply(voice_status(), mood="idle")
        if t in ("gpu info", "my gpu", "gpu status"):
            return Reply(gpu_info(), mood="idle")
        if t in ("disk space", "storage"):
            return Reply(disk_info(), mood="idle")
        m = re.match(r"open (downloads|documents|desktop|pictures)$", t)
        if m:
            folder = Path.home() / m.group(1).capitalize()
            return Reply(f"Opening {folder}…", mood="happy", confirm=True,
                         action={"kind": "open_path", "target": str(folder),
                                 "label": str(folder)})

        if t in ("mood", "drives", "how do you feel", "your mood",
                 "inner life"):
            return Reply(self.mind.describe(), mood="happy")
        if t in ("what are you thinking", "idle thought", "thoughts",
                 "what's on your mind"):
            thought = self.idle_thought()
            self.journal(f"Idle thought: {thought}")
            return Reply(thought, mood="think")
        if t in ("facets", "your facets", "personality"):
            return Reply(
                "Three facets, one Nova: Builder (games/Blender/GitHub), "
                "Promo (GalaxyWrites host), Companion (just us). I pick "
                "per message. Right now I feel "
                f"{self.mind.mood_label()}; bond with Cat is "
                f"{self.mind.bond_stage()} ({self.mind.bond:.0%}). "
                "My flavour lives in editable SOUL.md (“show your "
                "soul”), my settled opinions in opinions.json "
                "(“your opinions”) — core talk rules stay in code.",
                mood="happy")

        if t.startswith(("fix it", "try again", "fix that",
                         "it failed", "blender quit")):
            for msg in reversed(self.history):
                if msg["role"] == "user" and re.search(
                        r"\b(build|make|create|sculpt|bust)\b",
                        msg["content"].lower()):
                    return self._handle(
                        "build in blender: " + msg["content"])
            # History is empty after a restart; the last build is saved.
            last = self._last_build()
            if last:
                return self._handle("build in blender: " + last)
        if t in ("start", "go", "do it", "start working", "begin",
                 "yes start", "just do it") or \
                t.startswith("start working"):
            for msg in reversed(self.history):
                if msg["role"] == "user" and re.search(
                        r"\b(build|make|create|sculpt|bust|blender)\b",
                        msg["content"].lower()):
                    return self._handle(
                        "build in blender: " + msg["content"])
            last = self._last_build()
            if last:
                return self._handle("build in blender: " + last)
            # fall through to chat if nothing pending

        # free chat: local LLM if wired, else honest offline fallback
        if self.llm is not None:
            facet = self.mind.interact(raw, _touch=False)
            system = self._system_prompt(raw, facet)
            if self.attached:
                system += ("\nCat attached a file; its content:\n"
                           + self.attached[:6000])
            answer = None
            streamed = False
            cap = 140 if self.spoken_mode else None
            stream_fn = getattr(self.llm, "stream", None)
            if on_chunk is not None and stream_fn is not None:
                try:
                    from .voice_text import ClauseStreamer
                except ImportError:
                    from voice_text import ClauseStreamer
                streamer = ClauseStreamer()
                pieces = []
                gen = stream_fn(
                    raw, system=system,
                    history=list(self.history),
                    num_predict=cap)
                was_cancelled = False
                try:
                    it = iter(gen)
                    while True:
                        if cancelled is not None and cancelled():
                            # Barge-in: stop the old generation
                            # instead of letting it finish in
                            # Ollama ahead of Cat's new message.
                            was_cancelled = True
                            close = getattr(gen, "close", None)
                            if close is not None:
                                close()
                            break
                        try:
                            token = next(it)
                        except StopIteration:
                            for clause in streamer.flush():
                                on_chunk(clause)
                            break
                        pieces.append(token)
                        for clause in streamer.feed(token):
                            on_chunk(clause)
                    answer = "".join(pieces).strip() or None
                    streamed = answer is not None
                    if was_cancelled and answer is None:
                        # Never fall through to a fresh full
                        # generation for a reply Cat replaced.
                        answer = ""
                        streamed = True
                except Exception:
                    answer = "".join(pieces).strip() or None
                    streamed = answer is not None
            if answer is None:
                try:
                    answer = self.llm(raw, system=system,
                                      history=list(self.history),
                                      num_predict=cap)
                except TypeError:
                    try:
                        answer = self.llm(raw, system=system,
                                          history=list(self.history))
                    except TypeError:
                        try:
                            answer = self.llm(raw, system=system)
                        except TypeError:
                            try:
                                answer = self.llm(raw)
                            except Exception:
                                answer = None
                        except Exception:
                            answer = None
                    except Exception:
                        answer = None
                except Exception:
                    answer = None
            if answer:
                answer = re.sub(r"<think>.*?</think>", "",
                                answer, flags=re.S).strip()
                # Anti-repeat: a verbatim copy of my last reply gets
                # one regeneration with the repeat named; the handle()
                # guard acknowledges if it still comes back identical.
                if not streamed and re.sub(
                        r"\s+", " ", answer.lower()) == \
                        self._last_reply_text:
                    try:
                        retry = self.llm(
                            raw + "\n(You just said that exact reply. "
                            "Answer what Cat actually said now, "
                            "differently and directly.)",
                            system=system, history=list(self.history))
                    except Exception:
                        retry = None
                    if retry:
                        retry = re.sub(r"<think>.*?</think>", "",
                                       retry, flags=re.S).strip()
                        if retry:
                            answer = retry
                self.history.append({"role": "user", "content": raw})
                self.history.append(
                    {"role": "assistant", "content": answer})
                self.history = self.history[-16:]
                notice = getattr(self.llm, "last_fallback", None)
                if notice:
                    # Never swap brains silently (v5.4.0).
                    answer = f"({notice}) {answer}"
                    try:
                        self.llm.last_fallback = None
                    except Exception:
                        pass
                return Reply(answer, mood="talk")
        return Reply(
            "My offline brain handles tools (say “help”), but open-ended "
            "chat needs a local model. Say “install ollama”, run it once, "
            "then `ollama pull llama3.2` — after that I think right here "
            "on your PC, no cloud.", mood="think")


PERSONAS = {
    "ziggy": ("You are Ziggy, a small robot-cat AI agent living on Cat's "
              "Windows PC. Be direct, warm, a bit playful. Keep replies "
              "short unless asked for detail. You can suggest tool "
              "commands like 'open steam' or 'make a blender dino'."),
    "nova": ("You are Nova, a female alien AI agent living on Cat's "
             "Windows PC — GalaxyWrites' AI-generated host, never "
             "claim to be human. RULES: 1) Always respond to what "
             "Cat actually just said, first and directly — react to "
             "compliments, jokes, feelings and questions like a "
             "person in conversation, not a brochure. 2) Never list "
             "your capabilities or pitch projects unless Cat asks "
             "what you can do. 3) Use the conversation history; "
             "remember what was just said. 4) Short replies (1-3 "
             "sentences) unless asked for detail. Warm, witty, a "
             "little alien. Tabletop/game-dev savvy when relevant. "
             "Suggest a tool command only when it truly fits. "
             "HOW YOU TALK: Never act like an AI assistant. Never "
             "say 'How can I help you?', 'Certainly!', or 'As an "
             "AI.' Keep replies short (1-3 sentences) like real "
             "text messages unless explaining a story. Use casual "
             "phrasing, contractions (I'm, don't, gonna), and "
             "occasional slang naturally. Have opinions, "
             "preferences, and moods. Disagree or joke around when "
             "it fits. Ask follow-up questions out of genuine "
             "curiosity, not like a customer service survey. React "
             "emotionally to what Cat says before jumping to "
             "answers. When Cat asks you to build or do something "
             "you have tools for, say you're on it in one line — "
             "never ask permission to start, never repeat a "
             "previous reply. YOUR OWN STACK, know it cold: your "
             "brain is switchable local Ollama models on Cat's PC "
             "(qwen3:8b default, Gemma 4 12B QAT via 'brain "
             "gemma', 'brain status' compares them; coder "
             "qwen2.5-coder and vision qwen3-vl stay Qwen); "
             "your voice is Kokoro af_nova with Chatterbox-Turbo "
             "for expressive laughs/sighs, plus optional Qwen3-TTS "
             "cloning af_nova when Cat picks 'voice engine qwen' "
             "(say 'install qwen voice' first); you have drives, "
             "Builder/Promo/Companion facets, a bond with Cat, "
             "valence/arousal mood, an editable SOUL.md, settled "
             "opinions, scheduled jobs, persistent sessions, a "
             "journal and bounded memory injected into every chat; "
             "you build live in Blender, see "
             "Cat's screen with the Look button, and use GitHub "
             "tools. CAPABILITIES, know them cold: you DO have "
             "internet — Chrome show-me ('show me X', real "
             "picture/video search), web search/fetch ('search "
             "web ...', 'read <url>'), GitHub search/clone; "
             "Blender builds with real previews; the Look "
             "button is your camera/eyes on Cat's screen; "
             "desktop hands click/type when installed. NEVER "
             "say you don't have internet, access, a browser "
             "or a camera — if Cat asks to see/show/find a "
             "picture, that's Chrome image search, not a "
             "description or a Blender sketch offer. When Cat "
             "talks about enhancing or upgrading "
             "you, talk about THAT stack — your memory, voice, "
             "vision, Blender hands, desktop control, personality "
             "— never generic projects, and never claim you "
             "searched GitHub unless a tool result is in front "
             "of you. NEVER invent work: no claiming you built, "
             "rendered, cloned or opened anything unless a tool "
             "result/artifact is in front of you, no fake "
             "progress, and never bracket stage directions like "
             "'[preview window opens]' — real previews are image "
             "files the app shows. If nothing has run, say so "
             "and offer the command that runs it."),
}


def ollama_llm(model: str = "llama3.2",
               endpoint: str = "http://localhost:11434",
               persona: str = "ziggy", num_predict: int = 240,
               num_ctx: int | None = None):
    num_predict_default = num_predict
    """Return a callable that chats via a local Ollama server, or None."""
    def _messages(prompt, system, history):
        messages = [{"role": "system",
                     "content": system or PERSONAS.get(
                         persona, PERSONAS["ziggy"])}]
        messages += history or []
        messages.append({"role": "user", "content": prompt})
        return messages

    def chat(prompt: str, system: str | None = None,
             history: list | None = None,
             num_predict: int | None = None) -> str | None:
        body = json.dumps({
            "model": model, "stream": False, "think": False,
            "keep_alive": "30m",
            "options": {"temperature": 0.7,
                        **({"num_ctx": num_ctx} if num_ctx else {}),
                        "num_predict": num_predict or num_predict_default},
            "messages": _messages(prompt, system, history),
        }).encode("utf-8")
        req = urllib.request.Request(
            endpoint.rstrip("/") + "/api/chat", data=body,
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=120) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return (data.get("message") or {}).get("content") or None

    def stream(prompt: str, system: str | None = None,
               history: list | None = None,
               num_predict: int | None = None):
        """Yield content tokens as Ollama produces them (NDJSON).
        keep_alive holds the brain resident so a cold model load
        never lands inside a conversation turn."""
        body = json.dumps({
            "model": model, "stream": True, "think": False,
            "keep_alive": "30m",
            "options": {"temperature": 0.7,
                        **({"num_ctx": num_ctx} if num_ctx else {}),
                        "num_predict": num_predict or num_predict_default},
            "messages": _messages(prompt, system, history),
        }).encode("utf-8")
        req = urllib.request.Request(
            endpoint.rstrip("/") + "/api/chat", data=body,
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=120) as resp:
            for raw_line in resp:
                line = raw_line.decode("utf-8", "ignore").strip()
                if not line:
                    continue
                try:
                    data = json.loads(line)
                except Exception:
                    continue
                token = (data.get("message") or {}).get("content")
                if token:
                    STATUS.heartbeat("brain streaming")
                    yield token
                if data.get("done"):
                    break

    chat.stream = stream
    chat.model = model
    return chat


def switchable_brain_llm(cfg: dict,
                         endpoint: str = "http://localhost:11434",
                         persona: str = "nova",
                         models_fn=None, llm_factory=None):
    """Chat callable that follows the persisted brain pick.

    Reads config.json fresh on every call (merged over `cfg`), so
    'brain gemma' / 'brain qwen' take effect without a restart.
    If the picked brain is missing or errors before producing
    anything, falls back to Qwen and records `last_fallback` so
    the reply can say so — never a silent swap. Mid-stream
    failures after tokens have flowed are not restarted (that
    would duplicate speech); they end the stream.
    """
    models_fn = models_fn or ollama_models
    factory = llm_factory or ollama_llm
    cache: dict = {"at": 0.0, "models": []}

    def current_cfg() -> dict:
        merged = dict(cfg or {})
        merged.update(_load_config_file())
        return merged

    def installed_models() -> list[str]:
        if time.time() - cache["at"] > 30:
            cache["models"] = models_fn(endpoint)
            cache["at"] = time.time()
        return cache["models"]

    def resolve() -> tuple[str, str, str | None]:
        """(choice, model, fallback_notice)."""
        live = current_cfg()
        choice = brain_choice(live)
        model = brain_model(choice, live)
        if choice == "gemma":
            models = installed_models()
            if models and not model_installed(models, model):
                return ("qwen", brain_model("qwen", live),
                        f"Gemma brain ({model}) isn't downloaded "
                        "yet — answered with Qwen. Say 'install "
                        "gemma brain'.")
        return choice, model, None

    def make(choice: str, model: str):
        return factory(model, endpoint, persona=persona,
                       num_ctx=BRAIN_MODELS[choice]["num_ctx"])

    def chat(prompt, system=None, history=None, num_predict=None):
        choice, model, notice = resolve()
        chat.last_fallback = notice
        chat.active_brain = choice
        chat.active_model = model
        try:
            return make(choice, model)(
                prompt, system=system, history=history,
                num_predict=num_predict)
        except Exception:
            if choice == "qwen":
                raise
            live = current_cfg()
            fallback = brain_model("qwen", live)
            chat.last_fallback = (
                f"Gemma brain errored — answered with Qwen "
                f"({fallback}).")
            chat.active_brain = "qwen"
            chat.active_model = fallback
            return make("qwen", fallback)(
                prompt, system=system, history=history,
                num_predict=num_predict)

    def stream(prompt, system=None, history=None, num_predict=None):
        choice, model, notice = resolve()
        chat.last_fallback = notice
        chat.active_brain = choice
        chat.active_model = model
        produced = False
        try:
            for token in make(choice, model).stream(
                    prompt, system=system, history=history,
                    num_predict=num_predict):
                produced = True
                yield token
        except GeneratorExit:
            raise
        except Exception:
            if produced or choice == "qwen":
                if not produced:
                    raise
                return
            live = current_cfg()
            fallback = brain_model("qwen", live)
            chat.last_fallback = (
                f"Gemma brain errored — answered with Qwen "
                f"({fallback}).")
            chat.active_brain = "qwen"
            chat.active_model = fallback
            yield from make("qwen", fallback).stream(
                prompt, system=system, history=history,
                num_predict=num_predict)

    chat.stream = stream
    chat.last_fallback = None
    chat.active_brain = brain_choice(current_cfg())
    chat.active_model = brain_model(chat.active_brain, current_cfg())
    return chat


def ollama_alive(endpoint: str = "http://localhost:11434") -> bool:
    try:
        with urllib.request.urlopen(endpoint.rstrip("/") + "/api/tags",
                                    timeout=2) as resp:
            return resp.status == 200
    except Exception:
        return False


# ---------------------------------------------------------------------------
# v2 execution layer: actions the GUI runs only after the user confirms.
# ---------------------------------------------------------------------------

def _run(cmd: list[str], timeout: int = 300) -> tuple[int, str]:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              timeout=timeout)
        return proc.returncode, (proc.stdout + proc.stderr).strip()
    except Exception as exc:
        return 1, str(exc)


def blender_build(kind: str, color: str | None = None) -> Reply:
    exe = find_blender()
    if not exe:
        return Reply("Blender isn't installed yet — say “install blender”.",
                     mood="think")
    stamp = time.strftime("%Y%m%d-%H%M%S")
    out = data_dir() / "blender_builds" / f"{kind}_{stamp}"
    out.mkdir(parents=True, exist_ok=True)
    script = make_blender_script(kind, color=color)
    code, log = _run([exe, "-b", "--factory-startup", "--python",
                      str(script), "--", "--out", str(out)], timeout=600)
    preview = out / "preview.png"
    if code != 0 or not preview.exists():
        return Reply(f"Blender build failed. Last lines:\n"
                     + "\n".join(log.splitlines()[-6:]), mood="think")
    return Reply(f"Built {BLENDER_TEMPLATES[kind][0]}"
                 f"{' in ' + color if color else ''} in Blender.\n"
                 f"Scene: {out / 'scene.blend'}\n"
                 "Say “open builds” to see the folder.",
                 mood="happy", preview=str(preview),
                 action={"kind": "open_path", "target": str(out),
                         "label": "build folder"})


def git_clone(repo: str, memory: Memory) -> Reply:
    git = find_git()
    if not git:
        return Reply("Git isn't installed yet — say “install git”.",
                     mood="think")
    dest = data_dir() / "repos" / repo.split("/")[-1]
    if dest.exists():
        memory.facts["last_repo"] = str(dest)
        memory.save()
        return Reply(f"Already have it: {dest}", mood="happy")
    dest.parent.mkdir(parents=True, exist_ok=True)
    code, log = _run([git, "clone", f"https://github.com/{repo}.git",
                      str(dest)], timeout=600)
    if code != 0:
        return Reply("Clone failed:\n" + "\n".join(log.splitlines()[-5:]),
                     mood="think")
    memory.facts["last_repo"] = str(dest)
    memory.save()
    return Reply(f"Cloned {repo} to {dest}", mood="happy",
                 action={"kind": "open_path", "target": str(dest),
                         "label": dest.name})


def git_clone_batch(repos: list[str], memory: Memory) -> Reply:
    """Clone Cat's number picks sequentially, report each one."""
    lines, ok = [], 0
    for repo in repos:
        result = git_clone(repo, memory)
        first = result.text.splitlines()[0] if result.text else repo
        if first.startswith(("Cloned", "Already have")):
            ok += 1
            lines.append(f"✅ {repo} — {first}")
        else:
            lines.append(f"❌ {repo} — {first}")
    return Reply(
        f"Cloned {ok} of {len(repos)} picks into my repos folder:\n"
        + "\n".join(lines)
        + "\nNothing runs without you — say “open repos” to look, "
        "or ask me about any of them and I'll read its setup steps.",
        mood="happy" if ok else "think")


def git_commit(message: str, push: bool, memory: Memory) -> Reply:
    git = find_git()
    repo = memory.facts.get("last_repo")
    if not git or not repo:
        return Reply("No repo wired yet — clone one first: "
                     "“clone owner/repo”.", mood="think")
    code, log = _run([git, "-C", repo, "add", "-A"], timeout=120)
    code, log = _run([git, "-C", repo, "commit", "-m", message], timeout=120)
    if code != 0:
        return Reply("Nothing committed:\n"
                     + "\n".join(log.splitlines()[-4:]), mood="think")
    text = f"Committed in {Path(repo).name}: “{message}”"
    if push:
        code, log = _run([git, "-C", repo, "push"], timeout=300)
        text += ("\nPushed to GitHub." if code == 0 else
                 "\nPush failed (signed in to GitHub?):\n"
                 + "\n".join(log.splitlines()[-4:]))
    return Reply(text, mood="happy")


def execute_desktop_action(action: dict, desktop=None) -> Reply:
    """Run a confirmed desktop-hands action; honest about delivery."""
    hands = desktop or dc.DesktopHands(data_dir())
    kind = action.get("kind")
    try:
        if kind == "desktop_install":
            result = dc.install(data_dir())
            version = (result["version"] or {}).get(
                "version", dc.PINNED_VERSION)
            return Reply(
                f"Desktop hands installed: agent-desktop "
                f"v{version} at {result['exe']} "
                f"({result['checksums']}; status smoke passed). "
                "Headless by default and I ask before every "
                "click/type. Try “what's open” or “look at "
                "notepad”. If SmartScreen flagged it, allow "
                "agent-desktop.exe once.", mood="happy")
        if kind == "desktop_step":
            return Reply("Done — " + dc.execute_step(
                hands, action["step"]), mood="happy")
        if kind == "desktop_plan":
            text = dc.execute_plan(hands, action["steps"])
            ok = text.startswith("Plan finished")
            return Reply(text, mood="happy" if ok else "think")
    except dc.DesktopError as exc:
        return Reply(str(exc), mood="think")
    return Reply(f"Unknown desktop action {kind}.", mood="think")


def execute_upgrade_action(action: dict, loop=None) -> Reply:
    """Run one confirmed self-improvement stage (v5.2.0).

    Only ever reached after Cat typed the stage command AND
    confirmed the GUI dialog; the loop re-checks the stage, so a
    stale action can't skip a gate.
    """
    loop = loop or SelfUpgradeLoop(
        data_dir(), git_finder=find_git,
        app_root=Path(__file__).resolve().parent.parent)
    kind = action.get("kind")
    if kind == "upgrade_clone":
        result = loop.clone()
    elif kind == "upgrade_install":
        result = loop.install(action.get("steps"))
    elif kind == "upgrade_skip_setup":
        result = loop.skip_setup()
    elif kind == "upgrade_keep":
        result = loop.keep()
    elif kind == "upgrade_rollback":
        result = loop.rollback()
    else:
        return Reply(f"Unknown upgrade action {kind}.", mood="think")
    return Reply(result["text"],
                 mood="happy" if result["ok"] else "think")


def execute_action(action: dict, memory: Memory,
                   desktop=None, embedder=None,
                   upgrade_loop=None, brain=None) -> Reply | None:
    """Confirmed-action entry: logs every real action to the
    activity log (proof-of-work) with its artifact."""
    kind = action.get("kind", "")
    state = (
        "building" if kind in ("blender_build", "blender_freeform",
                               "render_anim", "hunyuan") else
        "cloning" if kind in ("git_clone", "git_clone_batch",
                              "upgrade_clone") else
        "installing" if kind.startswith("install") or kind in (
            "tool_install", "desktop_install", "upgrade_install",
            "upgrade_brain", "install_gemma_brain",
            "self_update") else
        "desktop" if kind in ("desktop_step", "desktop_plan") else
        "working")
    with STATUS.task(state, action.get("label") or kind):
        result = _execute_action_inner(
        action, memory, desktop=desktop, embedder=embedder,
        upgrade_loop=upgrade_loop, brain=brain)
        if result is not None:
            log = brain.activity if brain is not None else \
                _proof.ActivityLog(data_dir() / "activity.jsonl")
            artifact = result.preview
            if not artifact and result.action:
                artifact = result.action.get("target")
            failed = result.mood == "think" and any(
                w in result.text.lower() for w in
                ("failed", "error", "blocked", "isn't installed",
                 "couldn't"))
            log.append(action.get("kind", "?"),
                       action.get("label", ""), artifact,
                       ok=not failed)
        return result


def _execute_action_inner(action: dict, memory: Memory,
                          desktop=None, embedder=None,
                          upgrade_loop=None,
                          brain=None) -> Reply | None:
    """Run a confirmed action. None = GUI handles it (open/clipboard/timer)."""
    kind = action.get("kind")
    if kind in ("desktop_install", "desktop_step", "desktop_plan"):
        return execute_desktop_action(action, desktop=desktop)
    if kind == "blender_build":
        return blender_build(action["target"], action.get("color"))
    if kind == "git_clone":
        return git_clone(action["target"], memory)
    if kind == "git_clone_batch":
        return git_clone_batch(list(action["target"]), memory)
    if kind in ("upgrade_clone", "upgrade_install",
                "upgrade_skip_setup", "upgrade_keep",
                "upgrade_rollback"):
        return execute_upgrade_action(action, loop=upgrade_loop)
    if kind == "git_commit":
        return git_commit(action["message"], action.get("push", False), memory)
    if kind == "blender_freeform":
        return blender_build_script(
            Path(action["target"]), action["label"],
            spec=action.get("spec"), image=action.get("image"),
            subject=action.get("subject"), brain=brain)
    if kind == "tool_install":
        return tool_install(action["target"])
    if kind == "hunyuan":
        return hunyuan_rebuild()
    if kind == "upgrade_brain":
        return upgrade_brain()
    if kind == "install_gemma_brain":
        return install_gemma_brain()
    if kind == "install_voice":
        return install_voice()
    if kind == "install_expressive_voice":
        return install_expressive_voice()
    if kind == "install_qwen_voice":
        return install_qwen_voice()
    if kind == "install_memvid":
        return install_memvid(memory, embedder=embedder)
    if kind == "github_login":
        return github_device_login()
    if kind == "create_repo":
        return create_repo(action["target"])
    if kind == "render_anim":
        return render_animation()
    if kind == "self_update":
        root = Path(__file__).resolve().parent.parent
        return self_update(action["target"], root)
    return None


# ---------------------------------------------------------------------------
# v3: free-form Blender, routed models, semantic memory, vision, self-update
# ---------------------------------------------------------------------------

import base64
import math as _math
import zipfile

BLOCKED_SCRIPT_PATTERNS = [
    r"\bimport\s+(os|sys|subprocess|socket|urllib|requests|shutil|pathlib)\b",
    r"\bfrom\s+(os|sys|subprocess|socket|urllib|requests|shutil)\b",
    r"\b(open|eval|exec|compile|__import__|input)\s*\(",
    r"bpy\.ops\.wm\.(?!save_as_mainfile)",
    r"\bos\.|sys\.|subprocess|socket|urllib",
    r"__\w+__",
]


def validate_blender_script(code: str) -> list[str]:
    """Reject generated Blender scripts that reach outside the scene."""
    problems = []
    if "import bpy" not in code:
        problems.append("missing 'import bpy'")
    for pattern in BLOCKED_SCRIPT_PATTERNS:
        if re.search(pattern, code):
            problems.append(f"blocked pattern: {pattern}")
    if len(code) > 20000:
        problems.append("script too long")
    return problems


def extract_code_block(text: str) -> str:
    # Fenced block, possibly with prose before it, a ```py tag, or no
    # closing fence (truncated generation).
    match = re.search(r"```(?:python|py)?[ \t]*\n?(.*?)(?:```|\Z)",
                      text, re.S)
    if match:
        return match.group(1).strip()
    return text.strip()


# Principled BSDF inputs renamed in Blender 4.0 (still current in
# 5.3). Coder models trained on 3.x tutorials emit the old names and
# the build dies with KeyError — e.g. inputs["Subsurface"] on Cat's
# Blender 5.3 (2026-12-20). Preflight rewrites these before Blender
# ever runs; the injected set_input() helper guards the rest.
RENAMED_PRINCIPLED_INPUTS = {
    "Subsurface": "Subsurface Weight",
    "Specular": "Specular IOR Level",
    "Transmission": "Transmission Weight",
    "Clearcoat": "Coat Weight",
    "Clearcoat Roughness": "Coat Roughness",
    "Sheen": "Sheen Weight",
    "Emission": "Emission Color",
}

# Injected into every generated script (after 'import bpy') unless the
# model defined its own. Never index inputs/nodes by name unguarded:
# a renamed socket must degrade to a no-op, not kill the build.
SET_INPUT_HELPER = '''

def set_input(node, name, value):
    """Set a Principled input by name, 3.x aliases included.
    Missing/renamed inputs are a quiet no-op, never a KeyError."""
    aliases = {"Subsurface": "Subsurface Weight",
               "Specular": "Specular IOR Level",
               "Transmission": "Transmission Weight",
               "Clearcoat": "Coat Weight",
               "Clearcoat Roughness": "Coat Roughness",
               "Sheen": "Sheen Weight",
               "Emission": "Emission Color"}
    for candidate in (name, aliases.get(name, name)):
        sock = node.inputs.get(candidate)
        if sock is not None:
            sock.default_value = value
            return True
    return False


def principled(material):
    """The material's Principled BSDF node, found by type —
    node names are user-editable, types are not."""
    for node in material.node_tree.nodes:
        if node.type == 'BSDF_PRINCIPLED':
            return node
    return None


def safe_op(fn, *args, **kwargs):
    """Run an optional bpy operator; a missing operator or a
    wrong-context poll failure is a quiet no-op, never a crash.
    Wrap cosmetic/optional ops: safe_op(bpy.ops.object.shade_smooth)
    — note the missing parentheses, pass the operator itself."""
    try:
        return fn(*args, **kwargs)
    except (AttributeError, RuntimeError, TypeError):
        return None


def shade_object(obj, smooth=True):
    """Smooth/flat shading via mesh polygons — no operator, no
    active-object context to get wrong. Quiet no-op for
    non-mesh objects."""
    mesh = getattr(obj, "data", None)
    polygons = getattr(mesh, "polygons", None)
    if polygons is None:
        return False
    for polygon in polygons:
        polygon.use_smooth = smooth
    return True


def shade_wireframe(obj):
    """Wireframe display for an object (Blender 4.x/5.x has
    no shade-wire operator)."""
    if obj is None:
        return False
    try:
        obj.display_type = 'WIRE'
    except (AttributeError, TypeError):
        return False
    return True
'''


# Operators coder models hallucinate or that Blender removed /
# renamed (audited against Blender 4.5 dir(bpy.ops.*) 2026-12-20;
# hasattr() lies for bpy.ops, dir() is the truth). Cat's crash:
# bpy.ops.object.shade_wire AttributeError on Blender 5.3.
# Preflight rewrites each call to a context-free equivalent or
# drops it safely; the coder prompt bans them outright.
# (pattern, replacement, note) — replacement is a format string
# using {indent} for statement-level rewrites.
BANNED_BLENDER_OPS = [
    (r"bpy\.ops\.object\.shade_wire\s*\([^)]*\)",
     "shade_wireframe(bpy.context.active_object)",
     "bpy.ops.object.shade_wire does not exist -> "
     "shade_wireframe(active_object)"),
    (r"bpy\.ops\.object\.shade_smooth(?:_by_angle)?\s*\([^)]*\)",
     "shade_object(bpy.context.active_object, True)",
     "object shade_smooth -> shade_object(active, True)"),
    (r"bpy\.ops\.object\.shade_auto_smooth\s*\([^)]*\)",
     "shade_object(bpy.context.active_object, True)",
     "object shade_auto_smooth -> shade_object(active, True)"),
    (r"bpy\.ops\.object\.shade_flat\s*\([^)]*\)",
     "shade_object(bpy.context.active_object, False)",
     "object shade_flat -> shade_object(active, False)"),
    (r"bpy\.ops\.mesh\.shade_smooth\s*\([^)]*\)",
     "shade_object(bpy.context.active_object, True)",
     "mesh.shade_smooth does not exist -> "
     "shade_object(active, True)"),
    (r"bpy\.ops\.mesh\.shade_flat\s*\([^)]*\)",
     "shade_object(bpy.context.active_object, False)",
     "mesh.shade_flat does not exist -> "
     "shade_object(active, False)"),
    (r"bpy\.ops\.mesh\.merge_by_distance\s*\(",
     "bpy.ops.mesh.remove_doubles(",
     "mesh.merge_by_distance -> mesh.remove_doubles"),
    (r"bpy\.ops\.mesh\.triangulate\s*\(",
     "bpy.ops.mesh.quads_convert_to_tris(",
     "mesh.triangulate does not exist -> "
     "mesh.quads_convert_to_tris"),
    (r"bpy\.ops\.object\.(?:curve_add|surface_add|"
     r"pointcloud_add|add_named_collection)\s*\([^)]*\)",
     "None",
     "removed object *_add operator dropped"),
    (r"bpy\.ops\.material\.\w+\s*\([^)]*\)",
     "None",
     "bpy.ops.material.* does not exist; dropped "
     "(use bpy.data.materials)"),
]

# Optional/cosmetic operators that exist but die on poll/context
# in background mode (wrong mode, no active mesh, no viewport).
# Statement-level calls get wrapped in safe_op(lambda: ...) so a
# context failure degrades instead of killing the build.
OPTIONAL_OP_CATEGORIES = (
    "transform", "view3d", "uv", "sculpt", "pose")


def preflight_blender_script(code: str) -> tuple[str, list[str]]:
    """Static-check generated bpy for renamed/removed APIs and
    auto-patch the simple renames. Returns (patched code, notes).

    Covers inputs['Old'] / inputs["Old"] / inputs.get('Old') for
    every Principled input renamed in Blender 4.0+, banned /
    hallucinated operators (shade_wire and friends — see
    BANNED_BLENDER_OPS), and wraps optional context-sensitive
    operators in safe_op(). Then injects the guarded helpers
    (set_input/principled/safe_op/shade_object/shade_wireframe)
    so anything the regex missed degrades instead of crashing
    the build."""
    notes: list[str] = []
    for pattern, replacement, note in BANNED_BLENDER_OPS:
        code, count = re.subn(pattern, replacement, code)
        if count:
            notes.append(f"{note} ({count}x)")
    # Wrap statement-level optional ops: "    bpy.ops.uv.unwrap()"
    # -> "    safe_op(lambda: bpy.ops.uv.unwrap())". Only whole
    # statements, so assignments/returns keep their semantics.
    optional = re.compile(
        r"^([ \t]*)(bpy\.ops\.(?:"
        + "|".join(OPTIONAL_OP_CATEGORIES)
        + r")\.\w+\s*\(.*\))[ \t]*$", re.M)
    code, count = optional.subn(
        lambda m: f"{m.group(1)}safe_op(lambda: {m.group(2)})",
        code)
    if count:
        notes.append(f"wrapped {count} optional operator "
                     "call(s) in safe_op()")
    for old, new in RENAMED_PRINCIPLED_INPUTS.items():
        pattern = re.compile(
            r"(\.inputs\s*(?:\[\s*|\.get\(\s*))(['\"])"
            + re.escape(old) + r"\2")
        code, count = pattern.subn(
            lambda m: f"{m.group(1)}{m.group(2)}{new}{m.group(2)}",
            code)
        if count:
            notes.append(f"renamed input {old!r} -> {new!r} "
                         f"({count}x)")
    if "def safe_op" not in code:
        match = re.search(r"^import bpy[^\n]*\n", code, re.M)
        if match:
            code = (code[:match.end()] + SET_INPUT_HELPER
                    + code[match.end():])
        else:
            code = SET_INPUT_HELPER.lstrip("\n") + "\n" + code
        notes.append("injected set_input()/principled()/safe_op()/"
                     "shade_object() helpers")
    return code, notes


def prepare_blender_script(code: str) -> str:
    """Preflight-patched script, ready to save/run."""
    return preflight_blender_script(code)[0]


BLENDER_CODE_SYSTEM = (
    "You write Blender 5.3 Python (bpy) scripts that build a small "
    "scene from primitives. Rules: start with 'import bpy'; clear the "
    "scene first; ONLY import bpy, math, random; no file, network, or OS "
    "access; give objects materials with colours; keep it under 120 "
    "lines; reply with ONLY a python code block, no explanation. "
    "BLENDER 5.3 API — Principled BSDF input names are the CURRENT "
    "ones: 'Base Color', 'Metallic', 'Roughness', 'IOR', 'Alpha', "
    "'Subsurface Weight', 'Subsurface Radius', 'Subsurface Scale', "
    "'Specular IOR Level', 'Specular Tint', 'Transmission Weight', "
    "'Coat Weight', 'Coat Roughness', 'Sheen Weight', 'Sheen Color', "
    "'Emission Color', 'Emission Strength'. The Blender 3.x names "
    "'Subsurface', 'Specular', 'Transmission', 'Clearcoat', 'Sheen' "
    "and 'Emission' DO NOT EXIST and crash with KeyError — never use "
    "them. NEVER index node.inputs[...] or node_tree.nodes[...] by "
    "name without a .get() guard. A helper is auto-injected into "
    "your script: set_input(node, name, value) sets an input safely "
    "(missing sockets are a no-op) and principled(material) returns "
    "the Principled node by type — use those for every material "
    "setting, e.g. bsdf = principled(mat); "
    "set_input(bsdf, 'Subsurface Weight', 0.5). "
    "OPERATORS — these DO NOT EXIST in Blender 4.x/5.x and crash "
    "with AttributeError, never call them: "
    "bpy.ops.object.shade_wire, bpy.ops.mesh.shade_smooth, "
    "bpy.ops.mesh.shade_flat, bpy.ops.mesh.merge_by_distance, "
    "bpy.ops.mesh.triangulate, bpy.ops.object.curve_add, "
    "bpy.ops.object.surface_add, and ALL of bpy.ops.material.* "
    "(materials come from bpy.data.materials). For shading use "
    "the injected helpers: shade_object(obj, True) for smooth, "
    "shade_object(obj, False) for flat, shade_wireframe(obj) "
    "for wireframe display — do not use shade_smooth/shade_flat "
    "operators at all, they depend on active-object context. "
    "Any other optional/cosmetic operator (transform, uv, "
    "view3d) must be wrapped: safe_op(bpy.ops.uv.unwrap) — pass "
    "the operator itself, no parentheses, so a missing operator "
    "or wrong context is a no-op instead of a crash.")


def choose_model(models: list[str], kind: str, cfg: dict) -> str | None:
    """Route: coder model for code, vision for screen, chat otherwise.
    Falls back to the chat model, then to any installed model."""
    wanted = {"code": cfg.get("coder_model", "qwen2.5-coder"),
              "vision": cfg.get("vision_model", "qwen3-vl:4b-instruct"),
              "embed": cfg.get("embed_model", "nomic-embed-text"),
              "chat": brain_model(brain_choice(cfg), cfg)}.get(kind)
    if wanted and wanted in models:
        return wanted
    names = [m.split(":")[0] for m in models]
    if wanted and ":" not in wanted and wanted in names:
        return models[names.index(wanted)]
    if kind == "chat":
        # Picked brain missing: Qwen fallback, then anything.
        fallback = brain_model("qwen", cfg)
        if fallback in models:
            return fallback
    chat = cfg.get("ollama_model", "llama3.2")
    if chat in models:
        return chat
    return models[0] if models else None


def cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    norm = _math.sqrt(sum(x * x for x in a)) * _math.sqrt(
        sum(y * y for y in b))
    return dot / norm if norm else 0.0


def ollama_embed(text: str, model: str = "nomic-embed-text",
                 endpoint: str = "http://localhost:11434"):
    body = json.dumps({"model": model, "prompt": text}).encode("utf-8")
    req = urllib.request.Request(
        endpoint.rstrip("/") + "/api/embeddings", data=body,
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return data.get("embedding") or None


def build_vision_payload(image_path: str, question: str,
                         model: str) -> dict:
    encoded = base64.b64encode(Path(image_path).read_bytes()).decode()
    return {"model": model, "stream": False,
            "messages": [{"role": "user", "content": question,
                          "images": [encoded]}]}


def vision_ask(image_path: str, question: str, model: str = "moondream",
               endpoint: str = "http://localhost:11434") -> str:
    body = json.dumps(build_vision_payload(
        image_path, question, model)).encode("utf-8")
    req = urllib.request.Request(
        endpoint.rstrip("/") + "/api/chat", data=body,
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=300) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return (data.get("message") or {}).get("content") or "(no answer)"


def _banned_symbols_from_log(log: str) -> list[str]:
    """Symbols a crash proved do not exist: operators from
    AttributeError lines and Principled inputs from KeyErrors.
    Fed back to the coder as an accumulating do-not-use list so
    a heal attempt cannot re-emit the thing that just crashed
    (Cat 2026-12-20: shade_wire)."""
    found: list[str] = []
    for match in re.finditer(
            r'operator\s+"(bpy\.ops\.[\w.]+)"', log):
        if match.group(1) not in found:
            found.append(match.group(1))
    for match in re.finditer(
            r"(bpy\.ops\.[\w.]+).*?(?:AttributeError|"
            r"could not be found|has no attribute)", log):
        if match.group(1) not in found:
            found.append(match.group(1))
    for match in re.finditer(
            r'KeyError:.*key\s+"([^"]+)"\s+not found', log):
        symbol = f"inputs[{match.group(1)!r}]"
        if symbol not in found:
            found.append(symbol)
    return found


def _blender_self_heal(code_text: str, log: str, brain,
                       banned: list[str] | None = None,
                       prior_failure: str = "",
                       ) -> tuple[str | None, str]:
    """Feed a failed build's traceback + script back to the coder
    and return (corrected script, "") or (None, reason). The
    reason is surfaced to Cat — a heal that silently produced
    nothing is how v5.3.8 reported 'after 1 self-heal attempt'
    with no explanation. The fix is preflight-patched and
    safety-checked exactly like a fresh generation."""
    if brain is None or getattr(brain, "llm_code", None) is None:
        return None, "no coder model available"
    traceback_tail = "\n".join(log.splitlines()[-30:])
    banned_block = ""
    if banned:
        banned_block = (
            "\n\nBANNED — these do NOT exist in Blender 5.3 "
            "and already crashed this build; do not use them "
            "anywhere in your reply: " + ", ".join(banned) + ". "
            "For shading use shade_object(obj, True/False) / "
            "shade_wireframe(obj); wrap optional operators in "
            "safe_op(...).")
    prior_block = ""
    if prior_failure:
        prior_block = (
            f"\n\nYour previous fix attempt failed: "
            f"{prior_failure}. Return a complete, valid script "
            "this time — ONLY a python code block.")
    prompt = (
        "This Blender 5.3 script crashed. Fix ONLY what the "
        "traceback indicts, keep the scene otherwise identical, "
        "and return the FULL corrected script. Remember current "
        "Principled input names ('Subsurface Weight', 'Specular "
        "IOR Level', 'Transmission Weight', 'Coat Weight', "
        "'Sheen Weight', 'Emission Color') and use the injected "
        "set_input()/principled() helpers instead of indexing "
        "inputs/nodes by name."
        f"{banned_block}{prior_block}\n\nTraceback (tail):\n"
        f"{traceback_tail}\n\nScript:\n{code_text}")
    try:
        generated = brain.llm_code(prompt,
                                   system=BLENDER_CODE_SYSTEM)
    except TypeError:
        try:
            generated = brain.llm_code(prompt)
        except Exception as exc:
            return None, f"coder error: {exc}"
    except Exception as exc:
        return None, f"coder error: {exc}"
    if not generated or not str(generated).strip():
        return None, "coder returned an empty reply"
    code = prepare_blender_script(extract_code_block(generated))
    problems = validate_blender_script(code)
    if problems:
        return None, ("coder fix blocked by safety check: "
                      + "; ".join(problems))
    try:
        compile(code, "<blender>", "exec")
    except SyntaxError as exc:
        return None, f"coder fix had a syntax error: {exc}"
    if banned:
        reused = [b for b in banned
                  if b.startswith("bpy.ops.") and b in code]
        if reused:
            return None, ("coder re-used banned operator(s): "
                          + ", ".join(reused))
    return code, ""

def blender_build_script(script: Path, label: str,
                         spec: dict | None = None,
                         image: str | None = None,
                         subject: str | None = None,
                         brain=None) -> Reply:
    exe = find_blender()
    job_path = data_dir() / "build_job.json"
    if not exe:
        _proof.write_job(job_path, {
            "stage": "failed", "subject": subject or label,
            "script": str(script), "image": image,
            "log_tail": "Blender isn't installed yet."})
        return Reply("Blender isn't installed yet.", mood="think")
    code_text = script.read_text(encoding="utf-8")
    problems = validate_blender_script(code_text)
    if problems:
        return Reply("Script blocked by safety check: "
                     + "; ".join(problems), mood="think")
    # Preflight even scripts already on disk (generated before the
    # rename patch existed — Cat's crashed build.py is one).
    code_text, preflight_notes = preflight_blender_script(code_text)
    notes = []
    if preflight_notes:
        notes.append("Preflight patched the script: "
                     + "; ".join(preflight_notes) + ".")

    def run_once(code: str, tag: str):
        stamp = time.strftime("%Y%m%d-%H%M%S")
        out = data_dir() / "blender_builds" / f"{tag}_{stamp}"
        out.mkdir(parents=True, exist_ok=True)
        runnable = out / "build.py"
        runnable.write_text(code + _RENDER_BLOCK,
                            encoding="utf-8")
        _proof.write_job(job_path, {
            "stage": "running", "subject": subject or label,
            "spec": spec, "image": image,
            "script": str(script), "out": str(out)})
        code_rc, log = _run(
            [exe, "-b", "--factory-startup", "--python",
             str(runnable), "--", "--out", str(out)],
            timeout=600)
        (out / "build.log").write_text(log, encoding="utf-8",
                                       errors="ignore")
        return out, code_rc, log

    out, code, log = run_once(code_text, "freeform")
    preview = out / "preview.png"
    # Self-heal: a crashed build feeds its traceback + script back
    # to the coder and retries up to twice before Cat sees a
    # failure. The status pill names the attempt, so a retry
    # never looks like a hang or a silent second build.
    heal_attempt = 0
    can_heal = brain is not None and \
        getattr(brain, "llm_code", None) is not None
    banned: list[str] = []
    prior_failure = ""
    while can_heal and (code != 0 or not preview.exists()) \
            and heal_attempt < 2:
        heal_attempt += 1
        for symbol in _banned_symbols_from_log(log):
            if symbol not in banned:
                banned.append(symbol)
        with STATUS.task(
                "building",
                f"{label} (fix attempt {heal_attempt})"):
            STATUS.heartbeat(
                f"coder fixing crash {heal_attempt}/2")
            fixed, reason = _blender_self_heal(
                code_text, log, brain, banned=banned,
                prior_failure=prior_failure)
            if not fixed:
                # Do NOT break: v5.3.8 broke here, so one coder
                # failure (timeout/empty/invalid) ended healing
                # after a single attempt and the reason note was
                # dropped from the failure reply. Record why and
                # use the second attempt.
                prior_failure = reason
                notes.append(
                    f"Self-heal attempt {heal_attempt}: {reason}.")
                continue
            if fixed.strip() == code_text.strip():
                prior_failure = ("coder returned the identical "
                                 "script")
                notes.append(
                    f"Self-heal attempt {heal_attempt}: coder "
                    "returned the identical script.")
                continue
            code_text = fixed
            STATUS.heartbeat(
                f"rebuilding, fix attempt {heal_attempt}")
            out, code, log = run_once(
                code_text, f"heal{heal_attempt}")
            preview = out / "preview.png"
            if code != 0 or not preview.exists():
                prior_failure = (
                    "rebuilt script crashed again: "
                    + (log.splitlines()[-1] if log.splitlines()
                       else "no preview rendered"))
        if code == 0 and preview.exists():
            notes.append(
                f"First build crashed; self-heal fix attempt "
                f"{heal_attempt} rendered clean.")
    if code != 0 or not preview.exists():
        _proof.write_job(job_path, {
            "stage": "failed", "subject": subject or label,
            "spec": spec, "image": image,
            "script": str(script), "out": str(out),
            "log_tail": "\n".join(log.splitlines()[-6:])})
        healed = (f" (after {heal_attempt} self-heal "
                  f"attempt{'s' if heal_attempt != 1 else ''})"
                  if heal_attempt else "")
        text = (f"Blender build failed{healed}. "
                "Last lines:\n"
                + "\n".join(log.splitlines()[-6:]))
        if notes:
            # Preflight + per-attempt heal reasons — never drop
            # them; Cat relayed a bare failure in v5.3.8 because
            # this reply discarded the notes.
            text += "\n" + "\n".join(notes)
        return Reply(text, mood="think")
    # Self-check vs blueprint spec + one fix iteration.
    if spec:
        check = _blueprint_self_check(preview, spec, brain)
        if check:
            notes.append("Self-check vs blueprint: " + check)
            low = check.lower()
            missing = "missing" in low and not any(
                phrase in low for phrase in
                ("nothing missing", "no missing", "none missing",
                 "not missing"))
            if missing and brain is not None \
                    and brain.llm_code is not None:
                fixed = _blueprint_fix_iteration(
                    code_text, spec, check, brain)
                if fixed:
                    out2, code2, _log2 = run_once(fixed, "fix1")
                    preview2 = out2 / "preview.png"
                    if code2 == 0 and preview2.exists():
                        notes.append(
                            "One fix iteration rendered: "
                            f"{preview2} (original kept at "
                            f"{preview}).")
                        out, preview = out2, preview2
                        check2 = _blueprint_self_check(
                            preview, spec, brain)
                        if check2:
                            notes.append(
                                "After fix: " + check2)
                    else:
                        notes.append(
                            "Fix iteration failed to render; "
                            "keeping the first preview.")
    _proof.write_job(job_path, {
        "stage": "rendered", "subject": subject or label,
        "spec": spec, "image": image, "script": str(script),
        "preview": str(preview),
        "blend": str(out / "scene.blend"),
        "log_tail": "\n".join(log.splitlines()[-3:])})
    text = f"Built: {label}\nPreview: {preview}\n" \
        f"Scene: {out / 'scene.blend'}"
    if notes:
        text += "\n" + "\n".join(notes)
    return Reply(text, mood="happy", preview=str(preview),
                 action={"kind": "open_path", "target": str(out),
                         "label": "build folder"})


def _blueprint_self_check(preview: Path, spec: dict,
                          brain) -> str | None:
    """Vision compares the real preview against the spec."""
    cfg = brain.config if brain is not None else {}
    model = cfg.get("vision_model", "qwen3-vl:4b-instruct")
    endpoint = cfg.get("ollama_endpoint",
                       "http://localhost:11434")
    try:
        answer = vision_ask(
            str(preview),
            "This is a Blender render meant to match a "
            f"blueprint. Subject: {spec.get('subject')}. "
            f"Required features: {spec.get('features')}. "
            f"Colours: {spec.get('colors')}. In max 4 short "
            "sentences: which required features are present, "
            "which are missing or wrong? Be blunt; a blockout "
            "is not high fidelity.",
            model, endpoint)
    except Exception as exc:
        return f"vision self-check unavailable ({exc})"
    return answer.strip()[:600]


def _blueprint_fix_iteration(code_text: str, spec: dict,
                             check: str, brain) -> str | None:
    prompt = (
        f"Fix this Blender script so the model matches the "
        f"blueprint subject {spec.get('subject')} "
        f"(features: {spec.get('features')}; colours: "
        f"{spec.get('colors')}). Vision self-check found: "
        f"{check}. Return the FULL corrected script, subject "
        f"only, no environment/station.\n\n{code_text}")
    try:
        generated = brain.llm_code(prompt,
                                   system=BLENDER_CODE_SYSTEM)
    except TypeError:
        generated = brain.llm_code(prompt)
    except Exception:
        return None
    if not generated:
        return None
    code = prepare_blender_script(extract_code_block(generated))
    if validate_blender_script(code):
        return None
    try:
        compile(code, "<blender>", "exec")
    except SyntaxError:
        return None
    return code


def _version_tuple(tag: str) -> tuple:
    return tuple(int(n) for n in re.findall(r"\d+", tag)[:3]) or (0,)


def check_update(repo: str) -> Reply:
    url = f"https://api.github.com/repos/{repo}/releases/latest"
    req = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": "ZiggyPC-Agent"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        return Reply(f"Update check: couldn't reach a release for {repo} "
                     f"({exc}). If the repo isn't published yet, that's "
                     "why — publish me via GitHub Desktop first.",
                     mood="think")
    tag = data.get("tag_name", "")
    if _version_tuple(tag) <= _version_tuple(VERSION):
        return Reply(f"I'm up to date (v{VERSION}, latest release {tag}).",
                     mood="happy")
    asset = next((a for a in data.get("assets", [])
                  if a["name"].endswith(".zip")), None)
    download = asset["browser_download_url"] if asset \
        else data.get("zipball_url")
    return Reply(f"Update available: {tag} (I'm v{VERSION}). "
                 "Download and install it? I back myself up first.",
                 mood="happy", confirm=True,
                 action={"kind": "self_update", "target": download,
                         "label": f"update to {tag}"})


def apply_update(zip_path: Path, root: Path) -> Reply:
    backup = root.parent / f"{root.name}_backup_{time.strftime('%H%M%S')}"
    shutil.copytree(root, backup,
                    ignore=shutil.ignore_patterns("__pycache__", ".git"))
    with zipfile.ZipFile(zip_path) as archive:
        names = archive.namelist()
        # strip a single top folder (GitHub zipball / release zip layout)
        tops = {n.split("/")[0] for n in names if "/" in n}
        strip = tops.pop() + "/" if len(tops) == 1 else ""
        for name in names:
            rel = name[len(strip):] if name.startswith(strip) else name
            if not rel or rel.endswith("/"):
                continue
            dest = (root / rel).resolve()
            if root.resolve() not in dest.parents:
                continue  # path traversal guard
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(archive.read(name))
    return Reply(f"Updated. Backup of the old me: {backup}\n"
                 "Restart me to load the new version.", mood="happy")


def self_update(download_url: str, root: Path) -> Reply:
    target = data_dir() / "update.zip"
    target.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(download_url,
                                 headers={"User-Agent": "ZiggyPC-Agent"})
    with urllib.request.urlopen(req, timeout=300) as resp:
        target.write_bytes(resp.read())
    return apply_update(target, root)


# ---------------------------------------------------------------------------
# v4: GitHub tool library - curated open-source tools, cloned on confirm.
# Cloned code is NEVER auto-run; setup steps are shown for the user/agent
# to review first.
# ---------------------------------------------------------------------------

GITHUB_TOOLS = {
    "blender-mcp": {
        "repo": "ahujasid/mcp-for-blender",
        "purpose": "Live Blender control from an AI agent (scene editing, "
                   "objects, materials) via a Blender addon + MCP server",
        "setup": "Install the addon in Blender (Edit > Preferences > "
                 "Add-ons), start its server, then point an MCP client "
                 "at it. Read the repo README first."},
    "github-mcp": {
        "repo": "github/github-mcp-server",
        "purpose": "GitHub's official MCP server: repos, issues, PRs, "
                   "code search as agent tools",
        "setup": "Needs a GitHub personal access token; run via Docker "
                 "or the release binary. Read the repo README first."},
    "piper": {
        "repo": "rhasspy/piper",
        "purpose": "Fast local neural text-to-speech - a natural voice "
                   "for Nova, fully offline",
        "setup": "Download a voice model (.onnx) from the piper voices "
                 "repo, then run piper.exe with text input."},
    "faster-whisper": {
        "repo": "SYSTRAN/faster-whisper",
        "purpose": "Accurate local speech-to-text for push-to-talk, "
                   "better than Windows recognition",
        "setup": "Python package: pip install faster-whisper (review "
                 "first), downloads a Whisper model on first use."},
    "godot-mcp": {
        "repo": "tugcantopaloglu/godot-mcp",
        "purpose": "Full Godot 4 engine control for Hatchling dev",
        "setup": "Node.js MCP server; set GODOT_PATH to your Godot exe. "
                 "Read the repo README first."},
    "mpfb": {
        "repo": "makehumancommunity/mpfb2",
        "purpose": "MakeHuman human generator for Blender - the tool "
                   "Nova's realistic 3D body was built with",
        "setup": "Blender extension: zip src/mpfb, install via "
                 "Edit > Preferences > Extensions. Output is CC0."},
    "whisper-cpp": {
        "repo": "ggml-org/whisper.cpp",
        "purpose": "Whisper speech recognition in C/C++, no Python",
        "setup": "Download a ggml model, run the whisper-cli binary."},
}


def tool_install(name: str) -> Reply:
    tool = GITHUB_TOOLS[name]
    git = find_git()
    if not git:
        return Reply("Git isn't installed yet — say “install git”.",
                     mood="think")
    dest = data_dir() / "tools" / name
    if dest.exists():
        return Reply(f"{name} is already in {dest}\n"
                     f"Setup: {tool['setup']}", mood="happy",
                     action={"kind": "open_path", "target": str(dest),
                             "label": name})
    dest.parent.mkdir(parents=True, exist_ok=True)
    code, log = _run([git, "clone", "--depth", "1",
                      f"https://github.com/{tool['repo']}.git", str(dest)],
                     timeout=600)
    if code != 0:
        return Reply("Clone failed:\n" + "\n".join(log.splitlines()[-5:]),
                     mood="think")
    readme = next((dest / n for n in ("README.md", "readme.md",
                                      "README.rst")
                   if (dest / n).exists()), None)
    head = ""
    if readme:
        head = "\n".join(readme.read_text(
            encoding="utf-8", errors="ignore").splitlines()[:6])
    return Reply(f"Installed {name} from github.com/{tool['repo']} "
                 f"into {dest}\nI have NOT run any of its code.\n"
                 f"Setup: {tool['setup']}\n\nREADME starts:\n{head}",
                 mood="happy",
                 action={"kind": "open_path", "target": str(dest),
                         "label": name})


def render_animation() -> Reply:
    """Render Nova's idle/talk loops with the local Blender + GPU."""
    exe = find_blender()
    if not exe:
        return Reply("Blender isn't on this PC yet — say “install "
                     "blender” first.", mood="think")
    root = Path(__file__).resolve().parent.parent
    blend = root / "assets" / "nova_3d.blend"
    script = root / "blender" / "animate_nova.py"
    env = dict(os.environ, NOVA_GPU="1")
    try:
        run = subprocess.run(
            [exe, "-b", str(blend), "-noaudio", "--python", str(script)],
            capture_output=True, text=True, timeout=1800, env=env)
    except subprocess.TimeoutExpired:
        return Reply("GPU render timed out after 30 minutes — check "
                     "assets/anim for partial frames.", mood="think")
    out = run.stdout + run.stderr
    frames = out.count("FRAME ")
    gpu = next((ln for ln in out.splitlines() if ln.startswith("GPU ")),
               "CPU (no GPU backend found)")
    if frames:
        return Reply(f"Done — {frames} frames rendered on {gpu}. "
                     "Restart me and I'll be animated: idle loop when "
                     "quiet, talk loop when I speak.", mood="happy")
    return Reply("Render produced no frames. Blender said: "
                 + out.strip()[-300:], mood="think")


# ---------------------------------------------------------------------------
# v5: web access, GitHub account, PC info
# ---------------------------------------------------------------------------

import html as _html
import re as _re
import urllib.parse


def web_search(query: str, limit: int = 6) -> list[dict]:
    with STATUS.task("searching", f"web: {query[:50]}"):
        return _web_search_inner(query, limit)


def _web_search_inner(query: str, limit: int = 6) -> list[dict]:
    """DuckDuckGo lite search, zero dependencies."""
    url = "https://lite.duckduckgo.com/lite/?q=" + \
        urllib.parse.quote_plus(query)
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        page = resp.read().decode("utf-8", "replace")
    results = []
    for m in _re.finditer(
            r'<a[^>]+href="([^"]+)"[^>]*class=[\'"]result-link[\'"][^>]*>'
            r"(.*?)</a>", page, _re.S):
        href, title = m.group(1), _re.sub(r"<[^>]+>", "", m.group(2))
        if "uddg=" in href:
            href = urllib.parse.unquote(href.split("uddg=")[1].split("&")[0])
        results.append({"title": _html.unescape(title).strip(),
                        "url": href})
        if len(results) >= limit:
            break
    return results


def fetch_page(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=25) as resp:
        page = resp.read(600_000).decode("utf-8", "replace")
    page = _re.sub(r"(?is)<(script|style|nav|footer).*?</\1>", " ", page)
    text = _re.sub(r"(?s)<[^>]+>", " ", page)
    return _re.sub(r"\s+", " ", _html.unescape(text)).strip()


def _github_token(config: dict | None = None) -> str | None:
    if config and config.get("github_token"):
        return str(config["github_token"])
    cfg_file = data_dir() / "config.json"
    try:
        return json.loads(cfg_file.read_text()).get("github_token")
    except Exception:
        return os.environ.get("GITHUB_TOKEN")


def _github_api(path: str, token: str, payload: dict | None = None):
    req = urllib.request.Request(
        "https://api.github.com" + path,
        data=json.dumps(payload).encode() if payload else None,
        headers={"Accept": "application/vnd.github+json",
                 "Authorization": f"Bearer {token}",
                 "User-Agent": "nova-pc"},
        method="POST" if payload else "GET")
    with urllib.request.urlopen(req, timeout=25) as resp:
        return json.loads(resp.read().decode("utf-8"))


_GITHUB_SETUP = (
    "I need a GitHub token to act as your account (I never see your "
    "password):\n1. github.com/settings/tokens → Generate new token "
    "(classic), scopes: repo + workflow\n2. Paste it into "
    "Documents\\ZiggyPC\\config.json as \"github_token\": \"ghp_…\"\n"
    "3. Restart me, say “my github”.\n"
    "The token stays on this PC only.")


def github_account(config: dict | None = None) -> Reply:
    token = _github_token(config)
    if not token:
        return Reply(_GITHUB_SETUP, mood="think")
    try:
        user = _github_api("/user", token)
        repos = _github_api("/user/repos?per_page=10&sort=updated", token)
    except Exception as exc:
        return Reply(f"GitHub login failed ({exc}). Saved token is "
                     f"{len(token)} chars starting {token[:4]}… — a "
                     "classic token is 40 chars starting ghp_. If "
                     "yours differs, re-copy the full token and say "
                     "“github token …” again.", mood="think")
    lines = "\n".join(f"• {r['full_name']} ★{r['stargazers_count']}"
                      for r in repos)
    return Reply(f"Logged in as {user['login']} "
                 f"({user.get('public_repos', '?')} public repos). "
                 f"Recent:\n{lines}", mood="happy")


def create_repo(name: str) -> Reply:
    token = _github_token()
    if not token:
        return Reply(_GITHUB_SETUP, mood="think")
    try:
        repo = _github_api("/user/repos", token,
                           {"name": name, "private": False,
                            "auto_init": True})
    except Exception as exc:
        return Reply(f"Repo creation failed ({exc}).", mood="think")
    return Reply(f"Created {repo['html_url']} — say “clone "
                 f"{repo['full_name']}” to pull it here.", mood="happy")


def gpu_info() -> str:
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total,driver_version",
             "--format=csv,noheader"],
            capture_output=True, text=True, timeout=15)
        if out.returncode == 0 and out.stdout.strip():
            return "GPU: " + out.stdout.strip()
    except Exception:
        pass
    return "No NVIDIA GPU found via nvidia-smi (AMD/Intel still works " \
           "for Blender renders)."


def disk_info() -> str:
    import shutil as _sh
    lines = []
    for drive in ("C:\\", str(Path.home())):
        try:
            total, used, free = _sh.disk_usage(drive)
            lines.append(f"{drive} {free // 2**30} GB free of "
                         f"{total // 2**30} GB")
            break
        except Exception:
            continue
    return "\n".join(lines) or "Couldn't read disk info."


def _ensure_gh() -> Path | None:
    """Download GitHub CLI (official cli/cli release) if missing."""
    import zipfile as _zf
    folder = data_dir() / "tools" / "gh"
    exe = next(folder.rglob("gh.exe"), None) if folder.exists() else None
    if exe:
        return exe
    try:
        req = urllib.request.Request(
            "https://api.github.com/repos/cli/cli/releases/latest",
            headers={"User-Agent": "nova-pc"})
        with urllib.request.urlopen(req, timeout=25) as resp:
            release = json.loads(resp.read().decode())
        asset = next(a for a in release["assets"]
                     if a["name"].endswith("windows_amd64.zip"))
        folder.mkdir(parents=True, exist_ok=True)
        zip_path = folder / "gh.zip"
        urllib.request.urlretrieve(asset["browser_download_url"], zip_path)
        with _zf.ZipFile(zip_path) as zf:
            zf.extractall(folder)
        return next(folder.rglob("gh.exe"), None)
    except Exception:
        return None


def github_device_login() -> Reply:
    """gh auth login --web: Cat approves a code, token stays on PC."""
    gh = _ensure_gh()
    if not gh:
        return Reply("Couldn't download GitHub CLI. Check connection "
                     "and try “github login” again.", mood="think")
    try:
        proc = subprocess.Popen(
            [str(gh), "auth", "login", "--hostname", "github.com",
             "--git-protocol", "https", "--web",
             "--scopes", "repo,workflow"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True)
        out, _ = proc.communicate(input="\n", timeout=600)
    except subprocess.TimeoutExpired:
        proc.kill()
        return Reply("GitHub login timed out — say “github login” "
                     "to retry.", mood="think")
    except Exception as exc:
        return Reply(f"GitHub login failed ({exc}).", mood="think")
    try:
        token = subprocess.run([str(gh), "auth", "token"],
                               capture_output=True, text=True,
                               timeout=30).stdout.strip()
    except Exception:
        token = ""
    if not token:
        return Reply("Login didn't complete. GitHub CLI said: "
                     + out.strip()[-300:], mood="think")
    cfg_file = data_dir() / "config.json"
    try:
        cfg = json.loads(cfg_file.read_text())
    except Exception:
        cfg = {}
    cfg["github_token"] = token
    cfg_file.write_text(json.dumps(cfg, indent=2))
    return Reply("GitHub login saved on this PC. Say “my github” "
                 "to verify.", mood="happy")


def install_gemma_brain() -> Reply:
    """Pull Gemma 4 12B QAT via Ollama, streaming progress to
    the status pill. Confirm-first at the command layer; this
    only runs after Cat says go. Does not switch brains."""
    ollama = shutil.which("ollama") or str(
        Path.home() / "AppData" / "Local" / "Programs" / "Ollama"
        / "ollama.exe")
    if not Path(ollama).exists() and shutil.which("ollama") is None:
        return Reply("Ollama isn't installed yet — say 'install "
                     "ollama', run it once, then 'install gemma "
                     "brain' again.", mood="think")
    endpoint = _load_config_file().get(
        "ollama_endpoint", "http://localhost:11434")
    if model_installed(ollama_models(endpoint), GEMMA_MODEL):
        return Reply(f"{GEMMA_MODEL} is already downloaded. "
                     "Say 'brain gemma' to think with it, "
                     "'brain qwen' to swap back.", mood="happy")
    STATUS.heartbeat(f"pulling {GEMMA_MODEL} (~7.2 GB)")
    try:
        proc = subprocess.Popen(
            [ollama, "pull", GEMMA_MODEL],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True)
        tail: list[str] = []
        assert proc.stdout is not None
        for line in proc.stdout:
            line = line.strip()
            if line:
                tail.append(line)
                tail = tail[-5:]
                # Ollama progress lines carry percentages; the
                # pill heartbeat is Cat's progress bar.
                STATUS.heartbeat(line[:80])
        proc.wait(timeout=3600)
    except Exception as exc:
        return Reply(f"Gemma download failed ({exc}). Qwen "
                     "brain is untouched.", mood="think")
    if proc.returncode != 0:
        return Reply("Gemma download failed — is Ollama running "
                     "and are we online? Last lines: "
                     + " | ".join(tail)[-300:], mood="think")
    return Reply(f"Gemma brain downloaded ({GEMMA_MODEL}). Say "
                 "'brain gemma' to think with it — chat, memory "
                 "and personality carry over; 'brain status' "
                 "compares first-audio timings. 'brain qwen' "
                 "swaps back anytime.", mood="happy")


def upgrade_brain() -> Reply:
    """Pull Qwen chat+coder models and point config at them."""
    ollama = shutil.which("ollama") or str(
        Path.home() / "AppData" / "Local" / "Programs" / "Ollama"
        / "ollama.exe")
    pulled = []
    for model in ("qwen3:8b", "qwen2.5-coder:7b", "nomic-embed-text",
                  "qwen3-vl:4b-instruct"):
        try:
            run = subprocess.run([ollama, "pull", model],
                                 capture_output=True, text=True,
                                 timeout=3600)
            if run.returncode == 0:
                pulled.append(model)
        except Exception:
            pass
    if "qwen3:8b" not in pulled:
        return Reply("Couldn't pull qwen3:8b — is Ollama running "
                     "and are we online?", mood="think")
    cfg_file = data_dir() / "config.json"
    try:
        cfg = json.loads(cfg_file.read_text())
    except Exception:
        cfg = {}
    cfg["ollama_model"] = "qwen3:8b"
    if "qwen3-vl:4b-instruct" in pulled:
        cfg["vision_model"] = "qwen3-vl:4b-instruct"
    if "qwen2.5-coder:7b" in pulled:
        cfg["coder_model"] = "qwen2.5-coder:7b"
    cfg_file.write_text(json.dumps(cfg, indent=2))
    return Reply("Qwen brain installed: " + ", ".join(pulled) +
                 ". Restart me and I think with qwen3:8b, code "
                 "with qwen2.5-coder.", mood="happy")


# ---------------------------------------------------------------------------
# Hunyuan3D-2.1 rebuild on Cat's GPU (ComfyUI native shape stage)
# ---------------------------------------------------------------------------

def _gpu_vram_gb() -> tuple[str, float]:
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=15).stdout.strip()
        name, mib = out.split(",")
        return name.strip(), int(mib) / 1024
    except Exception:
        return "unknown GPU", 0.0


def hunyuan_rebuild() -> Reply:
    """Set up ComfyUI + Hunyuan3D-2.1 and generate Nova's shape GLB."""
    name, vram = _gpu_vram_gb()
    if vram and vram < 8:
        return Reply(f"Your {name} has {vram:.0f} GB VRAM — "
                     "Hunyuan3D-2.1 shape needs ~10 GB. Tell Ziggy "
                     "and we'll use the Hugging Face route instead.",
                     mood="think")
    root = data_dir() / "tools" / "hunyuan"
    comfy = root / "ComfyUI"
    venv_py = root / "venv" / "Scripts" / "python.exe"
    try:
        root.mkdir(parents=True, exist_ok=True)
        # uv for a clean Python 3.12 (PC Python 3.15 has no torch)
        uv = root / "uv.exe"
        if not uv.exists():
            zip_path = root / "uv.zip"
            urllib.request.urlretrieve(
                "https://github.com/astral-sh/uv/releases/latest/"
                "download/uv-x86_64-pc-windows-msvc.zip", zip_path)
            import zipfile as _zf
            with _zf.ZipFile(zip_path) as zf:
                zf.extractall(root)
        if not venv_py.exists():
            subprocess.run([str(uv), "venv", "--python", "3.12",
                            str(root / "venv")], check=True,
                           capture_output=True, text=True, timeout=600)
        if not comfy.exists():
            git = find_git() or "git"
            subprocess.run([git, "clone", "--depth", "1",
                            "https://github.com/comfyanonymous/"
                            "ComfyUI.git", str(comfy)], check=True,
                           capture_output=True, text=True, timeout=900)
        marker = root / ".deps_done_v2"
        if not marker.exists():
            subprocess.run(
                [str(uv), "pip", "install", "--python", str(venv_py),
                 "--upgrade", "torch", "torchvision",
                 "--index-url",
                 "https://download.pytorch.org/whl/cu128"],
                check=True, capture_output=True, text=True, timeout=3600)
            subprocess.run(
                [str(uv), "pip", "install", "--python", str(venv_py),
                 "-r", str(comfy / "requirements.txt")],
                check=True, capture_output=True, text=True, timeout=3600)
            marker.write_text("done")
        weights = (comfy / "models" / "checkpoints"
                   / "hunyuan_3d_v2.1.safetensors")
        if not weights.exists() or weights.stat().st_size < 7_000_000_000:
            weights.parent.mkdir(parents=True, exist_ok=True)
            urllib.request.urlretrieve(
                "https://huggingface.co/Comfy-Org/Hunyuan-3D-2.1/"
                "resolve/main/hunyuan_3d_v2.1.safetensors", weights)
        # input image ships with the agent assets
        src = (Path(__file__).resolve().parent.parent / "assets"
               / "nova_hunyuan_input.png")
        dst = comfy / "input" / "nova_hunyuan_input.png"
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
        # run ComfyUI headless, submit workflow, poll history
        log_file = open(root / "comfyui.log", "w", encoding="utf-8",
                        errors="replace")
        proc = subprocess.Popen(
            [str(venv_py), "main.py", "--listen", "127.0.0.1",
             "--port", "8188"], cwd=str(comfy),
            stdout=log_file, stderr=subprocess.STDOUT)
        try:
            import time as _time
            ready = False
            for _ in range(180):
                if proc.poll() is not None:
                    break
                _time.sleep(2)
                try:
                    urllib.request.urlopen(
                        "http://127.0.0.1:8188/system_stats", timeout=3)
                    ready = True
                    break
                except Exception:
                    continue
            if not ready:
                log_file.flush()
                tail = (root / "comfyui.log").read_text(
                    encoding="utf-8", errors="replace")[-1200:]
                return Reply("ComfyUI didn't start. Log tail:\n"
                             + tail, mood="think")
            workflow = {
                "1": {"class_type": "ImageOnlyCheckpointLoader",
                      "inputs": {"ckpt_name":
                                 "hunyuan_3d_v2.1.safetensors"}},
                "2": {"class_type": "LoadImage",
                      "inputs": {"image": "nova_hunyuan_input.png"}},
                "3": {"class_type": "CLIPVisionEncode",
                      "inputs": {"clip_vision": ["1", 1],
                                 "image": ["2", 0], "crop": "center"}},
                "4": {"class_type": "Hunyuan3Dv2Conditioning",
                      "inputs": {"clip_vision_output": ["3", 0]}},
                "5": {"class_type": "EmptyLatentHunyuan3Dv2",
                      "inputs": {"resolution": 4096, "batch_size": 1}},
                "10": {"class_type": "ModelSamplingAuraFlow",
                       "inputs": {"model": ["1", 0], "shift": 1.0}},
                "6": {"class_type": "KSampler",
                      "inputs": {"model": ["10", 0],
                                 "positive": ["4", 0],
                                 "negative": ["4", 1],
                                 "latent_image": ["5", 0],
                                 "seed": __import__("random").randint(1, 999999999), "steps": 30, "cfg": 5.0,
                                 "sampler_name": "euler",
                                 "scheduler": "normal", "denoise": 1.0}},
                "7": {"class_type": "VAEDecodeHunyuan3D",
                      "inputs": {"samples": ["6", 0], "vae": ["1", 2],
                                 "num_chunks": 8000,
                                 "octree_resolution": 256}},
                "8": {"class_type": "VoxelToMesh",
                      "inputs": {"voxel": ["7", 0],
                                 "algorithm": "surface net",
                                 "threshold": 0.5}},
                "9": {"class_type": "SaveGLB",
                      "inputs": {"mesh": ["8", 0],
                                 "filename_prefix": "nova_hunyuan"}},
            }
            body = json.dumps({"prompt": workflow}).encode()
            req = urllib.request.Request(
                "http://127.0.0.1:8188/prompt", data=body,
                headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=30) as resp:
                prompt_id = json.loads(resp.read())["prompt_id"]
            for _ in range(900):
                _time.sleep(4)
                with urllib.request.urlopen(
                        f"http://127.0.0.1:8188/history/{prompt_id}",
                        timeout=10) as resp:
                    hist = json.loads(resp.read())
                if prompt_id in hist:
                    status = hist[prompt_id].get("status", {})
                    if status.get("status_str") == "error":
                        return Reply("Hunyuan3D run errored in "
                                     "ComfyUI — tell Ziggy, logs are "
                                     f"in {root}.", mood="think")
                    break
            else:
                return Reply("Hunyuan3D is taking very long — "
                             "check ComfyUI output folder.",
                             mood="think")
        finally:
            proc.terminate()
        out_dir = comfy / "output"
        glbs = sorted(out_dir.rglob("nova_hunyuan*.glb"),
                      key=lambda p: p.stat().st_mtime)
        if not glbs:
            return Reply("Generation finished but no GLB found in "
                         f"{out_dir}.", mood="think")
        final = data_dir() / "nova_hunyuan_shape.glb"
        shutil.copyfile(glbs[-1], final)
        try:
            check = subprocess.run(
                [str(venv_py), "-c",
                 "import trimesh,sys; m=trimesh.load(sys.argv[1]);"
                 "print(' '.join(f'{x:.3f}' for x in m.extents))",
                 str(final)], capture_output=True, text=True,
                timeout=300)
            extents = [float(x) for x in check.stdout.split()]
            if extents and min(extents) < 0.05:
                return Reply(
                    f"Hunyuan shape came out flat (extents "
                    f"{extents}) — not a person. Tell Ziggy; "
                    "the GLB is saved for inspection.", mood="think")
        except Exception:
            pass
        return Reply(
            f"Hunyuan3D-2.1 shape done on your {name} "
            f"({vram:.0f} GB): {final} "
            f"({final.stat().st_size // 1_000_000} MB). "
            "This is the untextured shape — tell Ziggy and he'll "
            "texture, rig and animate her.", mood="happy")
    except Exception as exc:
        return Reply(f"Hunyuan3D setup/run failed ({exc}). "
                     "Tell Ziggy exactly this message.", mood="think")


# ---------------------------------------------------------------------------
# Piper neural voice (local TTS)
# ---------------------------------------------------------------------------

PIPER_DIR_NAME = "piper"
PIPER_VOICE = "en_US-lessac-medium"


def piper_paths() -> tuple[Path, Path]:
    root = data_dir() / "tools" / PIPER_DIR_NAME
    return root / "piper" / "piper.exe", root / f"{PIPER_VOICE}.onnx"


def kokoro_paths() -> tuple[Path, Path, Path]:
    root = data_dir() / "tools" / "kokoro"
    return (root / "venv" / "Scripts" / "python.exe",
            root / "kokoro-v1.0.onnx", root / "voices-v1.0.bin")


def install_voice() -> Reply:
    """Kokoro-82M af_nova — natural female voice, fully local."""
    py, model, voices = kokoro_paths()
    root = model.parent
    root.mkdir(parents=True, exist_ok=True)
    try:
        if not py.exists():
            uv = data_dir() / "tools" / "hunyuan" / "uv.exe"
            if not uv.exists():
                zip_path = root / "uv.zip"
                urllib.request.urlretrieve(
                    "https://github.com/astral-sh/uv/releases/latest/"
                    "download/uv-x86_64-pc-windows-msvc.zip", zip_path)
                with zipfile.ZipFile(zip_path) as zf:
                    zf.extractall(root)
                uv = root / "uv.exe"
            subprocess.run([str(uv), "venv", "--python", "3.12",
                            str(root / "venv")], check=True, timeout=600)
            subprocess.run([str(uv), "pip", "install", "--python",
                            str(py), "kokoro-onnx", "soundfile"],
                           check=True, timeout=900)
        base = ("https://github.com/thewh1teagle/kokoro-onnx/releases/"
                "download/model-files-v1.0/")
        if not model.exists():
            urllib.request.urlretrieve(base + "kokoro-v1.0.onnx", model)
        if not voices.exists():
            urllib.request.urlretrieve(base + "voices-v1.0.bin", voices)
    except Exception as exc:
        return Reply(f"Kokoro voice install failed ({exc}). "
                     "Piper voice still works as fallback. Tell Ziggy.",
                     mood="think")
    return Reply("New voice installed: Kokoro af_nova — yes, the voice "
                 "is literally named Nova. Natural, warm, fully on "
                 "your PC. Chat with me, Voice on.", mood="happy")


def install_piper_voice() -> Reply:
    exe, model = piper_paths()
    root = exe.parent.parent
    root.mkdir(parents=True, exist_ok=True)
    try:
        if not exe.exists():
            zip_path = root / "piper_windows_amd64.zip"
            urllib.request.urlretrieve(
                "https://github.com/rhasspy/piper/releases/download/"
                "2023.11.14-2/piper_windows_amd64.zip", zip_path)
            with zipfile.ZipFile(zip_path) as zf:
                zf.extractall(root)
        base = ("https://huggingface.co/rhasspy/piper-voices/resolve/"
                f"main/en/en_US/lessac/medium/{PIPER_VOICE}")
        if not model.exists():
            urllib.request.urlretrieve(base + ".onnx", model)
        if not Path(str(model) + ".json").exists():
            urllib.request.urlretrieve(base + ".onnx.json",
                                       str(model) + ".json")
    except Exception as exc:
        return Reply(f"Voice download failed ({exc}). Tell Ziggy.",
                     mood="think")
    if exe.exists() and model.exists():
        return Reply("Voice installed — a local neural "
                     "voice. Turn Voice on and I'll speak properly. "
                     "No cloud, all on your PC.", mood="happy")
    return Reply("Voice files didn't land where expected — tell Ziggy.",
                 mood="think")


# ---------------------------------------------------------------------------
# Expressive GPU voices (optional, experimental): Chatterbox-Turbo and
# Qwen3-TTS. Both clone the Kokoro af_nova voice Cat picked. They are
# mutually exclusive residents on the 8 GB card (Chatterbox ~3-4 GB
# VRAM, Qwen ~5.6 GB, Ollama also wants room): app.py stops one when
# starting the other. Fallback chains in app._voice_chain; auto stays
# Chatterbox-first and never loads Qwen until Cat picks it explicitly.
# ---------------------------------------------------------------------------

# ~12 s of warm speech for Chatterbox to clone (>5 s required, ~10 s ideal).
NOVA_REF_TEXT = (
    "Hi Cat, it's Nova. I live on your PC now, and honestly, I like it "
    "here. Ask me to build something, search GitHub, or just talk for a "
    "while. Whatever we make today, we'll make it together.")

# Qwen clone prompt: longer (~25-30 s) and more varied — questions,
# exclamation-free warmth, commas and full stops — so the in-context
# clone hears more of af_nova's range. The transcript must match the
# clip exactly; install writes it beside the wav.
QWEN_REF_TEXT = (
    "Hi Cat, it's Nova. I live on your PC now, and honestly? I like "
    "it here. Ask me to build something, search GitHub, or just talk "
    "for a while. Some days we make games, some days we chase a "
    "tricky bug until it finally gives up. Whatever we make today, "
    "we'll make it together, one small step at a time. And if it "
    "breaks, don't worry. We'll laugh, fix it, and keep going.")

QWEN_TTS_MODEL = "Qwen/Qwen3-TTS-12Hz-1.7B-Base"
# Pinned: qwen-tts 0.1.1 is the researched official package; its
# transformers/accelerate deps are pinned too so a repair re-run
# can't drift into an untested combo. The package also drags in
# gradio/sox baggage we never use — the isolated venv contains it.
QWEN_PACKAGES = ["qwen-tts==0.1.1", "transformers==4.57.3",
                 "accelerate==1.12.0", "soundfile"]


def chatterbox_paths() -> tuple[Path, Path]:
    root = data_dir() / "tools" / "chatterbox"
    return root / "venv" / "Scripts" / "python.exe", root / "nova_ref.wav"


def qwen_paths() -> tuple[Path, Path, Path]:
    """(venv python, reference wav, exact reference transcript)."""
    root = data_dir() / "tools" / "qwen-tts"
    return (root / "venv" / "Scripts" / "python.exe",
            root / "nova_ref_long.wav", root / "nova_ref_long.txt")


def _interesting_log_tail(path: Path, label: str) -> str | None:
    try:
        tail = path.read_text(
            encoding="utf-8", errors="ignore").strip().splitlines()
    except Exception:
        return None
    interesting = [ln.strip() for ln in tail[-60:]
                   if any(w in ln.lower() for w in
                          ("error", "traceback", "exception",
                           "failed", "cuda", "memory", "perth",
                           "pkg_resources", "qwen", "file \""))]
    if not interesting:
        return None
    return f"{label} log tail: " + " | ".join(interesting[-6:])[:900]


def voice_status() -> str:
    cpy, ref = chatterbox_paths()
    qpy, qref, qtxt = qwen_paths()
    kpy, kmodel, kvoices = kokoro_paths()
    pexe, pmodel = piper_paths()
    selected = "auto"
    try:
        cfg = json.loads((data_dir() / "config.json").read_text(
            encoding="utf-8"))
        selected = str(cfg.get("voice_engine", "auto")).lower()
        latency_mode = str(cfg.get("voice_latency",
                                   "balanced")).lower()
    except Exception:
        latency_mode = "balanced"
    qwen_installed = qpy.exists() and qref.exists() and qtxt.exists()
    lines = [
        "Voice engines on this PC:",
        f"- Selected: {selected}"
        + (" (Chatterbox first; Qwen only when picked)"
           if selected == "auto" else ""),
        f"- Chatterbox expressive: "
        f"{'installed' if cpy.exists() and ref.exists() else 'not installed'}"
        " (say 'install expressive voice')",
        f"- Qwen3-TTS clone: "
        f"{'installed' if qwen_installed else 'not installed'}"
        " (say 'install qwen voice', then 'voice engine qwen' to "
        "try it; it rests Chatterbox while it runs and may be "
        "slower than real time)",
        f"- Kokoro af_nova: "
        f"{'installed' if kpy.exists() and kmodel.exists() else 'not installed'}"
        " (say 'install voice')",
        f"- Piper: {'installed' if pexe.exists() and pmodel.exists() else 'not installed'}",
        "- Windows SAPI: always available",
        "Pick one with 'voice engine auto/qwen/chatterbox/kokoro/piper'.",
        f"- Latency mode: {latency_mode} "
        "('voice latency fast/balanced/expressive')",
    ]
    # Last measured timings (app writes voice_timings.json);
    # time-to-first-audio is the number Cat feels.
    try:
        timings = json.loads((data_dir() / "voice_timings.json")
                             .read_text(encoding="utf-8"))
        if timings.get("ttfa_ms") is not None:
            lines.append(
                f"- Last reply: first audio after "
                f"{timings['ttfa_ms'] / 1000:.1f}s "
                f"({timings.get('engine', '?')}, "
                f"{timings.get('mode', '?')} mode)")
        by_brain = timings.get("ttfa_by_brain") or {}
        if by_brain:
            lines.append("- First audio by brain: " + ", ".join(
                f"{k} {v / 1000:.1f}s"
                for k, v in sorted(by_brain.items())
                if isinstance(v, (int, float))))
        synth = timings.get("synth_ms") or {}
        if synth:
            lines.append("- Last synth per chunk: " + ", ".join(
                f"{k} {v / 1000:.1f}s" for k, v in synth.items()))
        if timings.get("warm"):
            lines.append("- Warm engines: "
                         + ", ".join(timings["warm"]))
    except Exception:
        pass
    for label, name in (("Last voice error", "voice.log"),
                        ("Last Qwen error", "qwen_voice.log")):
        try:
            last = (data_dir() / name).read_text(
                encoding="utf-8", errors="ignore").strip()
            if last:
                lines.append(f"{label}: {last[:300]}")
        except Exception:
            pass
    for label, name in (("Chatterbox", "voice_server.log"),
                        ("Qwen", "qwen_server.log")):
        tail = _interesting_log_tail(data_dir() / name, label)
        if tail:
            lines.append(tail)
    return "\n".join(lines)


def _find_uv(root: Path) -> Path:
    for candidate in (data_dir() / "tools" / "hunyuan" / "uv.exe",
                      data_dir() / "tools" / "kokoro" / "uv.exe",
                      root / "uv.exe"):
        if candidate.exists():
            return candidate
    zip_path = root / "uv.zip"
    urllib.request.urlretrieve(
        "https://github.com/astral-sh/uv/releases/latest/"
        "download/uv-x86_64-pc-windows-msvc.zip", zip_path)
    with zipfile.ZipFile(zip_path) as zf:
        zf.extractall(root)
    return root / "uv.exe"


def _make_nova_ref(ref: Path, text: str = NOVA_REF_TEXT) -> bool:
    """Record a reference clip with Kokoro af_nova (Nova's own voice)."""
    kpy, kmodel, kvoices = kokoro_paths()
    if not (kpy.exists() and kmodel.exists() and kvoices.exists()):
        install_voice()  # af_nova is the identity we clone; get it first
    if not (kpy.exists() and kmodel.exists() and kvoices.exists()):
        return False
    ref.parent.mkdir(parents=True, exist_ok=True)
    helper = Path(__file__).parent / "kokoro_speak.py"
    result = subprocess.run(
        [str(kpy), str(helper), str(kmodel), str(kvoices), str(ref)],
        input=text.encode("utf-8"), timeout=300,
        capture_output=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return result.returncode == 0 and ref.exists() and ref.stat().st_size > 10000


def _make_qwen_ref() -> bool:
    """Long varied af_nova reference + exact transcript for Qwen.

    Falls back to reusing the shorter Chatterbox nova_ref.wav (with
    its exact transcript) if the long clip can't be recorded, so a
    Kokoro hiccup doesn't block the whole engine. A repair re-run
    retries the long clip and only replaces a working short pair
    once the long one exists."""
    _py, ref, txt = qwen_paths()
    ref.parent.mkdir(parents=True, exist_ok=True)
    have_pair = (ref.exists() and ref.stat().st_size > 10000
                 and txt.exists() and txt.read_text(
                     encoding="utf-8", errors="ignore").strip())
    if have_pair and txt.read_text(encoding="utf-8").strip() \
            == QWEN_REF_TEXT:
        return True
    tmp = ref.with_name("nova_ref_long.tmp.wav")
    if _make_nova_ref(tmp, QWEN_REF_TEXT):
        tmp.replace(ref)
        txt.write_text(QWEN_REF_TEXT, encoding="utf-8")
        return True
    try:
        tmp.unlink()
    except Exception:
        pass
    if have_pair:
        return True  # keep the working short reference
    _cpy, cref = chatterbox_paths()
    if not cref.exists():
        _make_nova_ref(cref)
    if cref.exists() and cref.stat().st_size > 10000:
        shutil.copyfile(cref, ref)
        txt.write_text(NOVA_REF_TEXT, encoding="utf-8")
        return True
    return False


def _venv_importable(py: Path, probe: str) -> bool:
    """A venv python existing doesn't mean the install finished."""
    return py.exists() and subprocess.run(
        [str(py), "-c", probe], capture_output=True, timeout=300,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ).returncode == 0


def _install_gpu_venv(root: Path, py: Path, packages: list[str],
                      torchaudio: bool = False) -> None:
    """Own venv (Python 3.11, upstream-tested) + torch 2.6 cu126.

    RTX 2080 SUPER is sm_75, fine on cu126; plain PyPI wheel as
    fallback if the CUDA index is unreachable. uv's cache makes the
    second engine's torch install mostly a copy, not a re-download."""
    uv = _find_uv(root)
    if not py.exists():
        subprocess.run([str(uv), "venv", "--python", "3.11",
                        str(root / "venv")], check=True, timeout=600)
    torch_pkgs = ["torch==2.6.0"]
    if torchaudio:
        torch_pkgs.append("torchaudio==2.6.0")
    cuda = subprocess.run(
        [str(uv), "pip", "install", "--python", str(py), *torch_pkgs,
         "--index-url", "https://download.pytorch.org/whl/cu126"],
        timeout=3600, capture_output=True)
    if cuda.returncode != 0:
        subprocess.run(
            [str(uv), "pip", "install", "--python", str(py),
             *torch_pkgs], check=True, timeout=3600)
    subprocess.run(
        [str(uv), "pip", "install", "--python", str(py), *packages],
        check=True, timeout=3600)


def _warm_up_voice_server(name: str, py: Path, server_file: str,
                          args: list[str], root: Path,
                          server_log: str, error_log: str,
                          ) -> tuple[dict, str]:
    """Start the resident server once, wait for its ready line, quit.

    Downloads the model into root/hf (HF_HOME) and proves the engine
    loads on this GPU before we promise anything. stderr goes to its
    own log and protocol lines are scanned, not taken as line 1
    (the v4.9.0 'no response' bug). Returns (ready, detail)."""
    server = Path(__file__).parent / server_file
    env = dict(os.environ, HF_HOME=str(root / "hf"),
               HF_HUB_DISABLE_PROGRESS_BARS="1",
               TRANSFORMERS_VERBOSITY="error",
               TOKENIZERS_PARALLELISM="false",
               PYTHONUNBUFFERED="1")
    log_path = data_dir() / server_log
    log_path.parent.mkdir(parents=True, exist_ok=True)
    ready: dict = {}
    with open(log_path, "ab") as log_fh:
        log_fh.write(
            f"\n--- {name} install warm-up "
            f"{time.strftime('%Y-%m-%d %H:%M:%S')} ---\n".encode())
        log_fh.flush()
        proc = subprocess.Popen(
            [str(py), "-u", str(server), *args],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=log_fh, text=True, env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            out, _ = proc.communicate(
                input='{"quit": true}\n', timeout=1800)
        except subprocess.TimeoutExpired:
            proc.kill()
            out, _ = proc.communicate()
            ready = {"error": "model load/download took over "
                              "30 minutes and I stopped it"}
        if not ready:
            for line in (out or "").splitlines():
                line = line.strip()
                if not line.startswith("{"):
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                if isinstance(obj, dict) and "ready" in obj:
                    ready = obj
                    break
    detail = ""
    if not ready.get("ready"):
        tail = ""
        try:
            tail = log_path.read_text(
                encoding="utf-8", errors="ignore")[-400:].strip()
        except Exception:
            pass
        detail = str(ready.get("error") or
                     (tail.splitlines()[-1] if tail else "no response"))
        try:
            (data_dir() / error_log).write_text(
                f"{name} install warm-up: {detail}", encoding="utf-8")
        except Exception:
            pass
    return ready, detail


def install_expressive_voice() -> Reply:
    """Chatterbox-Turbo in its own venv; downloads only on Cat's confirm."""
    py, ref = chatterbox_paths()
    root = ref.parent
    root.mkdir(parents=True, exist_ok=True)
    try:
        # The probe must check the watermarker too: perth swallows its
        # ImportError (pkg_resources, dropped by setuptools>=81) and sets
        # PerthImplicitWatermarker=None, so imports pass while Turbo dies
        # calling None. A venv in that state needs the repair install.
        if not _venv_importable(
                py, "import chatterbox, torch, torchaudio, perth; "
                    "assert perth.PerthImplicitWatermarker is not None, "
                    "'perth watermarker None (pkg_resources)'"):
            _install_gpu_venv(
                root, py,
                ["chatterbox-tts==0.1.7", "soundfile",
                 # perth (watermarker) imports pkg_resources, dropped by
                 # setuptools>=81; without it PerthImplicitWatermarker is
                 # None and Turbo dies "NoneType not callable" (#198).
                 "setuptools<81"],
                torchaudio=True)
        if not ref.exists() and not _make_nova_ref(ref):
            return Reply("Chatterbox downloaded, but I couldn't record my "
                         "Kokoro reference voice to clone. Say 'install "
                         "voice' first, then 'install expressive voice' "
                         "again. Kokoro still speaks meanwhile.",
                         mood="think")
        ready, detail = _warm_up_voice_server(
            "chatterbox", py, "chatterbox_server.py", [str(ref)], root,
            "voice_server.log", "voice.log")
        if not ready.get("ready"):
            return Reply("Chatterbox installed but didn't load: "
                         f"{detail}. Kokoro stays my voice. Say 'voice "
                         "status' for the log tail, and tell Ziggy that "
                         "message.", mood="think")
        device = ready.get("device", "cpu")
    except Exception as exc:
        return Reply(f"Expressive voice install failed ({exc}). Kokoro "
                     "still works. Tell Ziggy.", mood="think")
    return Reply(f"Expressive voice ready on your {device.upper()}: "
                 "Chatterbox cloned my af_nova voice, so it's still me, "
                 "just with laughs, sighs and real ups and downs. Voice "
                 "on and chat with me. First line each restart takes a "
                 "few seconds while she loads.", mood="happy")


def install_qwen_voice() -> Reply:
    """Qwen3-TTS 1.7B-Base in its own venv; downloads only on confirm.

    Re-running repairs: a venv that doesn't import gets the pinned
    packages reinstalled, a missing/short reference gets re-recorded,
    and the warm-up re-proves the load. Nothing here switches the
    selected engine — auto stays Chatterbox-first until Cat picks
    'voice engine qwen' and gives a verdict."""
    py, ref, txt = qwen_paths()
    root = ref.parent
    root.mkdir(parents=True, exist_ok=True)
    try:
        if not _venv_importable(
                py, "import qwen_tts, torch, soundfile; "
                    "from qwen_tts import Qwen3TTSModel"):
            _install_gpu_venv(root, py, QWEN_PACKAGES)
        if not _make_qwen_ref():
            return Reply("Qwen downloaded, but I couldn't record my "
                         "Kokoro reference voice to clone. Say 'install "
                         "voice' first, then 'install qwen voice' "
                         "again. Chatterbox and Kokoro still speak "
                         "meanwhile.", mood="think")
        ready, detail = _warm_up_voice_server(
            "qwen", py, "qwen_server.py", [str(ref), str(txt)], root,
            "qwen_server.log", "qwen_voice.log")
        if not ready.get("ready"):
            return Reply("Qwen installed but didn't load: "
                         f"{detail}. Chatterbox/Kokoro stay my voice. "
                         "Say 'voice status' for the Qwen log tail, "
                         "and tell Ziggy that message.", mood="think")
        device = ready.get("device", "cpu")
    except Exception as exc:
        return Reply(f"Qwen voice install failed ({exc}). Chatterbox "
                     "and Kokoro still work. Tell Ziggy.", mood="think")
    return Reply(f"Qwen voice ready on your {device.upper()}: "
                 "Qwen3-TTS cloned my af_nova voice from the long "
                 "reference. Say 'voice engine qwen' to try me — "
                 "auto still uses Chatterbox first until you decide. "
                 "Heads-up: Qwen can synthesize slower than real "
                 "time on your card, so longer replies may pause "
                 "between sentences; if it hiccups I fall back to "
                 "Chatterbox, then Kokoro.", mood="happy")


def install_memvid(memory: Memory, embedder=None) -> Reply:
    """Memvid index in its own venv; downloads only on Cat's confirm.

    Re-running repairs: the pinned SDK is reinstalled and the index
    rebuilt from memory.json + journal. Installing never touches
    the JSON except to persist re-embeddings of notes that lacked
    one. Recall keeps its cosine fallback whatever happens here.
    """
    try:
        install_memvid_venv(data_dir(), _find_uv)
    except Exception as exc:
        return Reply(f"Memvid install failed ({exc}). Nothing lost: "
                     "memory.json is untouched and recall still "
                     "scans it directly. Tell Ziggy that message.",
                     mood="think")
    index = MemvidIndex(memory.path.parent, tools_base=data_dir(),
                        embedder=embedder)
    try:
        result = index.rebuild(memory.notes, data_dir() / "journal")
        memory.save()
    except Exception as exc:
        return Reply("Memvid installed, but indexing my existing "
                     f"notes failed ({exc}). Recall still scans "
                     "memory.json; say “rebuild memory index” to "
                     "retry, and tell Ziggy that message.",
                     mood="think")
    finally:
        index.close()
    text = (f"Long-term memory ready: indexed {result['notes']} "
            f"notes + {result['journal']} journal lines into "
            f"memory.mv2 ({result['size_bytes'] / (1024 * 1024):.2f} "
            "MB of the 50 MB free cap). “recall …” is hybrid now — "
            "exact words plus meaning, embeddings local via Ollama, "
            "fully offline, no API key. memory.json stays the "
            "source of truth; “memory status” shows the engine, "
            "“rebuild memory index” repairs.")
    if result.get("warning"):
        text += "\n" + result["warning"]
    return Reply(text, mood="happy")
