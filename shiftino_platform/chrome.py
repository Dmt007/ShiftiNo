from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path


def profile_directory() -> Path:
    root = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[1]
    return root / "chrome-cdp-profile"


def chrome_executable() -> str | None:
    if os.name != "nt":
        mac_chrome = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
        return str(mac_chrome) if mac_chrome.is_file() else shutil.which("google-chrome")

    import winreg

    key = r"Software\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe"
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, key) as entry:
                executable = os.path.expandvars(winreg.QueryValue(entry, "").strip('"'))
                if Path(executable).is_file():
                    return executable
        except OSError:
            continue
    for name in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
        if parent := os.environ.get(name):
            executable = Path(parent) / "Google/Chrome/Application/chrome.exe"
            if executable.is_file():
                return str(executable)
    return shutil.which("chrome.exe")


def launch_chrome(executable: str, profile: Path, url: str) -> subprocess.Popen:
    profile.mkdir(parents=True, exist_ok=True)
    return subprocess.Popen(
        [executable, f"--user-data-dir={profile}", "--remote-debugging-port=0",
         "--no-first-run", "--no-default-browser-check", url],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
