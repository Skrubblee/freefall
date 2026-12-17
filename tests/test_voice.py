"""Run: python -m tests.test_voice (from the repo root, in the Freefall venv)."""
from freefall.voice import parse_wake

assert parse_wake("Hej Claude, öppna YouTube") == (True, "öppna YouTube")
assert parse_wake("Okej, hej Claude pausa") == (True, "pausa")
assert parse_wake("Eh, hej Claude") == (True, "")
assert parse_wake("Hey Cloud, stäng fliken") == (True, "stäng fliken")
# In the middle of a sentence it is not a command.
assert parse_wake("Jag sa hej Claude till honom igår") == (False, "")
assert parse_wake("Han säger hej Claude hela tiden") == (False, "")
assert parse_wake("öppna YouTube") == (False, "")
print("ok")

from freefall.intent import is_noise

# Made-up captions Whisper hears in silence never become commands.
assert is_noise("Tack till elever och personer som hjälpte med videon.")
assert is_noise("Tack till elever och personal vid Kärm, som hjälpte med videon.")
assert not is_noise("Tack, kan du öppna videon")
assert not is_noise("öppna youtube")
print("ok")

import time
from freefall import voice as V

# The mic watchdog: a stream that stopped giving audio (sleep) is reopened, a live one is left alone.
opened = []


class FakeStream:
    def __init__(self, **kw):
        opened.append(self)
        self.closed = False

    def start(self): pass
    def abort(self): pass
    def close(self): self.closed = True


real = V.sd.InputStream, V.sd._terminate, V.sd._initialize, V.sd.query_devices
V.sd.InputStream, V.sd._terminate, V.sd._initialize = FakeStream, lambda: None, lambda: None
V.sd.query_devices = lambda kind=None: {"name": "testmikrofon"}
v = V.Voice.__new__(V.Voice)
v._stream, v._segmenter, v.on_status = None, V.Segmenter(lambda *a: None), lambda *a: None
assert v._open_stream() and len(opened) == 1
assert not v._check_stream()  # audio just arrived: nothing happens
v._last_audio = time.monotonic() - 10  # no audio for 10 s
assert v._check_stream() and len(opened) == 2 and opened[0].closed and v._stream is opened[1]
# A paused mic still gives audio: the watchdog must not reopen it.
import numpy as np
v.paused, v._ptt, v._last_audio = True, False, 0.0
v._audio(np.zeros((480, 1), np.float32), 480, None, None)
assert not v._check_stream() and len(opened) == 2
# Restore: sounddevice calls _terminate in a loop when Python exits.
V.sd.InputStream, V.sd._terminate, V.sd._initialize, V.sd.query_devices = real
print("ok")

from freefall import lang

# English wake word.
lang.set_language("en")
assert parse_wake("Hey Claude, open YouTube") == (True, "open YouTube")
assert parse_wake("Okay hey Claude pause") == (True, "pause")
assert parse_wake("I said hey Claude to him yesterday") == (False, "")
assert is_noise("Thanks for watching!")
assert not is_noise("open youtube")
print("ok")
