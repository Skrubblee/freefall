"""Which windows are open, and on which screen. Only looks: opening and clicking is done with the mouse."""

from __future__ import annotations

import ctypes
from ctypes import wintypes

user32 = ctypes.WinDLL("user32")
_EnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
user32.EnumWindows.argtypes = [_EnumProc, wintypes.LPARAM]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.IsWindowVisible.argtypes = user32.IsIconic.argtypes = [wintypes.HWND]
user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
DWMWA_CLOAKED = 14  # set for windows that exist but aren't shown (suspended apps, other desktops)
GWL_EXSTYLE, WS_EX_TOOLWINDOW = -20, 0x80


def open_windows() -> list[tuple[str, tuple[int, int, int, int]]]:
    """(title, (left, top, right, bottom)) for every window you can see, the front one first."""
    found = []

    def each(hwnd, _):
        if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            return True
        if user32.GetWindowLongW(hwnd, GWL_EXSTYLE) & WS_EX_TOOLWINDOW:  # e.g. Skyhand's own overlay
            return True
        cloaked = wintypes.DWORD()
        ctypes.windll.dwmapi.DwmGetWindowAttribute(
            wintypes.HWND(hwnd), DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
        title = ctypes.create_unicode_buffer(300)
        user32.GetWindowTextW(hwnd, title, 300)
        r = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(r))
        if not cloaked.value and title.value and r.right - r.left > 60 and r.bottom - r.top > 60:
            found.append((title.value, (r.left, r.top, r.right, r.bottom)))
        return True

    user32.EnumWindows(_EnumProc(each), 0)
    return found


def find(text: str) -> tuple[str, tuple[int, int, int, int]] | None:
    """The frontmost window whose title contains the text."""
    text = text.strip().lower()
    return next((w for w in open_windows() if text and text in w[0].lower()), None)


# ---- is a game in front? Then "go left" means holding A ----
GAME_FOLDERS = ("\\steamapps\\common\\", "\\epic games\\", "\\xboxgames\\", "\\riot games\\", "\\gog games\\",
                "\\gog galaxy\\games\\", "\\roblox\\", "\\.minecraft\\", "\\battle.net\\")
NOT_GAMES = {"explorer.exe", "chrome.exe", "brave.exe", "msedge.exe", "firefox.exe", "opera.exe", "vivaldi.exe",
             "vlc.exe", "powerpnt.exe", "netflix.exe", "spotify.exe", "windowsterminal.exe", "code.exe", ""}
WS_CAPTION, GWL_STYLE = 0x00C00000, -16


class MonitorInfo(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD)]


user32.GetForegroundWindow.restype = wintypes.HWND
user32.MonitorFromWindow.argtypes, user32.MonitorFromWindow.restype = [wintypes.HWND, wintypes.DWORD], wintypes.HMONITOR
user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(MonitorInfo)]


def program_of(hwnd) -> str:
    """The full path of the program that owns a window, in lower case ("" if Windows won't say)."""
    k = ctypes.windll.kernel32
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
    k.OpenProcess.restype = wintypes.HANDLE
    handle = k.OpenProcess(0x1000, False, pid.value)  # only allowed to read basic facts
    if not handle:
        return ""
    try:
        buf, size = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
        ok = k.QueryFullProcessImageNameW(wintypes.HANDLE(handle), 0, buf, ctypes.byref(size))
        return buf.value.lower() if ok else ""
    finally:
        k.CloseHandle(wintypes.HANDLE(handle))


def looks_like_game(path: str, covers_screen: bool) -> bool:
    if any(folder in path for folder in GAME_FOLDERS):
        return True
    return covers_screen and path.rsplit("\\", 1)[-1] not in NOT_GAMES


def in_game() -> bool:
    """The front window belongs to a game library, or fills a whole screen without a title bar."""
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return False
    r, screen = wintypes.RECT(), MonitorInfo(cbSize=ctypes.sizeof(MonitorInfo))
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    user32.GetMonitorInfoW(user32.MonitorFromWindow(hwnd, 2), ctypes.byref(screen))
    m = screen.rcMonitor
    title_bar = (user32.GetWindowLongW(hwnd, GWL_STYLE) & WS_CAPTION) == WS_CAPTION
    covers = not title_bar and (r.left, r.top, r.right, r.bottom) == (m.left, m.top, m.right, m.bottom)
    return looks_like_game(program_of(hwnd), covers)
