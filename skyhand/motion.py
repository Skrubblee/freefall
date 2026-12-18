"""Sees when the screen changes: waits exactly as long as needed and notices clicks that did nothing.

Every captured frame is shrunk to a small grid of tiles and compared with the one before. From
that we know, tile by tile, when something last changed and whether it moves all the time.

- A wait ends as soon as the screen has changed a lot and then been still for a moment, instead
  of always taking the full time. `seconds` is the upper limit, so it is never slower than before.
- A large area that keeps moving is a video, and it isn't waited for. A small one is a loading
  spinner, and it is.
"""

from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass

import numpy as np

STEP = 8             # look at every 8th pixel
TILE = 5             # a tile is 5x5 of those, so 40x40 real pixels
PIXEL_DIFF = 5       # color levels a pixel must differ by (a screenshot has no noise, so low is fine)
BIG = 0.03           # this share of the screen must change to count as "a new page or window"
VIDEO = 0.04         # moving areas at least this large are videos
STILL = 0.35         # seconds without changes = settled (longer for long waits)
SMALL_STILL = 1.2    # the same after only a small change (a button that lit up, a checkbox)
MOVING_TAU = 0.35    # how fast a tile starts and stops counting as "always moving"


@dataclass
class Mark:
    """What the screen looked like right before an action."""
    time: float
    small: np.ndarray
    moving: np.ndarray


class Motion:
    def __init__(self):
        self._cond = threading.Condition()
        self.reset()

    def reset(self):
        """A new screen: nothing is known yet."""
        with self._cond:
            self._small: np.ndarray | None = None
            self._time = 0.0
            self._changed_at: np.ndarray | None = None  # per tile
            self._ema: np.ndarray | None = None         # per tile: share of recent time it moved

    @staticmethod
    def _tiles(a: np.ndarray, b: np.ndarray) -> np.ndarray:
        """Which tiles differ between two shrunken frames."""
        diff = (np.abs(a - b).max(axis=2) > PIXEL_DIFF)
        h, w = diff.shape
        th, tw = math.ceil(h / TILE), math.ceil(w / TILE)
        diff = np.pad(diff, ((0, th * TILE - h), (0, tw * TILE - w)))
        return diff.reshape(th, TILE, tw, TILE).any(axis=(1, 3))

    def feed(self, frame: np.ndarray, now: float | None = None):
        """Called by the screen stream with every frame (BGRA). Takes about a millisecond."""
        now = time.time() if now is None else now
        small = frame[STEP // 2::STEP, STEP // 2::STEP, :3].astype(np.int16)
        with self._cond:
            if self._small is None or self._small.shape != small.shape:
                th, tw = (math.ceil(n / TILE) for n in small.shape[:2])
                self._changed_at = np.zeros((th, tw))
                self._ema = np.zeros((th, tw), np.float32)
            else:
                changed = self._tiles(small, self._small)
                self._changed_at[changed] = now
                k = 1 - math.exp(-max(now - self._time, 0.001) / MOVING_TAU)
                self._ema += (changed - self._ema) * k
            self._small, self._time = small, now
            self._cond.notify_all()

    # ---- before an action ----
    def mark(self) -> Mark | None:
        with self._cond:
            if self._small is None:
                return None
            return Mark(time.time(), self._small, self._ema > 0.3)

    # ---- after an action ----
    def _state(self, mark: Mark, now: float) -> tuple[float, float]:
        """(share of the screen that is new since the mark, seconds it has been still)."""
        ignore = mark.moving.copy()
        moving = self._ema > 0.5
        if moving.mean() >= VIDEO:  # a video: ignore the whole box around it
            ys, xs = np.nonzero(moving)
            ignore[ys.min():ys.max() + 1, xs.min():xs.max() + 1] = True
            new = self._tiles(self._small, mark.small) & ~mark.moving
        else:
            new = self._tiles(self._small, mark.small) & ~ignore
        last = float(self._changed_at[~ignore].max(initial=0.0))
        return float(new.mean()), now - max(last, mark.time)

    def changed(self, mark: Mark | None, timeout: float = 0.6, stop: threading.Event | None = None) -> bool:
        """Did anything on the screen react? Returns as soon as it did. True when we can't tell."""
        if mark is None:
            return True
        deadline = time.time() + timeout
        with self._cond:
            while True:
                if self._small is None or self._small.shape != mark.small.shape:
                    return True
                if self._time > mark.time:
                    if (self._tiles(self._small, mark.small) & ~mark.moving).any():
                        return True
                    if (self._changed_at[~mark.moving] > mark.time).any():
                        return True  # it blinked and went back
                    was, now_moving = mark.moving.mean(), (self._ema > 0.3).mean()
                    if was >= VIDEO and now_moving < was / 3:
                        return True  # a video stopped
                left = deadline - time.time()
                if left <= 0 or (stop is not None and stop.is_set()):
                    return False
                self._cond.wait(min(left, 0.1))

    def in_motion(self, mark: Mark | None, x: float, y: float) -> bool:
        """Was the spot (0–1 of the width and height) inside something that moved, e.g. a video?"""
        if mark is None or mark.moving.mean() < VIDEO:
            return False
        ys, xs = np.nonzero(mark.moving)
        h, w = mark.moving.shape
        return (ys.min() <= y * h <= ys.max() + 1) and (xs.min() <= x * w <= xs.max() + 1)

    def settle(self, mark: Mark | None, seconds: float, stop: threading.Event | None = None) -> str:
        """Waits until the screen has changed and calmed down, at most `seconds`.
        Returns "settled", "nothing changed", "still changing" or "stopped"."""
        mark = mark or self.mark()
        deadline = time.time() + seconds
        big_still = max(STILL, 0.1 * seconds)  # 10 s is asked for when something slow is starting
        small_still = max(SMALL_STILL, 0.4 * seconds)
        share, still = 0.0, 0.0
        while True:
            if stop is not None and stop.is_set():
                return "stopped"
            now = time.time()
            with self._cond:
                if mark is not None and self._small is not None and self._time > mark.time:
                    if self._small.shape != mark.small.shape:
                        mark = Mark(now, self._small, self._ema > 0.3)
                    share, still = self._state(mark, now)
                    if share >= BIG and still >= big_still:
                        return "settled"
                    if share > 0 and still >= small_still:
                        return "settled"
                left = deadline - now
                if left <= 0:
                    return ("nothing changed" if share == 0 else
                            "settled" if still >= STILL else "still changing")
                self._cond.wait(min(left, 0.05))
