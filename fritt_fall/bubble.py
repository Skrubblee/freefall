"""Statusbubblan under orben: mörkt glas med mjuk skugga, en lysande statusikon
och text som tonar in och glider ned.

Ritas med PIL och visas i ett eget lagrat fönster med genomskinlighet per pixel,
precis som orben. Den går att klicka igenom och syns inte i skärmbilderna.
"""

from __future__ import annotations

import math
import time
import tkinter as tk

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .orb import (GWL_EXSTYLE, WDA_EXCLUDEFROMCAPTURE, WS_EX_LAYERED, WS_EX_NOACTIVATE,
                  WS_EX_TOOLWINDOW, WS_EX_TRANSPARENT, _LayeredSurface, user32)

W, H = 700, 110  # fönstrets storlek, inklusive skugga
MAX_TEXT_W = 460  # textens bredd innan den bryts
PAD = 16  # plats för skuggan runt bubblan
SS = 3  # översampling för mjuka kanter

# Färg för ikon och glöd per läge.
ACCENT = {
    "idle": (148, 163, 184),
    "listening": (56, 189, 248),
    "thinking": (129, 140, 248),
    "acting": (14, 165, 233),
    "done": (94, 234, 212),
    "stopped": (251, 113, 133),
    "error": (251, 113, 133),
    "hint": (253, 230, 138),
}


def _quotes(text: str) -> str:
    """Raka citattecken blir svenska: ”så här”."""
    out, n = [], 0
    for ch in text:
        if ch == '"':
            out.append("”")
            n += 1
        else:
            out.append(ch)
    return "".join(out)


def _font(size: int, weight: str = "Semibold"):
    for name in ("SegUIVar.ttf", "seguisb.ttf", "segoeui.ttf"):
        try:
            f = ImageFont.truetype(name, size)
            if name == "SegUIVar.ttf":
                try:
                    f.set_variation_by_name(weight)
                except Exception:
                    pass
            return f
        except OSError:
            continue
    return ImageFont.load_default(size)


def _wrap(text: str, font, width: int, max_lines: int = 2) -> list[str]:
    words, lines, line = text.split(), [], ""
    for w in words:
        test = f"{line} {w}".strip()
        if font.getlength(test) <= width:
            line = test
        else:
            if line:
                lines.append(line)
            line = w
        if len(lines) == max_lines:
            break
    if line and len(lines) < max_lines:
        lines.append(line)
    shown = " ".join(lines)
    if len(shown) < len(" ".join(words)):  # för lång: avsluta med …
        last = lines[-1]
        while last and font.getlength(last + "…") > width:
            last = last[:-1].rstrip()
        lines[-1] = last + "…"
    return lines


