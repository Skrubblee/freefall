"""Alltid-lyssna-läget: avgör om det du just sa var till Claude eller bara prat i rummet.

Mikrofonen lyssnar hela tiden och Whisper skriver ut allt lokalt. Varje mening går sedan
genom ett snabbt filter:

1. Lokala regler slänger direkt utfyllnad ("mm", "ja"), Whisper-hallucinationer och tomt.
2. En varm Claude Haiku-process (via samma Claude Code-prenumeration) läser meningen med
   lite sammanhang: vad som sades nyss, vilket fönster som är aktivt, om datorn spelar ljud
   just nu (då är tal ofta från videon) och vad Claude gjorde senast.
   Den svarar bara ja/nej plus en städad version av kommandot.

Osäkert räknas som nej: hellre att du får säga "Hej Claude" än att den gör något du inte bad om.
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

PROMPT = """Du är ett filter framför en röststyrd datorassistent som heter Claude. Mikrofonen lyssnar hela tiden, och varje meddelande innehåller en bit tal som just skrivits ut av taligenkänning (den kan ha stavfel).

Avgör om den NYA biten är riktad till assistenten: att användaren vill att datorn gör något eller ställer en fråga som assistenten ska svara på. Allt annat är bakgrundsprat.

Till assistenten (till_mig = true):
- Uppmaningar om datorn: pausa, spela, sätt på den här videon, nästa, stäng fliken, öppna YouTube, sök på …, scrolla ner, gör den större, helskärm, höj ljudet, gå tillbaka.
- Frågor om skärmen eller som en assistent ska svara på: vad är det här?, vem är det som pratar?, vad kostar den?, vad betyder det här ordet?, hur långt är klippet?
- Korta följdkommandon strax efter att assistenten gjort något: "en till", "längre ner", "nej, den andra", "högre".

Inte till assistenten (till_mig = false):
- Samtal med en annan person i rummet eller i telefon: namn, "vad sa du?", "ska vi äta?", "vill du ha kaffe?", berättelser, skämt, planer.
- Tal från en video, ett spel, tv eller musik som mikrofonen råkar höra. Är ljud igång från datorn och biten låter som en replik, en berättarröst, reklam, en sångtext eller någon som pratar till en publik, är det nästan alltid videon.
- Att tänka högt, halva meningar, utfyllnad (mm, ja, okej, aha), skratt, upprepningar av det som sägs i videon.

Väg in: ser det ut som en instruktion eller fråga till en dator? Passar den till fönstret som är aktivt? Fortsätter den ett pågående samtal med någon annan? Är du osäker: false.

Svara med exakt en rad JSON och inget annat:
{"till_mig": true eller false, "kommando": "begäran, kort och städad, på svenska (tom om false)"}"""

FILLERS = {"mm", "mhm", "mmm", "ja", "jaa", "nej", "nä", "okej", "ok", "aha", "ah", "eh", "öh", "hm",
           "hmm", "jaha", "precis", "exakt", "tack", "japp", "jo", "näe", "nja", "hej", "hallå"}

# Sådant Whisper hittar på i tystnad eller brus (vanligt på svenska).
HALLUCINATIONS = re.compile(
    r"textning\.nu|tack för att (du|ni) (tittade|lyssnade|tittat)|undertext(er|ning)|amara\.org|"
    r"svensktextning|prenumerera på kanalen|^\W*(musik|music|applåder)\W*$|^[\W♪]*$|"
    r"tack till .{0,60}(hjälpte|hjälp) (till )?med (videon|filmen|klippet|textningen)",
    re.IGNORECASE)


def _words(text: str) -> list[str]:
    return re.findall(r"[\wåäöÅÄÖ]+", text.lower())


def is_noise(text: str, domain_prompt: str = "") -> bool:
    """Saker som aldrig är ett kommando, så de behöver inte skickas vidare."""
    w = _words(text)
    if not w or HALLUCINATIONS.search(text):
        return True
    if all(x in FILLERS for x in w):
        return True
    if domain_prompt and len(w) >= 4:  # Whisper upprepar ibland bara sin egen ledtext
        pw = set(_words(domain_prompt))
        if sum(x in pw for x in w) / len(w) > 0.8:
            return True
    return False


# ---- signaler från datorn ----
_meter = None


def media_playing(threshold: float = 0.02) -> bool:
    """Spelar datorn upp ljud just nu (t.ex. en video)?"""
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
    """Håller en varm Claude Haiku-process och frågar den om varje mening."""

    def __init__(self, claude: str, env: dict, workdir: Path, model: str = "haiku",
                 max_turns: int = 20):
        self.claude, self.env, self.workdir, self.model = claude, env, workdir, model
        self.max_turns = max_turns
        self.recent: deque[tuple[float, str]] = deque(maxlen=6)  # vad som sagts nyss
        self.last_task: tuple[float, str] | None = None  # vad Claude gjorde senast
        self.lock = threading.Lock()
        self.proc: subprocess.Popen | None = None
        self.turns = 0
        threading.Thread(target=self._warm, daemon=True).start()

    def note_task(self, command: str):
        self.last_task = (time.time(), command)

    # ---- processen ----
    def _spawn(self):
        if self.proc is not None and self.proc.poll() is None and self.turns < self.max_turns:
            return
        self._close()
        self.proc = subprocess.Popen(
            [self.claude, "-p", "--input-format", "stream-json", "--output-format", "stream-json",
             "--verbose", "--model", self.model, "--effort", "low", "--tools", "",
             "--disable-slash-commands", "--strict-mcp-config", "--no-session-persistence",
             "--system-prompt", PROMPT],
            cwd=self.workdir, env=self.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.turns = 0

    def _warm(self):
        with self.lock:
            try:
                self._spawn()
            except Exception as e:
                print(f"[lyssna] Kunde inte starta filtret: {e}")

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

    # ---- frågan ----
    def _message(self, text: str) -> str:
        now = time.time()
        earlier = [f'- för {now - t:.0f} s sedan: "{s}"' for t, s in self.recent if now - t < 120]
        parts = ["Tidigare tal (äldst först):", *(earlier or ["- inget nyss"]),
                 f"Ljud spelas från datorn just nu: {'ja' if media_playing() else 'nej'}",
                 f"Aktivt fönster: {foreground_title() or 'okänt'}"]
        if self.last_task and now - self.last_task[0] < 60:
            parts.append(f'Assistenten gjorde för {now - self.last_task[0]:.0f} s sedan: "{self.last_task[1]}"')
        parts.append(f'NY BIT: "{text}"')
        return json.dumps({"type": "user", "message": {"role": "user", "content": "\n".join(parts)}},
                          ensure_ascii=False) + "\n"

    def classify(self, text: str, timeout: float = 6.0) -> tuple[bool, str, float]:
        """(till_mig, städat kommando, sekunder). Fel eller tidsgräns räknas som nej."""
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
                print(f"[lyssna] Filterfel: {e}")
                self._close()
                return False, "", time.perf_counter() - t0
        dt = time.perf_counter() - t0
        if result is None:
            self._close()  # hängde: börja om nästa gång
            return False, "", dt
        m = re.search(r"\{.*\}", result, re.S)
        try:
            data = json.loads(m.group(0)) if m else {}
        except json.JSONDecodeError:
            data = {}
        yes = bool(data.get("till_mig"))
        return yes, (str(data.get("kommando") or "").strip() or text) if yes else "", dt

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
