"""Händerna: utför Claudes datoråtgärder med riktig mus och riktigt tangentbord.

Allt går genom muspekaren och tangenterna, precis som när du själv sitter vid datorn.
"""

from __future__ import annotations

import ctypes
import math
import threading
import time
from ctypes import wintypes

from pynput.keyboard import Controller as KeyboardController
from pynput.keyboard import Key, KeyCode
from pynput.mouse import Button
from pynput.mouse import Controller as MouseController

from .screen import ScreenStream


class Stopped(Exception):
    """Användaren tog över eller tryckte på nödstopp."""


_KEYS = {
    "return": Key.enter, "enter": Key.enter, "kp_enter": Key.enter,
    "tab": Key.tab, "escape": Key.esc, "esc": Key.esc,
    "backspace": Key.backspace, "delete": Key.delete, "del": Key.delete,
    "insert": Key.insert, "space": Key.space,
    "up": Key.up, "down": Key.down, "left": Key.left, "right": Key.right,
    "home": Key.home, "end": Key.end,
    "page_up": Key.page_up, "pageup": Key.page_up, "prior": Key.page_up,
    "page_down": Key.page_down, "pagedown": Key.page_down, "next": Key.page_down,
    "ctrl": Key.ctrl, "control": Key.ctrl, "control_l": Key.ctrl_l, "control_r": Key.ctrl_r,
    "shift": Key.shift, "shift_l": Key.shift_l, "shift_r": Key.shift_r,
    "alt": Key.alt, "alt_l": Key.alt_l, "alt_r": Key.alt_r,
    "super": Key.cmd, "super_l": Key.cmd, "win": Key.cmd, "windows": Key.cmd,
    "cmd": Key.cmd, "meta": Key.cmd,
    "caps_lock": Key.caps_lock, "capslock": Key.caps_lock,
    "print": Key.print_screen, "print_screen": Key.print_screen,
    "menu": Key.menu, "pause": Key.pause, "num_lock": Key.num_lock,
    "minus": KeyCode.from_char("-"), "plus": KeyCode.from_char("+"),
    "equal": KeyCode.from_char("="), "period": KeyCode.from_char("."),
    "comma": KeyCode.from_char(","), "slash": KeyCode.from_char("/"),
    "backslash": KeyCode.from_char("\\"), "semicolon": KeyCode.from_char(";"),
    "apostrophe": KeyCode.from_char("'"), "grave": KeyCode.from_char("`"),
    "bracketleft": KeyCode.from_char("["), "bracketright": KeyCode.from_char("]"),
}
for _i in range(1, 21):
    _KEYS[f"f{_i}"] = getattr(Key, f"f{_i}")


def parse_key(name: str):
    raw = name.strip()
    low = raw.lower().replace("-", "_")
    if low in _KEYS:
        return _KEYS[low]
    if len(raw) == 1:
        return KeyCode.from_char(raw.lower() if raw.isalpha() else raw)
    raise ValueError(f"Okänd tangent: {name!r}")


def parse_combo(text: str) -> list:
    if text.strip() == "+":
        return [KeyCode.from_char("+")]
    parts = [p for p in text.split("+") if p.strip()]
    if text.endswith("++"):  # t.ex. "ctrl++"
        parts.append("+")
    if not parts:
        raise ValueError("Tom tangentkombination")
    return [parse_key(p) for p in parts]


def cursor_pos() -> tuple[int, int]:
    pt = wintypes.POINT()
    ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


# Minsta tid mellan ett kortkommando och nästa tangent eller text.
# shortcut: fast väntetid, testad mot en sida som är 150 ms sen per tangent; en ännu segare
# sida kan behöva mer. Byt mot att vänta på fokusbyte (UI Automation) om det händer igen.
SHORTCUT_SETTLE = 0.5

MOUSE_ACTIONS = {"left_click", "right_click", "middle_click", "double_click", "triple_click",
                 "mouse_move", "left_click_drag", "scroll"}


