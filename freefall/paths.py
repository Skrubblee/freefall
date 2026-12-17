"""Where Freefall keeps its files: %USERPROFILE%\\.freefall

Holds the Python environment, the Claude Code login used by Freefall, the optional
Dexter server, the memory file and logs. Older installs used .fritt-fall; that folder
is still used if it has an install and .freefall does not.
"""

from __future__ import annotations

import os
from pathlib import Path


def _data_dir() -> Path:
    override = os.environ.get("FREEFALL_HOME")
    if override:
        return Path(override)
    new, old = Path.home() / ".freefall", Path.home() / ".fritt-fall"
    if (old / "venv").exists() and not (new / "venv").exists():
        return old
    return new


DATA_DIR = _data_dir()
CLAUDE_CONFIG_DIR = DATA_DIR / "claude"
DEXTER_DIR = DATA_DIR / "dexter"
LOG_FILE = DATA_DIR / "freefall.log"


def memory_file() -> Path:
    old = DATA_DIR / "minne.md"
    return old if old.exists() and not (DATA_DIR / "memory.md").exists() else DATA_DIR / "memory.md"
