"""Screen vision tools (Stage 8, part 2): capture + OCR.

Captures the screen with mss and extracts text with pytesseract if available.
The vision model hook lets a multimodal GGUF describe an image when configured;
otherwise the raw text/OCR path is used.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Callable

from core.platform_detect import detect
from security.emergency import EmergencyStopError, get_emergency_stop
from security.permissions import Risk
from tools.base import Tool

_DESCRIBER: Callable[[str, str], str] | None = None


def _check_stop() -> None:
    stop = get_emergency_stop()
    if stop is not None and stop.stopped:
        raise EmergencyStopError("Emergency Stop active: screen capture cancelled")


def configure(describer: Callable[[str, str], str] | None) -> None:
    """Install an optional local vision-model describer."""
    global _DESCRIBER
    _DESCRIBER = describer


def _display_ok() -> bool:
    return detect().display


def capture_screen(path: str = "logs/screen.png") -> str:
    _check_stop()
    import mss

    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with mss.MSS() as sct:
        monitor = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
        shot = sct.grab(monitor)
        mss.tools.to_png(shot.rgb, shot.size, output=str(out))
    return str(out)


def ocr_screen(path: str = "logs/screen.png") -> str:
    capture_screen(path)
    return ocr_image(path)


def ocr_image(path: str) -> str:
    _check_stop()
    if shutil.which("tesseract") is None:
        return "OCR unavailable: tesseract is not installed."
    try:
        import pytesseract
        from PIL import Image
    except ImportError:
        return "OCR unavailable: pytesseract/Pillow not installed."
    return pytesseract.image_to_string(Image.open(path)).strip()


def describe_screen(question: str = "What is on the screen?") -> str:
    """Describe the screen with a local vision model, falling back to OCR."""
    path = capture_screen()
    if _DESCRIBER is not None:
        try:
            description = _DESCRIBER(path, question)
            if description:
                return description
        except Exception as exc:
            # A broken/missing multimodal model must not break the screen tools.
            print(f"[vision] {type(exc).__name__}: {exc}")
    text = ocr_image(path)
    if not text:
        return f"Screen captured to {path}, but no readable text was found."
    if text.startswith("OCR unavailable:"):
        return (
            f"Screen captured to {path}. {text} "
            "Install Tesseract OCR to let Javes read text from the screen."
        )
    return f"Screen captured to {path}. Text found on screen:\n{text}"


def build_screen_vision_tools() -> list[Tool]:
    return [
        Tool("capture_screen", "Save a screenshot of the screen.", Risk.SAFE, capture_screen, _display_ok),
        Tool("ocr_screen", "Capture the screen and read its text with OCR.", Risk.SAFE, ocr_screen, _display_ok),
        Tool("ocr_image", "Read text from an image file with OCR.", Risk.SAFE, ocr_image),
        Tool("describe_screen", "Explain what is currently on the screen.", Risk.SAFE, describe_screen, _display_ok),
    ]
