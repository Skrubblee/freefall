"""Röst: säg "Hej Claude" eller håll in vänster Alt (eller höger Ctrl). Allt körs lokalt med Whisper.

Två sätt att prata:
- Väckningsord: mikrofonen lyssnar hela tiden. När du pratar klipps talet ut
  (enkel röstdetektering) och tolkas lokalt. Bara det som börjar med
  "Hej Claude" blir ett kommando, allt annat kastas direkt.
  "Hej Claude, öppna YouTube"  → kommandot "öppna YouTube"
  "Hej Claude" … (paus) … "öppna YouTube"  → fungerar också
- Tryck-för-att-prata: håll in vänster Alt eller höger Ctrl, prata, släpp.
- Alltid lyssna (valfritt): inget väckningsord behövs. Allt du säger tolkas och ett
  filter (intent.py) avgör om det var till Claude eller bara prat i rummet.

Ljudet lämnar aldrig datorn.
"""

from __future__ import annotations

import glob
import os
import re
import site
import threading
import time
from collections import deque


def _add_cuda_dll_dirs() -> None:
    """Gör CUDA-biblioteken från pip-paketen (nvidia-cublas/cudnn) synliga för Whisper."""
    for sp in site.getsitepackages():
        for d in glob.glob(os.path.join(sp, "nvidia", "*", "bin")):
            try:
                os.add_dll_directory(d)
            except OSError:
                pass
            os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")


_add_cuda_dll_dirs()
# Windows utan utvecklarläge saknar symlänkar; cachen fungerar ändå, så varningen är bara brus.
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

import numpy as np  # noqa: E402
import sounddevice as sd  # noqa: E402

SAMPLE_RATE = 16000
BLOCK = 480  # 30 ms

# "hej/hey/hallå/okej + Claude", med de stavningar Whisper brukar hitta på.
WAKE_RE = re.compile(
    r"(?:^|\W)(?:hej|hey|hejsan|hallå|halla|hello|hi|okej|ok|okay|ey|ej)\W+"
    r"(?:claude|clode|claud|klod|klaud|klåd|clod|cloud|klo|klaude|cláudio|claudi)\b\W*",
    re.IGNORECASE,
)


DOMAIN_PROMPT = ("Spola tillbaka, spola fram, pausa, fullscreen, helskärm, YouTube, Chrome, "
                 "scrolla, stäng fliken, ny flik, sök på, klicka, stopp, avbryt.")


# Ord som får stå före väckningsordet ("eh, hej Claude", "okej hej Claude").
WAKE_PREFIX_OK = {"eh", "öh", "äh", "ehm", "hm", "hmm", "okej", "ok", "och", "men", "så", "ja",
                  "nej", "alltså", "du"}


def parse_wake(text: str) -> tuple[bool, str]:
    """Returnerar (väckt, kommandot efter väckningsordet)."""
    m = WAKE_RE.search(text.strip())
    if not m:
        return False, ""
    # Bara i början, efter högst ett par korta utfyllnadsord ("eh", "okej", "och"):
    # "Jag sa hej Claude till honom" mitt i en mening är inget kommando.
    before = re.findall(r"\w+", text.strip()[:m.start()].lower())
    if len(before) > 2 or any(w not in WAKE_PREFIX_OK for w in before):
        return False, ""
    return True, text.strip()[m.end():].strip(" ,.!?")


