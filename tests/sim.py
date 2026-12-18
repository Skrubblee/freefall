"""A simulated PC for tests: two screens, a mouse, a keyboard and a few small apps.

Skyhand's real screen stream, hands and engine run against it, so drawing, waiting and dragging
can be tested without touching the real mouse or showing anything from the real screen.
"""

from __future__ import annotations

import math
import threading
import time
from types import SimpleNamespace

from PIL import Image, ImageDraw, ImageFont
from pynput.mouse import Button

from skyhand import actions, screen

LEFT = screen.Monitor(1, -1920, 0, 1920, 1080, False)
MAIN = screen.Monitor(2, 0, 0, 1920, 1080, True)


def font(size: int, bold: bool = False):
    return ImageFont.truetype("segoeuib.ttf" if bold else "segoeui.ttf", size)


class PC:
    """Holds the app and routes the mouse and keyboard to it. Like real programs, the app reads
    the mouse about 60 times per second while a button is down, not at every tiny movement. And
    like Paint, it only sees real mouse input (send_move), not a pointer that is teleported."""

    def __init__(self, app):
        app.pc = self
        self.app, self.pos, self.down = app, (960, 1060), False
        self.seen = self.pos  # where the app believes the mouse is
        self.lock = threading.RLock()
        self.pressed: dict = {}  # everything that is down right now -> when it went down
        self.log: list = []      # (what, seconds it was down, key repeats)
        self._cache = {}
        self._stop = threading.Event()
        threading.Thread(target=self._poll, daemon=True).start()

    def close(self):
        self._stop.set()

    def _poll(self):
        while not self._stop.is_set():
            time.sleep(1 / 60)
            with self.lock:
                if self.down:
                    self.app.move(*self.seen)
                self.app.tick(time.time())

    # ---- pynput's mouse and keyboard controllers ----
    @property
    def position(self):
        return self.pos

    @position.setter
    def position(self, p):
        self.pos = (max(-1920, min(1919, int(p[0]))), max(0, min(1079, int(p[1]))))

    def send_move(self, x, y):
        self.position = (x, y)
        self.seen = self.pos

    def press(self, button):
        with self.lock:
            since, repeats = self.pressed.get(button, (time.monotonic(), -1))
            self.pressed[button] = since, repeats + 1
            if button is Button.left:
                self.down, self.seen = True, self.pos
                self.app.press(*self.pos)
            elif not isinstance(button, Button):
                self.app.key(button)
            else:
                self.seen = self.pos

    def release(self, button):
        with self.lock:
            since, repeats = self.pressed.pop(button, (time.monotonic(), 0))
            self.log.append((button, time.monotonic() - since, repeats))
            if button is Button.left and self.down:
                self.app.move(*self.pos)
                self.down = False
                self.app.release(*self.pos)

    def click(self, button, count=1):
        for _ in range(count):
            self.press(button)
            self.release(button)

    def scroll(self, dx, dy):
        with self.lock:
            self.app.scroll(dx, dy)

    def type(self, text):
        with self.lock:
            self.app.type(text)

    # ---- screen capture (mss) ----
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def grab(self, rect):
        key = (rect["left"], rect["width"])
        version, raw = self._cache.get(key, (None, None))
        if version != self.app.version:  # drawn without the lock, so the mouse never waits for it
            version = self.app.version
            full = Image.new("RGB", (rect["width"], rect["height"]))
            for m in (LEFT, MAIN):
                if m.left < rect["left"] + rect["width"] and m.left + m.width > rect["left"]:
                    full.paste(self.app.render(m), (m.left - rect["left"], 0))
            raw = full.convert("RGBA").tobytes("raw", "BGRA")
            self._cache[key] = (version, raw)
        time.sleep(0.008)
        return SimpleNamespace(bgra=raw, width=rect["width"], height=rect["height"],
                               size=(rect["width"], rect["height"]))


