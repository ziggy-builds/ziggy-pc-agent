"""Ziggy PC agent brain: offline tools + optional local LLM (Ollama).

Zero third-party dependencies. Everything here is testable without the GUI.
Safety model: the brain never executes shell commands from chat. It returns
an optional *action* dict; the GUI asks the user before opening apps/URLs.
"""
from __future__ import annotations

import json
import os
import platform
import re
import shutil
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

APP_NAME = "ZiggyPC"
VERSION = "1.0.0"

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
    action: dict | None = None  # {kind: open_app|open_url|open_path, target, label}
    confirm: bool = False       # GUI should ask before running the action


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


BLENDER_TEMPLATES = {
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


def make_blender_script(kind: str, out_dir: Path | None = None) -> Path:
    label, body = BLENDER_TEMPLATES[kind]
    folder = (out_dir or data_dir()) / "blender_scripts"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"make_{kind}.py"
    path.write_text(
        f'"""Generated by Ziggy PC: {label}.\n'
        "In Blender: Scripting workspace > Open this file > Run Script.\n"
        'Headless: blender -b --python make_' + kind + '.py\n"""\n'
        "import bpy\n\n"
        "bpy.ops.object.select_all(action='SELECT')\n"
        "bpy.ops.object.delete()\n\n" + body +
        "\nprint('ZIGGY_DONE " + kind + "')\n", encoding="utf-8")
    return path


def github_search(query: str, limit: int = 5) -> list[dict]:
    url = ("https://api.github.com/search/repositories?q="
           + urllib.parse.quote(query) + f"&per_page={limit}&sort=stars")
    req = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": "ZiggyPC-Agent"})
    with urllib.request.urlopen(req, timeout=12) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return [{"name": r["full_name"], "stars": r["stargazers_count"],
             "desc": (r.get("description") or "")[:90],
             "url": r["html_url"]} for r in data.get("items", [])]


class Brain:
    """Offline command brain. `llm` is an optional callable(str)->str|None."""

    def __init__(self, memory: Memory | None = None, llm=None):
        self.memory = (memory or Memory()).load()
        self.llm = llm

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
    def handle(self, text: str) -> Reply:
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
                "• “make a blender dino” (tree / rock / house / character too)\n"
                "• “blender status”, “git status”, “ollama status”, “time”\n"
                "Install Ollama and I can also just chat and think locally.",
                mood="happy")

        if t in ("hi", "hello", "hey", "yo", "hello ziggy", "hi ziggy"):
            return Reply("Hey Cat. I live here now. Say “help” for my tricks, "
                         "or just tell me what we're building.", mood="happy")

        if re.search(r"\b(time|date|day is it)\b", t):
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
            self.memory.notes.append(
                {"text": note, "at": datetime.now().isoformat(timespec="seconds")})
            self.memory.save()
            return Reply(f"Saved to my memory on this PC: “{note}”",
                         mood="happy")
        if "what do you remember" in t or t == "memory":
            if not self.memory.notes:
                return Reply("Nothing saved yet. Say “remember that …”.",
                             mood="idle")
            lines = "\n".join(f"• {n['text']}" for n in self.memory.notes[-10:])
            return Reply("Here's what I remember:\n" + lines, mood="idle")
        if t in ("forget everything", "clear memory"):
            self.memory.notes.clear()
            self.memory.save()
            return Reply("Memory cleared.", mood="sleep")

        m = re.match(r"(?:find|search)(?: for)? files?(?: called| named)? (.+)", t)
        if m:
            return self._search_files(m.group(1).strip(" \"'"))
        if t in ("open folder", "open that folder"):
            return Reply("Which one? Search for a file first and I'll offer "
                         "its folder.", mood="think")

        m = re.match(r"github search (.+)", t)
        if m:
            try:
                results = github_search(m.group(1))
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

        m = re.search(r"blender (?:script )?(?:for )?(?:a |an )?"
                      r"(tree|rock|dino|house|character)", t)
        if m or re.match(r"make (?:a |an )?(tree|rock|dino|house|character)", t):
            kind = (m or re.match(
                r"make (?:a |an )?(tree|rock|dino|house|character)", t)).group(1)
            path = make_blender_script(kind)
            exe = find_blender()
            extra = ("Blender is installed, so I can run it headless if you "
                     "say “run it”." if exe else
                     "Once Blender is installed, open it > Scripting > "
                     "Open this file > Run Script.")
            return Reply(f"Made you a Blender script for "
                         f"{BLENDER_TEMPLATES[kind][0]}:\n{path}\n{extra}",
                         mood="happy",
                         action={"kind": "open_path", "target": str(path.parent),
                                 "label": "blender_scripts folder"})

        if t in ("git status", "github status", "is git installed"):
            git, desk = find_git(), find_github_desktop()
            bits = [f"Git: {git or 'not installed yet (installer in Downloads)'}",
                    f"GitHub Desktop: {desk or 'not found'}"]
            return Reply("\n".join(bits), mood="happy" if git else "think")

        if t in ("ollama status", "brain status", "is ollama running"):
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

        m = re.match(r"open (?:the )?(.+)", t)
        if m:
            target = m.group(1).strip()
            if target in KNOWN_SITES:
                return Reply(f"Opening {target}…", mood="happy",
                             action={"kind": "open_url",
                                     "target": KNOWN_SITES[target],
                                     "label": target}, confirm=True)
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

        # free chat: local LLM if wired, else honest offline fallback
        if self.llm is not None:
            try:
                answer = self.llm(raw)
            except Exception:
                answer = None
            if answer:
                return Reply(answer, mood="talk")
        return Reply(
            "My offline brain handles tools (say “help”), but open-ended "
            "chat needs a local model. Say “install ollama”, run it once, "
            "then `ollama pull llama3.2` — after that I think right here "
            "on your PC, no cloud.", mood="think")


def ollama_llm(model: str = "llama3.2",
               endpoint: str = "http://localhost:11434"):
    """Return a callable that chats via a local Ollama server, or None."""
    def chat(prompt: str) -> str | None:
        body = json.dumps({
            "model": model, "stream": False,
            "messages": [
                {"role": "system", "content":
                 "You are Ziggy, a small robot-cat AI agent living on Cat's "
                 "Windows PC. Be direct, warm, a bit playful. Keep replies "
                 "short unless asked for detail. You can suggest tool "
                 "commands like 'open steam' or 'make a blender dino'."},
                {"role": "user", "content": prompt}],
        }).encode("utf-8")
        req = urllib.request.Request(
            endpoint.rstrip("/") + "/api/chat", data=body,
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=120) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return (data.get("message") or {}).get("content") or None
    return chat


def ollama_alive(endpoint: str = "http://localhost:11434") -> bool:
    try:
        with urllib.request.urlopen(endpoint.rstrip("/") + "/api/tags",
                                    timeout=2) as resp:
            return resp.status == 200
    except Exception:
        return False
