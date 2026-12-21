"""Portable runtime paths used by the desktop panel.

The panel is distributed as a single executable.  It should work when the
executable is copied to a writable folder and should also work from a folder
such as Program Files where Windows denies application writes.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


def executable_directory() -> Path:
    """Return the directory containing the source tree or frozen executable."""

    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def _writable(directory: Path) -> bool:
    """Check writability without requiring a pre-existing configuration."""

    try:
        directory.mkdir(parents=True, exist_ok=True)
        probe = directory / ".shiftino-write-check"
        with probe.open("a", encoding="utf-8"):
            pass
        probe.unlink()
        return True
    except OSError:
        return False


def runtime_directory() -> Path:
    """Return the self-created directory for mutable application data."""

    configured = os.environ.get("SHIFTINO_HOME", "").strip()
    if configured:
        path = Path(configured).expanduser()
        path.mkdir(parents=True, exist_ok=True)
        return path

    application_directory = executable_directory()
    portable_data = application_directory / "data"
    if portable_data.exists() and _writable(portable_data):
        return portable_data
    if not portable_data.exists() and _writable(application_directory):
        portable_data.mkdir(parents=True, exist_ok=True)
        return portable_data

    local_app_data = os.environ.get("LOCALAPPDATA")
    base = Path(local_app_data) if local_app_data else Path.home() / "AppData" / "Local"
    path = base / "Shiftino" / "data"
    path.mkdir(parents=True, exist_ok=True)
    return path


def ensure_runtime_directories() -> Path:
    """Create the mutable runtime folders and return the data directory."""

    data_directory = runtime_directory()
    (data_directory / "outputs").mkdir(parents=True, exist_ok=True)
    (data_directory / "logs").mkdir(parents=True, exist_ok=True)
    return data_directory

