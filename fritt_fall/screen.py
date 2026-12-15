"""Kontinuerlig skärmström: fångar primärskärmen hela tiden i en bakgrundstråd.

Agenten behöver aldrig vänta på en skärmdump – den senaste bildrutan finns
alltid redo, precis som en videoström.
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

# Gränser för bilder till Claude (Claude 4.7 och senare): långsida och visuella tokens.
API_MAX_EDGE = 2576
API_MAX_TOKENS = 4784


def make_dpi_aware() -> None:
    """Gör processen DPI-medveten så att skärmbilder och musens koordinater
    använder samma fysiska pixlar, även med 125 % eller 150 % skalning i Windows."""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # per-monitor aware
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def model_size(width: int, height: int, max_long_edge: int) -> tuple[int, int]:
    """Storleken vi skickar till modellen: ryms inom vår egen gräns och API:ts."""
    scale = min(1.0, max_long_edge / max(width, height), API_MAX_EDGE / max(width, height))
    w, h = max(1, round(width * scale)), max(1, round(height * scale))
    while math.ceil(w / 28) * math.ceil(h / 28) > API_MAX_TOKENS:
        scale *= 0.97
        w, h = max(1, round(width * scale)), max(1, round(height * scale))
    return w, h


@dataclass
class Monitor:
    number: int  # 1, 2, 3 … från vänster till höger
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
            pos = "vänster"
        elif self.number == total:
            pos = "höger"
        else:
            pos = "mitten"
        parts = [p for p in (pos, "huvudskärm" if self.primary else "",
                             "stående" if self.height > self.width else "") if p]
        return f"skärm {self.number}" + (f" ({', '.join(parts)})" if parts else "")


def list_monitors() -> list[Monitor]:
    with mss.mss() as sct:
        mons = sorted(sct.monitors[1:], key=lambda m: (m["left"], m["top"]))
    return [Monitor(i, m["left"], m["top"], m["width"], m["height"],
                    bool(m.get("is_primary")) or (m["left"] == 0 and m["top"] == 0))
            for i, m in enumerate(mons, 1)]


class ScreenStream:
    """Fångar EN skärm i taget (den aktiva) med hög bildfrekvens. Byt med set_screen()."""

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

        self._lock = threading.Condition()
        self._bgra: np.ndarray | None = None  # full upplösning, råa BGRA-pixlar
        self._pil_cache: tuple[int, Image.Image] | None = None
        self._small_cache: tuple[int, np.ndarray] | None = None
        self._frame_time = 0.0
        self._seq = 0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="screen", daemon=True)
        self.measured_fps = 0.0

    # ---- livscykel ----
    def start(self) -> "ScreenStream":
        self._thread.start()
        self.wait_for_frame(after=0, timeout=3)
        return self

    def stop(self) -> None:
        self._stop.set()

    # ---- flera skärmar ----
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
        return f"{mon.label(len(self.monitors))}, bilden är {w}x{h}"

    def layout_text(self) -> str:
        return "; ".join(self.describe(m) for m in self.monitors)

    def set_screen(self, number: int) -> bool:
        """Byter aktiv skärm. Returnerar True om den byttes."""
        mon = next((m for m in self.monitors if m.number == number), None)
        if mon is None:
            raise ValueError(f"Det finns ingen skärm {number} (det finns {len(self.monitors)}).")
        if mon is self.active:
            return False
        with self._lock:
            self._apply(mon)
            self._bgra, self._pil_cache, self._small_cache = None, None, None
            switched_at = self._frame_time = time.time()
        self.wait_for_frame(after=switched_at, timeout=2)
        return True

    def overview_block(self, max_width: int = 1600) -> dict:
        return self.encode(self.overview_image(max_width))

    def overview_image(self, max_width: int = 1600) -> Image.Image:
        """En liten bild av alla skärmar på en gång, med skärmnumren utritade."""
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
            d.text((bx + 14, by + 12), f"Skärm {m.number}", fill="white", font=font)
        return img

    def _run(self) -> None:
        interval = 1.0 / self.fps
        count, t0 = 0, time.perf_counter()
        with mss.mss() as sct:  # mss måste skapas i tråden som använder den
            while not self._stop.is_set():
                start = time.perf_counter()
                mon = self.active
                try:
                    raw = sct.grab({"left": mon.left, "top": mon.top,
                                    "width": mon.width, "height": mon.height})
                except Exception:  # t.ex. låst skärm, UAC-ruta, vila: försök igen strax
                    self._stop.wait(0.25)
                    continue
                arr = np.frombuffer(raw.bgra, dtype=np.uint8).reshape(raw.height, raw.width, 4)
                with self._lock:
                    if mon is not self.active:  # skärmen byttes medan vi fångade
                        continue
                    self._bgra = arr
                    self._frame_time = time.time()
                    self._seq += 1
                    self._lock.notify_all()
                count += 1
                if count % 30 == 0:
                    now = time.perf_counter()
                    self.measured_fps = 30 / (now - t0)
                    t0 = now
                self._stop.wait(max(0.0, interval - (time.perf_counter() - start)))

    # ---- bildrutor ----
    def _wait_raw(self, after: float, timeout: float) -> tuple[int, np.ndarray]:
        deadline = time.time() + timeout
        with self._lock:
            while self._bgra is None or self._frame_time <= after:
                left = deadline - time.time()
                if left <= 0:
                    break
                self._lock.wait(left)
            if self._bgra is None:
                raise RuntimeError("Ingen skärmbild kunde fångas.")
            return self._seq, self._bgra

    def wait_for_frame(self, after: float, timeout: float = 1.0) -> Image.Image:
        """Returnerar första bildrutan (som PIL-bild) som fångats efter tidpunkten `after`."""
        seq, arr = self._wait_raw(after, timeout)
        with self._lock:
            cached = self._pil_cache
        if cached and cached[0] == seq:
            return cached[1]
        h, w = arr.shape[:2]
        img = Image.frombuffer("RGB", (w, h), arr, "raw", "BGRX", 0, 1)  # ingen kopia
        with self._lock:
            self._pil_cache = (seq, img)
        return img

    def latest_small_bgra(self) -> tuple[int, np.ndarray]:
        """Senaste bildrutan nedskalad till modellstorleken, som BGRA (för Dexter)."""
        seq, arr = self._wait_raw(0, 1.0)
        with self._lock:
            cached = self._small_cache
            mw, mh = self.model_w, self.model_h
        if cached and cached[0] == seq:
            return cached
        h, w = arr.shape[:2]
        if (w, h) == (mw, mh):
            small = arr
        else:  # kanalordningen spelar ingen roll för skalningen, BGRA förblir BGRA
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
        """Kodar en bild som ett image-block till Claude (JPEG: mindre och snabbare än PNG)."""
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
        """Beskär ett område (i modellens koordinater) ur fullupplöst bild."""
        x0, y0, x1, y1 = region
        x0, x1 = sorted((x0, x1))
        y0, y1 = sorted((y0, y1))
        box = (
            max(0, int(x0 * self.sx)),
            max(0, int(y0 * self.sy)),
            min(self.width, max(int(x1 * self.sx), int(x0 * self.sx) + 1)),
            min(self.height, max(int(y1 * self.sy), int(y0 * self.sy) + 1)),
        )
        crop = self.wait_for_frame(after).crop(box)
        w, h = model_size(crop.width, crop.height, max(self.model_w, self.model_h))
        if (w, h) != crop.size:
            crop = crop.resize((w, h), Image.LANCZOS)
        return crop

    # ---- koordinater ----
    def to_screen(self, x: float, y: float) -> tuple[int, int]:
        mw, mh = self.model_w, self.model_h
        if x < -4 or x > mw + 3 or y < -4 or y > mh + 3:
            # Kläm inte in tyst: ett klick i hörnet kan öppna t.ex. aviseringspanelen.
            raise ValueError(f"({x:g}, {y:g}) ligger utanför skärmbilden: x måste vara 0–{mw - 1} "
                             f"och y 0–{mh - 1}")
        x = min(max(x, 0), mw - 1)
        y = min(max(y, 0), mh - 1)
        # Mitten av modellpixeln, inte dess övre vänstra hörn.
        return (self.left + min(int((x + 0.5) * self.sx), self.width - 1),
                self.top + min(int((y + 0.5) * self.sy), self.height - 1))

    def to_model(self, sx: int, sy: int) -> tuple[int, int]:
        return round((sx - self.left) / self.sx), round((sy - self.top) / self.sy)
