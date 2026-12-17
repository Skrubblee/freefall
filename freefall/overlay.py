"""Overlay: a transparent layer over the whole screen that shows what the agent is doing.

- The orb and status bubble at the top (listening / thinking / clicking / done)
- Freefall's own mouse pointer that glides to where it will click
- Boxes with labels when it points something out
- A countdown before sensitive actions

The window is click-through and doesn't show up in the screenshots sent to
the model (WDA_EXCLUDEFROMCAPTURE), so it bothers neither you nor the agent.
"""

from __future__ import annotations

import ctypes
import queue
import tkinter as tk

KEY = "#010203"  # the color that becomes transparent
GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
WDA_EXCLUDEFROMCAPTURE = 0x11

STATE_COLORS = {
    "idle": "#6b7280",
    "listening": "#2563eb",
    "thinking": "#7c3aed",
    "acting": "#ea580c",
    "done": "#16a34a",
    "stopped": "#dc2626",
    "error": "#dc2626",
}


class _Rect:
    def __init__(self, left, top, width, height):
        self.left, self.top, self.width, self.height = left, top, width, height


class Overlay:
    def __init__(self, left: int, top: int, width: int, height: int, primary=None):
        """left/top/width/height: the whole desktop (all screens).
        primary: the primary screen (where the orb sits); it is also active at the start."""
        self.left, self.top, self.width, self.height = left, top, width, height
        self.primary = primary or _Rect(left, top, width, height)
        self.screen = self.primary
        self._is_active = False
        self._closed = False
        self.q: queue.Queue = queue.Queue()
        self.root = tk.Tk()
        self.root.overrideredirect(True)
        self.root.geometry(f"{width}x{height}+{left}+{top}")
        self.root.configure(bg=KEY)
        self.root.attributes("-topmost", True)
        self.root.attributes("-transparentcolor", KEY)
        self.c = tk.Canvas(self.root, bg=KEY, highlightthickness=0, width=width, height=height)
        self.c.pack(fill="both", expand=True)
        self.root.update_idletasks()
        self._make_click_through()
        from .orb import Orb
        p = self.primary
        self.orb = Orb(self.root, p.left, p.top, p.width)
        from .bubble import Bubble
        self.bubble = Bubble(self.root, p.left + p.width // 2, self.orb.bottom + 4)
        from .cursor import AgentCursor
        self.cursor = AgentCursor(self.root)
        self._status_items: list[int] = []
        self._status_job = None
        self._orb_job = None
        self._countdown: list[int] = []
        self.status("Freefall is starting…", "idle")
        self.root.after(30, self._pump)

    def _make_click_through(self):
        user32 = ctypes.windll.user32
        hwnd = user32.GetParent(self.root.winfo_id()) or self.root.winfo_id()
        style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        user32.SetWindowLongW(
            hwnd, GWL_EXSTYLE,
            style | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE,
        )
        # Hides the overlay from screen capture (Windows 10 2004 and later).
        user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)

    # ---- thread-safe API: called from other threads ----
    def post(self, *event):
        self.q.put(event)

    def status(self, text: str | None, state: str = "idle", sub: str | None = None):
        self.post("status", text, state, sub)

    def active(self, on: bool):
        self.post("active", on)

    def set_screen(self, mon):
        """Remembers which screen the agent works on (the countdown is shown there)."""
        self.post("set_screen", mon)

    def ripple(self, sx: int, sy: int):
        """A click ring at (sx, sy), drawn by Freefall's own pointer."""
        self.post("ripple", sx, sy)

    def cursor_glide(self, sx: int, sy: int, seconds: float, start=None):
        self.post("cursor_glide", sx, sy, seconds, start)

    def cursor_set(self, sx: int, sy: int):
        self.post("cursor_set", sx, sy)

    def level(self, value: float):
        """Microphone level 0..1 (the orb grows with your voice). Called often, so no queue."""
        self.orb.audio = value

    def annotate(self, sx: int, sy: int, sw: int, sh: int, label: str, seconds: float = 4):
        self.post("annotate", sx, sy, sw, sh, label, seconds)

    def countdown(self, seconds: int, text: str):
        self.post("countdown", seconds, text)

    def clear_countdown(self):
        self.post("clear_countdown")

    def quit(self):
        self.post("quit")

    def run(self):
        self.root.mainloop()

    # ---- drawing (only in the tk thread) ----
    def _pump(self):
        while not self._closed:
            try:
                ev = self.q.get_nowait()
            except queue.Empty:
                break
            try:
                getattr(self, "_on_" + ev[0])(*ev[1:])
            except Exception as e:  # a broken event must never stop the overlay
                print(f"[overlay] Error in {ev[0]}: {e}")
        if not self._closed:
            self.root.after(10, self._pump)

    def _on_quit(self):
        self._closed = True
        self.orb.close()
        self.bubble.close()
        self.cursor.close()
        self.root.destroy()

    def _on_status(self, text: str | None, state: str, sub: str | None = None):
        """The orb shows the state; the bubble under it only shows for a while when something happens.
        text=None only changes the orb's state. Both the orb and the bubble have their own timers
        that always expire, so nothing can get stuck on the screen."""
        self.orb.set_state(state)
        # The orb: back to rest after a while (longer while the agent works).
        if self._orb_job:
            self.root.after_cancel(self._orb_job)
        orb_delay = {"thinking": 60000, "acting": 60000, "listening": 9000}.get(state, 4000)
        self._orb_job = None if state == "idle" else self.root.after(orb_delay, self._orb_rest)
        if text is None:
            return
        if self._status_job:
            self.root.after_cancel(self._status_job)
            self._status_job = None
        text = " ".join(text.split())
        if sub is None and " – " in text and len(text) <= 80:
            # "Stopped – you're in control" becomes a title + subtitle.
            text, sub = text.split(" – ", 1)
            sub = sub[:1].upper() + sub[1:]
        if not text:
            self.bubble.hide()
            return
        self.bubble.show(text, state, sub)
        # The bubble: reading time by length; during ongoing work it stays until the next step.
        read = 2500 + 45 * len(text + (sub or ""))
        delay = 30000 if state in ("thinking", "acting") else min(max(read, 3000), 9000)
        self._status_job = self.root.after(delay, self._bubble_rest)

    def _bubble_rest(self):
        self._status_job = None
        self.bubble.hide()

    def _orb_rest(self):
        self._orb_job = None
        self.orb.set_state("idle")

    def _on_set_screen(self, mon):
        self.screen = mon
        self._on_active(self._is_active)

    def _on_active(self, on: bool):
        # No frame around the screen anymore: the orb already shows when the agent works.
        self._is_active = on
        if not on:
            self.cursor.finish()

    def _on_ripple(self, sx: int, sy: int):
        self.cursor.pulse(sx, sy)

    def _on_cursor_glide(self, sx: int, sy: int, seconds: float, start=None):
        self.cursor.glide(sx, sy, seconds, start)

    def _on_cursor_set(self, sx: int, sy: int):
        self.cursor.set(sx, sy)

    def _on_annotate(self, sx, sy, sw, sh, label, seconds):
        x, y = sx - self.left, sy - self.top
        rect = self.c.create_rectangle(x, y, x + sw, y + sh, outline="#facc15", width=3)
        t = self.c.create_text(x + 4, y - 14, text=label or " ", anchor="w", fill="#111827",
                               font=("Segoe UI", 11, "bold"))
        items = [rect, t]
        box = self.c.bbox(t)
        if box:
            bx0, by0, bx1, by1 = box
            items.append(self.c.create_rectangle(bx0 - 4, by0 - 2, bx1 + 4, by1 + 2,
                                                 fill="#facc15", outline="#facc15"))
            self.c.tag_raise(t)
        self.root.after(int(seconds * 1000), lambda: [self.c.delete(i) for i in items])

    def _on_countdown(self, seconds: int, text: str):
        self._on_clear_countdown()
        cx = self.screen.left - self.left + self.screen.width // 2
        cy = self.screen.top - self.top + self.screen.height // 2

        def tick(n):
            for i in self._countdown:
                self.c.delete(i)
            self._countdown = []
            if n <= 0:
                return
            msg = f"{text}\nGoing ahead in {n} s – move the mouse or press Esc twice to cancel"
            t = self.c.create_text(cx, cy, text=msg, fill="#ffffff", justify="center",
                                   font=("Segoe UI", 16, "bold"))
            x0, y0, x1, y1 = self.c.bbox(t)
            bg = self.c.create_rectangle(x0 - 24, y0 - 18, x1 + 24, y1 + 18, fill="#111827",
                                         outline="#dc2626", width=3)
            self.c.tag_raise(t)
            self._countdown = [bg, t]
            self._countdown_job = self.root.after(1000, tick, n - 1)

        tick(seconds)

    def _on_clear_countdown(self):
        job = getattr(self, "_countdown_job", None)
        if job:
            self.root.after_cancel(job)
            self._countdown_job = None
        for i in self._countdown:
            self.c.delete(i)
        self._countdown = []
