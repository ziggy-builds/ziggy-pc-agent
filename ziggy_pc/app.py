"""Ziggy PC desktop window: Blender avatar + chat + local tools.

Pure standard library (tkinter). Run via START_ZIGGY.pyw.
"""
from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

import tkinter as tk
from tkinter import messagebox

from .agent import (Brain, Memory, Reply, data_dir, find_blender,
                    find_git, ollama_alive, ollama_llm, ollama_models)

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
NAVY, TEAL, GOLD, CREAM = "#0a1830", "#14b8a6", "#d99a2b", "#f3ead8"


def load_config() -> dict:
    cfg = {"ollama_model": "llama3.2", "ollama_endpoint": "http://localhost:11434",
           "voice": False, "always_on_top": True}
    path = data_dir() / "config.json"
    try:
        cfg.update(json.loads(path.read_text(encoding="utf-8")))
    except Exception:
        pass
    return cfg


def save_config(cfg: dict) -> None:
    path = data_dir() / "config.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")


def speak(text: str) -> None:
    """Windows built-in voice (SAPI) via PowerShell; silent elsewhere."""
    if sys.platform != "win32":
        return
    clean = text.replace("'", "''")[:400]
    script = ("Add-Type -AssemblyName System.Speech; "
              "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer; "
              f"$s.Speak('{clean}')")
    try:
        subprocess.Popen(["powershell", "-NoProfile", "-Command", script],
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception:
        pass


class ZiggyWindow:
    def __init__(self) -> None:
        self.cfg = load_config()
        self.brain = Brain(Memory())
        self.mood = "idle"
        self.mood_until = 0.0
        self._drag = (0, 0)

        self.root = tk.Tk()
        self.root.title("Ziggy PC")
        self.root.configure(bg=NAVY)
        self.root.geometry("360x560+40+40")
        self.root.minsize(320, 480)
        self.root.attributes("-topmost", bool(self.cfg["always_on_top"]))

        self.images = {}
        for state in ("idle", "blink", "talk", "think", "happy", "sleep"):
            path = ASSETS / f"avatar_{state}.png"
            if path.exists():
                img = tk.PhotoImage(file=str(path))
                self.images[state] = img.subsample(3, 3)  # 512 -> ~170px

        self.canvas = tk.Canvas(self.root, width=360, height=210, bg=NAVY,
                                highlightthickness=0)
        self.canvas.pack(fill="x")
        self.sprite = self.canvas.create_image(180, 105, image=self.images.get("idle"))
        self.canvas.bind("<ButtonPress-1>", self._drag_start)
        self.canvas.bind("<B1-Motion>", self._drag_move)
        self.canvas.bind("<Double-Button-1>", lambda e: self._send("help"))

        self.bubble = tk.Text(self.root, height=9, wrap="word", bg="#10233f",
                              fg=CREAM, font=("Segoe UI", 10), relief="flat",
                              padx=10, pady=8)
        self.bubble.pack(fill="both", expand=True, padx=10, pady=(0, 8))
        self.bubble.configure(state="disabled")

        row = tk.Frame(self.root, bg=NAVY)
        row.pack(fill="x", padx=10, pady=(0, 6))
        self.entry = tk.Entry(row, font=("Segoe UI", 11), bg="#10233f",
                              fg=CREAM, insertbackground=TEAL, relief="flat")
        self.entry.pack(side="left", fill="x", expand=True, ipady=6)
        self.entry.bind("<Return>", lambda e: self._send())
        tk.Button(row, text="Send", command=self._send, bg=TEAL, fg=NAVY,
                  font=("Segoe UI", 10, "bold"), relief="flat",
                  padx=12).pack(side="left", padx=(6, 0))

        bar = tk.Frame(self.root, bg=NAVY)
        bar.pack(fill="x", padx=10, pady=(0, 10))
        for label, fn in (("Help", lambda: self._send("help")),
                          ("Voice", self._toggle_voice),
                          ("Autostart", self._autostart),
                          ("Brain", self._brain_status),
                          ("Quit", self.root.destroy)):
            tk.Button(bar, text=label, command=fn, bg="#10233f", fg=CREAM,
                      font=("Segoe UI", 9), relief="flat",
                      padx=8, pady=4).pack(side="left", padx=2)

        self._say("Ziggy", "Hey Cat — I live on this PC now. My body was "
                            "built in Blender, my memory is a file in your "
                            "Documents, and I work offline. Say “help”.")
        threading.Thread(target=self._wire_llm, daemon=True).start()
        self._animate()
        self.entry.focus_set()

    # -- wiring -------------------------------------------------------------
    def _wire_llm(self) -> None:
        if ollama_alive(self.cfg["ollama_endpoint"]):
            self.brain.llm = ollama_llm(self.cfg["ollama_model"],
                                        self.cfg["ollama_endpoint"])
            self.root.after(0, lambda: self._say(
                "Ziggy", f"Local brain connected: Ollama "
                         f"({self.cfg['ollama_model']}). Chat away — it "
                         "never leaves this PC.", mood="happy"))

    def _brain_status(self) -> None:
        alive = ollama_alive(self.cfg["ollama_endpoint"])
        models = ollama_models(self.cfg["ollama_endpoint"]) if alive else []
        blender = find_blender() or "not installed yet"
        git = find_git() or "not installed yet"
        self._say("Ziggy",
                  f"Offline tools: on. Ollama: "
                  f"{'running, models: ' + (', '.join(models) or 'NONE — run: ollama pull ' + self.cfg['ollama_model']) if alive else 'not running'}. "
                  f"Blender: {blender}. Git: {git}. Voice: "
                  f"{'on' if self.cfg['voice'] else 'off'}.",
                  mood="happy" if models and blender != "not installed yet" else "think")

    def _toggle_voice(self) -> None:
        self.cfg["voice"] = not self.cfg["voice"]
        save_config(self.cfg)
        self._say("Ziggy", f"Voice {'on' if self.cfg['voice'] else 'off'}.",
                  mood="happy")
        if self.cfg["voice"]:
            speak("Voice on. I live on your PC now.")

    def _autostart(self) -> None:
        if sys.platform != "win32":
            self._say("Ziggy", "Autostart is Windows-only in v1.", mood="think")
            return
        startup = (Path(os.environ.get("APPDATA", Path.home()))
                   / "Microsoft/Windows/Start Menu/Programs/Startup")
        launcher = ROOT / "START_ZIGGY.pyw"
        bat = startup / "ZiggyPC.bat"
        try:
            startup.mkdir(parents=True, exist_ok=True)
            bat.write_text(f'@echo off\r\nstart "" "{sys.executable}" '
                           f'"{launcher}"\r\n', encoding="utf-8")
            self._say("Ziggy", "Done — I'll wake up when Windows starts. "
                               f"(Remove {bat.name} from your Startup folder "
                               "to undo.)", mood="happy")
        except Exception as exc:
            self._say("Ziggy", f"Autostart failed: {exc}", mood="think")

    # -- chat ---------------------------------------------------------------
    def _say(self, who: str, text: str, mood: str = "idle") -> None:
        self.bubble.configure(state="normal")
        self.bubble.insert("end", f"{who}: {text}\n\n")
        self.bubble.see("end")
        self.bubble.configure(state="disabled")
        self.mood = mood
        self.mood_until = time.time() + 4.0
        if who == "Ziggy" and self.cfg.get("voice"):
            speak(text)

    def _send(self, preset: str | None = None) -> None:
        text = preset or self.entry.get().strip()
        if not text:
            return
        self.entry.delete(0, "end")
        self._say("Cat", text)
        self.mood = "think"
        self.mood_until = time.time() + 30

        def work() -> None:
            reply = self.brain.handle(text)
            self.root.after(0, lambda: self._deliver(reply))

        threading.Thread(target=work, daemon=True).start()

    def _deliver(self, reply: Reply) -> None:
        self._say("Ziggy", reply.text, mood=reply.mood)
        if not reply.action:
            return
        if reply.confirm and not messagebox.askyesno(
                "Ziggy PC", f"Open {reply.action['label']}?"):
            self._say("Ziggy", "Okay, staying put.", mood="idle")
            return
        kind, target = reply.action["kind"], reply.action["target"]
        try:
            if kind == "open_url":
                webbrowser.open(target)
            elif kind == "open_path":
                if sys.platform == "win32":
                    os.startfile(target)  # noqa: S606 - user-confirmed path
                else:
                    subprocess.Popen(["xdg-open", target])
            elif kind == "open_app":
                if sys.platform == "win32":
                    os.startfile(target)  # noqa: S606 - whitelisted app
                else:
                    subprocess.Popen([target])
        except Exception as exc:
            self._say("Ziggy", f"Couldn't open that: {exc}", mood="think")

    # -- animation / dragging ------------------------------------------------
    def _animate(self) -> None:
        now = time.time()
        state = self.mood if now < self.mood_until else "idle"
        if state == "idle" and int(now * 2) % 9 == 0:
            state = "blink"
        if state in self.images:
            self.canvas.itemconfigure(self.sprite, image=self.images[state])
        bob = math.sin(now * 2.2) * 5
        self.canvas.coords(self.sprite, 180, 105 + bob)
        self.root.after(90, self._animate)

    def _drag_start(self, event) -> None:
        self._drag = (event.x_root - self.root.winfo_x(),
                      event.y_root - self.root.winfo_y())

    def _drag_move(self, event) -> None:
        self.root.geometry(f"+{event.x_root - self._drag[0]}"
                           f"+{event.y_root - self._drag[1]}")

    def run(self) -> None:
        self.root.mainloop()


def main() -> None:
    ZiggyWindow().run()


if __name__ == "__main__":
    main()
