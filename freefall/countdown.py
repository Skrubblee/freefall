"""The countdown before a sensitive action: a dark glass card in the sky theme.

A sky-blue ring drains smoothly around the seconds left, next to what Freefall is about to
do and how to cancel. Like the orb and the bubble, it is a layered window with per-pixel
transparency that is click-through and hidden from the screenshots sent to the model.
"""

from __future__ import annotations

import math
import time
import tkinter as tk

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from .bubble import _font, _quotes, _wrap
from .orb import (GWL_EXSTYLE, WDA_EXCLUDEFROMCAPTURE, WS_EX_LAYERED, WS_EX_NOACTIVATE,
                  WS_EX_TOOLWINDOW, WS_EX_TRANSPARENT, _LayeredSurface, user32)

W, H = 620, 190  # window size, including the shadow
PAD = 24  # room for the shadow
SS = 3  # supersampling for the ring
RING_R, RING_W = 34, 5
SKY, DEEP = np.array((125, 211, 252), np.float32), np.array((37, 99, 235), np.float32)
WARM = np.array((253, 186, 116), np.float32)  # the last second turns softly warm
TEXT_W = W - 2 * PAD - (22 + 2 * RING_R + 26) - 30  # widest the title may get


def card(text: str) -> tuple[Image.Image, tuple[int, int, int, int]]:
    """The static part: glass card, title and the cancel hint. Returns the image and the card box."""
    title_f, label_f = _font(17, "Semibold"), _font(11, "Semibold")
    sub_f, key_f = _font(13, "Regular"), _font(11, "Semibold")
    lines = _wrap(_quotes(" ".join(text.split())), title_f, TEXT_W, 2)
    parts = ("Move the mouse or press ", "Esc", "Esc", " to cancel")
    key_w = key_f.getlength("Esc") + 12
    sub_w = sum(key_w + 4 if p == "Esc" else sub_f.getlength(p) for p in parts)
    label_h, line_h, sub_h = 18, 23, 26
    content_h = label_h + line_h * len(lines) + 8 + sub_h
    content_w = max([title_f.getlength(line) for line in lines] + [sub_w])
    cw = int(min(W - 2 * PAD, max(380, 22 + 2 * RING_R + 26 + content_w + 30)))
    ch = max(2 * RING_R + 44, content_h + 36)
    x0 = (W - cw) // 2
    x0, y0, x1, y1 = x0, (H - ch) // 2, x0 + cw, (H - ch) // 2 + ch

    out = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    shadow = Image.new("L", (W, H), 0)
    ImageDraw.Draw(shadow).rounded_rectangle([x0 + 6, y0 + 10, x1 - 6, y1 + 6], radius=22, fill=120)
    out.paste(Image.new("RGBA", (W, H), (2, 6, 23, 255)), (0, 0), shadow.filter(ImageFilter.GaussianBlur(14)))

    big = Image.new("RGBA", (cw * SS, ch * SS), (0, 0, 0, 0))
    ImageDraw.Draw(big).rounded_rectangle([0, 0, big.width - 1, big.height - 1], radius=22 * SS,
                                          fill=(15, 20, 32, 232), outline=(255, 255, 255, 34), width=SS)
    glass = big.resize((cw, ch), Image.LANCZOS)
    # A soft sky glow behind the ring, fading smoothly into the glass.
    yy, xx = np.mgrid[0:ch, 0:cw].astype(np.float32)
    g = np.exp(-(((xx - 22 - RING_R) ** 2 + (yy - ch / 2) ** 2) / (2 * 55 ** 2))) * 0.22
    a = np.asarray(glass).astype(np.float32)
    inside = a[..., 3:4] / 255
    a[..., :3] = a[..., :3] * (1 - g[..., None]) + np.array((56, 189, 248.)) * g[..., None]
    a[..., 3:4] = np.maximum(a[..., 3:4], 0) * (inside > 0)
    out.alpha_composite(Image.fromarray(np.clip(a, 0, 255).astype(np.uint8), "RGBA"), (x0, y0))

    fg = Image.new("RGBA", (W, H), (0, 0, 0, 0))  # text on its own layer, so edges blend
    d = ImageDraw.Draw(fg)
    tx = x0 + 22 + 2 * RING_R + 26
    ty = y0 + (ch - content_h) // 2
    d.text((tx, ty), "ABOUT TO", font=label_f, fill=(125, 211, 252, 255))
    ty += label_h
    for i, line in enumerate(lines):
        d.text((tx, ty + i * line_h), line, font=title_f, fill=(241, 245, 249, 255))
    ty += line_h * len(lines) + 8
    x = tx
    for part in parts:  # "Move the mouse or press [Esc][Esc] to cancel", with little keycaps
        if part == "Esc":
            d.rounded_rectangle([x, ty - 1, x + key_w, ty + 19], radius=5, fill=(255, 255, 255, 26),
                                outline=(255, 255, 255, 70))
            d.text((x + key_w / 2, ty + 9), "Esc", font=key_f, fill=(226, 232, 240, 255), anchor="mm")
            x += key_w + 4
        else:
            d.text((x, ty + 1), part, font=sub_f, fill=(148, 163, 184, 255))
            x += sub_f.getlength(part)
    out.alpha_composite(fg)
    return out, (x0, y0, x1, y1)


