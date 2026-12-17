"""Quick commands: short, common commands done instantly, without asking Claude.

"Pause", "scroll down", "full screen", "close the tab" … don't need a big model.
Scrolling is done right away with the mouse in the middle of the active window. Button
clicks are done by Dexter (the local model), which looks at the screen and clicks with the
mouse just as when Claude asks for it. If anything goes wrong, Claude takes over as usual.

Only whole, short sentences count ("pause the video"), never a word in the middle of a longer
sentence, so ordinary talk never becomes a command. English and Swedish both work.
"""

from __future__ import annotations

import ctypes
import re
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass

_POLITE = (r"(?:(?:hej claude|hey claude|claude|kan du|snälla|du kan|can you|could you|please)"
           r"[ ,]+)*")
_THANKS = r"(?:[ ,]+(?:tack|snälla|nu|då|please|thanks|thank you|now))*"


@dataclass
class Quick:
    reply: str                  # shown to you, and told to Claude next time
    dexter: str | None = None   # instruction for Dexter (English)
    scroll: str | None = None   # "up" or "down"
    amount: int = 5


def _q(pattern: str) -> re.Pattern:
    return re.compile(rf"^{_POLITE}(?:{pattern}){_THANKS}$")


SV_MEDIA = r"(?: (?:videon|videoklippet|filmen|klippet|youtube|musiken|låten))?"
EN_MEDIA = r"(?: (?:the |this )?(?:video|clip|movie|film|youtube|music|song))?"
PAUSE = Quick("Paused.", dexter='Click the "Pause" button of the video player')
PLAY = Quick("Playing.", dexter='Click the "Play" button of the video player')
FULL = Quick("Full screen.", dexter='Click the "Full screen" button of the video player')
EXIT_FULL = Quick("Left full screen.", dexter='Click the "Exit full screen" button of the video player')
CLOSE_TAB = Quick("Closed the tab.", dexter='Click the "Close tab" X button on the active browser tab')
NEW_TAB = Quick("Opened a new tab.", dexter='Click the "New tab" + button in the browser tab bar')
BACK = Quick("Went back.", dexter='Click the "Back" arrow button of the browser')

COMMANDS: list[tuple[re.Pattern, Quick]] = [
    # Swedish
    (_q(rf"pausa{SV_MEDIA}|pause"), PAUSE),
    (_q(rf"(?:spela|spela upp|fortsätt spela|play)(?: igen)?{SV_MEDIA}|"
        r"fortsätt (?:videon|filmen|klippet|musiken|låten)"), PLAY),
    (_q(r"(?:gör |sätt på |kör )?(?:helskärm|fullskärm|full ?screen)(?: läge)?"), FULL),
    (_q(r"(?:avsluta|stäng av|lämna|gå ur) (?:helskärm|fullskärm|full ?screen)(?:släget)?"), EXIT_FULL),
    (_q(r"stäng (?:den här |den |denna )?fliken|stäng tabben"), CLOSE_TAB),
    (_q(r"(?:öppna )?(?:en )?ny flik|ny tabb"), NEW_TAB),
    (_q(r"gå tillbaka(?: en sida)?|föregående sida|bakåt"), BACK),
    (_q(r"(?:scrolla|skrolla|rulla) (?:ner|ned|nedåt)(?: lite)?"), Quick("Scrolled down.", scroll="down")),
    (_q(r"(?:scrolla|skrolla|rulla) (?:ner|ned|nedåt) (?:mycket|mer|långt)"),
     Quick("Scrolled down.", scroll="down", amount=12)),
    (_q(r"(?:scrolla|skrolla|rulla) upp(?:åt)?(?: lite)?"), Quick("Scrolled up.", scroll="up")),
    (_q(r"(?:scrolla|skrolla|rulla) upp(?:åt)? (?:mycket|mer|långt)"),
     Quick("Scrolled up.", scroll="up", amount=12)),
    (_q(r"(?:scrolla|skrolla|rulla) (?:högst )?upp till toppen|till toppen"),
     Quick("Scrolled to the top.", scroll="up", amount=40)),
    # English
    (_q(rf"pause{EN_MEDIA}|pause it"), PAUSE),
    (_q(rf"(?:play|resume|keep playing|unpause)(?: it)?{EN_MEDIA}(?: again)?|"
        r"continue (?:the )?(?:video|clip|movie|film|music|song)"), PLAY),
    (_q(r"(?:go |make it |put it in |switch to )?full ?screen(?: mode)?"), FULL),
    (_q(r"(?:exit|leave|close|get out of) full ?screen(?: mode)?"), EXIT_FULL),
    (_q(r"close (?:the |this )?tab"), CLOSE_TAB),
    (_q(r"(?:open )?(?:a )?new tab"), NEW_TAB),
    (_q(r"go back(?: a page)?|previous page"), BACK),
    (_q(r"scroll down(?: a bit| a little)?"), Quick("Scrolled down.", scroll="down")),
    (_q(r"scroll down (?:a lot|more|far)"), Quick("Scrolled down.", scroll="down", amount=12)),
    (_q(r"scroll up(?: a bit| a little)?"), Quick("Scrolled up.", scroll="up")),
    (_q(r"scroll up (?:a lot|more|far)"), Quick("Scrolled up.", scroll="up", amount=12)),
    (_q(r"scroll (?:all the way )?(?:up )?to the top|go to the top"),
     Quick("Scrolled to the top.", scroll="up", amount=40)),
]


def normalize(text: str) -> str:
    t = text.lower().replace("’", "'")
    t = re.sub(r"[.!?;:\"]", " ", t)
    return re.sub(r"\s+", " ", t).strip(" ,'")


def match(text: str) -> Quick | None:
    t = normalize(text)
    if len(t) > 48:  # quick commands are short; anything longer goes to Claude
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
        self.done: list[str] = []  # told to Claude with the next command

    def _fg_center(self) -> tuple[int, int] | None:
        r = foreground_rect()
        if not r:
            return None
        cx, cy = (r[0] + r[2]) // 2, (r[1] + r[3]) // 2
        for m in self.screen.monitors:
            if m.left <= cx < m.left + m.width and m.top <= cy < m.top + m.height:
                # The middle of the window, a bit lower so we don't land on a header.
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
        """Tries to do the command right away. False = let Claude do it."""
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
                self.overlay.status(q.reply.replace("Scrolled", "Scrolling"), "acting")
                c = self._fg_center()
                self.executor.run("scroll", {"screen_xy": list(c), "scroll_direction": q.scroll,
                                             "scroll_amount": q.amount})
                ok, info = True, "scroll"
            else:
                self.overlay.status(f"Dexter: {q.reply}", "acting")
                ok, info = self.dexter.pointer(q.dexter, timeout_s=8)
        except Exception as e:  # e.g. Stopped when you take over
            ok, info = False, str(e) or type(e).__name__
        finally:
            self.executor.release_all()
            self.executor.finish_task()
            self.overlay.active(False)
            self.running = False
        dt = time.perf_counter() - t0
        if self.stop_event.is_set():
            self.overlay.status("Stopped – you're in control", "stopped")
            print(f"[quick] Stopped after {dt:.1f} s.")
            return True
        if not ok:
            print(f"[quick] Didn't work ({info}), Claude takes over.")
            return False
        self.done.append(q.reply.rstrip(".").lower())
        self.overlay.status(q.reply, "done")
        print(f"[quick] {q.reply} ({dt:.1f} s, {info}) – without Claude.")
        return True

    def take_notes(self) -> list[str]:
        notes, self.done = self.done, []
        return notes
