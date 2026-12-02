"""
winutil.py
-----------
Tiny Windows-only helpers (via ctypes, no extra packages) used to:
  - find the visible browser windows that belong to a session
  - ask them to close politely (WM_CLOSE) so the browser can flush cookies
    and login data to disk before exiting (a hard kill can lose the newest
    cookies, which is exactly what would make a login "not stick")
  - bring a running session's window to the front ("Focus" button)

On non-Windows systems every function is a safe no-op.
"""

import logging
import sys
from typing import Iterable, List

logger = logging.getLogger("winutil")

IS_WIN = sys.platform == "win32"
# Chromium-family and Firefox-family (incl. Tor Browser) top-level window classes
WINDOW_CLASSES = ("Chrome_WidgetWin", "MozillaWindowClass")
WM_CLOSE = 0x0010
SW_RESTORE = 9


def find_windows(pids: Iterable[int]) -> List[int]:
    """Visible, titled top-level browser windows (Chromium or Firefox) owned by any of `pids`."""
    if not IS_WIN:
        return []
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    enum_proc_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = [enum_proc_type, wintypes.LPARAM]
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.argtypes = [wintypes.HWND]

    wanted = set(pids)
    found: List[int] = []

    def _callback(hwnd, _lparam):
        try:
            if not user32.IsWindowVisible(hwnd):
                return True
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value not in wanted:
                return True
            cls = ctypes.create_unicode_buffer(128)
            user32.GetClassNameW(hwnd, cls, 128)
            if cls.value.startswith(WINDOW_CLASSES) and user32.GetWindowTextLengthW(hwnd) > 0:
                found.append(int(hwnd))
        except Exception:
            logger.exception("Error inside EnumWindows callback")
        return True

    callback = enum_proc_type(_callback)  # keep a reference alive during the call
    user32.EnumWindows(callback, 0)
    return found


def post_close(hwnds: Iterable[int]) -> int:
    """Send WM_CLOSE to each window. Returns how many messages were posted."""
    if not IS_WIN:
        return 0
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    sent = 0
    for hwnd in hwnds:
        if user32.PostMessageW(hwnd, WM_CLOSE, 0, 0):
            sent += 1
        else:
            logger.warning("PostMessageW(WM_CLOSE) failed for hwnd=%s (winerror=%s)",
                           hwnd, ctypes.get_last_error())
    return sent


def focus_window(hwnd: int) -> bool:
    """Restore (if minimised) and bring a window to the foreground."""
    if not IS_WIN:
        return False
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
    ok = bool(user32.SetForegroundWindow(hwnd))
    if not ok:
        logger.warning("SetForegroundWindow refused for hwnd=%s (Windows foreground lock?)", hwnd)
    return ok


def open_folder(path) -> bool:
    """Open a folder in Explorer (Windows) / the default file manager (elsewhere)."""
    import os
    import subprocess
    try:
        if IS_WIN:
            os.startfile(str(path))  # noqa: S606
        else:
            subprocess.Popen(["xdg-open", str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except Exception:
        logger.exception("Could not open folder %s", path)
        return False