def ring(left: float, total: float, pulse: float) -> Image.Image:
    """The draining ring with the number of seconds in the middle (RGBA, 2*R+24 square)."""
    size = 2 * RING_R + 24
    big = Image.new("RGBA", (size * SS, size * SS), (0, 0, 0, 0))
    c = size * SS / 2
    r = RING_R * SS
    d = ImageDraw.Draw(big)
    d.ellipse([c - r, c - r, c + r, c + r], outline=(255, 255, 255, 32), width=RING_W * SS)
    frac = max(0.0, min(1.0, left / total)) if total > 0 else 0.0
    warm = min(1.0, max(0.0, 1.0 - left) * 2)  # 0 until the last second
    arc = Image.new("RGBA", big.size, (0, 0, 0, 0))
    ad = ImageDraw.Draw(arc)
    steps = max(1, int(90 * frac))
    for i in range(steps):  # gradient along the arc: sky blue -> deep blue
        a0 = -90 + 360 * frac * i / steps
        a1 = -90 + 360 * frac * (i + 1) / steps + 0.6
        u = i / max(steps - 1, 1)
        col = SKY * (1 - u) + DEEP * u
        col = col * (1 - warm) + WARM * warm
        ad.arc([c - r, c - r, c + r, c + r], a0, a1, fill=tuple(int(v) for v in col) + (255,),
               width=RING_W * SS)
    if frac > 0:  # round cap at the moving end
        ang = math.radians(-90 + 360 * frac)
        ex, ey = c + (r - RING_W * SS / 2) * math.cos(ang), c + (r - RING_W * SS / 2) * math.sin(ang)
        cr = RING_W * SS / 2
        col = DEEP * (1 - warm) + WARM * warm
        ad.ellipse([ex - cr, ey - cr, ex + cr, ey + cr], fill=tuple(int(v) for v in col) + (255,))
    glow = arc.filter(ImageFilter.GaussianBlur(5 * SS))
    big.alpha_composite(glow)
    big.alpha_composite(arc)
    n = max(0, math.ceil(left - 1e-6))
    f = _font(int(30 * SS * (1 + 0.12 * pulse)), "Semibold")
    d = ImageDraw.Draw(big)
    d.text((c, c + SS), str(n), font=f, fill=(255, 255, 255, 255), anchor="mm")
    return big.resize((size, size), Image.LANCZOS)


class Countdown:
    """Shows the countdown card centered on a screen, animating at about 60 fps."""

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
        self.base: Image.Image | None = None
        self.box = (0, 0, 0, 0)
        self.total = 0.0
        self.t0 = 0.0
        self.shown = 0.0
        self.target = 0.0
        self.x = self.y = -32000
        self._job = None
        self._last_n = None
        self._pulse_t = 0.0

    def start(self, center_x: int, center_y: int, seconds: float, text: str):
        self.base, self.box = card(text)
        self.x, self.y = center_x - W // 2, center_y - H // 2
        self.total, self.t0 = float(seconds), time.monotonic()
        self.target, self._last_n = 1.0, None
        self._tick()

    def stop(self):
        self.target = 0.0
        if self.base is not None:
            self._tick()

    def _frame(self, now: float) -> Image.Image:
        left = self.total - (now - self.t0)
        n = math.ceil(max(left, 0) - 1e-6)
        if n != self._last_n:
            self._last_n, self._pulse_t = n, now
        pulse = max(0.0, 1 - (now - self._pulse_t) / 0.25)
        img = self.base.copy()
        rg = ring(max(left, 0.0), self.total, pulse)
        x0, y0, x1, y1 = self.box
        img.alpha_composite(rg, (x0 + 22 - 12, (y0 + y1) // 2 - rg.height // 2))
        return img

    def _tick(self):
        if self._job:
            self.root.after_cancel(self._job)
            self._job = None
        if self.surface.hdc is None or self.base is None:
            return
        now = time.monotonic()
        step = 0.12 if self.target > self.shown else 0.16
        self.shown = self.target if abs(self.target - self.shown) <= step else \
            self.shown + math.copysign(step, self.target - self.shown)
        if self.shown <= 0.001:
            self.surface.push(self.hwnd, Image.new("RGBA", (W, H), (0, 0, 0, 0)), -32000, -32000)
            self.base = None
            return
        img = self._frame(now)
        if self.shown < 1:
            a = np.asarray(img).copy()
            a[..., 3] = (a[..., 3].astype(np.float32) * self.shown).astype(np.uint8)
            img = Image.fromarray(a, "RGBA")
        ease = 1 - (1 - self.shown) ** 3
        dy = int(round((1 - ease) * 10))  # rises 10 px while fading in
        self.surface.push(self.hwnd, img, self.x, self.y + dy)
        if now - self.t0 > self.total + 2.0:  # never left on screen if nobody clears it
            self.target = 0.0
        self._job = self.root.after(16, self._tick)

    def close(self):
        if self._job:
            self.root.after_cancel(self._job)
            self._job = None
        self.surface.close()