class App:
    """A program on the simulated PC. Bump `version` when something on the screen changes."""
    title = "App"

    def __init__(self):
        self.version = 0

    def changed(self):
        self.version += 1

    def press(self, x, y): pass
    def move(self, x, y): pass
    def release(self, x, y): pass
    def key(self, k): pass
    def type(self, text): pass
    def scroll(self, dx, dy): pass
    def tick(self, now): pass

    def desktop(self, mon) -> Image.Image:
        img = Image.new("RGB", (mon.width, mon.height), "#27496d" if mon is MAIN else "#2d5a3d")
        d = ImageDraw.Draw(img)
        d.rectangle([0, 1032, 1920, 1080], fill="#1b2430")
        return img

    def window(self, d, x, y, w, h, title):
        d.rectangle([x, y, x + w, y + h], fill="white", outline="#8a94a3")
        d.rectangle([x, y, x + w, y + 40], fill="#e5e9ef")
        d.text((x + 14, y + 8), title, font=font(17), fill="#111")

    def render(self, mon) -> Image.Image:
        img = self.desktop(mon)
        if mon is MAIN:
            self.paint(ImageDraw.Draw(img))
        return img

    def paint(self, d): pass


class Paint(App):
    """A small drawing program with a pen, colors, sizes and a red dot to aim at."""
    COLORS = ["#111111", "#dc2626", "#2563eb", "#16a34a", "#f59e0b", "#a855f7"]
    SIZES = [3, 8, 16]
    CANVAS = (120, 170, 1800, 1000)

    def __init__(self, dot=None):
        super().__init__()
        self.dot, self.color, self.size, self.lines, self.cur = dot, 0, 0, [], None

    def press(self, x, y):
        for i in range(len(self.COLORS)):
            if math.dist((x, y), (500 + i * 60, 120)) <= 22:
                self.color = i
                return self.changed()
        for i in range(len(self.SIZES)):
            if abs(x - (1010 + i * 70)) <= 28 and abs(y - 120) <= 26:
                self.size = i
                return self.changed()
        x0, y0, x1, y1 = self.CANVAS
        if x0 <= x <= x1 and y0 <= y <= y1:
            self.cur = [(x, y)]
            self.lines.append((self.COLORS[self.color], self.SIZES[self.size], self.cur))
            self.changed()

    def move(self, x, y):
        if self.cur and self.cur[-1] != (x, y):
            self.cur.append((x, y))
            self.changed()

    def release(self, x, y):
        self.cur = None

    def paint(self, d):
        self.window(d, 60, 30, 1800, 990, "Drawing – Paint")
        d.text((420, 108), "Colors", font=font(16), fill="#333")
        for i, c in enumerate(self.COLORS):
            x = 500 + i * 60
            if i == self.color:
                d.ellipse([x - 23, 97, x + 23, 143], outline="#0f172a", width=3)
            d.ellipse([x - 17, 103, x + 17, 137], fill=c)
        d.text((930, 108), "Size", font=font(16), fill="#333")
        for i, s in enumerate(self.SIZES):
            x = 1010 + i * 70
            if i == self.size:
                d.rounded_rectangle([x - 28, 94, x + 28, 146], 6, outline="#0f172a", width=3)
            d.ellipse([x - s, 120 - s, x + s, 120 + s], fill="#333")
        d.rectangle(self.CANVAS, fill="white", outline="#c3cad4")
        if self.dot:
            x, y = self.dot
            d.ellipse([x - 14, y - 14, x + 14, y + 14], fill="#dc2626")
        self.draw_lines(d)

    def draw_lines(self, d):
        for color, size, pts in self.lines:
            if len(pts) > 1:
                d.line(pts, fill=color, width=size, joint="curve")
            x, y = pts[0]
            d.ellipse([x - size / 2, y - size / 2, x + size / 2, y + size / 2], fill=color)

    def picture(self) -> Image.Image:
        img = Image.new("RGB", (1920, 1080), "white")
        self.draw_lines(ImageDraw.Draw(img))
        return img.crop(self.CANVAS)


