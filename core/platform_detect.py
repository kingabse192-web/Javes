"""Platform capability detection for Javes.

Javes is designed to run natively on Windows and Linux. Under WSL2 there is no
audio device and no access to the Windows desktop, so those subsystems report
unavailable instead of crashing the assistant.
"""

from __future__ import annotations

import importlib.util
import platform
import shutil
import sys
from dataclasses import dataclass


def _module_available(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def is_wsl() -> bool:
    if sys.platform != "linux":
        return False
    if "microsoft" in platform.release().lower():
        return True
    try:
        return "microsoft" in open("/proc/version").read().lower()
    except OSError:
        return False


_AUDIO_CACHE: "bool | None" = None


def _audio_available() -> bool:
    global _AUDIO_CACHE
    if _AUDIO_CACHE is not None:
        return _AUDIO_CACHE
    # WSL2 has no audio device and importing sounddevice there is slow because
    # the failed PortAudio import is retried every time. Short-circuit it.
    if is_wsl():
        _AUDIO_CACHE = False
        return False
    if not _module_available("sounddevice"):
        _AUDIO_CACHE = False
        return False
    try:
        import sounddevice as sd

        devices = sd.query_devices()
        has_in = any(d.get("max_input_channels", 0) > 0 for d in devices)
        has_out = any(d.get("max_output_channels", 0) > 0 for d in devices)
        _AUDIO_CACHE = has_in or has_out
    except Exception:
        _AUDIO_CACHE = False
    return _AUDIO_CACHE


def _display_available() -> bool:
    if sys.platform.startswith("linux") and not os_environ_display():
        return False
    if is_wsl():
        return False
    return _module_available("mss") or _module_available("pyautogui")


def os_environ_display() -> bool:
    import os

    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


@dataclass(frozen=True)
class Capabilities:
    os_name: str
    is_windows: bool
    is_linux: bool
    is_wsl: bool
    audio: bool
    display: bool
    tesseract: bool
    ffmpeg: bool
    gpu: bool

    def report(self) -> str:
        rows = [
            ("OS", self.os_name),
            ("Windows", self.is_windows),
            ("Linux", self.is_linux),
            ("WSL", self.is_wsl),
            ("Audio (mic/speaker)", self.audio),
            ("Display (screen control)", self.display),
            ("OCR (tesseract)", self.tesseract),
            ("FFmpeg", self.ffmpeg),
            ("GPU", self.gpu),
        ]
        width = max(len(name) for name, _ in rows)
        lines = []
        for name, value in rows:
            shown = value if isinstance(value, str) else ("yes" if value else "no")
            lines.append(f"  {name:<{width}} : {shown}")
        return "\n".join(lines)


_CACHE: "Capabilities | None" = None


def detect(refresh: bool = False) -> Capabilities:
    """Detect platform capabilities. Cached because probing audio/display is
    expensive (a missing PortAudio makes each import attempt take seconds)."""
    global _CACHE
    if _CACHE is not None and not refresh:
        return _CACHE
    _CACHE = Capabilities(
        os_name=f"{platform.system()} {platform.release()}",
        is_windows=sys.platform.startswith("win"),
        is_linux=sys.platform.startswith("linux"),
        is_wsl=is_wsl(),
        audio=_audio_available(),
        display=_display_available(),
        tesseract=shutil.which("tesseract") is not None,
        ffmpeg=shutil.which("ffmpeg") is not None,
        gpu=_module_available("torch") or _gpu_likely(),
    )
    return _CACHE


def _gpu_likely() -> bool:
    if shutil.which("nvidia-smi"):
        return True
    return False


if __name__ == "__main__":
    print("Javes capability report:")
    print(detect().report())
