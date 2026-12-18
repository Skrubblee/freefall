"""Voice: say "Hey Claude", or hold left Alt (or right Ctrl). Everything runs locally with Whisper.

Ways to talk:
- Wake word: the microphone listens all the time. Speech is cut out with simple voice
  activity detection and transcribed locally. Only sentences that start with
  "Hey Claude" become commands; everything else is thrown away.
    "Hey Claude, open YouTube"              -> the command "open YouTube"
    "Hey Claude" ... (pause) ... "open YouTube"  -> also works
- Push to talk: hold left Alt or right Ctrl, speak, release.
- Always listen (optional): no wake word needed. Everything you say is transcribed and a
  filter (intent.py) decides whether it was meant for Claude or just talk in the room.

Audio never leaves the computer.
"""

from __future__ import annotations

import glob
import os
import re
import site
import threading
import time
from collections import deque

from . import lang


def _add_cuda_dll_dirs() -> None:
    """Make the CUDA libraries from the pip packages (nvidia-cublas/cudnn) visible to Whisper."""
    for sp in site.getsitepackages():
        for d in glob.glob(os.path.join(sp, "nvidia", "*", "bin")):
            try:
                os.add_dll_directory(d)
            except OSError:
                pass
            os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")


_add_cuda_dll_dirs()
# Windows without developer mode has no symlinks; the cache still works, so the warning is noise.
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

import numpy as np  # noqa: E402
import sounddevice as sd  # noqa: E402

SAMPLE_RATE = 16000
BLOCK = 480  # 30 ms

# "hey/hi/okay + Claude" (and Swedish "hej/hallå/okej"), with the spellings Whisper tends to invent.
WAKE_RE = re.compile(
    r"(?:^|\W)(?:hej|hey|hejsan|hallå|halla|hello|hi|okej|ok|okay|ey|ej)\W+"
    r"(?:claude|clode|claud|klod|klaud|klåd|clod|cloud|klo|klaude|cláudio|claudi)\b\W*",
    re.IGNORECASE,
)

# Words allowed before the wake word ("uh, hey Claude", "okay hey Claude").
WAKE_PREFIX_OK = {"eh", "öh", "äh", "ehm", "hm", "hmm", "okej", "ok", "och", "men", "så", "ja",
                  "nej", "alltså", "du", "uh", "um", "okay", "and", "so", "yes", "yeah", "no",
                  "oh", "well"}


def domain_prompt() -> str:
    return lang.get("domain")


def parse_wake(text: str) -> tuple[bool, str]:
    """Returns (woken, the command after the wake word)."""
    m = WAKE_RE.search(text.strip())
    if not m:
        return False, ""
    # Only at the start, after at most a couple of short fillers ("uh", "okay", "and"):
    # "I said hey Claude to him" in the middle of a sentence is not a command.
    before = re.findall(r"\w+", text.strip()[:m.start()].lower())
    if len(before) > 2 or any(w not in WAKE_PREFIX_OK for w in before):
        return False, ""
    return True, text.strip()[m.end():].strip(" ,.!?")


class Segmenter:
    """Simple voice activity detection: adapts to the background level (even when a video
    plays the whole time) and cuts out continuous speech (ends after a short silence)."""

    def __init__(self, on_segment, silence_s: float = 0.55, max_s: float = 12.0):
        self.on_segment = on_segment  # called with (audio, time the speech started)
        self.silence_blocks = int(silence_s * SAMPLE_RATE / BLOCK)
        self.max_blocks = int(max_s * SAMPLE_RATE / BLOCK)
        self.history = deque(maxlen=100)  # levels of the last 3 s without speech
        self.seg_rms: list[float] = []
        self.noise = 0.0
        self.pre = deque(maxlen=10)  # 0.3 s before the speech, so the first word isn't cut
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
        if not self.buf:  # learn only from the background, not from your speech
            self.history.append(rms)
            self.n += 1
            if self.n % 10 == 0:  # background level = the lower fifth of the last 3 s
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
                # 12 s of "speech" is usually constant background sound (a video):
                # learn that level so the next part is split correctly.
                self.noise = max(self.noise, float(np.percentile(self.seg_rms, 20)))
            audio = np.concatenate(self.buf)
            enough = self.speech_blocks >= 8  # at least ~0.25 s of actual speech
            self.buf, self.quiet, self.speech_blocks, self.seg_rms = [], 0, 0, []
            self.pre.clear()
            if enough:
                self.on_segment(audio, self.start_time)


