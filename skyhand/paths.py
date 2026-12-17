"""Where Skyhand keeps its files: %USERPROFILE%\\.skyhand

Holds the Python environment, the Claude Code login used by Skyhand, the optional
Dexter server, the memory file and logs. Older installs used .freefall or .fritt-fall
(the project's earlier names); such a folder is still used if it has an install and
.skyhand does not.
"""

from __future__ import annotations

import os
from pathlib import Path


def _data_dir() -> Path:
    override = os.environ.get("SKYHAND_HOME") or os.environ.get("FREEFALL_HOME")
    if override:
        return Path(override)
    new = Path.home() / ".skyhand"
    if not (new / "venv").exists():
        for old in (Path.home() / ".freefall", Path.home() / ".fritt-fall"):
            if (old / "venv").exists():
                return old
    return new


DATA_DIR = _data_dir()
CLAUDE_CONFIG_DIR = DATA_DIR / "claude"
DEXTER_DIR = DATA_DIR / "dexter"
LOG_FILE = DATA_DIR / "skyhand.log"


def memory_file() -> Path:
    old = DATA_DIR / "minne.md"
    return old if old.exists() and not (DATA_DIR / "memory.md").exists() else DATA_DIR / "memory.md"
