"""A continuous screen stream: captures the active screen all the time in a background thread.

The agent never has to wait for a screenshot – the latest frame is
always ready, just like a video stream.
"""

from __future__ import annotations

import base64
import ctypes
import io
import math
import threading
import time

from dataclasses import dataclass

import mss
import numpy as np
from PIL import Image

from .motion import Motion

# Limits for images sent to Claude (Claude 4.7 and later): long edge and visual tokens.
API_MAX_EDGE = 2576
API_MAX_TOKENS = 4784


def make_dpi_aware() -> None:
    """Makes the process DPI aware so that screenshots and mouse coordinates
    use the same physical pixels, even with 125 % or 150 % scaling in Windows."""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # per-monitor aware
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def model_size(width: int, height: int, max_long_edge: int) -> tuple[int, int]:
    """The size we send to the model: fits within our own limit and the API's."""
    scale = min(1.0, max_long_edge / max(width, height), API_MAX_EDGE / max(width, height))
    w, h = max(1, round(width * scale)), max(1, round(height * scale))
    while math.ceil(w / 28) * math.ceil(h / 28) > API_MAX_TOKENS:
        scale *= 0.97
        w, h = max(1, round(width * scale)), max(1, round(height * scale))
    return w, h


@dataclass
class Monitor:
    number: int  # 1, 2, 3 … from left to right
    left: int
    top: int
    width: int
    height: int
    primary: bool
    name: str = ""

    def label(self, total: int) -> str:
        if total == 1:
            pos = ""
        elif self.number == 1:
            pos = "left"
        elif self.number == total:
            pos = "right"
        else:
            pos = "middle"
        parts = [p for p in (pos, "primary" if self.primary else "",
                             "portrait" if self.height > self.width else "") if p]
        return f"screen {self.number}" + (f" ({', '.join(parts)})" if parts else "")


def list_monitors() -> list[Monitor]:
    with mss.mss() as sct:
        mons = sorted(sct.monitors[1:], key=lambda m: (m["left"], m["top"]))
    return [Monitor(i, m["left"], m["top"], m["width"], m["height"],
                    bool(m.get("is_primary")) or (m["left"] == 0 and m["top"] == 0))
            for i, m in enumerate(mons, 1)]


