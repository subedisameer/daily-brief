"""Finding, placing and closing the app's own browser windows on Windows. Does nothing on other systems.

Only windows of a browser that runs on one of the app's own profile folders are touched, never your normal
browser windows: Chrome and Edge keep a hidden window named after the profile folder they use.
"""
from __future__ import annotations

import os
import time
from pathlib import Path

ON_WINDOWS = os.name == "nt"

if ON_WINDOWS:
    import ctypes
    from ctypes import wintypes as w

    U = ctypes.WinDLL("user32", use_last_error=True)
    EnumProc = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    U.FindWindowExW.argtypes, U.FindWindowExW.restype = [w.HWND, w.HWND, w.LPCWSTR, w.LPCWSTR], w.HWND
    U.GetWindowThreadProcessId.argtypes = [w.HWND, ctypes.POINTER(w.DWORD)]
    U.EnumWindows.argtypes = [EnumProc, w.LPARAM]
    U.IsWindowVisible.argtypes = U.SetForegroundWindow.argtypes = U.GetDpiForWindow.argtypes = [w.HWND]
    U.GetWindowTextLengthW.argtypes = [w.HWND]
    U.GetWindowRect.argtypes = [w.HWND, ctypes.POINTER(w.RECT)]
    U.SetWindowPos.argtypes = [w.HWND, w.HWND] + [ctypes.c_int] * 4 + [w.UINT]
    U.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
    U.ShowWindow.argtypes = [w.HWND, ctypes.c_int]
    U.SystemParametersInfoW.argtypes = [w.UINT, w.UINT, ctypes.c_void_p, w.UINT]
    U.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
    U.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p


def corner(area: tuple[int, int, int, int], zoom: float, size: tuple[int, int], gap: int = 24) -> tuple[int, int, int, int]:
    """x, y, width and height, in real pixels, of a window in the top-right corner of `area` (left, top, right, bottom)."""
    left, top, right, bottom = area
    g = round(gap * zoom)
    wide, high = min(round(size[0] * zoom), right - left), min(round(size[1] * zoom), bottom - top - 2 * g)
    return max(left, right - wide - g), top + g, wide, high


def windows_of(profile: Path) -> list[int]:
    """The visible windows of the browser that runs on this profile folder."""
    if not ON_WINDOWS:
        return []
    hidden = U.FindWindowExW(w.HWND(-3), None, "Chrome_MessageWindow", str(profile))  # -3: message-only windows
    if not hidden:
        return []
    owner, found = w.DWORD(), []
    U.GetWindowThreadProcessId(hidden, ctypes.byref(owner))

    def each(hwnd, _):
        pid = w.DWORD()
        U.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value == owner.value and U.IsWindowVisible(hwnd) and U.GetWindowTextLengthW(hwnd):
            found.append(hwnd)
        return True

    U.EnumWindows(EnumProc(each), 0)
    return found


def bring_to_front(profile: Path) -> bool:
    """Show the window that is already open, instead of opening a second one. False if there is none."""
    found = windows_of(profile)
    if not found:
        return False
    U.ShowWindow(found[0], 6)  # minimise and restore: Windows only flashes the taskbar otherwise
    U.ShowWindow(found[0], 9)
    U.SetForegroundWindow(found[0])
    return True


def close(profile: Path, wait: float = 3) -> None:
    """Close the windows on this profile the normal way, as if you pressed the X."""
    for hwnd in windows_of(profile):
        U.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
    end = time.monotonic() + wait
    while ON_WINDOWS and time.monotonic() < end and U.FindWindowExW(w.HWND(-3), None, "Chrome_MessageWindow", str(profile)):
        time.sleep(0.1)


def place_in_corner(profile: Path, size: tuple[int, int], wait: float = 20) -> bool:
    """Move the widget to the top-right corner of the main screen once its window is there. The browser's own
    position setting goes wrong with display scaling and a second screen."""
    if not ON_WINDOWS:
        return False
    U.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))  # real pixels on every screen
    end = time.monotonic() + wait
    while not (found := windows_of(profile)):
        if time.monotonic() > end:
            return False
        time.sleep(0.05)
    area = main_area()
    for _ in range(4):  # the browser resizes itself when it lands on a screen with other scaling: check again
        U.SetWindowPos(found[0], None, area[0] + 50, area[1] + 50, 0, 0, 0x0015)  # to the main screen first, for its scaling
        zoom = (U.GetDpiForWindow(found[0]) or 96) / 96
        target = corner(area, zoom, size)
        U.SetWindowPos(found[0], None, *target, 0x0014)  # keep the order, don't take the focus
        time.sleep(0.4)
        now = rect(found[0])
        if (now[0], now[1], now[2] - now[0]) == target[:3]:
            return True
    return False


def rect(hwnd: int) -> tuple[int, int, int, int]:
    r = w.RECT()
    U.GetWindowRect(hwnd, ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


def main_area() -> tuple[int, int, int, int]:
    """The main screen without the taskbar."""
    area = w.RECT()
    U.SystemParametersInfoW(0x0030, 0, ctypes.byref(area), 0)
    return area.left, area.top, area.right, area.bottom
