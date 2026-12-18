"""Always-listen mode: decides whether what you just said was meant for Claude or was
just talk in the room.

The microphone listens all the time and Whisper transcribes everything locally. Each
sentence then goes through a fast filter:

1. Local rules immediately drop fillers ("mm", "yeah"), Whisper hallucinations and empty text.
2. A warm Claude Haiku process (through the same Claude Code subscription) reads the sentence
   with a little context: what was said just before, which window is active, whether the
   computer is playing audio right now (then speech is often from the video) and what Claude
   did last. It answers yes/no plus a cleaned-up version of the command.

Unsure counts as no: better that you say "Hey Claude" than that it does something you didn't ask for.
"""

from __future__ import annotations

import ctypes
import json
import re
import subprocess
import threading
import time
from collections import deque
from pathlib import Path

from . import lang

PROMPT = """You are a filter in front of a voice-controlled computer assistant called Claude. The microphone listens all the time, and every message contains a piece of speech that speech recognition just transcribed (it may contain spelling mistakes). The user speaks {language}.

Decide whether the NEW piece is directed at the assistant: the user wants the computer to do something, or asks a question the assistant should answer. Everything else is background talk.

For the assistant (for_me = true):
- Requests about the computer: pause, play, put this video on, next, close the tab, open YouTube, search for …, scroll down, make it bigger, full screen, turn it up, go back. In Swedish: pausa, spela, stäng fliken, öppna YouTube, sök på …, scrolla ner, helskärm, höj ljudet, gå tillbaka.
- Controlling a game for the user: hold right-click, hold W, hold space, hold shift and W, walk forward, go left, run back, release. In Swedish: håll in högerklick, håll in W, gå framåt, spring åt vänster, släpp. Exception: if it sounds like the user is guiding a friend they play with (a name, "you should", a running conversation), it is background talk.
- Questions about the screen or for an assistant to answer: what is this?, who is talking?, how much does it cost?, what does this word mean?, how long is the clip?
- Short follow-ups right after the assistant did something: "one more", "further down", "no, the other one", "louder".

Not for the assistant (for_me = false):
- Conversation with another person in the room or on the phone: names, "what did you say?", "shall we eat?", "do you want coffee?", stories, jokes, plans.
- Speech from a video, game, TV or music that the microphone happens to hear. If audio is playing from the computer and the piece sounds like a line of dialogue, a narrator, an ad, song lyrics or someone addressing an audience, it is almost always the video.
- Thinking aloud, half sentences, fillers (mm, yeah, okay, aha), laughter, repeating what the video says.

Consider: does it look like an instruction or question to a computer? Does it fit the active window? Does it continue an ongoing conversation with someone else? If unsure: false.

Answer with exactly one line of JSON and nothing else:
{{"for_me": true or false, "command": "the request, short and cleaned up, in the language it was spoken (empty if false)"}}"""

FILLERS = {"mm", "mhm", "mmm", "ja", "jaa", "nej", "nä", "okej", "ok", "aha", "ah", "eh", "öh", "hm",
           "hmm", "jaha", "precis", "exakt", "tack", "japp", "jo", "näe", "nja", "hej", "hallå",
           "yeah", "yes", "yep", "no", "nope", "okay", "uh", "um", "oh", "right", "exactly",
           "thanks", "hi", "hello", "huh", "wow"}

# Things Whisper makes up from silence or noise (common in both languages).
HALLUCINATIONS = re.compile(
    r"textning\.nu|tack för att (du|ni) (tittade|lyssnade|tittat)|undertext(er|ning)|amara\.org|"
    r"svensktextning|prenumerera på kanalen|^\W*(musik|music|applåder|applause)\W*$|^[\W♪]*$|"
    r"tack till .{0,60}(hjälpte|hjälp) (till )?med (videon|filmen|klippet|textningen)|"
    r"thanks? (you )?for watching|thank you for listening|please subscribe|"
    r"subtitles by|captions by|like and subscribe",
    re.IGNORECASE)


def _words(text: str) -> list[str]:
    return re.findall(r"[\wåäöÅÄÖ]+", text.lower())


def is_noise(text: str, domain_prompt: str = "") -> bool:
    """Things that are never a command, so they don't need to go any further."""
    w = _words(text)
    if not w or HALLUCINATIONS.search(text):
        return True
    if all(x in FILLERS for x in w):
        return True
    if domain_prompt and len(w) >= 4:  # Whisper sometimes just repeats its own prompt
        pw = set(_words(domain_prompt))
        if sum(x in pw for x in w) / len(w) > 0.8:
            return True
    return False


# ---- signals from the computer ----
_meter = None


