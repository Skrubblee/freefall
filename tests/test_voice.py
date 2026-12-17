"""Kör: python -m tests.test_voice (från repots rot, i Fritt falls venv)."""
from fritt_fall.voice import parse_wake

assert parse_wake("Hej Claude, öppna YouTube") == (True, "öppna YouTube")
assert parse_wake("Okej, hej Claude pausa") == (True, "pausa")
assert parse_wake("Eh, hej Claude") == (True, "")
assert parse_wake("Hey Cloud, stäng fliken") == (True, "stäng fliken")
# Mitt i en mening är det inget kommando.
assert parse_wake("Jag sa hej Claude till honom igår") == (False, "")
assert parse_wake("Han säger hej Claude hela tiden") == (False, "")
assert parse_wake("öppna YouTube") == (False, "")
print("ok")

from fritt_fall.intent import is_noise

# Påhittade eftertexter som Whisper hör i tystnad blir aldrig kommandon.
assert is_noise("Tack till elever och personer som hjälpte med videon.")
assert is_noise("Tack till elever och personal vid Kärm, som hjälpte med videon.")
assert not is_noise("Tack, kan du öppna videon")
assert not is_noise("öppna youtube")
print("ok")

import time
from fritt_fall import voice as V

# Mikrofonvakten: en ström som slutat ge ljud (viloläge) öppnas igen, en levande lämnas i fred.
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
assert not v._check_stream()  # ljudet kom nyss: inget händer
v._last_audio = time.monotonic() - 10  # inget ljud på 10 s
assert v._check_stream() and len(opened) == 2 and opened[0].closed and v._stream is opened[1]
# En pausad mikrofon ger fortfarande ljud: vakten får inte öppna om den.
import numpy as np
v.paused, v._ptt, v._last_audio = True, False, 0.0
v._audio(np.zeros((480, 1), np.float32), 480, None, None)
assert not v._check_stream() and len(opened) == 2
# Återställ: sounddevice anropar _terminate i en loop när Python avslutas.
V.sd.InputStream, V.sd._terminate, V.sd._initialize, V.sd.query_devices = real
print("ok")
