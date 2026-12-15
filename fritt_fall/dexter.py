"""Dexter-1 som Fritt falls snabba "händer" på Windows.

Dexter-1 (SteelmanLabs, Apache 2.0) är en liten modell som styr muspekaren i
realtid utifrån skärmen som video. Claude bestämmer VAD som ska göras
("Klicka på knappen \"Prenumerera\""), Dexter gör det.

Steelman Labs klient finns bara för macOS. Här återanvänds deras
plattformsoberoende sessionslogik (vla_client) och bara den Windows-specifika
delen är ny: muspekare, skärmbilder och fönsterlista.

Dexter ser skärmen i 1366x768 (en av storlekarna modellen tränats på).
Musrörelserna skalas tillbaka till den riktiga skärmen.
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

from .actions import Executor, cursor_pos
from .screen import ScreenStream, model_size

DEXTER_DIR = Path.home() / ".fritt-fall" / "dexter"
SERVER_DIR = DEXTER_DIR / "server"
SERVER_PYTHON = SERVER_DIR / ".venv" / "Scripts" / "python.exe"
LOG_FILE = Path.home() / ".fritt-fall" / "dexter-server.log"
TAKEOVER_PX = 12

PROMPT = """
Snabba händer (Dexter):
- act har även åtgärden "pointer" med ett "instruction"-fält. Då styr en snabb lokal modell (Dexter) muspekaren i realtid utifrån skärmen som video.
- Använd pointer för mål som har en synlig text eller ett tydligt utseende: knappar, ikoner, flikar, länkar, menyval, kryssrutor och små mål. Det är snabbare och träffsäkrare än koordinater.
- Använd x och y i stället för mål utan namn som bara bestäms av sin position (t.ex. en punkt på en videos tidslinje eller en plats i en bild), på andra skärmar än huvudskärmen, och när kommandot säger att Dexter inte är redo.
- Dra och scrolla med pointer kräver until_done=true.
- Skriv instruktionen på engelska. Börja med handlingen (Click, Double-click, Right-click, Drag, Hold, Scroll), namnge målet med sin synliga text inom citattecken följt av typ och plats. Ingen punkt på slutet. Exempel: Click the "Subscribe" button below the video
- Ett mål eller en gest per instruktion. Dela "Click Sort and pick Price" i två pointer-åtgärder i samma act.
- Scroll: ange riktning och citera texten som ska bli synlig: Scroll down until "Nordic cabinet" is visible
- Lägg type och key i egna åtgärder direkt efter klicket som ger fokus.
- Svaret anger hur varje pointer slutade (released, complete, impossible, timed out). "released" och "complete" bevisar inte att rätt mål träffades: kontrollera i skärmbilden. Om Dexter missar: gör om med tydligare instruktion, eller använd ett vanligt klick med x och y.
"""


class WindowsFrames(VlaScreenStream):
    """Ger Dexter Fritt falls skärmström, nedskalad till 1366x768."""

    def __init__(self, screen: ScreenStream):
        self.screen = screen
        self.display: Rect | None = None
        self.last: StreamFrame | None = None

    def start(self, display: Rect) -> None:
        self.display = display

    def latest(self) -> StreamFrame:
        if self.screen.active is not self.screen.primary and self.last is not None:
            return self.last  # Dexter ser bara huvudskärmen; håll kvar senaste bilden därifrån
        seq, pixels = self.screen.latest_small_bgra()
        self.last = StreamFrame(pixels, time.monotonic(), seq, self.display)
        return self.last

    def stop(self) -> None:
        self.display = None


class WindowsDesktop:
    """Desktop-gränssnittet som vla_client förväntar sig, för Windows."""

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
        """Ny pointer-åtgärd: utgå från var musen står nu, inte var Dexter lämnade den förra gången
        (annars ser det ut som att du tagit över så fort du rört musen mellan två klick)."""
        self.last_physical = cursor_pos()
        self.takeover = None

    def position(self) -> ScreenPoint:
        """Muspekaren i Dexters koordinater, som alltid avser huvudskärmen."""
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
            self.takeover = f"musen stod på {now}, Dexter satte den på {self.last_physical}"
            self.stop_event.set()  # du rörde musen: du tar över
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
    """Startar Dexter-servern lokalt på grafikkortet, bara på 127.0.0.1 och med nyckel."""

    def __init__(self, device: str = "cuda:0"):
        if not SERVER_PYTHON.exists():
            raise FileNotFoundError(f"Dexter-servern är inte installerad ({SERVER_PYTHON}).")
        self.port = free_port()
        self.key = secrets.token_urlsafe(24)
        env = dict(os.environ, DEXTER_SERVER_KEY=self.key, PYTHONUTF8="1")
        self.log = open(LOG_FILE, "w", encoding="utf-8")
        self.proc = subprocess.Popen(
            [str(SERVER_PYTHON), "-m", "dexter_server.server", "serve",
             "--host", "127.0.0.1", "--port", str(self.port), "--device", device],
            cwd=SERVER_DIR, env=env, stdout=self.log, stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        atexit.register(self.stop)  # servern får aldrig bli kvar på grafikkortet

    @property
    def url(self) -> str:
        return f"ws://127.0.0.1:{self.port}/ws"

    def wait_ready(self, timeout: float = 900) -> None:
        """Väntar tills servern lyssnar (första gången laddas modellen ned, ~1,7 GB)."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError(f"Dexter-servern avslutades: {self.tail()}")
            if "serving on" in LOG_FILE.read_text(encoding="utf-8", errors="replace"):
                return
            time.sleep(0.5)
        raise TimeoutError("Dexter-servern startade inte i tid.")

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
            print("[dexter] Startar servern på grafikkortet (första gången hämtas modellen)…")
            self.server = DexterServer()
            self.server.wait_ready()
            print("[dexter] Servern lyssnar. Ansluter och värmer upp modellen…")
            desktop = self.desktop = WindowsDesktop(self.screen, self.executor, self.stop_event)
            self.session = ThinSession(FixedEndpoint(self.server.url, self.server.key), desktop,
                                       PixelFrameSource(WindowsFrames(self.screen)),
                                       Platform.LINUX, "fritt-fall-0.1")
            self.session.open()
            deadline = time.time() + 600
            while time.time() < deadline:
                st = self.session.state()
                if st.phase is Phase.READY:
                    self._ready.set()
                    print(f"[dexter] Redo ({st.model or 'Dexter-1'}).")
                    return
                if st.phase is Phase.FAILED or st.phase is Phase.CLOSED:
                    raise RuntimeError(st.shown())
                time.sleep(0.2)
            raise TimeoutError("Dexter blev inte redo i tid.")
        except Exception as e:
            self.error = str(e)
            tail = self.server.tail() if self.server else ""
            print(f"[dexter] Kunde inte starta: {e}\n{tail}")

    def pointer(self, instruction: str, timeout_s: float = 10.0, until_done: bool = False) -> tuple[bool, str]:
        """Kör en Dexter-instruktion. Returnerar (lyckades, beskrivning)."""
        if not self.ready or self.session is None:
            return False, f"Dexter är inte redo ({self.error or 'startar fortfarande'}). Använd x och y."
        if self.screen.active is not self.screen.primary:
            return False, "Dexter fungerar bara på huvudskärmen. Använd x och y på den här skärmen"
        with self.lock:
            self.executor.busy = True
            self.executor.moving_mouse = True
            ex = self.executor
            if ex.own_cursor and ex.agent_pos:
                ex._move(*ex.agent_pos)  # Dexter börjar där Fritt falls pekare står
            self.desktop.begin_action()
            try:
                end = self.session.play_pointer(
                    instruction.strip().rstrip("."), None, timeout_s, self.stop_event,
                    EndRule.STATUS if until_done else EndRule.RELEASE)
            finally:
                self.desktop.release_all()  # ingen musknapp får bli kvar nedtryckt
                self.executor.agent_pos = cursor_pos()
                if self.executor.own_cursor and self.executor.home and not self.stop_event.is_set():
                    time.sleep(0.03)
                    self.executor._move(*self.executor.home)  # tillbaka till din plats
                self.executor.moving_mouse = False
                self.executor.busy = False
                self.executor.last_action_time = time.time()
                self.executor.expected = cursor_pos()
        ok = end.how in (PointerHow.RELEASED, PointerHow.COMPLETE)
        return ok, f"{end.how.value} efter {end.seconds:.1f} s"

    def stop(self):
        try:
            if self.session:
                self.session.close()
        finally:
            if self.server:
                self.server.stop()
