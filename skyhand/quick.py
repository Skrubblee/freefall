"""Quick commands: short, common commands done instantly, without asking Claude.

"Pause", "scroll down", "full screen", "close the tab" … don't need a big model.
Scrolling is done right away with the mouse in the middle of the active window. Button
clicks are done by Dexter (the local model), which looks at the screen and clicks with the
mouse just as when Claude asks for it. If anything goes wrong, Claude takes over as usual.

Only whole, short sentences count ("pause the video"), never a word in the middle of a longer
sentence, so ordinary talk never becomes a command. English and Swedish both work.
"""

from __future__ import annotations

import ctypes
import re
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass

from . import windows

_POLITE = (r"(?:(?:hej claude|hey claude|claude|kan du|snälla|du kan|can you|could you|please)"
           r"[ ,]+)*")
_THANKS = r"(?:[ ,]+(?:tack|snälla|nu|då|please|thanks|thank you|now))*"


@dataclass
class Quick:
    reply: str                  # shown to you, and told to Claude next time
    dexter: str | None = None   # instruction for Dexter (English)
    scroll: str | None = None   # "up" or "down"
    amount: int = 5
    hold: dict | None = None    # what the hold action needs: button and/or text, and duration
    walk: bool = False          # "go left" only means walking when a game is in front


# Small words around a hold command. More than for the other commands: "okay, play it again"
# is often said to a friend, but "okay, hold W" isn't.
_BEFORE = (r"(?:(?:hej claude|hey claude|claude|kan du|skulle du kunna|du får|snälla|du kan|can you|could you|please|jalla|bror|bro|"
           r"okej|ok|okay|asså|alltså|typ|bara|just|ja|nu|och)[ ,]+)*")
_AFTER = (r"(?:[ ,]+(?:tack|snälla|nu|då|please|thanks|thank you|now|bror|bro|jalla|åt mig|för mig|for me|"
          r"igen|again|hela tiden|samtidigt|så länge|tills vidare))*")
_STRIP = re.compile(rf"^{_BEFORE}(?P<what>.*?){_AFTER}$")


def _q(pattern: str) -> re.Pattern:
    return re.compile(rf"^{_POLITE}(?:{pattern}){_THANKS}$")


SV_MEDIA = r"(?: (?:videon|videoklippet|filmen|klippet|youtube|musiken|låten))?"
EN_MEDIA = r"(?: (?:the |this )?(?:video|clip|movie|film|youtube|music|song))?"
PAUSE = Quick("Paused.", dexter='Click the "Pause" button of the video player')
PLAY = Quick("Playing.", dexter='Click the "Play" button of the video player')
FULL = Quick("Full screen.", dexter='Click the "Full screen" button of the video player')
EXIT_FULL = Quick("Left full screen.", dexter='Click the "Exit full screen" button of the video player')
CLOSE_TAB = Quick("Closed the tab.", dexter='Click the "Close tab" X button on the active browser tab')
NEW_TAB = Quick("Opened a new tab.", dexter='Click the "New tab" + button in the browser tab bar')
BACK = Quick("Went back.", dexter='Click the "Back" arrow button of the browser')

