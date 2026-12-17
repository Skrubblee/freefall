"""Dexter-1 as Freefall's fast "hands" on Windows.

Dexter-1 (Steelman Labs, Apache 2.0) is a small model that drives the mouse pointer in
real time from the screen as video. Claude decides WHAT to do
(Click the \"Subscribe\" button), Dexter does it.

Steelman Labs' client is macOS only. This reuses their
cross-platform session logic (vla_client), and only the Windows-specific
part is new: mouse pointer, screenshots and window list.

Dexter sees the screen at 1366x768 (one of the sizes the model was trained on).
The mouse movements are scaled back to the real screen.
"""

from __future__ import annotations

import atexit
import math
import os
import secrets
import socket
import subprocess
import threading
import time
from collections.abc import Sequence
from pathlib import Path

from pynput.mouse import Button
from pynput.mouse import Controller as MouseController
from vla_client.screen import (
    MouseCommand,
    PixelFrameSource,
    ScreenPoint,
    StreamFrame,
    WindowInfo,
)
from vla_client.screen import ScreenStream as VlaScreenStream
from vla_client.session import EndRule, FixedEndpoint, Phase, PointerHow, ThinSession
from vla_protocol import Platform, Rect

from . import paths
from .actions import Executor, cursor_pos
from .screen import ScreenStream, model_size

DEXTER_DIR = paths.DEXTER_DIR
SERVER_DIR = DEXTER_DIR / "server"
SERVER_PYTHON = SERVER_DIR / ".venv" / "Scripts" / "python.exe"
LOG_FILE = paths.DATA_DIR / "dexter-server.log"
TAKEOVER_PX = 12

PROMPT = """
Fast hands (Dexter):
- act also has the action "pointer" with an "instruction" field. A fast local model (Dexter) then drives the mouse pointer in real time from the screen as video.
- Use pointer for targets with visible text or a clear look: buttons, icons, tabs, links, menu items, checkboxes and small targets. It is faster and more accurate than coordinates.
- Use x and y instead for unnamed targets defined only by their position (e.g. a point on a video's timeline or a spot in an image), on screens other than the primary one, and when the command says Dexter isn't ready.
- Dragging and scrolling with pointer require until_done=true.
- Write the instruction in English. Start with the action (Click, Double-click, Right-click, Drag, Hold, Scroll), name the target by its visible text in quotes followed by its type and place. No period at the end. Example: Click the "Subscribe" button below the video
- One target or gesture per instruction. Split "Click Sort and pick Price" into two pointer actions in the same act.
- Scroll: give the direction and quote the text that should become visible: Scroll down until "Nordic cabinet" is visible
- Put type and key in their own actions right after the click that gives focus.
- The answer says how each pointer ended (released, complete, impossible, timed out). "released" and "complete" don't prove the right target was hit: check the screenshot. If Dexter misses: retry with a clearer instruction, or use a normal click with x and y.
"""


class WindowsFrames(VlaScreenStream):
    """Gives Dexter Freefall's screen stream, scaled down to 1366x768."""

    def __init__(self, screen: ScreenStream):
        self.screen = screen
        self.display: Rect | None = None
        self.last: StreamFrame | None = None

    def start(self, display: Rect) -> None:
        self.display = display

    def latest(self) -> StreamFrame:
        if self.screen.active is not self.screen.primary and self.last is not None:
            return self.last  # Dexter only sees the primary screen; keep the last frame from there
        seq, pixels = self.screen.latest_small_bgra()
        self.last = StreamFrame(pixels, time.monotonic(), seq, self.display)
        return self.last

    def stop(self) -> None:
        self.display = None