def render(text: str, state: str, sub: str | None = None) -> Image.Image:
    """Ritar en liten, diskret pill (med skugga) som en RGBA-bild på W x H.
    sub är en valfri andra rad i dämpad färg."""
    accent = ACCENT.get(state, ACCENT["idle"])
    font = _font(13, "Semibold")
    sub_font = _font(12, "Regular")
    lines = _wrap(_quotes(" ".join(text.split())), font, MAX_TEXT_W)
    sub_lines = _wrap(_quotes(" ".join(sub.split())), sub_font, MAX_TEXT_W, 1) if sub else []
    line_h, sub_h = 18, 16
    dot = 7
    text_w = max([font.getlength(line) for line in lines] +
                 [sub_font.getlength(line) for line in sub_lines])
    bw = int(14 + dot + 9 + text_w + 16)
    content_h = line_h * len(lines) + sub_h * len(sub_lines)
    bh = int(max(30, 7 * 2 + content_h))
    x0, y0 = (W - bw) // 2, PAD
    radius = min(bh // 2, 15)

    out = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    # Mjuk, låg skugga.
    shadow = Image.new("L", (W, H), 0)
    ImageDraw.Draw(shadow).rounded_rectangle([x0 + 3, y0 + 5, x0 + bw - 3, y0 + bh + 3],
                                             radius=radius, fill=90)
    out.paste(Image.new("RGBA", (W, H), (2, 6, 23, 255)), (0, 0),
              shadow.filter(ImageFilter.GaussianBlur(9)))

    # Glaset, översamplat för mjuka hörn.
    big = Image.new("RGBA", (bw * SS, bh * SS), (0, 0, 0, 0))
    bd = ImageDraw.Draw(big)
    bd.rounded_rectangle([0, 0, bw * SS - 1, bh * SS - 1], radius=radius * SS,
                         fill=(17, 20, 28, 205), outline=(255, 255, 255, 30), width=SS)
    # Statusprick med liten glöd.
    cx, cy, r = (14 + dot / 2) * SS, (7 + line_h / 2) * SS if sub_lines else bh * SS / 2, dot / 2 * SS
    halo = Image.new("L", big.size, 0)
    ImageDraw.Draw(halo).ellipse([cx - r * 2.2, cy - r * 2.2, cx + r * 2.2, cy + r * 2.2], fill=110)
    halo = halo.filter(ImageFilter.GaussianBlur(3 * SS))
    big.alpha_composite(Image.merge("RGBA", (*[Image.new("L", big.size, c) for c in accent], halo)))
    ImageDraw.Draw(big).ellipse([cx - r, cy - r, cx + r, cy + r], fill=accent + (255,))
    out.alpha_composite(big.resize((bw, bh), Image.LANCZOS), (x0, y0))

    d = ImageDraw.Draw(out)
    tx = x0 + 14 + dot + 9
    ty = y0 + (bh - content_h) / 2 - 1
    for i, line in enumerate(lines):
        d.text((tx, ty + i * line_h), line, font=font, fill=(236, 240, 245, 255))
    for i, line in enumerate(sub_lines):
        d.text((tx, ty + line_h * len(lines) + i * sub_h), line, font=sub_font,
               fill=(148, 156, 170, 255))
    return out


class Bubble:
    """Visar statusbubblan centrerad under orben, med mjuk in- och uttoning."""

    def __init__(self, root: tk.Tk, center_x: int, top_y: int):
        self.root = root
        self.x = center_x - W // 2
        self.y = top_y - PAD
        self.win = tk.Toplevel(root)
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        self.win.geometry(f"{W}x{H}+{self.x}+{self.y}")
        self.win.update_idletasks()
        self.hwnd = user32.GetParent(self.win.winfo_id()) or self.win.winfo_id()
        style = user32.GetWindowLongW(self.hwnd, GWL_EXSTYLE)
        user32.SetWindowLongW(self.hwnd, GWL_EXSTYLE, style | WS_EX_LAYERED | WS_EX_TRANSPARENT
                              | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE)
        user32.SetWindowDisplayAffinity(self.hwnd, WDA_EXCLUDEFROMCAPTURE)
        self.surface = _LayeredSurface(W, H)
        self.img: np.ndarray | None = None  # aktuell bild, RGBA
        self.shown = 0.0  # 0 = dold, 1 = helt synlig
        self.target = 0.0
        self.key: tuple | None = None
        self._job = None
        self._push(0.0)

    def show(self, text: str, state: str, sub: str | None = None):
        key = (" ".join(text.split()), state, sub)
        if key == self.key and self.target == 1.0:
            return
        replacing = self.shown > 0.5
        self.key = key
        self.img = np.asarray(render(*key), dtype=np.float32)
        self.target = 1.0
        if replacing:  # byt text direkt, med en kort puls i stället för ny inglidning
            self.shown = 0.82
        self._animate()

    def hide(self):
        self.target = 0.0
        self.key = None
        self._animate()

    def _push(self, t: float):
        if self.surface.hdc is None:
            return
        if self.img is None or t <= 0.001:
            frame = np.zeros((H, W, 4), np.uint8)
        else:
            frame = self.img.copy()
            frame[..., 3] *= t
            frame = frame.astype(np.uint8)
        ease = 1 - (1 - t) ** 3
        dy = int(round((1 - ease) * -6))  # glider ned 6 px när den tonar in
        self.surface.push(self.hwnd, Image.fromarray(frame, "RGBA"), self.x, self.y + dy)

    def _animate(self):
        if self._job:
            self.root.after_cancel(self._job)
            self._job = None
        step = 0.16 if self.target > self.shown else 0.11
        if abs(self.target - self.shown) <= step:
            self.shown = self.target
        else:
            self.shown += math.copysign(step, self.target - self.shown)
        self._push(self.shown)
        if self.shown != self.target:
            self._job = self.root.after(16, self._animate)

    def close(self):
        if self._job:
            self.root.after_cancel(self._job)
        self.surface.close()
