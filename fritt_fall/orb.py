"""Orben: en levande, böljande bubbla högst upp på skärmen med himmelsfärger som flyter runt inuti.

- Vilar: osynlig. Den tonar fram när du pratar med den eller när den jobbar.
- Allt i himmelstema: blått och vitt som flyter runt som moln.
- Lyssnar: växer i takt med din röst. Tänker: snurrar snabbare.
- Stoppad/fel: en svag röd ton.

Ritas med numpy och visas som ett lagrat fönster med äkta genomskinlighet per pixel
(UpdateLayeredWindow). Fönstret går att klicka igenom och syns inte i skärmbilderna
som skickas till modellen.
"""

from __future__ import annotations

import ctypes
import math
import time
import tkinter as tk
from ctypes import wintypes

import numpy as np
from PIL import Image

SIZE = 120  # fönstrets storlek i pixlar, inklusive glöd
CY = 50  # kulans mittpunkt (y) i fönstret

# Tre färger som flyter runt inuti kulan, per läge.
PALETTES = {  # himmelstema: blått och vitt som moln, oavsett läge
    "idle": ((224, 242, 254), (147, 197, 253), (186, 230, 253)),
    "listening": ((255, 255, 255), (56, 189, 248), (59, 130, 246)),
    "thinking": ((224, 231, 255), (96, 165, 250), (129, 140, 248)),
    "acting": ((240, 249, 255), (14, 165, 233), (37, 99, 235)),
    "done": ((240, 253, 250), (125, 211, 252), (94, 234, 212)),
    "hint": ((255, 255, 255), (147, 197, 253), (253, 230, 138)),
    "stopped": ((255, 241, 242), (251, 113, 133), (147, 197, 253)),
    "error": ((255, 241, 242), (251, 113, 133), (147, 197, 253)),
}
# Hur snabbt färgerna snurrar.
SPEED = {"idle": 0.35, "listening": 0.9, "thinking": 2.4, "acting": 1.6, "done": 0.6,
         "hint": 0.8, "stopped": 0.4, "error": 0.4}

# ---- Win32 ----
user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
WDA_EXCLUDEFROMCAPTURE = 0x11
ULW_ALPHA = 2


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [("BlendOp", ctypes.c_byte), ("BlendFlags", ctypes.c_byte),
                ("SourceConstantAlpha", ctypes.c_ubyte), ("AlphaFormat", ctypes.c_byte)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG),
                ("biHeight", wintypes.LONG), ("biPlanes", wintypes.WORD),
                ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
                ("biClrImportant", wintypes.DWORD)]


user32.GetDC.argtypes = [wintypes.HWND]
user32.GetDC.restype = wintypes.HDC
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
user32.GetParent.argtypes = [wintypes.HWND]
user32.GetParent.restype = wintypes.HWND
user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.LONG]
user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
user32.UpdateLayeredWindow.argtypes = [
    wintypes.HWND, wintypes.HDC, ctypes.POINTER(wintypes.POINT), ctypes.POINTER(wintypes.SIZE),
    wintypes.HDC, ctypes.POINTER(wintypes.POINT), wintypes.DWORD,
    ctypes.POINTER(BLENDFUNCTION), wintypes.DWORD]
gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
gdi32.CreateCompatibleDC.restype = wintypes.HDC
gdi32.CreateDIBSection.argtypes = [wintypes.HDC, ctypes.c_void_p, wintypes.UINT,
                                   ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD]
gdi32.CreateDIBSection.restype = wintypes.HBITMAP
gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
gdi32.SelectObject.restype = wintypes.HGDIOBJ
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
gdi32.DeleteDC.argtypes = [wintypes.HDC]


