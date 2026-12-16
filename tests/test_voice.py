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
