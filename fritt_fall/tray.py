"""Ikon i aktivitetsfältet (vid klockan) och start med Windows.

Högerklicka på den lilla himmelsbubblan för att pausa mikrofonen, slå på eller av
alltid-lyssna-läget, öppna minnet, välja om Fritt fall ska starta när du loggar in,
eller avsluta.

Autostarten är ett värde under HKCU\\...\\CurrentVersion\\Run som startar Fritt fall
utan konsolfönster (pythonw) med samma inställningar som du startade det med nu.
Utskrifterna hamnar då i ~/.fritt-fall/fritt-fall.log.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import winreg
from pathlib import Path

import numpy as np
from PIL import Image

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "Fritt fall"
HOME = Path.home() / ".fritt-fall"
LAUNCHER = HOME / "starta-dold.pyw"
LOG_FILE = HOME / "fritt-fall.log"
PROJECT = Path(__file__).resolve().parent.parent


# ---- autostart ----
def _pythonw() -> str:
    exe = Path(sys.executable)
    w = exe.with_name("pythonw.exe")
    return str(w if w.exists() else exe)


def autostart_command(args: list[str]) -> str:
    args = [a for a in args if a != "--bakgrund"] + ["--bakgrund"]
    return f'"{_pythonw()}" -X utf8 "{LAUNCHER}" ' + subprocess.list2cmdline(args)


def write_launcher(project: Path = PROJECT):
    """Ett litet startskript, eftersom Run-nyckeln inte kan välja arbetsmapp."""
    HOME.mkdir(parents=True, exist_ok=True)
    LAUNCHER.write_text(
        "# Startar Fritt fall utan konsolfönster (skapad av Fritt fall för autostart).\n"
        "import os, runpy, sys\n"
        f"project = {str(project)!r}\n"
        "if not os.path.isdir(project):\n"
        "    sys.exit(0)  # projektmappen finns inte längre\n"
        "os.chdir(project)\n"
        "sys.path.insert(0, project)\n"
        "sys.argv[0] = 'fritt_fall'\n"
        "runpy.run_module('fritt_fall', run_name='__main__', alter_sys=True)\n",
        encoding="utf-8")


def autostart_enabled(key_path: str = RUN_KEY) -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as k:
            winreg.QueryValueEx(k, RUN_NAME)
            return True
    except FileNotFoundError:
        return False


def set_autostart(on: bool, args: list[str], key_path: str = RUN_KEY):
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key_path) as k:
        if on:
            write_launcher()
            winreg.SetValueEx(k, RUN_NAME, 0, winreg.REG_SZ, autostart_command(args))
        else:
            try:
                winreg.DeleteValue(k, RUN_NAME)
            except FileNotFoundError:
                pass


def log_to_file():
    """Utan konsol (pythonw) finns ingen stdout: skriv till en loggfil i stället."""
    HOME.mkdir(parents=True, exist_ok=True)
    f = open(LOG_FILE, "w", encoding="utf-8", buffering=1)
    sys.stdout = sys.stderr = f


# ---- ikonen ----
def icon_image(size: int = 64, paused: bool = False) -> Image.Image:
    """En liten himmelsbubbla: blå till vit, som orben."""
    y, x = np.mgrid[0:size, 0:size].astype(np.float32)
    c = (size - 1) / 2
    r = size * 0.44
    d = np.hypot(x - c, y - c) / r
    t = np.clip((y - (c - r)) / (2 * r), 0, 1)[..., None]
    top = np.array([224, 242, 254], np.float32) if not paused else np.array([200, 205, 212], np.float32)
    bottom = np.array([37, 99, 235], np.float32) if not paused else np.array([100, 110, 125], np.float32)
    rgb = top * (1 - t) + bottom * t
    gloss = np.clip(1 - np.hypot(x - c * 0.7, y - c * 0.6) / (r * 0.55), 0, 1)[..., None] ** 2
    rgb = rgb * (1 - 0.6 * gloss) + 255 * 0.6 * gloss
    alpha = np.clip((1 - d) * r, 0, 1) * 255
    img = np.dstack([np.clip(rgb, 0, 255), alpha]).astype(np.uint8)
    return Image.fromarray(img, "RGBA")


class Tray:
    def __init__(self, voice, agent, on_quit, args: list[str]):
        import pystray
        self.pystray = pystray
        self.voice, self.agent, self.on_quit, self.args = voice, agent, on_quit, args
        M = pystray.MenuItem
        items = [
            M("Fritt fall", None, enabled=False),
            pystray.Menu.SEPARATOR,
        ]
        if voice is not None:
            items += [
                M("Pausa mikrofonen", self._toggle_pause, checked=lambda _: self.voice.paused),
                M("Lyssna alltid", self._toggle_always, checked=lambda _: self.voice.always),
            ]
        items += [
            M("Ny konversation", lambda: self._new()),
            M("Öppna minnet", lambda: self._open_memory()),
            M("Starta med Windows", self._toggle_autostart, checked=lambda _: autostart_enabled()),
            pystray.Menu.SEPARATOR,
            M("Avsluta", lambda: self._quit()),
        ]
        self.icon = pystray.Icon("fritt-fall", icon_image(), "Fritt fall", pystray.Menu(*items))

    def start(self):
        threading.Thread(target=self.icon.run, name="tray", daemon=True).start()

    def stop(self):
        try:
            self.icon.stop()
        except Exception:
            pass

    def _toggle_pause(self, *_):
        self.voice.set_paused(not self.voice.paused)
        self.icon.icon = icon_image(paused=self.voice.paused)
        self.icon.title = "Fritt fall (mikrofonen pausad)" if self.voice.paused else "Fritt fall"

    def _toggle_always(self, *_):
        self.voice.set_always(not self.voice.always)

    def _new(self):
        self.agent.reset()
        print("[fritt fall] Sammanhanget är rensat.")

    def _open_memory(self):
        from .memory import HEADER, MEMORY_FILE
        if not MEMORY_FILE.exists():
            MEMORY_FILE.parent.mkdir(parents=True, exist_ok=True)
            MEMORY_FILE.write_text(HEADER, encoding="utf-8")
        os.startfile(MEMORY_FILE)

    def _toggle_autostart(self, *_):
        on = not autostart_enabled()
        try:
            set_autostart(on, self.args)
            print("[fritt fall] Startar med Windows: " + ("ja." if on else "nej."))
        except OSError as e:
            print(f"[fritt fall] Kunde inte ändra autostart: {e}")

    def _quit(self):
        self.stop()
        self.on_quit()
