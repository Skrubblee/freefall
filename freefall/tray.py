"""Tray icon (by the clock) and starting with Windows.

Right-click the little sky bubble to pause the microphone, turn always-listen on or off,
open the memory file, choose whether Freefall starts when you log in, or quit.

Autostart is a value under HKCU\\...\\CurrentVersion\\Run that starts Freefall without a
console window (pythonw) with the same options you started it with now. Output then goes
to the log file in the data folder.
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

from .paths import DATA_DIR, LOG_FILE

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "Freefall"
OLD_RUN_NAME = "Fritt fall"
LAUNCHER = DATA_DIR / "start-hidden.pyw"
PROJECT = Path(__file__).resolve().parent.parent


# ---- autostart ----
def _pythonw() -> str:
    exe = Path(sys.executable)
    w = exe.with_name("pythonw.exe")
    return str(w if w.exists() else exe)


def autostart_command(args: list[str]) -> str:
    args = [a for a in args if a not in ("--background", "--bakgrund")] + ["--background"]
    return f'"{_pythonw()}" -X utf8 "{LAUNCHER}" ' + subprocess.list2cmdline(args)


def write_launcher(project: Path = PROJECT):
    """A tiny start script, because the Run key can't choose a working folder."""
    LAUNCHER.parent.mkdir(parents=True, exist_ok=True)
    LAUNCHER.write_text(
        "# Starts Freefall without a console window (written by Freefall for autostart).\n"
        "import os, runpy, sys\n"
        f"project = {str(project)!r}\n"
        "if not os.path.isdir(project):\n"
        "    sys.exit(0)  # the project folder no longer exists\n"
        "os.chdir(project)\n"
        "sys.path.insert(0, project)\n"
        "sys.argv[0] = 'freefall'\n"
        "runpy.run_module('freefall', run_name='__main__', alter_sys=True)\n",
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
        for name in (OLD_RUN_NAME,) + (() if on else (RUN_NAME,)):
            try:
                winreg.DeleteValue(k, name)
            except FileNotFoundError:
                pass
        if on:
            write_launcher()
            winreg.SetValueEx(k, RUN_NAME, 0, winreg.REG_SZ, autostart_command(args))


def log_to_file():
    """Without a console (pythonw) there is no stdout: write to a log file instead."""
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    f = open(LOG_FILE, "w", encoding="utf-8", buffering=1)
    sys.stdout = sys.stderr = f


# ---- the icon ----
def icon_image(size: int = 64, paused: bool = False) -> Image.Image:
    """A small sky bubble: blue to white, like the orb (grey when the microphone is paused)."""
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
            M("Freefall", None, enabled=False),
            pystray.Menu.SEPARATOR,
        ]
        if voice is not None:
            items += [
                M("Pause microphone", self._toggle_pause, checked=lambda _: self.voice.paused),
                M("Always listen", self._toggle_always, checked=lambda _: self.voice.always),
            ]
        items += [
            M("New conversation", lambda: self._new()),
            M("Open memory", lambda: self._open_memory()),
            M("Start with Windows", self._toggle_autostart, checked=lambda _: autostart_enabled()),
            pystray.Menu.SEPARATOR,
            M("Quit", lambda: self._quit()),
        ]
        self.icon = pystray.Icon("freefall", icon_image(), "Freefall", pystray.Menu(*items))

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
        self.icon.title = "Freefall (microphone paused)" if self.voice.paused else "Freefall"

    def _toggle_always(self, *_):
        self.voice.set_always(not self.voice.always)

    def _new(self):
        self.agent.reset()
        print("[freefall] Context cleared.")

    def _open_memory(self):
        from .memory import HEADER, memory_path
        path = memory_path()
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(HEADER, encoding="utf-8")
        os.startfile(path)

    def _toggle_autostart(self, *_):
        on = not autostart_enabled()
        try:
            set_autostart(on, self.args)
            print("[freefall] Start with Windows: " + ("on." if on else "off."))
        except OSError as e:
            print(f"[freefall] Could not change autostart: {e}")

    def _quit(self):
        self.stop()
        self.on_quit()