class WindowsDesktop:
    """The desktop interface vla_client expects, for Windows."""

    def __init__(self, screen: ScreenStream, executor: Executor, stop_event: threading.Event):
        self.screen, self.executor, self.stop_event = screen, executor, stop_event
        self.mouse = MouseController()
        self.left_down = False
        self.right_down = False
        self.last_physical: tuple[int, int] | None = None
        self.takeover: str | None = None

    def display_rects(self) -> tuple[Rect, ...]:
        p = self.screen.primary
        w, h = model_size(p.width, p.height, self.screen.max_long_edge)
        return (Rect(0, 0, w, h),)

    def list_windows(self) -> tuple[WindowInfo, ...]:
        return ()

    def begin_action(self) -> None:
        """New pointer action: start from where the mouse is now, not where Dexter left it last time
        (otherwise it looks like you took over as soon as you moved the mouse between two clicks)."""
        self.last_physical = cursor_pos()
        self.takeover = None

    def position(self) -> ScreenPoint:
        """The mouse pointer in Dexter's coordinates, which always refer to the primary screen."""
        p = self.screen.primary
        w, h = model_size(p.width, p.height, self.screen.max_long_edge)
        cx, cy = cursor_pos()
        x, y = round((cx - p.left) * w / p.width), round((cy - p.top) * h / p.height)
        return ScreenPoint(min(max(x, 0), w - 1), min(max(y, 0), h - 1))

    def apply(self, command: MouseCommand) -> None:
        if self.stop_event.is_set():
            self.release_all()
            return
        now = cursor_pos()
        if self.last_physical and math.dist(now, self.last_physical) > TAKEOVER_PX:
            self.takeover = f"the mouse was at {now}, Dexter put it at {self.last_physical}"
            self.stop_event.set()  # you moved the mouse: you take over
            self.release_all()
            return
        px, py = self.screen.to_screen(command.position.x, command.position.y)
        self.executor.expected = (px, py)
        self.mouse.position = (px, py)
        self.last_physical = (px, py)
        self.executor.follow(px, py)
        if command.left_down != self.left_down:
            (self.mouse.press if command.left_down else self.mouse.release)(Button.left)
            self.left_down = command.left_down
        if command.right_down != self.right_down:
            (self.mouse.press if command.right_down else self.mouse.release)(Button.right)
            self.right_down = command.right_down
        if command.scroll_ticks:
            self.mouse.scroll(0, command.scroll_ticks)

    def release_all(self) -> None:
        if self.left_down:
            self.mouse.release(Button.left)
            self.left_down = False
        if self.right_down:
            self.mouse.release(Button.right)
            self.right_down = False

    def type_text(self, text: str) -> None:
        self.executor.run("type", {"text": text})

    def press_keys(self, keys: Sequence[str]) -> None:
        self.executor.run("key", {"text": "+".join(keys)})


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class DexterServer:
    """Starts the Dexter server locally on the GPU, only on 127.0.0.1 and with a key."""

    def __init__(self, device: str = "cuda:0"):
        if not SERVER_PYTHON.exists():
            raise FileNotFoundError(f"The Dexter server isn't installed ({SERVER_PYTHON}). Run install.ps1 -Dexter.")
        self.port = free_port()
        self.key = secrets.token_urlsafe(24)
        env = dict(os.environ, DEXTER_SERVER_KEY=self.key, PYTHONUTF8="1")
        self.log = open(LOG_FILE, "w", encoding="utf-8")
        self.proc = subprocess.Popen(
            [str(SERVER_PYTHON), "-m", "dexter_server.server", "serve",
             "--host", "127.0.0.1", "--port", str(self.port), "--device", device],
            cwd=SERVER_DIR, env=env, stdout=self.log, stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        atexit.register(self.stop)  # the server must never be left running on the GPU

    @property
    def url(self) -> str:
        return f"ws://127.0.0.1:{self.port}/ws"

    def wait_ready(self, timeout: float = 900) -> None:
        """Waits until the server listens (the first time the model is downloaded, ~1.7 GB)."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError(f"Dexter-servern avslutades: {self.tail()}")
            if "serving on" in LOG_FILE.read_text(encoding="utf-8", errors="replace"):
                return
            time.sleep(0.5)
        raise TimeoutError("The Dexter server didn't start in time.")

    def tail(self) -> str:
        return LOG_FILE.read_text(encoding="utf-8", errors="replace").strip()[-400:]

    def stop(self) -> None:
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(3)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        try:
            self.log.close()
        except Exception:
            pass


class DexterHands:
    def __init__(self, screen: ScreenStream, executor: Executor, stop_event: threading.Event,
                 on_status=print):
        self.screen, self.executor, self.stop_event = screen, executor, stop_event
        self.on_status = on_status
        self.server: DexterServer | None = None
        self.session: ThinSession | None = None
        self.desktop: WindowsDesktop | None = None
        self.error: str | None = None
        self._ready = threading.Event()
        self.lock = threading.Lock()

    @property
    def ready(self) -> bool:
        return self._ready.is_set()

    def start_in_background(self):
        threading.Thread(target=self._start, name="dexter", daemon=True).start()

    def _start(self):
        try:
            print("[dexter] Starting the server on the GPU (the first time, the model is downloaded)…")
            self.server = DexterServer()
            self.server.wait_ready()
            print("[dexter] The server is listening. Connecting and warming up the model…")
            desktop = self.desktop = WindowsDesktop(self.screen, self.executor, self.stop_event)
            self.session = ThinSession(FixedEndpoint(self.server.url, self.server.key), desktop,
                                       PixelFrameSource(WindowsFrames(self.screen)),
                                       Platform.LINUX, "freefall-0.1")
            self.session.open()
            deadline = time.time() + 600
            while time.time() < deadline:
                st = self.session.state()
                if st.phase is Phase.READY:
                    self._ready.set()
                    print(f"[dexter] Ready ({st.model or 'Dexter-1'}).")
                    return
                if st.phase is Phase.FAILED or st.phase is Phase.CLOSED:
                    raise RuntimeError(st.shown())
                time.sleep(0.2)
            raise TimeoutError("Dexter wasn't ready in time.")
        except Exception as e:
            self.error = str(e)
            tail = self.server.tail() if self.server else ""
            print(f"[dexter] Could not start: {e}\n{tail}")

    def pointer(self, instruction: str, timeout_s: float = 10.0, until_done: bool = False) -> tuple[bool, str]:
        """Runs one Dexter instruction. Returns (succeeded, description)."""
        if not self.ready or self.session is None:
            return False, f"Dexter isn't ready ({self.error or 'still starting'}). Use x and y."
        if self.screen.active is not self.screen.primary:
            return False, "Dexter only works on the primary screen. Use x and y on this screen"
        with self.lock:
            self.executor.busy = True
            self.executor.moving_mouse = True
            ex = self.executor
            if ex.own_cursor and ex.agent_pos:
                ex._move(*ex.agent_pos)  # Dexter starts where Freefall's pointer is
            self.desktop.begin_action()
            try:
                end = self.session.play_pointer(
                    instruction.strip().rstrip("."), None, timeout_s, self.stop_event,
                    EndRule.STATUS if until_done else EndRule.RELEASE)
            finally:
                self.desktop.release_all()  # no mouse button may stay pressed
                self.executor.agent_pos = cursor_pos()
                if self.executor.own_cursor and self.executor.home and not self.stop_event.is_set():
                    time.sleep(0.03)
                    self.executor._move(*self.executor.home)  # back to your spot
                self.executor.moving_mouse = False
                self.executor.busy = False
                self.executor.last_action_time = time.time()
                self.executor.expected = cursor_pos()
        ok = end.how in (PointerHow.RELEASED, PointerHow.COMPLETE)
        return ok, f"{end.how.value} after {end.seconds:.1f} s"

    def stop(self):
        try:
            if self.session:
                self.session.close()
        finally:
            if self.server:
                self.server.stop()
