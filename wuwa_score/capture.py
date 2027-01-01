"""Capture the foreground game client's visible desktop pixels on Windows."""

import ctypes
from ctypes import wintypes
from dataclasses import dataclass

from PIL import Image, ImageGrab


_user32 = ctypes.WinDLL("user32", use_last_error=True)
_user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
_user32.SetProcessDpiAwarenessContext.restype = wintypes.BOOL
_user32.GetSystemMetrics.argtypes = [ctypes.c_int]
_user32.GetSystemMetrics.restype = ctypes.c_int
SM_CXSCREEN, SM_CYSCREEN = 0, 1
_user32.GetForegroundWindow.argtypes = []
_user32.GetForegroundWindow.restype = wintypes.HWND
_user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
_user32.GetClassNameW.restype = ctypes.c_int
_user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
_user32.GetWindowTextW.restype = ctypes.c_int
_user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
_user32.GetClientRect.restype = wintypes.BOOL
_user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
_user32.ClientToScreen.restype = wintypes.BOOL


@dataclass(frozen=True)
class GameWindow:
    hwnd: int
    bounds: tuple[int, int, int, int]


def enable_dpi_awareness():
    # Per-monitor v2 keeps the coordinates in physical pixels on every display.
    _user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))


def foreground_game():
    hwnd = _user32.GetForegroundWindow()
    if not hwnd:
        return None

    class_name = ctypes.create_unicode_buffer(128)
    _user32.GetClassNameW(hwnd, class_name, len(class_name))
    if class_name.value != "UnrealWindow":
        return None
    title = ctypes.create_unicode_buffer(256)
    _user32.GetWindowTextW(hwnd, title, len(title))
    if title.value.strip().casefold() not in {"鸣潮", "鳴潮", "wuthering waves"}:
        return None

    rect = wintypes.RECT()
    origin = wintypes.POINT(0, 0)
    if not _user32.GetClientRect(hwnd, ctypes.byref(rect)):
        return None
    if not _user32.ClientToScreen(hwnd, ctypes.byref(origin)):
        return None
    if rect.right < 640 or rect.bottom < 360:
        return None
    return GameWindow(hwnd, (origin.x, origin.y, origin.x + rect.right, origin.y + rect.bottom))


def capture_game():
    game = foreground_game()
    if game is None:
        return None
    # Pillow copies the desktop before cropping the requested rectangle.
    left, top, right, bottom = game.bounds
    primary = (left >= 0 and top >= 0 and right <= _user32.GetSystemMetrics(SM_CXSCREEN)
               and bottom <= _user32.GetSystemMetrics(SM_CYSCREEN))
    image = ImageGrab.grab(bbox=game.bounds, all_screens=not primary)
    if foreground_game() != game:
        return None
    return image, game


class ClientCapture:
    """Copy only the game client, reusing the scanner thread's GDI resources."""

    def __init__(self):
        self.screen = None
        self.disabled = False

    def close(self):
        if self.screen is not None:
            self.screen.close()
            self.screen = None

    def __call__(self):
        if self.disabled:
            return capture_game()
        game = foreground_game()
        if game is None:
            return None
        try:
            from mss import MSS
            from mss.exception import ScreenShotError
        except ImportError:
            self.disabled = True
            return capture_game()
        try:
            if self.screen is None:
                self.screen = MSS()
            shot = self.screen.grab(game.bounds)
            image = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
        except (ScreenShotError, OSError, RuntimeError, ValueError):
            self.disabled = True
            self.close()
            return capture_game()
        if foreground_game() == game:
            return image, game
        return None