class SlowPage(App):
    """A web page whose links first light up and then take a while to load."""

    def __init__(self, delay=1.1, total="48 213 kr"):
        super().__init__()
        self.delay, self.total, self.page, self.load_at, self.spin = delay, total, 0, None, 0

    def press(self, x, y):
        link = (700, 400, 1220, 460) if self.page == 0 else (700, 700, 1220, 760)
        if self.page < 2 and link[0] <= x <= link[2] and link[1] <= y <= link[3]:
            self.load_at = time.time() + self.delay
            self.changed()

    def tick(self, now):
        if self.load_at is None:
            return
        if now >= self.load_at:
            self.load_at, self.page = None, self.page + 1
            self.changed()
        elif int(now * 12) != self.spin:
            self.spin = int(now * 12)
            self.changed()

    def paint(self, d):
        self.window(d, 60, 30, 1800, 990, "Reports")
        if self.load_at:  # the spinner in the browser tab
            a = self.spin * 40 % 360
            d.arc([160, 38, 184, 62], a, a + 250, fill="#2563eb", width=3)
        if self.page == 0:
            d.text((700, 300), "Monthly reports", font=font(40, True), fill="#111")
            self.link(d, 400, "Open the November report")
        elif self.page == 1:
            d.rectangle([62, 71, 1858, 1018], fill="#f1f5f9")
            d.text((700, 220), "November", font=font(48, True), fill="#111")
            for i in range(8):
                d.text((700, 320 + i * 42), f"Week {44 + i // 2}, part {i % 2 + 1}: see the summary",
                       font=font(24), fill="#334155")
            self.link(d, 700, "Show the summary")
        else:
            d.rectangle([62, 71, 1858, 1018], fill="#fffbeb")
            d.text((700, 300), "Summary", font=font(48, True), fill="#111")
            d.text((700, 420), f"Total: {self.total}", font=font(36), fill="#111")

    def link(self, d, y, text):
        d.rounded_rectangle([700, y, 1220, y + 60], 10, fill="#1d4ed8" if self.load_at else "#2563eb")
        d.text((960, y + 30), text, font=font(24, True), fill="white", anchor="mm")


class SmallPrint(App):
    """A settings page where the answer is in tiny gray text."""

    def __init__(self, serial="8Q0-OB5-1IL7-Z2S"):
        super().__init__()
        self.serial = serial

    def paint(self, d):
        self.window(d, 60, 30, 1800, 990, "About this device")
        d.text((200, 160), "Device", font=font(40, True), fill="#111")
        for i, (k, v) in enumerate([("Name", "DESKTOP-KITCHEN"), ("Memory", "32 GB"), ("Serial number", self.serial),
                                    ("Product ID", "00330-8OOO0-00O00-AA1I4")]):
            d.text((200, 260 + i * 24), k, font=font(11), fill="#8b95a3")
            d.text((330, 260 + i * 24), v, font=font(11), fill="#8b95a3")