def media_playing(threshold: float = 0.02) -> bool:
    """Is the computer playing audio right now (e.g. a video)?"""
    global _meter
    try:
        if _meter is None:
            from ctypes import POINTER, cast

            from comtypes import CLSCTX_ALL
            from pycaw.pycaw import AudioUtilities, IAudioMeterInformation
            dev = AudioUtilities.GetSpeakers()
            dev = getattr(dev, "_dev", dev)
            _meter = cast(dev.Activate(IAudioMeterInformation._iid_, CLSCTX_ALL, None),
                          POINTER(IAudioMeterInformation))
        return _meter.GetPeakValue() > threshold
    except Exception:
        return False


def foreground_title() -> str:
    user32 = ctypes.windll.user32
    hwnd = user32.GetForegroundWindow()
    n = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value[:120]


class IntentGate:
    """Keeps a warm Claude Haiku process and asks it about every sentence."""

    def __init__(self, claude: str, env: dict, workdir: Path, model: str = "haiku",
                 max_turns: int = 20):
        self.claude, self.env, self.workdir, self.model = claude, env, workdir, model
        self.max_turns = max_turns
        self.recent: deque[tuple[float, str]] = deque(maxlen=6)  # what was said just before
        self.last_task: tuple[float, str] | None = None  # what Claude did last
        self.lock = threading.Lock()
        self.proc: subprocess.Popen | None = None
        self.turns = 0
        threading.Thread(target=self._warm, daemon=True).start()

    def note_task(self, command: str):
        self.last_task = (time.time(), command)

    # ---- the process ----
    def _spawn(self):
        if self.proc is not None and self.proc.poll() is None and self.turns < self.max_turns:
            return
        self._close()
        self.proc = subprocess.Popen(
            [self.claude, "-p", "--input-format", "stream-json", "--output-format", "stream-json",
             "--verbose", "--model", self.model, "--effort", "low", "--tools", "",
             "--disable-slash-commands", "--strict-mcp-config", "--no-session-persistence",
             "--system-prompt", PROMPT.format(language=lang.reply_language())],
            cwd=self.workdir, env=self.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.turns = 0

    def _warm(self):
        with self.lock:
            try:
                self._spawn()
            except Exception as e:
                print(f"[listen] Could not start the filter: {e}")

    def _close(self):
        if self.proc is not None:
            try:
                self.proc.kill()
            except Exception:
                pass
            self.proc = None

    def close(self):
        with self.lock:
            self._close()

    # ---- the question ----
    def _message(self, text: str) -> str:
        now = time.time()
        earlier = [f'- {now - t:.0f} s ago: "{s}"' for t, s in self.recent if now - t < 120]
        parts = ["Earlier speech (oldest first):", *(earlier or ["- nothing just now"]),
                 f"Audio playing from the computer right now: {'yes' if media_playing() else 'no'}",
                 f"Active window: {foreground_title() or 'unknown'}"]
        if self.last_task and now - self.last_task[0] < 60:
            parts.append(f'The assistant did this {now - self.last_task[0]:.0f} s ago: "{self.last_task[1]}"')
        parts.append(f'NEW PIECE: "{text}"')
        return json.dumps({"type": "user", "message": {"role": "user", "content": "\n".join(parts)}},
                          ensure_ascii=False) + "\n"

    def classify(self, text: str, timeout: float = 6.0) -> tuple[bool, str, float]:
        """(for_me, cleaned-up command, seconds). Errors or timeouts count as no."""
        t0 = time.perf_counter()
        with self.lock:
            try:
                self._spawn()
                msg = self._message(text)
                self.recent.append((time.time(), text))
                self.proc.stdin.write(msg)
                self.proc.stdin.flush()
                self.turns += 1
                result = self._read_result(timeout)
            except Exception as e:
                print(f"[listen] Filter error: {e}")
                self._close()
                return False, "", time.perf_counter() - t0
        dt = time.perf_counter() - t0
        if result is None:
            self._close()  # hung: start over next time
            return False, "", dt
        m = re.search(r"\{.*\}", result, re.S)
        try:
            data = json.loads(m.group(0)) if m else {}
        except json.JSONDecodeError:
            data = {}
        yes = bool(data.get("for_me"))
        return yes, (str(data.get("command") or "").strip() or text) if yes else "", dt

    def _read_result(self, timeout: float) -> str | None:
        box: list = []

        def read():
            for line in self.proc.stdout:
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if ev.get("type") == "result":
                    box.append(ev.get("result") or "")
                    return

        th = threading.Thread(target=read, daemon=True)
        th.start()
        th.join(timeout)
        return box[0] if box else None