class Voice:
    def __init__(self, on_text, on_status, model_size: str = "large-v3-turbo",
                 wake_word: bool = True, armed_seconds: float = 8.0, on_level=None,
                 gate_factory=None, always: bool = False, urgent=None):
        self.on_text = on_text
        self.urgent = urgent or (lambda text: False)  # "release" while a key is held: never filtered
        self.gate_factory = gate_factory  # creates the IntentGate the first time always-listen is on
        self.gate = None
        self.always = False
        self.on_level = on_level
        self.on_status = on_status
        self.model_size = model_size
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
        self._last_audio = time.monotonic()  # when the microphone last delivered audio
        threading.Thread(target=self._load, name="whisper-load", daemon=True).start()
        threading.Thread(target=self._worker, name="whisper", daemon=True).start()

    @property
    def language(self) -> str | None:
        return lang.get("whisper")

    # ---- model ----
    def _load(self):
        from faster_whisper import WhisperModel

        for device, compute in (("cuda", "int8_float16"), ("cuda", "float16"), ("cpu", "int8")):
            try:
                if device == "cuda":
                    self.on_status("Warming up speech recognition…", "idle")
                model = WhisperModel(self.model_size, device=device, compute_type=compute)
                list(model.transcribe(np.zeros(SAMPLE_RATE, dtype=np.float32),
                                      language=self.language)[0])  # warm-up
                self.model, self.device = model, device
                break
            except Exception as e:
                print(f"[voice] Whisper on {device} failed: {e}")
        self._ready.set()
        if self.model is None:
            print("[voice] Voice control is off. You can still type commands.")
            self.on_status("Voice off – type commands in the console", "error")
            return
        print(f"[voice] Whisper '{self.model_size}' ready on {self.device}.")
        if not self._open_stream():
            self.on_status("No microphone found", "error")
        threading.Thread(target=self._watch_stream, name="mic-watchdog", daemon=True).start()
        if self._stream is None:
            return
        hint = 'Say "Hey Claude …" or hold left Alt' if self.wake_word else "Hold left Alt and speak"
        self.on_status(f"Ready – {hint}", "idle")
        if self._want_always:
            self.set_always(True)

    # ---- always listen ----
    def set_always(self, on: bool):
        if on and not self.wake_word:  # before the gate, so no Haiku process starts for nothing
            print("[listen] Always-listen needs the microphone (start without --no-wake-word).")
            return
        if on and self.gate is None:
            if self.gate_factory is None:
                print("[listen] Always-listen can't be turned on here.")
                return
            self.gate = self.gate_factory()
        self.always = on
        if on:
            print("[listen] Always listening: talk as usual, I only react when you talk to me. "
                  'Say "Hey Claude, stop always listening" to turn it off.')
            self.on_status("Always listening", "listening", "I only react when you talk to me")
        else:
            print('[listen] Always-listen is off. Say "Hey Claude" first again.')
            self.on_status("Wake word only", "idle", "Always-listen is off")

    def set_paused(self, on: bool):
        """Pause listening (wake word and always-listen). Push to talk still works."""
        self.paused = on
        self._segmenter.reset()
        if on:
            print("[voice] Microphone paused. Hold left Alt to talk anyway.")
            self.on_status("Microphone paused", "idle", "Hold left Alt to talk")
        else:
            print("[voice] Listening again.")
            self.on_status("Listening again", "listening" if self.always else "idle")

    @property
    def available(self) -> bool:
        return self.model is not None

    # ---- audio stream ----
    def _open_stream(self, reinit: bool = False, quiet: bool = False) -> bool:
        """Opens the default microphone. reinit: re-read the audio devices first (after sleep,
        or when a microphone is plugged in or out, Windows renumbers them)."""
        old, self._stream = self._stream, None
        if old is not None:
            try:
                old.abort()
                old.close()
            except Exception:
                pass
        try:
            if reinit:
                sd._terminate()  # PortAudio only reads the device list when it starts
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
                print(f"[voice] Could not open the microphone: {e}")
            return False

    def _check_stream(self) -> bool:
        """Audio should arrive every 30 ms. If it has stopped completely (sleep, microphone
        changed) the microphone is reopened. Returns True if it was reopened."""
        if time.monotonic() - self._last_audio < 3.0:
            return False
        was_open = self._stream is not None  # without a mic: retry quietly until one appears
        if was_open:
            print("[voice] The microphone went silent (e.g. after sleep) – reopening it.")
        if self._open_stream(reinit=True, quiet=not was_open):
            print(f"[voice] Microphone is back: {sd.query_devices(kind='input')['name']}")
            self.on_status("Microphone is back", "idle")
        return True

    def _watch_stream(self):
        while True:
            time.sleep(2.0)
            try:
                self._check_stream()
            except Exception as e:  # the watchdog must never die
                print(f"[voice] Microphone watchdog: {e}")

    def _audio(self, indata, frames, t, status):
        self._last_audio = time.monotonic()  # first: a paused microphone is alive too (watchdog)
        if self.paused and not self._ptt:
            return  # microphone paused (push to talk still works)
        block = indata[:, 0].copy()
        if self.on_level:  # let the orb follow your voice
            self.on_level(min(1.0, float(np.sqrt(np.mean(block * block))) / 0.06))
        if self._ptt:
            self._ptt_chunks.append(block)
        elif self.wake_word:
            self._segmenter.feed(block)

    def _on_segment(self, audio: np.ndarray, started: float):
        self._jobs.append(("wake", audio, started))
        self._job_event.set()

    # ---- push to talk ----
    def start(self):
        if self._ptt:
            return
        if not self._ready.is_set():
            self.on_status("The speech model is still loading…", "idle")
            return
        if not self.available or self._stream is None:
            return
        self._ptt_chunks = []
        self._segmenter.reset()
        self._armed_until = 0
        self._ptt = True
        self.on_status("Listening…", "listening")

    def stop(self):
        if not self._ptt:
            return
        self._ptt = False
        chunks, self._ptt_chunks = self._ptt_chunks, []
        audio = np.concatenate(chunks) if chunks else np.zeros(0, np.float32)
        if len(audio) < SAMPLE_RATE * 0.3:
            self.on_status("Too short – hold the key while you speak", "idle")
            return
        self._jobs.append(("ptt", audio, time.time()))
        self._job_event.set()

    def cancel(self):
        """The talk key became a shortcut (Alt+Tab …): drop the recording."""
        if self._ptt:
            self._ptt = False
            self._ptt_chunks = []
            self.on_status("", "idle")

    def follow_up(self, seconds: float = 5.0):
        """After Claude finishes: keep listening a little while without "Hey Claude"."""
        if seconds <= 0 or not self.available or not self.wake_word or self._ptt:
            return
        until = time.time() + seconds
        self._armed_from = time.time() - 0.5
        self._armed_until = until
        self._ignored_hint_until = until + 20
        print(f"[voice] Listening {seconds:.0f} s more – just talk, no \"Hey Claude\" needed.")
        self.on_status(None, "listening")  # the orb lights up, Claude's answer stays

        def expire():
            # Don't reset the window: a command that started in time may finish.
            if self._armed_until == until and not self._ptt and not self._segmenter.buf:
                self.on_status("", "idle")
        timer = threading.Timer(seconds + 1.0, expire)
        timer.daemon = True  # must not keep the program alive after quitting
        timer.start()

    # ---- transcription ----
    def _transcribe(self, audio: np.ndarray, wake: bool) -> str:
        with self._model_lock:
            segments, _ = self.model.transcribe(
                audio, language=self.language, beam_size=1, vad_filter=True,
                vad_parameters={"min_speech_duration_ms": 120, "min_silence_duration_ms": 300},
                condition_on_previous_text=False,
                # Makes Whisper spell the wake word and common computer words correctly.
                initial_prompt=(lang.get("wake") if wake else "") + domain_prompt())
            # Drop pieces Whisper itself thinks are silence or guesses.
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
                    print(f"[voice] Transcription error: {e}")

    def _handle(self, kind: str, audio: np.ndarray, started: float):
        if kind == "ptt":
            self.on_status("Transcribing…", "thinking")
        t0 = time.perf_counter()
        text = self._transcribe(audio, wake=(kind == "wake"))
        ms = (time.perf_counter() - t0) * 1000
        if kind == "ptt":
            print(f"[voice] ({ms:.0f} ms) {text!r}")
            from .intent import HALLUCINATIONS
            if text and HALLUCINATIONS.search(text):
                # Only invented subtitles, not fillers: a "yes" with the key held is an answer.
                print("[voice] Ignored: Whisper made that up from silence.")
                text = ""
            if text:
                self.on_text(text)
            else:
                self.on_status("Didn't hear anything", "idle")
            return

        from .intent import is_noise
        from .quick import match as quick_match
        if is_noise(text, domain_prompt()):
            return  # fillers, noise or something Whisper made up
        if self.urgent(text):
            print(f"[voice] ({ms:.0f} ms) {text!r}")
            self.on_text(text)
            return
        woke, command = parse_wake(text)
        if woke and self.gate is not None:
            self.gate.recent.append((time.time(), text))
        if woke:
            print(f"[voice] Woken ({ms:.0f} ms): {text!r}")
            _beep(1000)
            if command:
                self._armed_until = 0
                self.on_text(command)
            else:
                self._armed_from = started
                self._armed_until = time.time() + self.armed_seconds
                self._ignored_hint_until = self._armed_until + 20
                self.on_status("Yes? I'm listening…", "listening", "Tell me what to do")
        elif self._armed_from <= started < self._armed_until and text and not (self.always and self.gate):
            # Counted from when you STARTED talking, so long commands aren't cut off.
            print(f"[voice] Command ({ms:.0f} ms): {text!r}")
            self._armed_until = 0
            self.on_text(text)
        elif (self.always and self.gate is not None and text
              and (quick := quick_match(text)) and quick.hold is None):
            # "Pause", "scroll down" … are always for Claude: skip the filter (~0.7 s faster).
            # Not "go left" and "hold W": in a game you say that to your friends too.
            print(f"[listen] Quick command ({ms:.0f} ms): {text!r}")
            _beep(1200)
            self.on_text(text)
        elif self.always and self.gate is not None and text:
            yes, cmd, dt = self.gate.classify(text)
            if yes:
                print(f"[listen] For Claude ({ms:.0f} + {dt * 1000:.0f} ms): {cmd!r}")
                _beep(1200)
                self.on_text(cmd)
            else:
                print(f"[listen] Background ({dt * 1000:.0f} ms): {text!r}")
        elif text and time.time() < self._ignored_hint_until:
            # Right after a wake word: say so instead of staying silent.
            print(f"[voice] Ignored (say \"Hey Claude\" first): {text!r}")
            self.on_status("Heard you", "hint", 'Start with "Hey Claude" – or hold left Alt')
        # Other speech is ignored completely (it wasn't meant for Claude).


def _beep(freq: int):
    try:
        import winsound
        threading.Thread(target=winsound.Beep, args=(freq, 90), daemon=True).start()
    except Exception:
        pass