COMMANDS: list[tuple[re.Pattern, Quick]] = [
    # Swedish
    (_q(rf"pausa{SV_MEDIA}|pause"), PAUSE),
    (_q(rf"(?:spela|spela upp|fortsätt spela|play)(?: igen)?{SV_MEDIA}|"
        r"fortsätt (?:videon|filmen|klippet|musiken|låten)"), PLAY),
    (_q(r"(?:gör |sätt på |kör )?(?:helskärm|fullskärm|full ?screen)(?: läge)?"), FULL),
    (_q(r"(?:avsluta|stäng av|lämna|gå ur) (?:helskärm|fullskärm|full ?screen)(?:släget)?"), EXIT_FULL),
    (_q(r"stäng (?:den här |den |denna )?fliken|stäng tabben"), CLOSE_TAB),
    (_q(r"(?:öppna )?(?:en )?ny flik|ny tabb"), NEW_TAB),
    (_q(r"gå tillbaka(?: en sida)?|föregående sida|bakåt"), BACK),
    (_q(r"(?:scrolla|skrolla|rulla) (?:ner|ned|nedåt)(?: lite)?"), Quick("Scrolled down.", scroll="down")),
    (_q(r"(?:scrolla|skrolla|rulla) (?:ner|ned|nedåt) (?:mycket|mer|långt)"),
     Quick("Scrolled down.", scroll="down", amount=12)),
    (_q(r"(?:scrolla|skrolla|rulla) upp(?:åt)?(?: lite)?"), Quick("Scrolled up.", scroll="up")),
    (_q(r"(?:scrolla|skrolla|rulla) upp(?:åt)? (?:mycket|mer|långt)"),
     Quick("Scrolled up.", scroll="up", amount=12)),
    (_q(r"(?:scrolla|skrolla|rulla) (?:högst )?upp till toppen|till toppen"),
     Quick("Scrolled to the top.", scroll="up", amount=40)),
    # English
    (_q(rf"pause{EN_MEDIA}|pause it"), PAUSE),
    (_q(rf"(?:play|resume|keep playing|unpause)(?: it)?{EN_MEDIA}(?: again)?|"
        r"continue (?:the )?(?:video|clip|movie|film|music|song)"), PLAY),
    (_q(r"(?:go |make it |put it in |switch to )?full ?screen(?: mode)?"), FULL),
    (_q(r"(?:exit|leave|close|get out of) full ?screen(?: mode)?"), EXIT_FULL),
    (_q(r"close (?:the |this )?tab"), CLOSE_TAB),
    (_q(r"(?:open )?(?:a )?new tab"), NEW_TAB),
    (_q(r"go back(?: a page)?|previous page"), BACK),
    (_q(r"scroll down(?: a bit| a little)?"), Quick("Scrolled down.", scroll="down")),
    (_q(r"scroll down (?:a lot|more|far)"), Quick("Scrolled down.", scroll="down", amount=12)),
    (_q(r"scroll up(?: a bit| a little)?"), Quick("Scrolled up.", scroll="up")),
    (_q(r"scroll up (?:a lot|more|far)"), Quick("Scrolled up.", scroll="up", amount=12)),
    (_q(r"scroll (?:all the way )?(?:up )?to the top|go to the top"),
     Quick("Scrolled to the top.", scroll="up", amount=40)),
]


# ---- holding buttons and keys ----
# "Håll in högerklick", "håll in W och space i tio sekunder", "hold left click", "gå framåt" (in games).
UNTIL_RELEASE = 600.0  # until you say "release", move the mouse or press Esc twice
_HOLD = re.compile(
    r"^(?:(?:tryck(?:a)?(?: ner| ned| in)? och |klicka och |fortsätta? (?:att )?|börja )?"
    r"(?:håll(?:a|er)? (?:typ |bara )?(?:in |inne |ner |ned |nere |nedtryckt )?|hål in )|"
    r"(?:press and |click and |keep |start )?hold(?:a|ing)? (?:down |in )?)(?P<what>.+)$")
_NOT_HOLD = re.compile(  # "hold on tight!", "keep left!"
    r"^(?:hålla?|hold(?:ing)?) (?:i|(?:the )?(?:vänster|höger|mitten|left|right|middle))$")
_RELEASE = re.compile(r"^(?:släpp(?:a)?(?: upp)?|sluta (?:att )?hålla? (?:in|inne|ner|ned|nere)|"
                      r"release|let go of|stop holding(?: down)?) (?P<what>.+)$")
_LET_GO = re.compile(  # only used while something is held
    r"(?:(?:stoppa?|stop|stanna|sluta|avbryt|cancel|abort|halt|släppa?|release|let go(?: of)?|stop holding)\b[ ,]*)+"
    r"(?:taget|upp|det|den|nu|the keys?|now|it|allt|allting|everything|båda|(?:alla )?knappar|knappen|knapparna|tangenten|musen|the button|the mouse|here|här|där|"
    r"(?:gå|springa|walking|running|moving)(?: \w+)?)?|stå still|stand still")