class ScreenStream:
    """Captures ONE screen at a time (the active one) at a high frame rate. Switch with set_screen()."""

    def __init__(self, fps: int = 15, max_long_edge: int = 1366, jpeg_quality: int = 80):
        self.fps = fps
        self.jpeg_quality = jpeg_quality
        self.max_long_edge = max_long_edge
        self.monitors = list_monitors()
        self.primary = next((m for m in self.monitors if m.primary), self.monitors[0])
        self.bounds = (min(m.left for m in self.monitors), min(m.top for m in self.monitors),
                       max(m.left + m.width for m in self.monitors),
                       max(m.top + m.height for m in self.monitors))
        self._apply(self.primary)
        self.motion = Motion()  # what changes on the active screen

        self._lock = threading.Condition()
        self._bgra: np.ndarray | None = None  # full resolution, raw BGRA pixels
        self._pil_cache: tuple[int, Image.Image] | None = None
        self._small_cache: tuple[int, np.ndarray] | None = None
        self._frame_time = 0.0
        self._seq = 0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="screen", daemon=True)
        self.measured_fps = 0.0

    # ---- lifecycle ----
    def start(self) -> "ScreenStream":
        self._thread.start()
        self.wait_for_frame(after=0, timeout=3)
        return self

    def stop(self) -> None:
        self._stop.set()

    # ---- several screens ----
    def _apply(self, mon: "Monitor") -> None:
        self.active = mon
        self.left, self.top = mon.left, mon.top
        self.width, self.height = mon.width, mon.height
        self.model_w, self.model_h = model_size(self.width, self.height, self.max_long_edge)
        self.sx = self.width / self.model_w
        self.sy = self.height / self.model_h

    def describe(self, mon: "Monitor | None" = None) -> str:
        mon = mon or self.active
        w, h = model_size(mon.width, mon.height, self.max_long_edge)
        return f"{mon.label(len(self.monitors))}, image {w}x{h}"

    def layout_text(self) -> str:
        return "; ".join(self.describe(m) for m in self.monitors)

    def set_screen(self, number: int) -> bool:
        """Switches the active screen. Returns True if it changed."""
        mon = next((m for m in self.monitors if m.number == number), None)
        if mon is None:
            raise ValueError(f"There is no screen {number} (there are {len(self.monitors)}).")
        if mon is self.active:
            return False
        with self._lock:
            self._apply(mon)
            self._bgra, self._pil_cache, self._small_cache = None, None, None
            switched_at = self._frame_time = time.time()
            self.motion.reset()
        self.wait_for_frame(after=switched_at, timeout=2)
        return True

    def overview_block(self, max_width: int = 1600) -> dict:
        return self.encode(self.overview_image(max_width))

    def overview_image(self, max_width: int = 1600) -> Image.Image:
        """A small image of all screens at once, with the screen numbers drawn on."""
        from PIL import ImageDraw, ImageFont
        try:
            font = ImageFont.truetype("segoeuib.ttf", 24)
        except OSError:
            font = ImageFont.load_default(24)
        x0, y0, x1, y1 = self.bounds
        with mss.mss() as sct:
            raw = sct.grab({"left": x0, "top": y0, "width": x1 - x0, "height": y1 - y0})
        img = Image.frombuffer("RGB", raw.size, raw.bgra, "raw", "BGRX", 0, 1)
        scale = min(1.0, max_width / img.width, 1000 / img.height)
        img = img.resize((round(img.width * scale), round(img.height * scale)), Image.BILINEAR)
        d = ImageDraw.Draw(img)
        for m in self.monitors:
            bx, by = (m.left - x0) * scale, (m.top - y0) * scale
            bw, bh = m.width * scale, m.height * scale
            color = "#ff7a00" if m is self.active else "#2563eb"
            d.rectangle([bx, by, bx + bw - 1, by + bh - 1], outline=color, width=4)
            d.rectangle([bx + 6, by + 6, bx + 150, by + 44], fill=color)
            d.text((bx + 14, by + 12), f"Screen {m.number}", fill="white", font=font)
        return img

    def _run(self) -> None:
        interval = 1.0 / self.fps
        count, t0 = 0, time.perf_counter()
        with mss.mss() as sct:  # mss must be created in the thread that uses it
            while not self._stop.is_set():
                start = time.perf_counter()
                mon = self.active
                try:
                    raw = sct.grab({"left": mon.left, "top": mon.top,
                                    "width": mon.width, "height": mon.height})
                except Exception:  # e.g. locked screen, UAC prompt, sleep: try again shortly
                    self._stop.wait(0.25)
                    continue
                arr = np.frombuffer(raw.bgra, dtype=np.uint8).reshape(raw.height, raw.width, 4)
                with self._lock:
                    if mon is not self.active:  # the screen changed while we captured
                        continue
                    self._bgra = arr
                    self._frame_time = time.time()
                    self.motion.feed(arr, self._frame_time)
                    self._seq += 1
                    self._lock.notify_all()
                count += 1
                if count % 30 == 0:
                    now = time.perf_counter()
                    self.measured_fps = 30 / (now - t0)
                    t0 = now
                self._stop.wait(max(0.0, interval - (time.perf_counter() - start)))

    # ---- frames ----
    def _wait_raw(self, after: float, timeout: float) -> tuple[int, np.ndarray]:
        deadline = time.time() + timeout
        with self._lock:
            while self._bgra is None or self._frame_time <= after:
                left = deadline - time.time()
                if left <= 0:
                    break
                self._lock.wait(left)
            if self._bgra is None:
                raise RuntimeError("No screenshot could be captured.")
            return self._seq, self._bgra

    def wait_for_frame(self, after: float, timeout: float = 1.0) -> Image.Image:
        """Returns the first frame (as a PIL image) captured after the time `after`."""
        seq, arr = self._wait_raw(after, timeout)
        with self._lock:
            cached = self._pil_cache
        if cached and cached[0] == seq:
            return cached[1]
        h, w = arr.shape[:2]
        img = Image.frombuffer("RGB", (w, h), arr, "raw", "BGRX", 0, 1)  # no copy
        with self._lock:
            self._pil_cache = (seq, img)
        return img

    def latest_small_bgra(self) -> tuple[int, np.ndarray]:
        """The latest frame scaled down to the model size, as BGRA (for Dexter)."""
        seq, arr = self._wait_raw(0, 1.0)
        with self._lock:
            cached = self._small_cache
            mw, mh = self.model_w, self.model_h
        if cached and cached[0] == seq:
            return cached
        h, w = arr.shape[:2]
        if (w, h) == (mw, mh):
            small = arr
        else:  # channel order doesn't matter for scaling, BGRA stays BGRA
            img = Image.frombuffer("RGBA", (w, h), arr, "raw", "RGBA", 0, 1)
            small = np.asarray(img.resize((mw, mh), Image.BILINEAR))
        with self._lock:
            self._small_cache = (seq, small)
        return seq, small

    @property
    def seq(self) -> int:
        return self._seq

    def latest(self) -> Image.Image:
        return self.wait_for_frame(after=0)

    def to_model_image(self, img: Image.Image) -> Image.Image:
        if img.size == (self.model_w, self.model_h):
            return img
        return img.resize((self.model_w, self.model_h), Image.BILINEAR)

    def jpeg_bytes(self, img: Image.Image) -> bytes:
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=self.jpeg_quality)
        return buf.getvalue()

    def encode(self, img: Image.Image) -> dict:
        """Encodes an image as an image block for Claude (JPEG: smaller and faster than PNG)."""
        data = self.jpeg_bytes(img)
        return {
            "type": "image",
            "source": {
                "type": "base64",
                "media_type": "image/jpeg",
                "data": base64.b64encode(data).decode("ascii"),
            },
        }

    def model_frame_block(self, after: float = 0.0) -> dict:
        return self.encode(self.to_model_image(self.wait_for_frame(after)))

    def zoom_block(self, region: list[int], after: float = 0.0) -> dict:
        return self.encode(self.zoom_image(region, after))

    def zoom_image(self, region: list[int], after: float = 0.0) -> Image.Image:
        """Crops an area (in model coordinates) out of the full-resolution image."""
        x0, y0, x1, y1 = region
        x0, x1 = sorted((x0, x1))
        y0, y1 = sorted((y0, y1))
        if x0 >= self.model_w or y0 >= self.model_h or x1 <= 0 or y1 <= 0:
            raise ValueError(f"The area is outside the screenshot ({self.model_w}x{self.model_h})")
        box = (
            max(0, int(x0 * self.sx)),
            max(0, int(y0 * self.sy)),
            min(self.width, max(int(x1 * self.sx), int(x0 * self.sx) + 1)),
            min(self.height, max(int(y1 * self.sy), int(y0 * self.sy) + 1)),
        )
        crop = self.wait_for_frame(after).crop(box)
        longest = max(self.model_w, self.model_h)
        w, h = model_size(crop.width, crop.height, longest)
        grow = min(3.0, longest / max(crop.size))
        if grow > 1:  # a small area: really enlarge it, tiny text is hard to read at its own size
            w, h = round(crop.width * grow), round(crop.height * grow)
        if (w, h) != crop.size:
            crop = crop.resize((w, h), Image.LANCZOS)
        return crop

    # ---- coordinates ----
    def to_screen(self, x: float, y: float, number: int | None = None) -> tuple[int, int]:
        """Model coordinates -> real pixels, on the active screen or on screen `number`."""
        mon = self.active
        if number is not None:
            mon = next((m for m in self.monitors if m.number == number), None)
            if mon is None:
                raise ValueError(f"There is no screen {number} (there are {len(self.monitors)}).")
        mw, mh = model_size(mon.width, mon.height, self.max_long_edge)
        if x < -4 or x > mw + 3 or y < -4 or y > mh + 3:
            # Don't clamp silently: a click in the corner can open e.g. the notification panel.
            raise ValueError(f"({x:g}, {y:g}) is outside the screenshot: x must be 0–{mw - 1} "
                             f"and y 0–{mh - 1}")
        x = min(max(x, 0), mw - 1)
        y = min(max(y, 0), mh - 1)
        # The middle of the model pixel, not its top-left corner.
        return (mon.left + min(int((x + 0.5) * mon.width / mw), mon.width - 1),
                mon.top + min(int((y + 0.5) * mon.height / mh), mon.height - 1))

    def to_model(self, sx: int, sy: int) -> tuple[int, int]:
        return round((sx - self.left) / self.sx), round((sy - self.top) / self.sy)
