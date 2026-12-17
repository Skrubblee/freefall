"""Spoken language.

The interface (status bubble, console, tray menu) is English. What you *say* can be
English or Swedish (--language en / sv), and Claude answers in that language.
'auto' lets Whisper guess the language of each sentence.
"""

from __future__ import annotations

SPEECH = {
    "en": {
        "name": "English",
        "whisper": "en",
        "wake": "Hey Claude, ",
        # Helps Whisper spell common computer words correctly.
        "domain": ("Rewind, fast forward, pause, play, full screen, YouTube, Chrome, scroll down, "
                   "close the tab, new tab, search for, click, stop, cancel."),
    },
    "sv": {
        "name": "Swedish",
        "whisper": "sv",
        "wake": "Hej Claude, ",
        "domain": ("Spola tillbaka, spola fram, pausa, fullscreen, helskärm, YouTube, Chrome, "
                   "scrolla, stäng fliken, ny flik, sök på, klicka, stopp, avbryt."),
    },
    "auto": {
        "name": "the same language the user speaks",
        "whisper": None,
        "wake": "Hey Claude, ",
        "domain": ("Pause, play, full screen, YouTube, Chrome, scroll down, close the tab, "
                   "new tab, click, stop."),
    },
}

current = "en"


def set_language(code: str) -> None:
    global current
    if code not in SPEECH:
        raise ValueError(f"Unsupported language {code!r}; use one of: {', '.join(SPEECH)}")
    current = code


def get(key: str):
    return SPEECH[current][key]


def reply_language() -> str:
    return SPEECH[current]["name"]