_FOR = re.compile(r"^(?P<what>.+?) (?:i|under|for) (?:typ |ungefär |like |about )?"
                  r"(?P<n>en halv|half an?|[\w,]+?) ?"
                  r"(?P<unit>sekunder|sekund|sek|s|minuter|minut|min|seconds?|secs?|minutes?)$")
_UNTIL = re.compile(r",? (?:tills|until|till) (?:jag|i) (?:säger|say|tell)\b.*$")
_DOWN = re.compile(r" (?:nere|nedtryckt|intryckt|inne|down)$")
_BUTTON = re.compile(
    r"^(?P<side>högra|vänstra|höger|vänster|mitten|mittersta|mellersta|right|left|middle)"
    # Whisper's spellings of "klick" included
    r"(?:[ -]?(?:mus|mouse|klick|klicka|klicken|klicket|klik|click|clic|klipp|fläck|knapp|knappen|musknapp|musknappen|button))*$")
_SIDES = {"höger": "right", "högra": "right", "vänster": "left", "vänstra": "left", "mitten": "middle",
          "mittersta": "middle", "mellersta": "middle"}
_KEY_NAMES = {
    "space": "space", "spacebar": "space", "space bar": "space", "mellanslag": "space",
    "mellanslaget": "space", "blanksteg": "space", "shift": "shift", "skift": "shift", "ctrl": "ctrl",
    "control": "ctrl", "kontroll": "ctrl", "alt": "alt", "tab": "tab", "tabb": "tab", "enter": "enter",
    "retur": "enter", "return": "enter", "esc": "esc", "escape": "esc", "backspace": "backspace",
    "delete": "delete", "shiften": "shift", "tabben": "tab", "spacebaren": "space", "dubbel v": "w", "dubbel-v": "w", "dubbelv": "w", "dubbelve": "w",
    "dubbelvé": "w", "dubbel ve": "w", "dubbel w": "w",
    "double u": "w", "double-u": "w", "ess": "s",
    "uppåtpil": "up", "uppåtpilen": "up", "uppil": "up", "pil upp": "up", "pil uppåt": "up",
    "up arrow": "up", "arrow up": "up", "nedåtpil": "down", "nedåtpilen": "down", "nerpil": "down",
    "pil ner": "down", "pil ned": "down", "pil nedåt": "down", "down arrow": "down", "arrow down": "down",
    "vänsterpil": "left", "vänsterpilen": "left", "pil vänster": "left", "vänster pil": "left", "left arrow": "left",
    "arrow left": "left", "högerpil": "right", "högerpilen": "right", "pil höger": "right", "höger pil": "right",
    "right arrow": "right", "arrow right": "right",
}
_NUMBERS = {"en halv": 0.5, "half a": 0.5, "half an": 0.5, "elva": 11, "tolv": 12, "tjugofem": 25,
            "fyrtio": 40, "fyrtiofem": 45, "femtio": 50, "sextio": 60, "hundra": 100, "forty": 40, "sixty": 60,
            "en": 1, "ett": 1, "två": 2, "tre": 3, "fyra": 4, "fem": 5, "sex": 6, "sju": 7, "åtta": 8,
            "nio": 9, "tio": 10, "femton": 15, "tjugo": 20, "trettio": 30, "a": 1, "one": 1, "two": 2,
            "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
            "fifteen": 15, "twenty": 20, "thirty": 30}

_WAY = (r"(?P<{0}>framåt|frammåt|tillbaka|fram|forwards?|ahead|bakåt|bak|backwards?|back|vänster|left|höger|right|"
        r"uppåt|upp|up|nedåt|neråt|ner|ned|down)")
_WALK = re.compile(
    r"^(?!go (?:right )?ahead)(?:fortsätta? (?:att )?|börja |keep |start )?"
    r"(?P<verb>walking|going|running|gå|spring|promenera|walk|go|run|move|sprint) (?:lite |en bit |snett |rakt |straight )*"
    r"(?:till |åt |to the )?" + _WAY.format("way") +
    r"(?: (?:och |and )?(?:till |åt |to the )?" + _WAY.format("way2") + r")?"
    r"(?P<bit> lite| en bit| a bit| a little)?$")
