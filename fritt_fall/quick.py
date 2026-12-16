"""Snabbkommandon: korta, vanliga kommandon som görs direkt, utan att fråga Claude.

"Pausa", "scrolla ner", "helskärm", "stäng fliken" … behöver ingen stor modell.
Scrollning görs direkt med musen mitt i det aktiva fönstret. Klick på knappar
görs av Dexter (den lokala modellen), som ser skärmen och klickar med musen
precis som när Claude ber om det. Går något fel tar Claude över som vanligt.

Bara hela, korta meningar räknas ("pausa videon"), aldrig ett ord mitt i en
längre mening, så att vanligt prat inte blir ett kommando.
"""

from __future__ import annotations

import ctypes
import re
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass

_POLITE = r"(?:(?:hej claude|claude|kan du|snälla|du kan)[ ,]+)*"
_THANKS = r"(?:[ ,]+(?:tack|snälla|nu|då))*"


@dataclass
class Quick:
    reply: str            # visas för dig och berättas för Claude nästa gång
    dexter: str | None = None   # instruktion till Dexter (engelska)
    scroll: str | None = None   # "up" eller "down"
    amount: int = 5


def _q(pattern: str) -> re.Pattern:
    return re.compile(rf"^{_POLITE}(?:{pattern}){_THANKS}$")


VIDEO = r"(?: (?:videon|videoklippet|filmen|klippet|youtube|musiken|låten))?"
COMMANDS: list[tuple[re.Pattern, Quick]] = [
    (_q(rf"pausa{VIDEO}|pause"),
     Quick("Pausade.", dexter='Click the "Pause" button of the video player')),
    (_q(rf"(?:spela|spela upp|fortsätt spela|play)(?: igen)?{VIDEO}|fortsätt (?:videon|filmen|klippet|musiken|låten)"),
     Quick("Spelar.", dexter='Click the "Play" button of the video player')),
    (_q(r"(?:gör |sätt på |kör )?(?:helskärm|fullskärm|full ?screen)(?: läge)?"),
     Quick("Helskärm.", dexter='Click the "Full screen" button of the video player')),
    (_q(r"(?:avsluta|stäng av|lämna|gå ur) (?:helskärm|fullskärm|full ?screen)(?:släget)?"),
     Quick("Lämnade helskärm.", dexter='Click the "Exit full screen" button of the video player')),
    (_q(r"stäng (?:den här |den |denna )?fliken|stäng tabben"),
     Quick("Stängde fliken.", dexter='Click the "Close tab" X button on the active browser tab')),
    (_q(r"(?:öppna )?(?:en )?ny flik|ny tabb"),
     Quick("Öppnade en ny flik.", dexter='Click the "New tab" + button in the browser tab bar')),
    (_q(r"gå tillbaka(?: en sida)?|föregående sida|bakåt"),
     Quick("Gick tillbaka.", dexter='Click the "Back" arrow button of the browser')),
    (_q(r"(?:scrolla|skrolla|rulla) (?:ner|ned|nedåt)(?: lite)?"),
     Quick("Scrollade ner.", scroll="down", amount=5)),
    (_q(r"(?:scrolla|skrolla|rulla) (?:ner|ned|nedåt) (?:mycket|mer|långt)"),
     Quick("Scrollade ner.", scroll="down", amount=12)),
    (_q(r"(?:scrolla|skrolla|rulla) upp(?:åt)?(?: lite)?"),
     Quick("Scrollade upp.", scroll="up", amount=5)),
    (_q(r"(?:scrolla|skrolla|rulla) upp(?:åt)? (?:mycket|mer|långt)"),
     Quick("Scrollade upp.", scroll="up", amount=12)),
    (_q(r"(?:scrolla|skrolla|rulla) (?:högst )?upp till toppen|till toppen"),
     Quick("Scrollade till toppen.", scroll="up", amount=40)),
]


def normalize(text: str) -> str:
    t = text.lower().replace("’", "'")
    t = re.sub(r"[.!?;:\"']", " ", t)
    return re.sub(r"\s+", " ", t).strip(" ,")


def match(text: str) -> Quick | None:
    t = normalize(text)
    if len(t) > 48:  # snabbkommandon är korta; allt längre går till Claude
        return None
    for pat, q in COMMANDS:
        if pat.match(t):
            return q
    return None


def foreground_rect() -> tuple[int, int, int, int] | None:
    user32 = ctypes.windll.user32
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return None
    r = wintypes.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(r)):
        return None
    return r.left, r.top, r.right, r.bottom


class QuickRunner:
    def __init__(self, screen, executor, overlay, stop_event: threading.Event, dexter=None):
        self.screen, self.executor, self.overlay = screen, executor, overlay
        self.stop_event, self.dexter = stop_event, dexter
        self.running = False
        self.done: list[str] = []  # berättas för Claude i nästa kommando

    def _fg_center(self) -> tuple[int, int] | None:
        r = foreground_rect()
        if not r:
            return None
        cx, cy = (r[0] + r[2]) // 2, (r[1] + r[3]) // 2
        for m in self.screen.monitors:
            if m.left <= cx < m.left + m.width and m.top <= cy < m.top + m.height:
                # Mitt i fönstret, men en bit ned så att vi inte hamnar på en rubrik.
                return cx, min(cy + (r[3] - r[1]) // 8, m.top + m.height - 40)
        return None

    def can_run(self, q: Quick) -> bool:
        if q.dexter:
            p = self.screen.primary
            c = self._fg_center()
            return (self.dexter is not None and self.dexter.ready and c is not None
                    and self.screen.active is p
                    and p.left <= c[0] < p.left + p.width and p.top <= c[1] < p.top + p.height)
        return self._fg_center() is not None

    def run(self, text: str) -> bool:
        """Försöker göra kommandot direkt. False = låt Claude göra det."""
        q = match(text)
        if q is None or not self.can_run(q):
            return False
        t0 = time.perf_counter()
        self.stop_event.clear()
        self.running = True
        self.overlay.active(True)
        self.executor.start_tracking()
        ok, info = False, ""
        try:
            if q.scroll:
                self.overlay.status(q.reply.replace("Scrollade", "Scrollar"), "acting")
                c = self._fg_center()
                self.executor.run("scroll", {"screen_xy": list(c), "scroll_direction": q.scroll,
                                             "scroll_amount": q.amount})
                ok, info = True, "scroll"
            else:
                self.overlay.status(f"Dexter: {q.reply}", "acting")
                ok, info = self.dexter.pointer(q.dexter, timeout_s=8)
        except Exception as e:  # t.ex. Stopped när du tar över
            ok, info = False, str(e) or type(e).__name__
        finally:
            self.executor.release_all()
            self.executor.finish_task()
            self.overlay.active(False)
            self.running = False
        dt = time.perf_counter() - t0
        if self.stop_event.is_set():
            self.overlay.status("Stoppad – du har kontrollen", "stopped")
            print(f"[snabb] Stoppad efter {dt:.1f} s.")
            return True
        if not ok:
            print(f"[snabb] Gick inte ({info}), Claude tar över.")
            return False
        self.done.append(q.reply.rstrip(".").lower())
        self.overlay.status(q.reply, "done")
        print(f"[snabb] {q.reply} ({dt:.1f} s, {info}) – utan Claude.")
        return True

    def take_notes(self) -> list[str]:
        notes, self.done = self.done, []
        return notes