class Game(App):
    """A game seen from above: walk with WASD (only while the keys are held, walls stop you) and
    remove conveyor belts by sweeping over them with the right mouse button held."""
    SPEED = 420  # pixels per second
    WALLS = [(900, 300, 960, 760)]
    FLAG = (1500, 520)

    def __init__(self):
        super().__init__()
        self.me = [420.0, 520.0]
        self.belts = [(600 + i * 44, 900) for i in range(12)]
        self.last = time.time()

    def tick(self, now):
        dt, self.last = min(now - self.last, 0.1), now
        keys = {getattr(k, "vk", None) for k in list(self.pc.pressed)}
        dx, dy = (0x44 in keys) - (0x41 in keys), (0x53 in keys) - (0x57 in keys)
        if dx or dy:
            step = self.SPEED * dt / math.hypot(dx, dy)
            for axis, d in ((0, dx), (1, dy)):
                new = list(self.me)
                new[axis] += d * step
                if not any(x0 - 24 < new[0] < x1 + 24 and y0 - 24 < new[1] < y1 + 24 for x0, y0, x1, y1 in self.WALLS):
                    self.me = [min(max(new[0], 40), 1880), min(max(new[1], 110), 1000)]
            self.changed()
        if Button.right in self.pc.pressed:
            left = [b for b in self.belts if math.dist((b[0] + 20, b[1] + 20), self.pc.seen) > 26]
            if left != self.belts:
                self.belts = left
                self.changed()

    def paint(self, d):
        d.rectangle([0, 0, 1920, 1032], fill="#6b8f4e")
        d.text((40, 20), "WASD: walk.  Hold right mouse button over belts: remove them.", font=font(24, True), fill="white")
        for wall in self.WALLS:
            d.rectangle(wall, fill="#4a4a4a")
        for x, y in self.belts:
            d.rectangle([x, y, x + 40, y + 40], fill="#d9a520", outline="#222")
            d.text((x + 12, y + 6), ">", font=font(22, True), fill="#222")
        x, y = self.FLAG
        d.rectangle([x - 3, y - 50, x + 3, y + 30], fill="#222")
        d.polygon([(x + 3, y - 50), (x + 50, y - 32), (x + 3, y - 14)], fill="#dc2626")
        x, y = self.me
        d.ellipse([x - 22, y - 22, x + 22, y + 22], fill="#2563eb", outline="white", width=3)
        d.text((x - 16, y - 50), "You", font=font(18, True), fill="white")


class TwoScreens(App):
    """A window that can be dragged by its title bar, also to the other screen."""

    def __init__(self):
        super().__init__()
        self.x, self.y, self.grip = 600, 300, None

    def press(self, x, y):
        if self.x <= x <= self.x + 620 and self.y <= y <= self.y + 40:
            self.grip = (x - self.x, y - self.y)

    def move(self, x, y):
        if self.grip:
            self.x, self.y = x - self.grip[0], max(0, y - self.grip[1])
            self.changed()

    def release(self, x, y):
        self.grip = None

    def render(self, mon):
        img = self.desktop(mon)
        d = ImageDraw.Draw(img)
        self.window(d, self.x - mon.left, self.y, 620, 420, "Music player")
        d.text((self.x - mon.left + 40, self.y + 120), "♪ Summer mix", font=font(30, True), fill="#111")
        return img


class Video(App):
    """A page where a video plays all the time, with a button next to it."""

    def __init__(self):
        super().__init__()
        self.frame, self.liked, self.page, self.playing = 0, False, 0, True

    def tick(self, now):
        if self.playing and int(now * 30) != self.frame:
            self.frame = int(now * 30)
            self.changed()

    def press(self, x, y):
        if x > 1300 and y > 700:
            self.liked = True
        elif x > 1300:
            self.page += 1
        self.changed()

    def paint(self, d):
        self.window(d, 60, 30, 1800, 990, "Clips")
        for i in range(12):
            c = (self.frame * 9 + i * 20) % 255
            d.rectangle([120 + i * 80, 200, 200 + i * 80, 800], fill=(c, 90, 255 - c))
        d.rectangle([1320, 200, 1780, 640], fill="#e2e8f0" if self.page % 2 == 0 else "#fde68a")
        d.rounded_rectangle([1320, 720, 1500, 780], 8, fill="#16a34a" if self.liked else "#94a3b8")


class Quiet:
    """An overlay that shows nothing."""
    def __getattr__(self, name):
        return lambda *a, **k: None


def start(app, fps=30):
    """Plugs the simulated PC into Skyhand. Returns (pc, stream, executor, stop event)."""
    pc = PC(app)
    screen.mss = SimpleNamespace(mss=lambda: pc)
    screen.list_monitors = lambda: [LEFT, MAIN]
    actions.cursor_pos = lambda: pc.pos
    actions.send_move = pc.send_move
    stop = threading.Event()
    stream = screen.ScreenStream(fps=fps).start()
    ex = actions.Executor(stream, stop, cursor=Quiet())
    ex.mouse = ex.kb = pc
    return pc, stream, ex, stop