class Executor:
    """Utför en åtgärd i taget och håller koll på var musen *borde* vara,
    så att vi märker direkt om användaren rör musen och vill ta över."""

    def __init__(self, screen: ScreenStream, stop_event: threading.Event, on_click=None,
                 cursor=None, own_cursor: bool = True):
        """cursor: overlayn (ritar Fritt falls egen pekare). own_cursor: din pekare stannar där
        du har den; den hoppar bara till målet precis när Fritt fall klickar, och tillbaka."""
        self.screen = screen
        self.cursor = cursor
        self.own_cursor = own_cursor and cursor is not None
        self.home: tuple[int, int] | None = None  # var din pekare står
        self.agent_pos: tuple[int, int] | None = None  # var Fritt falls pekare står
        self.stop_event = stop_event
        self.mouse = MouseController()
        self.kb = KeyboardController()
        self.on_click = on_click or (lambda x, y: None)
        self.lock = threading.Lock()
        self.busy = False
        self.moving_mouse = False  # sant bara när VI flyttar musen (vakthunden väntar då)
        self.held_keys: list = []
        self.held_buttons: set = set()
        self.expected: tuple[int, int] | None = None
        self.last_action_time = 0.0
        self.shortcut_at = 0.0  # när senaste kortkommandot (med Ctrl/Alt/Win) trycktes

    # ---- hjälpare ----
    def _check(self):
        if self.stop_event.is_set():
            raise Stopped()

    def _sleep(self, seconds: float):
        if self.stop_event.wait(seconds):
            raise Stopped()

    def _move(self, sx: int, sy: int):
        self.mouse.position = (sx, sy)
        if cursor_pos() != (sx, sy):  # sällsynt förskjutning mellan skärmar med olika skalning
            self.mouse.position = (sx, sy)
        self.expected = cursor_pos()

    def _point(self, inp: dict) -> tuple[int, int] | None:
        if inp.get("screen_xy"):  # redan i skärmens pixlar (snabbkommandon)
            return int(inp["screen_xy"][0]), int(inp["screen_xy"][1])
        c = inp.get("coordinate")
        if c is None:
            return None
        return self.screen.to_screen(c[0], c[1])

    def _require_point(self, inp: dict, key: str = "coordinate") -> tuple[int, int]:
        c = inp.get(key)
        if not c or len(c) != 2 or c[0] is None or c[1] is None:
            raise ValueError(f"{key} saknas: ange x och y")
        return self.screen.to_screen(c[0], c[1])

    def _press(self, k):
        self.kb.press(k)
        self.held_keys.append(k)

    def _release(self, k):
        try:
            self.kb.release(k)
        finally:
            if k in self.held_keys:
                self.held_keys.remove(k)

    def _with_keys(self, keys: list, fn):
        """Håller tangenterna medan fn körs. Släpper bara det som faktiskt trycktes ned,
        även om något går fel halvvägs."""
        pressed = []
        try:
            for k in keys:
                self._press(k)
                pressed.append(k)
            fn()
        finally:
            for k in reversed(pressed):
                self._release(k)

    def _after_shortcut(self):
        """Chrome låter sidan svara på ett kortkommando först (Ctrl+L, Ctrl+T …) och flyttar fokus
        efteråt. Skrivs text direkt efter hamnar den på sidan, t.ex. i ett Google-dokument."""
        wait = SHORTCUT_SETTLE - (time.monotonic() - self.shortcut_at)
        if wait > 0:
            self._sleep(wait)

    def _with_modifiers(self, text: str | None, fn):
        self._with_keys(parse_combo(text) if text else [], fn)

    def _button(self, button, down: bool):
        if down:
            self.mouse.press(button)
            self.held_buttons.add(button)
        else:
            try:
                self.mouse.release(button)
            finally:
                self.held_buttons.discard(button)

    def release_all(self):
        """Släpper allt som kan ha fastnat nedtryckt (anropas när en uppgift slutar)."""
        for b in list(self.held_buttons):
            try:
                self._button(b, False)
            except Exception:
                pass
        for k in reversed(list(self.held_keys)):
            try:
                self._release(k)
            except Exception:
                pass

    def start_tracking(self):
        self.expected = cursor_pos()
        self.home = self.expected
        self.agent_pos = None

    def finish_task(self):
        """Uppgiften är slut: lämna tillbaka din pekare där du hade den (om du inte tagit över)."""
        if not self.own_cursor or self.home is None or self.held_buttons:
            return
        if self.expected is not None and math.dist(cursor_pos(), self.expected) <= 12:
            self._move(*self.home)

    # ---- egen pekare ----
    def _takeover_check(self):
        if self.expected and math.dist(cursor_pos(), self.expected) > 12:
            self.stop_event.set()  # du rörde musen: du tar över
            raise Stopped()

    def _glide(self, p: tuple[int, int]):
        """Låter Fritt falls pekare glida till p (din pekare står still under tiden)."""
        if self.cursor is None:
            return
        frm = self.agent_pos or cursor_pos()
        dur = min(max(math.dist(frm, p) / 3200, 0.08), 0.22) if self.own_cursor else 0.0
        self.cursor.cursor_glide(p[0], p[1], dur, frm)
        self.agent_pos = p
        if dur:
            self._sleep(dur + 0.02)
            self._takeover_check()

    def _goto(self, p: tuple[int, int]):
        """Den riktiga pekaren till p, precis innan den behövs där."""
        self._glide(p)
        self._move(*p)

    def _park(self):
        """Tillbaka till där du hade pekaren (efter att klicket hunnit registreras)."""
        if self.own_cursor and self.home and not self.held_buttons:
            self._sleep(0.03)
            self._move(*self.home)

    def follow(self, sx: int, sy: int):
        """Dexter flyttade den riktiga pekaren: låt Fritt falls pekare följa med."""
        self.agent_pos = (sx, sy)
        if self.cursor is not None:
            self.cursor.cursor_set(sx, sy)

    # ---- huvudfunktion ----
    def run(self, name: str, inp: dict) -> str:
        """Utför en medlem i computer-verktygssatsen. Returnerar text för tool_result."""
        self._check()
        with self.lock:
            self.busy = True
            self.moving_mouse = name in MOUSE_ACTIONS
            try:
                result = self._dispatch(name, inp or {})
            finally:
                if name != "wait":  # efter en wait är skärmen redan lugn
                    self.last_action_time = time.time()
                self.moving_mouse = False
                self.busy = False
        return result

    def _dispatch(self, name: str, inp: dict) -> str:
        clicks = {"left_click": (Button.left, 1), "right_click": (Button.right, 1),
                  "middle_click": (Button.middle, 1), "double_click": (Button.left, 2),
                  "triple_click": (Button.left, 3)}
        if name in clicks:
            button, count = clicks[name]
            p = self._point(inp) or (self.agent_pos if self.own_cursor else None)
            if p:
                self._goto(p)
                self._sleep(0.015)  # låt hovring och träffytor hinna uppdateras
            pos = p or cursor_pos()
            self.on_click(*pos)
            self._with_modifiers(inp.get("text"), lambda: self.mouse.click(button, count))
            self._park()
            return "OK"

        if name == "mouse_move":
            # Hovring behöver den riktiga pekaren, så den stannar där till nästa åtgärd.
            self._goto(self._require_point(inp))
            return "OK"

        if name == "left_click_drag":
            start = self._require_point(inp, "start_coordinate")
            end = self._require_point(inp)

            def drag():
                self._goto(start)
                self._button(Button.left, True)
                try:
                    steps = 12
                    for i in range(1, steps + 1):
                        self._sleep(0.012)
                        if self.expected and math.dist(cursor_pos(), self.expected) > 12:
                            self.stop_event.set()  # du tog tag i musen mitt i dragningen
                            raise Stopped()
                        q = (start[0] + (end[0] - start[0]) * i // steps,
                             start[1] + (end[1] - start[1]) * i // steps)
                        self._move(*q)
                        self.follow(*q)
                finally:
                    self._button(Button.left, False)

            self._with_modifiers(inp.get("text"), drag)
            self._park()
            return "OK"

        if name in ("left_mouse_down", "left_mouse_up"):
            if self.own_cursor and self.agent_pos:
                self._move(*self.agent_pos)  # knappen ska tryckas där Fritt falls pekare står
            self._button(Button.left, name == "left_mouse_down")
            if name == "left_mouse_up":
                self._park()
            return "OK"

        if name == "cursor_position":
            x, y = self.screen.to_model(*(self.agent_pos if self.own_cursor and self.agent_pos
                                          else cursor_pos()))
            return f"X={x}, Y={y}"

        if name == "scroll":
            p = self._point(inp) or (self.agent_pos if self.own_cursor else None)
            if p:
                self._goto(p)
            amount = int(inp.get("scroll_amount", 3))
            d = inp.get("scroll_direction", "down")
            dx, dy = {"up": (0, amount), "down": (0, -amount),
                      "left": (-amount, 0), "right": (amount, 0)}[d]
            self._with_modifiers(inp.get("text"), lambda: self.mouse.scroll(dx, dy))
            self._park()
            return "OK"

        if name == "type":
            self._after_shortcut()
            text = inp.get("text", "")
            # Skriv i bitar så att nödstoppet hinner bita även på långa texter.
            for i in range(0, len(text), 40):
                self._check()
                self.kb.type(text[i:i + 40])
            return "OK"

        if name == "key":
            self._after_shortcut()
            combo = parse_combo(inp["text"])
            for _ in range(int(inp.get("repeat", 1))):
                self._check()
                self._with_keys(combo, lambda: None)
            if len(combo) > 1:
                self.shortcut_at = time.monotonic()
            return "OK"

        if name == "hold_key":
            combo = parse_combo(inp["text"])
            self._with_keys(combo, lambda: self._sleep(min(float(inp.get("duration", 1)), 30)))
            return "OK"

        if name == "wait":
            self._sleep(min(float(inp.get("duration", 1)), 30))
            return "OK"

        raise ValueError(f"Okänd åtgärd: {name}")
