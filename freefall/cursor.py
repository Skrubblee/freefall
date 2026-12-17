"""Freefall's own mouse pointer: a sky-blue pointer with a name tag that glides to where the agent will click.

Windows only has one real mouse pointer. This pointer is a separate transparent window
that shows where Freefall is working, while your real pointer stays where you left it.
Right at a click the real pointer jumps there, clicks and jumps back
(see actions.Executor). The window is click-through and doesn't show up in the screenshots.
"""

from __future__ import annotations

import time
import tkinter as tk

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from .bubble import _font
from .orb import (GWL_EXSTYLE, WDA_EXCLUDEFROMCAPTURE, WS_EX_LAYERED, WS_EX_NOACTIVATE,
                  WS_EX_TOOLWINDOW, WS_EX_TRANSPARENT, _LayeredSurface, user32)

W, H = 150, 86  # the window
TX, TY = 34, 28  # the pointer tip in the window (room around it for the click ring)
SS = 4
TOP, BOTTOM = (125, 211, 252), (37, 99, 235)  # sky blue -> deep blue
LABEL = "Claude"


def _sprite() -> np.ndarray:
    """Draws the pointer and the name tag once (RGBA, not premultiplied)."""
    big = Image.new("RGBA", (W * SS, H * SS), (0, 0, 0, 0))
    k = 21 * SS  # the pointer's height
    ox, oy = TX * SS, TY * SS
    shape = [(0, 0), (0, 0.98), (0.26, 0.74), (0.44, 1.12), (0.6, 1.05), (0.43, 0.68), (0.76, 0.66)]
    pts = [(ox + x * k, oy + y * k) for x, y in shape]

    # Shadow.
    sh = Image.new("L", big.size, 0)
    ImageDraw.Draw(sh).polygon([(x + 1.5 * SS, y + 2.5 * SS) for x, y in pts], fill=120)
    sh = sh.filter(ImageFilter.GaussianBlur(3 * SS))
    big.paste(Image.new("RGBA", big.size, (0, 0, 0, 255)), (0, 0), sh)

    # White outline and a gradient-filled body.
    edge = Image.new("L", big.size, 0)
    ImageDraw.Draw(edge).polygon(pts, fill=255)
    edge = edge.filter(ImageFilter.MaxFilter(2 * int(1.6 * SS) + 1))
    big.paste(Image.new("RGBA", big.size, (255, 255, 255, 255)), (0, 0), edge)
    body = Image.new("L", big.size, 0)
    ImageDraw.Draw(body).polygon(pts, fill=255)
    t = np.clip((np.arange(H * SS, dtype=np.float32) - oy) / (k * 1.1), 0, 1)[:, None, None]
    grad = (np.array(TOP, np.float32) * (1 - t) + np.array(BOTTOM, np.float32) * t)
    grad = np.repeat(grad, W * SS, axis=1).astype(np.uint8)
    big.paste(Image.fromarray(grad, "RGB").convert("RGBA"), (0, 0), body)

    # Name tag below and to the right of the pointer.
    font = _font(11 * SS, "Semibold")
    tw = font.getlength(LABEL)
    lx, ly = ox + 0.62 * k, oy + 0.98 * k
    lw, lh = tw + 16 * SS, 19 * SS
    d = ImageDraw.Draw(big)
    d.rounded_rectangle([lx, ly, lx + lw, ly + lh], radius=lh / 2, fill=(37, 99, 235, 235))
    grad2 = Image.new("RGBA", big.size, (0, 0, 0, 0))
    gd = ImageDraw.Draw(grad2)
    gd.rounded_rectangle([lx, ly, lx + lw * 0.6, ly + lh], radius=lh / 2, fill=TOP + (235,))
    grad2 = grad2.filter(ImageFilter.GaussianBlur(5 * SS))
    mask = Image.new("L", big.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle([lx, ly, lx + lw, ly + lh], radius=lh / 2, fill=255)
    big.paste(grad2, (0, 0), Image.fromarray(np.minimum(np.asarray(mask),
                                                        np.asarray(grad2.getchannel("A")))))
    d.text((lx + 8 * SS, ly + lh / 2), LABEL, font=font, fill=(255, 255, 255, 255), anchor="lm")
    return np.asarray(big.resize((W, H), Image.LANCZOS), dtype=np.float32)


class AgentCursor:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.win = tk.Toplevel(root)
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        self.win.geometry(f"{W}x{H}+-32000+-32000")
        self.win.update_idletasks()
        self.hwnd = user32.GetParent(self.win.winfo_id()) or self.win.winfo_id()
        style = user32.GetWindowLongW(self.hwnd, GWL_EXSTYLE)
        user32.SetWindowLongW(self.hwnd, GWL_EXSTYLE, style | WS_EX_LAYERED | WS_EX_TRANSPARENT
                              | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE)
        user32.SetWindowDisplayAffinity(self.hwnd, WDA_EXCLUDEFROMCAPTURE)
        self.surface = _LayeredSurface(W, H)
        self.sprite = _sprite()
        yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
        self._d = np.sqrt((xx - TX) ** 2 + (yy - TY) ** 2)
        self.pos: tuple[float, float] | None = None  # the tip's screen position
        self.alpha = 0.0
        self.ring = None  # (start time) of the click ring
        self._glide = None  # (from, to, start, duration)
        self._fade_job = None
        self._job = None

    # ---- called in the tk thread ----
    def glide(self, x: int, y: int, dur: float, start: tuple[int, int] | None = None):
        self._cancel_fade()
        if self.pos is None or self.alpha <= 0.01:
            self.pos = start or (x, y)  # appears where your pointer is and glides off
        self._glide = (self.pos, (x, y), time.perf_counter(), max(dur, 0.001))
        self._animate()

    def set(self, x: int, y: int):
        self._cancel_fade()
        self._glide = None
        self.pos = (x, y)
        self.alpha = 1.0
        self._draw()

    def pulse(self, x: int, y: int):
        self._cancel_fade()
        if self._glide is None:
            self.pos = (x, y)
        self.alpha = 1.0
        self.ring = time.perf_counter()
        self._animate()

    def finish(self):
        """The task is done: fade the pointer out after a short while."""
        self._cancel_fade()
        self._fade_job = self.root.after(900, self._fade)

    def close(self):
        self._cancel_fade()
        if self._job:
            self.root.after_cancel(self._job)
        self.surface.close()

    # ---- intern ----
    def _cancel_fade(self):
        if self._fade_job:
            self.root.after_cancel(self._fade_job)
            self._fade_job = None

    def _fade(self):
        self._fade_job = None
        self.alpha -= 0.12
        if self.alpha <= 0:
            self.alpha = 0.0
            self.pos = None
            self._draw()
            return
        self._draw()
        self._fade_job = self.root.after(16, self._fade)

    def _animate(self):
        if self._job:
            self.root.after_cancel(self._job)
            self._job = None
        now = time.perf_counter()
        busy = False
        self.alpha = min(1.0, self.alpha + 0.25)
        if self.alpha < 1.0:
            busy = True
        if self._glide:
            (x0, y0), (x1, y1), t0, dur = self._glide
            u = min(1.0, (now - t0) / dur)
            e = 4 * u ** 3 if u < 0.5 else 1 - (-2 * u + 2) ** 3 / 2  # soft start and stop
            self.pos = (x0 + (x1 - x0) * e, y0 + (y1 - y0) * e)
            if u >= 1.0:
                self._glide = None
            else:
                busy = True
        if self.ring is not None:
            if now - self.ring > 0.32:
                self.ring = None
            else:
                busy = True
        self._draw()
        if busy:
            self._job = self.root.after(12, self._animate)

    def _draw(self):
        if self.surface.hdc is None:
            return
        if self.pos is None or self.alpha <= 0:
            self.surface.push(self.hwnd, Image.new("RGBA", (W, H)), -32000, -32000)
            return
        img = self.sprite
        if self.ring is not None:
            p = min(1.0, (time.perf_counter() - self.ring) / 0.32)
            r = 5 + 20 * (1 - (1 - p) ** 2)
            ring = np.clip(1.6 - np.abs(self._d - r), 0, 1) * (1 - p) * 0.9
            ring += np.exp(-(self._d / (7 + 6 * p)) ** 2) * (1 - p) * 0.35  # a small flash at the tip
            img = img.copy()
            under = np.clip(ring - img[..., 3] / 255, 0, 1)  # the ring is drawn under the pointer
            col = np.array(TOP, np.float32)
            a0 = img[..., 3:4] / 255
            img[..., :3] = (img[..., :3] * a0 + col * under[..., None]) / np.maximum(a0 + under[..., None], 1e-4)
            img[..., 3] = np.clip((a0[..., 0] + under) * 255, 0, 255)
        if self.alpha < 1.0:
            img = img.copy()
            img[..., 3] *= self.alpha
        x, y = self.pos
        self.surface.push(self.hwnd, Image.fromarray(img.astype(np.uint8), "RGBA"),
                          int(round(x)) - TX, int(round(y)) - TY)