class _LayeredSurface:
    """En återanvänd DIB-yta för UpdateLayeredWindow (skapas en gång, inte per bildruta)."""

    def __init__(self, w: int, h: int):
        self.w, self.h = w, h
        self.hdc = gdi32.CreateCompatibleDC(None)
        bmi = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
        self.bits = ctypes.c_void_p()
        self.hbmp = gdi32.CreateDIBSection(self.hdc, ctypes.byref(bmi), 0,
                                           ctypes.byref(self.bits), None, 0)
        self.old = gdi32.SelectObject(self.hdc, self.hbmp)

    def push(self, hwnd, img: Image.Image, x: int, y: int):
        """Visar en RGBA-bild i ett lagrat fönster med genomskinlighet per pixel."""
        import numpy as np
        arr = np.asarray(img, dtype=np.uint16)
        alpha = arr[..., 3:4]
        # Förmultiplicera färgerna med alfa, som UpdateLayeredWindow kräver.
        rgb = (arr[..., :3] * alpha // 255).astype(np.uint8)
        data = np.dstack([rgb[..., 2], rgb[..., 1], rgb[..., 0],
                          arr[..., 3].astype(np.uint8)]).tobytes()
        ctypes.memmove(self.bits, data, len(data))
        blend = BLENDFUNCTION(0, 0, 255, 1)
        user32.UpdateLayeredWindow(hwnd, None, ctypes.byref(wintypes.POINT(x, y)),
                                   ctypes.byref(wintypes.SIZE(self.w, self.h)), self.hdc,
                                   ctypes.byref(wintypes.POINT(0, 0)), 0, ctypes.byref(blend),
                                   ULW_ALPHA)

    def close(self):
        if self.hdc:
            gdi32.SelectObject(self.hdc, self.old)
            gdi32.DeleteObject(self.hbmp)
            gdi32.DeleteDC(self.hdc)
            self.hdc = None


class Orb:
    def __init__(self, root: tk.Tk, screen_left: int, screen_top: int, screen_width: int):
        self.root = root
        self.win = tk.Toplevel(root)
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        self.x = screen_left + screen_width // 2 - SIZE // 2
        self.y = screen_top
        self.win.geometry(f"{SIZE}x{SIZE}+{self.x}+{self.y}")
        self.win.update_idletasks()
        self.hwnd = user32.GetParent(self.win.winfo_id()) or self.win.winfo_id()
        style = user32.GetWindowLongW(self.hwnd, GWL_EXSTYLE)
        user32.SetWindowLongW(self.hwnd, GWL_EXSTYLE, style | WS_EX_LAYERED | WS_EX_TRANSPARENT
                              | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE)
        user32.SetWindowDisplayAffinity(self.hwnd, WDA_EXCLUDEFROMCAPTURE)

        yy, xx = np.mgrid[0:SIZE, 0:SIZE].astype(np.float32)
        self._dx, self._dy = xx - SIZE / 2 + 0.5, yy - CY + 0.5
        self._dist = np.sqrt(self._dx ** 2 + self._dy ** 2)
        self._theta = np.arctan2(self._dy, self._dx)
        self.state = "idle"
        self.level = 0.0  # 0 = vilar, 1 = vaken (tonar mjukt mellan)
        self.audio = 0.0  # mikrofonnivå 0..1, sätts från röst-tråden
        self._audio_s = 0.0
        self.mix = np.array(PALETTES["idle"], np.float32)
        self._phase = 0.0
        self._last = time.time()
        self._surface = _LayeredSurface(SIZE, SIZE)
        self._hidden = False
        self._t0 = time.time()
        self._tick()

    @property
    def bottom(self) -> int:
        return self.y + CY + 34

    def set_state(self, state: str):
        self.state = state if state in PALETTES else "idle"

    # ---- animation ----
    def _tick(self):
        if self._surface.hdc is None:
            return  # stängd
        now = time.time()
        dt, self._last = min(now - self._last, 0.25), now
        target = 0.0 if self.state == "idle" else 1.0
        self.level += (target - self.level) * min(1.0, dt * 7)
        self.mix += (np.array(PALETTES[self.state], np.float32) - self.mix) * min(1.0, dt * 6)
        self._phase += dt * SPEED[self.state]
        a = self.audio if self.state == "listening" else 0.0
        self._audio_s += (a - self._audio_s) * (0.5 if a > self._audio_s else 0.15)
        hidden = self.state == "idle" and self.level < 0.01
        if not (hidden and self._hidden):  # osynlig: rita bara en tom bild en gång
            self._surface.push(self.hwnd, Image.fromarray(self._render(now - self._t0), "RGBA"),
                               self.x, self.y)
        self._hidden = hidden
        self.root.after(200 if hidden else 33, self._tick)

    def close(self):
        self._surface.close()

    def _render(self, t: float) -> np.ndarray:
        lv, ph = self.level, self._phase
        # Radie: liten när den vilar, större när den är vaken, andas och följer rösten.
        r = (13 + 9 * lv) * (1 + (0.02 + 0.03 * lv) * math.sin(t * 2.2)) * (1 + 0.28 * self._audio_s)
        d, dx, dy = self._dist, self._dx, self._dy
        # Den levande bubbelformen: kanten böljar mjukt runt om, mer när den är vaken.
        wob = 0.03 + 0.06 * lv
        th = self._theta
        rr = r * (1 + wob * np.sin(6 * th + t * 1.3) + wob * 0.5 * np.sin(3 * th - t * 0.9))

        # Färgerna inuti: tre mjuka fläckar som kretsar på olika banor.
        col = np.zeros((SIZE, SIZE, 3), np.float32)
        wsum = np.full((SIZE, SIZE), 1e-4, np.float32)
        for i, c in enumerate(self.mix):
            ang = ph * (1.0 + 0.35 * i) + i * 2.1
            bx = math.cos(ang) * r * 0.62
            by = math.sin(ang * (1.0 + 0.2 * i)) * r * 0.55
            w = np.exp(-((dx - bx) ** 2 + (dy - by) ** 2) / (2 * (r * 0.4) ** 2))
            col += w[..., None] * c
            wsum += w
        col /= wsum[..., None]

        u = np.clip(d / rr, 0, 1.2)
        # Djup: mörkare mot kanten, ljus kant (randljus) och en mjuk glans uppe till vänster.
        col *= (1.0 - 0.28 * u ** 3)[..., None]
        rim = np.exp(-((u - 0.93) ** 2) / 0.004) * np.clip(-(dx + dy) / (r * 1.4) + 0.35, 0, 1)
        gl = np.exp(-(((dx + r * 0.3) / (r * 0.42)) ** 2 + ((dy + r * 0.42) / (r * 0.26)) ** 2))
        col += (rim * 110 + gl * 95)[..., None]
        np.clip(col, 0, 255, out=col)

        body = np.clip(rr - d + 0.5, 0, 1)  # mjuk kant utan taggar
        glow_c = self.mix.mean(axis=0)
        glow = np.exp(-np.clip(d - rr, 0, None) / (5 + 5 * lv)) * (0.28 + 0.32 * lv) * (1 - body)
        glow *= np.clip(1 - d / (SIZE / 2 - 2), 0, 1) ** 2  # tona ut innan fönsterkanten

        opacity = min(1.0, lv * 1.15)  # helt osynlig i vila
        a = (body + glow) * opacity
        rgb = (col * body[..., None] + glow_c * glow[..., None]) / np.maximum(body + glow, 1e-4)[..., None]
        out = np.empty((SIZE, SIZE, 4), np.uint8)
        out[..., :3] = rgb
        out[..., 3] = np.clip(a * 255, 0, 255)
        return out