_WAYS = {"w": {"framåt", "frammåt", "fram", "forward", "forwards", "ahead", "uppåt", "upp", "up"},
         "s": {"bakåt", "tillbaka", "bak", "backward", "backwards", "back", "nedåt", "neråt", "ner", "ned", "down"},
         "a": {"vänster", "left"}, "d": {"höger", "right"}}


def _seconds(t: str) -> tuple[str, float] | None:
    """("w", 10.0) from "w i tio sekunder". None = an amount we don't understand."""
    t = _UNTIL.sub("", t)
    m = _FOR.match(t)
    if m is None:
        return t, UNTIL_RELEASE
    n = _NUMBERS.get(m["n"])
    if n is None:
        try:
            n = float(m["n"].replace(",", "."))
        except ValueError:
            return None
    if not 0 < n < 10000:
        return None
    return m["what"], min(n * (60 if m["unit"].startswith("min") else 1), UNTIL_RELEASE)


def _held_things(t: str) -> dict | None:
    """{"button": "right", "text": "shift+w"} from "högerklick, shift och w". None = something unknown."""
    button, keys = None, []
    for item in re.split(r",? (?:och(?: så| sen)?|and|&|plus|samt) |, ?| ?\+ ?|(?<=shift) (?=\w$)",
                         _DOWN.sub("", t)):
        # "den högra …", "W-knappen", "W:et", "mellanslagstangenten", "left shift"
        item = re.sub(r"^(?:the |den |både |bokstaven |knappen |tangenten |"
                      r"(?:vänster|left) (?=shift|skift|ctrl|control|alt))+|"
                      r"(?: |-|(?<=mellanslag)s)?(?:knappen|tangenten|key|button)$|(?<=^\w)[ -]et$| på musen$",
                      "", item).strip()
        if m := _BUTTON.match(item):
            if button:
                return None  # one button at a time
            button = _SIDES.get(m["side"], m["side"])
        elif key := _KEY_NAMES.get(item) or (
                item if re.fullmatch(r"[a-zåäö0-9]|f(?:[1-9]|1[0-2])", item) else None):
            if key not in keys:
                keys.append(key)
        else:
            return None
    keys.sort(key=lambda k: k not in ("ctrl", "shift", "alt"))  # modifiers go down first
    return {"button": button, "text": "+".join(keys) or None}


def match_hold(t: str) -> Quick | None:
    timed = _seconds(t)
    if timed is None:
        return None
    t, seconds = timed
    if _NOT_HOLD.match(t):
        return None
    if m := _HOLD.match(t):
        held = _held_things(m["what"])
        if held is None:
            return None
        names = [held["text"]] if held["text"] else []
        if held["button"]:
            names.append(f"{held['button']}-click")
        return Quick(f"Held {' + '.join(names)}.", hold={**held, "duration": seconds})
    if m := _WALK.match(t):
        keys = [k for k, words in _WAYS.items() if {m["way"], m["way2"]} & words]
        if m["way2"] and (len(keys) < 2 or set(keys) in ({"w", "s"}, {"a", "d"})):
            return None  # "left and left", "forward and back"
        if seconds == UNTIL_RELEASE and (m["bit"] or re.search(r" (?:lite|en bit) ", t)):
            seconds = 1.0
        if m["verb"] in ("spring", "run", "sprint", "running"):
            keys.insert(0, "shift")
        return Quick(f"Walked ({'+'.join(keys)}).", hold={"text": "+".join(keys), "duration": seconds},
                     walk=True)
    return None


def is_release(text: str) -> bool:
    """"Släpp", "okej stopp, stopp", "släpp högerklick", "stop holding W". Only ask while something
    is held: otherwise "stop" and "release" can mean anything."""
    t = normalize(text)
    bare = _STRIP.match(t)["what"]
    if _LET_GO.fullmatch(t) or _LET_GO.fullmatch(bare):
        return True
    m = _RELEASE.match(bare)
    return m is not None and _held_things(m["what"]) is not None