class Segmenter:
    """Enkel röstdetektering: anpassar sig till bakgrundsljudet (även när en video
    låter hela tiden) och klipper ut sammanhängande tal (avslutas efter en kort tystnad)."""

    def __init__(self, on_segment, silence_s: float = 0.55, max_s: float = 12.0):
        self.on_segment = on_segment  # anropas med (ljud, tidpunkt då talet började)
        self.silence_blocks = int(silence_s * SAMPLE_RATE / BLOCK)
        self.max_blocks = int(max_s * SAMPLE_RATE / BLOCK)
        self.history = deque(maxlen=100)  # ljudnivåer de senaste 3 s utan tal
        self.seg_rms: list[float] = []
        self.noise = 0.0
        self.pre = deque(maxlen=10)  # 0,3 s före talet, så första ordet inte klipps
        self.buf: list[np.ndarray] = []
        self.start_time = 0.0
        self.quiet = 0
        self.speech_blocks = 0
        self.n = 0

    def reset(self):
        self.buf, self.quiet, self.speech_blocks, self.seg_rms = [], 0, 0, []
        self.pre.clear()

    def feed(self, block: np.ndarray):
        rms = float(np.sqrt(np.mean(block * block)) + 1e-9)
        if not self.buf:  # lär bara av bakgrunden, inte av ditt tal
            self.history.append(rms)
            self.n += 1
            if self.n % 10 == 0:  # bakgrundsnivå = den lägre femtedelen av de senaste 3 s
                self.noise = float(np.percentile(self.history, 20))
        loud = rms > max(self.noise * 3.0, 0.006)
        if not self.buf:
            if loud:
                self.buf = list(self.pre) + [block]
                self.start_time = time.time() - len(self.buf) * BLOCK / SAMPLE_RATE
                self.quiet, self.speech_blocks = 0, 1
            else:
                self.pre.append(block)
            return
        self.buf.append(block)
        self.seg_rms.append(rms)
        if loud:
            self.quiet = 0
            self.speech_blocks += 1
        else:
            self.quiet += 1
        if self.quiet >= self.silence_blocks or len(self.buf) >= self.max_blocks:
            if len(self.buf) >= self.max_blocks:
                # Ett 12 s långt "tal" är oftast konstant bakgrundsljud (t.ex. en video):
                # lär dig den nivån så att nästa del delas upp rätt.
                self.noise = max(self.noise, float(np.percentile(self.seg_rms, 20)))
            audio = np.concatenate(self.buf)
            enough = self.speech_blocks >= 8  # minst ~0,25 s faktiskt tal
            self.buf, self.quiet, self.speech_blocks, self.seg_rms = [], 0, 0, []
            self.pre.clear()
            if enough:
                self.on_segment(audio, self.start_time)


