"""The hands: carry out Claude's computer actions with the real mouse and keyboard.

Everything goes through the mouse pointer and the keys, just like when you sit at the computer yourself.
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
    """The user took over or pressed the emergency stop."""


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
    raise ValueError(f"Unknown key: {name!r}")


def parse_combo(text: str) -> list:
    if text.strip() == "+":
        return [KeyCode.from_char("+")]
    parts = [p for p in text.split("+") if p.strip()]
    if text.endswith("++"):  # e.g. "ctrl++"
        parts.append("+")
    if not parts:
        raise ValueError("Empty key combination")
    return [parse_key(p) for p in parts]


def cursor_pos() -> tuple[int, int]:
    pt = wintypes.POINT()
    ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


# Minimum time between a shortcut and the next key or text.
# A fixed wait, tested against a page that lags 150 ms per key; an even slower page may
# need more. Switch to waiting for the focus change (UI Automation) if it happens again.
SHORTCUT_SETTLE = 0.5

MOUSE_ACTIONS = {"left_click", "right_click", "middle_click", "double_click", "triple_click",
                 "mouse_move", "left_click_drag", "scroll"}


class Executor:
    """Runs one action at a time and keeps track of where the mouse *should* be,
    so we notice right away if the user moves the mouse and wants to take over."""

    def __init__(self, screen: ScreenStream, stop_event: threading.Event, on_click=None,
                 cursor=None, own_cursor: bool = True):
        """cursor: the overlay (draws Freefall's own pointer). own_cursor: your pointer stays where
        you left it; it only jumps to the target right when Freefall clicks, and back."""
        self.screen = screen
        self.cursor = cursor
        self.own_cursor = own_cursor and cursor is not None
        self.home: tuple[int, int] | None = None  # where your pointer is
        self.agent_pos: tuple[int, int] | None = None  # where Freefall's pointer is
        self.stop_event = stop_event
        self.mouse = MouseController()
        self.kb = KeyboardController()
        self.on_click = on_click or (lambda x, y: None)
        self.lock = threading.Lock()
        self.busy = False
        self.moving_mouse = False  # true only while WE move the mouse (the watchdog waits then)
        self.held_keys: list = []
        self.held_buttons: set = set()
        self.expected: tuple[int, int] | None = None
        self.last_action_time = 0.0
        self.shortcut_at = 0.0  # when the last shortcut (with Ctrl/Alt/Win) was pressed

    # ---- helpers ----
    def _check(self):
        if self.stop_event.is_set():
            raise Stopped()

    def _sleep(self, seconds: float):
        if self.stop_event.wait(seconds):
            raise Stopped()

    def _move(self, sx: int, sy: int):
        self.mouse.position = (sx, sy)
        if cursor_pos() != (sx, sy):  # rare offset between screens with different scaling
            self.mouse.position = (sx, sy)
        self.expected = cursor_pos()

    def _point(self, inp: dict) -> tuple[int, int] | None:
        if inp.get("screen_xy"):  # already in screen pixels (quick commands)
            return int(inp["screen_xy"][0]), int(inp["screen_xy"][1])
        c = inp.get("coordinate")
        if c is None:
            return None
        return self.screen.to_screen(c[0], c[1])

    def _require_point(self, inp: dict, key: str = "coordinate") -> tuple[int, int]:
        c = inp.get(key)
        if not c or len(c) != 2 or c[0] is None or c[1] is None:
            raise ValueError(f"{key} is missing: give x and y")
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
        """Holds the keys while fn runs. Releases only what was actually pressed,
        even if something fails halfway."""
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
        """Chrome lets the page respond to a shortcut first (Ctrl+L, Ctrl+T …) and moves focus
        afterwards. Text typed right after lands on the page, e.g. in a Google Doc."""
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
        """Releases anything that may be stuck down (called when a task ends)."""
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
        """The task is over: put your pointer back where you had it (unless you took over)."""
        if not self.own_cursor or self.home is None or self.held_buttons:
            return
        if self.expected is not None and math.dist(cursor_pos(), self.expected) <= 12:
            self._move(*self.home)

    # ---- own pointer ----
    def _takeover_check(self):
        if self.expected and math.dist(cursor_pos(), self.expected) > 12:
            self.stop_event.set()  # you moved the mouse: you take over
            raise Stopped()

    def _glide(self, p: tuple[int, int]):
        """Lets Freefall's pointer glide to p (your pointer stays still meanwhile)."""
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
        """The real pointer to p, right before it is needed there."""
        self._glide(p)
        self._move(*p)

    def _park(self):
        """Back to where you had the pointer (after the click has registered)."""
        if self.own_cursor and self.home and not self.held_buttons:
            self._sleep(0.03)
            self._move(*self.home)

    def follow(self, sx: int, sy: int):
        """Dexter moved the real pointer: let Freefall's pointer follow."""
        self.agent_pos = (sx, sy)
        if self.cursor is not None:
            self.cursor.cursor_set(sx, sy)

    # ---- main function ----
    def run(self, name: str, inp: dict) -> str:
        """Runs one member of the computer toolset. Returns text for the tool_result."""
        self._check()
        with self.lock:
            self.busy = True
            self.moving_mouse = name in MOUSE_ACTIONS
            try:
                result = self._dispatch(name, inp or {})
            finally:
                if name != "wait":  # after a wait the screen is already calm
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
                self._sleep(0.015)  # let hover states and hit areas update
            pos = p or cursor_pos()
            self.on_click(*pos)
            self._with_modifiers(inp.get("text"), lambda: self.mouse.click(button, count))
            self._park()
            return "OK"

        if name == "mouse_move":
            # Hovering needs the real pointer, so it stays there until the next action.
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
                            self.stop_event.set()  # you grabbed the mouse in the middle of the drag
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
                self._move(*self.agent_pos)  # press the button where Freefall's pointer is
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
            # Type in chunks so the emergency stop works even on long texts.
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

        raise ValueError(f"Unknown action: {name}")
