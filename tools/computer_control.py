"""Computer control tools (Stage 8, part 1): take over the desktop.

Uses pyautogui where a real display is present. On WSL2 there is no desktop,
so these tools report unavailable instead of crashing.
"""

from __future__ import annotations

import platform
import threading
import time

from core.platform_detect import detect
from security.emergency import EmergencyStopError, get_emergency_stop
from security.permissions import Risk
from tools.base import Tool

_ABORT = threading.Event()


def _check() -> None:
    """Cooperative stop check before any mouse/keyboard action."""
    if _ABORT.is_set():
        raise EmergencyStopError("Emergency Stop active: computer control aborted")
    stop = get_emergency_stop()
    if stop is not None and stop.stopped:
        raise EmergencyStopError("Emergency Stop active: computer control aborted")


def _register_stop() -> None:
    stop = get_emergency_stop()
    stop.register_callback("computer_control", _ABORT.set, timeout=1.0)
    stop.register_reset_callback("computer_control", _reset_abort)


def _reset_abort() -> None:
    """Only for an authenticated operator after an approved reset."""
    _ABORT.clear()


def _display_ok() -> bool:
    return detect().display


def _load():
    import pyautogui

    pyautogui.FAILSAFE = True
    return pyautogui


def move_cursor(x: int, y: int, duration: float = 0.2) -> str:
    _check()
    pg = _load()
    pg.moveTo(int(x), int(y), duration=duration)
    return f"moved cursor to ({x}, {y})"


def click(x: int | None = None, y: int | None = None, button: str = "left", clicks: int = 1) -> str:
    _check()
    pg = _load()
    if x is not None and y is not None:
        pg.click(int(x), int(y), clicks=clicks, button=button)
    else:
        pg.click(clicks=clicks, button=button)
    where = f" at ({x}, {y})" if x is not None else ""
    return f"{button} clicked {clicks}x{where}"


def type_text(text: str, interval: float = 0.02) -> str:
    _check()
    pg = _load()
    pg.typewrite(text, interval=interval)
    return f"typed {len(text)} characters"


def press_keys(keys: str) -> str:
    _check()
    pg = _load()
    combo = [k.strip() for k in keys.split("+") if k.strip()]
    pg.hotkey(*combo)
    return f"pressed {'+'.join(combo)}"


def screenshot(path: str = "logs/screen.png") -> str:
    _check()
    from tools.screen_vision import capture_screen

    return capture_screen(path)


def scroll(amount: int) -> str:
    _check()
    pg = _load()
    pg.scroll(int(amount))
    return f"scrolled {amount}"


def build_computer_control_tools() -> list[Tool]:
    _register_stop()
    return [
        Tool("move_cursor", "Move the mouse cursor to x,y.", Risk.MEDIUM, move_cursor, _display_ok),
        Tool("click", "Click the mouse, optionally at x,y.", Risk.MEDIUM, click, _display_ok),
        Tool("type_text", "Type text with the keyboard.", Risk.MEDIUM, type_text, _display_ok),
        Tool("press_keys", "Press a key combo like ctrl+c.", Risk.MEDIUM, press_keys, _display_ok),
        Tool("scroll", "Scroll the screen by an amount.", Risk.MEDIUM, scroll, _display_ok),
        Tool("screenshot", "Capture the screen to a PNG file.", Risk.SAFE, screenshot, _display_ok),
    ]