class Voice:
    def __init__(self, on_text, on_status, model_size: str = "large-v3-turbo", language: str | None = "sv",
                 wake_word: bool = True, armed_seconds: float = 8.0, on_level=None,
                 gate_factory=None, always: bool = False):
        self.on_text = on_text
        self.gate_factory = gate_factory  # skapar IntentGate första gången alltid-läget slås på
        self.gate = None
        self.always = False
        self.on_level = on_level
        self.on_status = on_status
        self.model_size = model_size
        self.language = language
        self.wake_word = wake_word
        self.armed_seconds = armed_seconds
        self._want_always = always
        self.model = None
        self.device = "?"
        self._ptt = False
        self.paused = False
        self._ptt_chunks: list[np.ndarray] = []
        self._armed_until = 0.0
        self._armed_from = 0.0
        self._ignored_hint_until = 0.0
        self._model_lock = threading.Lock()
        self._jobs: deque = deque(maxlen=3)
        self._job_event = threading.Event()
        self._ready = threading.Event()
        self._segmenter = Segmenter(self._on_segment)
        self._stream: sd.InputStream | None = None
        self._last_audio = time.monotonic()  # när mikrofonen senast gav ljud
        threading.Thread(target=self._load, name="whisper-load", daemon=True).start()
        threading.Thread(target=self._worker, name="whisper", daemon=True).start()

    # ---- modell ----
    def _load(self):
        from faster_whisper import WhisperModel

        for device, compute in (("cuda", "int8_float16"), ("cuda", "float16"), ("cpu", "int8")):
            try:
                if device == "cuda":
                    self.on_status("Värmer upp grafikkortet för taligenkänning…", "idle")
                model = WhisperModel(self.model_size, device=device, compute_type=compute)
                list(model.transcribe(np.zeros(SAMPLE_RATE, dtype=np.float32),
                                      language=self.language)[0])  # uppvärmning
                self.model, self.device = model, device
                break
            except Exception as e:
                print(f"[röst] Whisper på {device} gick inte: {e}")
        self._ready.set()
        if self.model is None:
            print("[röst] Röststyrning är avstängd. Du kan fortfarande skriva kommandon.")
            self.on_status("Röst avstängd – skriv kommandon i konsolen", "error")
            return
        print(f"[röst] Whisper '{self.model_size}' redo på {self.device}.")
        if not self._open_stream():
            self.on_status("Hittar ingen mikrofon", "error")
        threading.Thread(target=self._watch_stream, name="mikrofon-vakt", daemon=True).start()
        if self._stream is None:
            return
        hint = 'Säg "Hej Claude …" eller håll in vänster Alt' if self.wake_word \
            else "Håll in vänster Alt och prata"
        self.on_status(f"Redo – {hint}", "idle")
        if self._want_always:
            self.set_always(True)

    # ---- alltid lyssna ----
    def set_always(self, on: bool):
        if on and not self.wake_word:  # före filtret, så ingen Haiku-process startas i onödan
            print("[lyssna] Alltid-läget behöver mikrofonen (starta utan --utan-vakeord).")
            return
        if on and self.gate is None:
            if self.gate_factory is None:
                print("[lyssna] Alltid-läget går inte att slå på här.")
                return
            self.gate = self.gate_factory()
        self.always = on
        if on:
            print("[lyssna] Lyssnar alltid: prata som vanligt, jag reagerar bara när du pratar med mig. "
                  "Säg \"Hej Claude, sluta lyssna hela tiden\" för att stänga av.")
            self.on_status("Lyssnar alltid", "listening", "Jag reagerar bara när du pratar med mig")
        else:
            print('[lyssna] Alltid-läget är av. Säg "Hej Claude" först igen.')
            self.on_status("Bara med Hej Claude", "idle", "Alltid-läget är av")

    def set_paused(self, on: bool):
        """Pausa lyssnandet (väckningsord och alltid-läget). Höger Ctrl fungerar fortfarande."""
        self.paused = on
        self._segmenter.reset()
        if on:
            print("[röst] Mikrofonen är pausad. Håll in vänster Alt för att prata ändå.")
            self.on_status("Mikrofonen är pausad", "idle", "Håll in vänster Alt för att prata")
        else:
            print("[röst] Lyssnar igen.")
            self.on_status("Lyssnar igen", "listening" if self.always else "idle")

    @property
    def available(self) -> bool:
        return self.model is not None

    # ---- ljudström ----
    def _open_stream(self, reinit: bool = False, quiet: bool = False) -> bool:
        """Öppnar standardmikrofonen. reinit: läs om ljudenheterna först (efter viloläge eller
        när en mikrofon kopplats in eller ur får de nya nummer i Windows)."""
        old, self._stream = self._stream, None
        if old is not None:
            try:
                old.abort()
                old.close()
            except Exception:
                pass
        try:
            if reinit:
                sd._terminate()  # PortAudio läser bara enhetslistan när den startas
                sd._initialize()
            self._segmenter.reset()
            self._last_audio = time.monotonic()
            self._stream = sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32",
                                          blocksize=BLOCK, callback=self._audio)
            self._stream.start()
            return True
        except Exception as e:
            self._stream = None
            if not quiet:
                print(f"[röst] Kunde inte öppna mikrofonen: {e}")
            return False

    def _check_stream(self) -> bool:
        """Ljudet ska komma var 30:e ms. Har det tystnat helt (viloläge, mikrofonen bytt)
        öppnas mikrofonen igen. Returnerar True om den öppnades om."""
        if time.monotonic() - self._last_audio < 3.0:
            return False
        was_open = self._stream is not None  # utan mikrofon: försök tyst igen tills en dyker upp
        if was_open:
            print("[röst] Mikrofonen gav inget ljud (t.ex. efter viloläge) – öppnar den igen.")
        if self._open_stream(reinit=True, quiet=not was_open):
            print(f"[röst] Mikrofonen är igång igen: {sd.query_devices(kind='input')['name']}")
            self.on_status("Mikrofonen är igång igen", "idle")
        return True

    def _watch_stream(self):
        while True:
            time.sleep(2.0)
            try:
                self._check_stream()
            except Exception as e:  # vakten får aldrig dö
                print(f"[röst] Mikrofonvakten: {e}")

    def _audio(self, indata, frames, t, status):
        self._last_audio = time.monotonic()  # först: en pausad mikrofon lever också (vakten)
        if self.paused and not self._ptt:
            return  # mikrofonen är pausad (prata-knappen fungerar ändå)
        block = indata[:, 0].copy()
        if self.on_level:  # låt orben följa rösten
            self.on_level(min(1.0, float(np.sqrt(np.mean(block * block))) / 0.06))
        if self._ptt:
            self._ptt_chunks.append(block)
        elif self.wake_word:
            self._segmenter.feed(block)

    def _on_segment(self, audio: np.ndarray, started: float):
        self._jobs.append(("wake", audio, started))
        self._job_event.set()

    # ---- tryck-för-att-prata ----
    def start(self):
        if self._ptt:
            return
        if not self._ready.is_set():
            self.on_status("Röstmodellen laddas fortfarande…", "idle")
            return
        if not self.available or self._stream is None:
            return
        self._ptt_chunks = []
        self._segmenter.reset()
        self._armed_until = 0
        self._ptt = True
        self.on_status("Lyssnar…", "listening")

    def stop(self):
        if not self._ptt:
            return
        self._ptt = False
        chunks, self._ptt_chunks = self._ptt_chunks, []
        audio = np.concatenate(chunks) if chunks else np.zeros(0, np.float32)
        if len(audio) < SAMPLE_RATE * 0.3:
            self.on_status("För kort – håll in knappen medan du pratar", "idle")
            return
        self._jobs.append(("ptt", audio, time.time()))
        self._job_event.set()

    def cancel(self):
        """Prata-knappen blev ett kortkommando (Alt+Tab …): släng inspelningen."""
        if self._ptt:
            self._ptt = False
            self._ptt_chunks = []
            self.on_status("", "idle")

    def follow_up(self, seconds: float = 5.0):
        """Efter att Claude gjort klart: lyssna en stund till utan "Hej Claude"."""
        if seconds <= 0 or not self.available or not self.wake_word or self._ptt:
            return
        until = time.time() + seconds
        self._armed_from = time.time() - 0.5
        self._armed_until = until
        self._ignored_hint_until = until + 20
        print(f"[röst] Lyssnar {seconds:.0f} s till – prata bara, inget \"Hej Claude\" behövs.")
        self.on_status(None, "listening")  # orben lyser, Claudes svar står kvar

        def expire():
            # Nollställ inte fönstret: ett kommando som började i tid får bli klart.
            if self._armed_until == until and not self._ptt and not self._segmenter.buf:
                self.on_status("", "idle")
        timer = threading.Timer(seconds + 1.0, expire)
        timer.daemon = True  # får inte hålla kvar programmet efter "avsluta"
        timer.start()

    # ---- tolkning ----
    def _transcribe(self, audio: np.ndarray, wake: bool) -> str:
        with self._model_lock:
            segments, _ = self.model.transcribe(
                audio, language=self.language, beam_size=1, vad_filter=True,
                vad_parameters={"min_speech_duration_ms": 120, "min_silence_duration_ms": 300},
                condition_on_previous_text=False,
                # Får Whisper att stava väckningsordet och vanliga datorord rätt.
                initial_prompt=("Hej Claude, " if wake else "") + DOMAIN_PROMPT)
            # Släng bitar som Whisper själv tror är tystnad eller gissningar.
            keep = [s.text.strip() for s in segments
                    if not (s.no_speech_prob > 0.6 and s.avg_logprob < -0.8)]
            return " ".join(keep).strip()

    def _worker(self):
        while True:
            self._job_event.wait()
            self._job_event.clear()
            while self._jobs:
                kind, audio, started = self._jobs.popleft()
                try:
                    self._handle(kind, audio, started)
                except Exception as e:
                    print(f"[röst] Fel vid tolkning: {e}")

    def _handle(self, kind: str, audio: np.ndarray, started: float):
        if kind == "ptt":
            self.on_status("Tolkar tal…", "thinking")
        t0 = time.perf_counter()
        text = self._transcribe(audio, wake=(kind == "wake"))
        ms = (time.perf_counter() - t0) * 1000
        if kind == "ptt":
            print(f"[röst] ({ms:.0f} ms) {text!r}")
            from .intent import HALLUCINATIONS
            if text and HALLUCINATIONS.search(text):
                # Bara påhittade eftertexter, inte utfyllnad: ett "ja" med knappen är ett svar.
                print("[röst] Ignorerat: Whisper hittade på det i tystnad.")
                text = ""
            if text:
                self.on_text(text)
            else:
                self.on_status("Hörde inget", "idle")
            return

        from .intent import is_noise
        from .quick import match as quick_match
        if is_noise(text, DOMAIN_PROMPT):
            return  # utfyllnad, brus eller något Whisper hittade på
        woke, command = parse_wake(text)
        if woke and self.gate is not None:
            self.gate.recent.append((time.time(), text))
        if woke:
            print(f"[röst] Väckt ({ms:.0f} ms): {text!r}")
            _beep(1000)
            if command:
                self._armed_until = 0
                self.on_text(command)
            else:
                self._armed_from = started
                self._armed_until = time.time() + self.armed_seconds
                self._ignored_hint_until = self._armed_until + 20
                self.on_status("Ja? Jag lyssnar…", "listening", "Säg vad jag ska göra")
        elif self._armed_from <= started < self._armed_until and text and not (self.always and self.gate):
            # Räknas från när du BÖRJADE prata, så långa kommandon inte klipps bort.
            print(f"[röst] Kommando ({ms:.0f} ms): {text!r}")
            self._armed_until = 0
            self.on_text(text)
        elif self.always and self.gate is not None and text and quick_match(text):
            # "Pausa", "scrolla ner" … är alltid till Claude: hoppa över filtret (~0,7 s snabbare).
            print(f"[lyssna] Snabbkommando ({ms:.0f} ms): {text!r}")
            _beep(1200)
            self.on_text(text)
        elif self.always and self.gate is not None and text:
            yes, cmd, dt = self.gate.classify(text)
            if yes:
                print(f"[lyssna] Till Claude ({ms:.0f} + {dt * 1000:.0f} ms): {cmd!r}")
                _beep(1200)
                self.on_text(cmd)
            else:
                print(f"[lyssna] Bakgrund ({dt * 1000:.0f} ms): {text!r}")
        elif text and time.time() < self._ignored_hint_until:
            # Strax efter ett väckningsord: säg till i stället för att tiga.
            print(f"[röst] Ignorerat (säg \"Hej Claude\" först): {text!r}")
            self.on_status("Hörde dig", "hint", 'Börja med "Hej Claude" – eller håll in vänster Alt')
        # Annat tal ignoreras helt (det är inte riktat till Claude).


def _beep(freq: int):
    try:
        import winsound
        threading.Thread(target=winsound.Beep, args=(freq, 90), daemon=True).start()
    except Exception:
        pass
