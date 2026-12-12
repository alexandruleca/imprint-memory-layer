"""The Chromium browsers installed on this device that Imprint starts: Chrome
for the dashboard's app window (``api._launch_browser``), and Chrome, Edge or
Chromium in headless mode for Artifact thumbnails (ADR 0409)."""

from __future__ import annotations

import os
import platform
import shutil


def _wsl() -> bool:
    try:
        with open('/proc/version', encoding='utf-8', errors='replace') as version:
            return 'microsoft' in version.read().lower()
    except OSError:
        return False


def candidates(*, headless: bool = False, system: str | None = None) -> list[str]:
    """Names and paths to try, in order.

    For the app window: Google Chrome, on WSL the Windows one first, then
    Chromium. For headless work (``headless``): Chrome, Edge, then Chromium,
    never a Windows browser from WSL, which could neither write a screenshot
    to a Linux path nor be killed with its children from here."""
    system = system or platform.system()
    found: list[str] = []
    if system == 'Linux':
        if headless:
            found += ['google-chrome', 'google-chrome-stable', 'microsoft-edge', 'microsoft-edge-stable',
                      'chromium', 'chromium-browser']
        else:
            if _wsl():
                found += [path for path in ('/mnt/c/Program Files/Google/Chrome/Application/chrome.exe',
                                            '/mnt/c/Program Files (x86)/Google/Chrome/Application/chrome.exe')
                          if os.path.exists(path)]
            found += ['chromium', 'chromium-browser', 'google-chrome', 'google-chrome-stable']
    elif system == 'Darwin':
        found.append('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome')
        if headless:
            found += [os.path.expanduser('~/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'),
                      '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
                      '/Applications/Chromium.app/Contents/MacOS/Chromium']
        found += ['chromium', 'google-chrome']
    elif system == 'Windows':
        found += [os.path.expandvars(r'%ProgramFiles%\Google\Chrome\Application\chrome.exe'),
                  os.path.expandvars(r'%LocalAppData%\Google\Chrome\Application\chrome.exe')]
        if headless:
            found += [os.path.expandvars(r'%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe'),
                      os.path.expandvars(r'%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe'),
                      os.path.expandvars(r'%ProgramFiles%\Microsoft\Edge\Application\msedge.exe')]
    return found


def locate(candidate: str) -> str | None:
    """A candidate's executable: by name on the PATH, or as a path."""
    return shutil.which(candidate) or (candidate if os.path.exists(candidate) else None)


def find(*, headless: bool = False) -> str | None:
    """The first installed browser of ``candidates``, or None."""
    for candidate in candidates(headless=headless):
        found = locate(candidate)
        if found:
            return found
    return None