def normalize(text: str) -> str:
    t = text.lower().replace("’", "'")
    t = re.sub(r"(?<=\d)\.(?=\d)", ",", t)  # 2.5 seconds
    t = re.sub(r"[.!?;:\"…]", " ", t)
    return re.sub(r"\s+", " ", t).strip(" ,'")


def match(text: str, game: bool | None = None) -> Quick | None:
    """game: is a game in front? Then "go back" and "go left" mean walking. None = find out."""
    in_game = windows.in_game if game is None else lambda: game
    t = normalize(text)
    if len(t) > 80:  # quick commands are short; anything longer goes to Claude
        return None
    bare = _STRIP.match(t)["what"]
    if q := match_hold(bare):
        if not q.walk or in_game():
            return q
    if len(t) > 48:
        return None
    for pat, q in COMMANDS:
        if pat.match(t):
            return None if q is BACK and in_game() else q  # a game has no Back button
    return None


def foreground_rect() -> tuple[int, int, int, int] | None:
    user32 = ctypes.windll.user32
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return None
    r = wintypes.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(r)):
        return None
    return r.left, r.top, r.right, r.bottom


class QuickRunner:
    def __init__(self, screen, executor, overlay, stop_event: threading.Event, dexter=None):
        self.screen, self.executor, self.overlay = screen, executor, overlay
        self.stop_event, self.dexter = stop_event, dexter
        self.running = False
        self.done: list[str] = []  # told to Claude with the next command

    def _fg_center(self) -> tuple[int, int] | None:
        r = foreground_rect()
        if not r:
            return None
        cx, cy = (r[0] + r[2]) // 2, (r[1] + r[3]) // 2
        for m in self.screen.monitors:
            if m.left <= cx < m.left + m.width and m.top <= cy < m.top + m.height:
                # The middle of the window, a bit lower so we don't land on a header.
                return cx, min(cy + (r[3] - r[1]) // 8, m.top + m.height - 40)
        return None

    def can_run(self, q: Quick) -> bool:
        if q.hold:
            return True  # where your pointer is
        if q.dexter:
            p = self.screen.primary
            c = self._fg_center()
            return (self.dexter is not None and self.dexter.ready and c is not None
                    and self.screen.active is p
                    and p.left <= c[0] < p.left + p.width and p.top <= c[1] < p.top + p.height)
        return self._fg_center() is not None

    def run(self, text: str) -> bool:
        """Tries to do the command right away. False = let Claude do it."""
        q = match(text)
        if q is None or not self.can_run(q):
            return False
        t0 = time.perf_counter()
        self.stop_event.clear()
        self.running = True
        self.overlay.active(True)
        self.executor.start_tracking()
        ok, info = False, ""
        try:
            if q.hold:
                what = q.reply.rstrip(".").replace("Held", "Holding")
                self.overlay.status(f"{what} – say “release” or move the mouse to let go", "acting")
                info = self.executor.run("hold", q.hold)
                ok = True
            elif q.scroll:
                self.overlay.status(q.reply.replace("Scrolled", "Scrolling"), "acting")
                c = self._fg_center()
                self.executor.run("scroll", {"screen_xy": list(c), "scroll_direction": q.scroll,
                                             "scroll_amount": q.amount})
                ok, info = True, "scroll"
            else:
                self.overlay.status(f"Dexter: {q.reply}", "acting")
                ok, info = self.dexter.pointer(q.dexter, timeout_s=8)
        except Exception as e:  # e.g. Stopped when you take over
            ok, info = False, str(e) or type(e).__name__
        finally:
            self.executor.end_task()
            self.executor.finish_task()
            self.overlay.active(False)
            self.running = False
        dt = time.perf_counter() - t0
        if self.stop_event.is_set():
            self.overlay.status("Stopped – you're in control", "stopped")
            print(f"[quick] Stopped after {dt:.1f} s.")
            return True
        if not ok:
            print(f"[quick] Didn't work ({info}), Claude takes over.")
            return False
        self.done.append(q.reply.rstrip(".").lower())
        self.overlay.status(q.reply, "done")
        print(f"[quick] {q.reply} ({dt:.1f} s, {info}) – without Claude.")
        return True

    def take_notes(self) -> list[str]:
        notes, self.done = self.done, []
        return notes
