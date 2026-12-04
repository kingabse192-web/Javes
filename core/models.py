"""Find and rank local GGUF models, and pick the best one that fits in RAM.

This lets Javes use any .gguf file the user already has, and automatically
choose the smartest model that will actually run on the machine's memory.

Usage from the CLI:
    python main.py --models          # list everything found, ranked
    python main.py --model <name>    # force a specific model
"""

from __future__ import annotations

import os
import re
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable


def total_ram_bytes() -> int:
    """Total physical RAM, cross-platform, with a sane fallback."""
    try:
        if os.name == "nt":
            import ctypes

            class _MEMSTATUS(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = _MEMSTATUS()
            stat.dwLength = ctypes.sizeof(stat)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat))
            return int(stat.ullTotalPhys)
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    return int(line.split()[1]) * 1024
    except Exception:
        pass
    return 8 * 1024 * 1024 * 1024  # assume 8 GB if unknown


def available_ram_bytes() -> int:
    """Best-effort free/available RAM, cross-platform, with a sane fallback."""
    try:
        if os.name == "nt":
            import ctypes

            class _MEMSTATUS(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = _MEMSTATUS()
            stat.dwLength = ctypes.sizeof(stat)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat))
            return int(stat.ullAvailPhys)
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) * 1024
    except Exception:
        pass
    return 4 * 1024 * 1024 * 1024  # assume 4 GB if unknown


def model_budget_bytes() -> int:
    """RAM a model may use: 60% of total physical RAM (mmap keeps the rest safe)."""
    return int(total_ram_bytes() * 0.6)

# GGUF metadata value types (see the GGUF spec).
_U8, _I8, _U16, _I16, _U32, _I32, _F32, _BOOL, _STR, _ARR, _U64, _I64, _F64 = range(13)
_FIXED = {
    _U8: ("<B", 1), _I8: ("<b", 1), _U16: ("<H", 2), _I16: ("<h", 2),
    _U32: ("<I", 4), _I32: ("<i", 4), _F32: ("<f", 4), _BOOL: ("<B", 1),
    _U64: ("<Q", 8), _I64: ("<q", 8), _F64: ("<d", 8),
}

# Rough "bits per weight" for common quant names, used to score quality.
_BITS = {
    "f32": 32.0, "f16": 16.0, "bf16": 16.0, "fp16": 16.0,
    "q8_0": 8.5, "q6_k": 6.6, "q6": 6.6,
    "q5_k_m": 5.7, "q5_k_s": 5.5, "q5_1": 5.5, "q5_0": 5.5, "q5": 5.5,
    "q4_k_m": 4.9, "q4_k_s": 4.7, "q4_1": 4.5, "q4_0": 4.5, "q4": 4.6,
    "q3_k_l": 3.9, "q3_k_m": 3.7, "q3_k_s": 3.5, "q3_k": 3.6,
    "iq3_xs": 3.2, "iq3_xxs": 3.0, "iq3_m": 3.4,
    "q2_k": 2.6, "iq2_xs": 2.3, "iq2_xxs": 2.1, "iq2_m": 2.4, "iq2_s": 2.2,
    "iq1_m": 1.75, "iq1_s": 1.6,
}

# Lower is better: these model families are weak for tool-use / chat.
_ARCH_BONUS = {
    "llama": 0.0, "qwen": 0.2, "qwen2": 0.2, "qwen3": 0.4,
    "mistral": 0.1, "gemma": 0.2, "phi": 0.0, "deepseek": 0.2,
}
# Names hinting the model rejects the standard chat template we use.
_PENALTY_WORDS = ("abliterated", "uncensored", "heretic", "obliterated")


@dataclass
class ModelInfo:
    path: Path
    name: str
    arch: str
    params_b: float          # billions of parameters (best guess)
    quant: str
    bits: float
    size_bytes: int

    @property
    def size_mb(self) -> float:
        return self.size_bytes / (1024 * 1024)

    @property
    def ram_needed(self) -> int:
        # File size + ~25% + fixed overhead for the runtime.
        return int(self.size_bytes * 1.25) + 350 * 1024 * 1024

    def score(self, budget_bytes: int) -> float:
        """Higher is better. Models that don't fit score -1."""
        if self.ram_needed > budget_bytes:
            return -1.0
        quality = min(self.bits, 8.0) / 8.0          # reward less compression
        s = (self.params_b ** 0.5) * (0.35 + 0.65 * quality)
        s += _ARCH_BONUS.get(self.arch, 0.0)
        if any(w in self.name.lower() for w in _PENALTY_WORDS):
            s *= 0.97
        if self.bits < 2.0:                           # IQ1: usually garbage
            s *= 0.5
        return s


def _read_string(f) -> str:
    (n,) = struct.unpack("<Q", f.read(8))
    return f.read(n).decode("utf-8", "replace")


def _skip_value(f, vtype: int):
    if vtype in _FIXED:
        f.seek(_FIXED[vtype][1], 1)
        return None
    if vtype == _STR:
        (n,) = struct.unpack("<Q", f.read(8))
        f.seek(n, 1)
        return None
    if vtype == _ARR:
        (etype,) = struct.unpack("<I", f.read(4))
        (count,) = struct.unpack("<Q", f.read(8))
        if etype == _STR:
            for _ in range(count):
                (n,) = struct.unpack("<Q", f.read(8))
                f.seek(n, 1)
        elif etype in _FIXED:
            f.seek(_FIXED[etype][1] * count, 1)
        elif etype == _ARR:
            for _ in range(count):
                _skip_value(f, _ARR)
        return None
    return None


def read_gguf_meta(path: Path, keys: Iterable[str] = ()) -> dict:
    """Read only the metadata section of a GGUF file (never touches tensors)."""
    wanted = set(keys)
    out: dict = {}
    try:
        with open(path, "rb") as f:
            if f.read(4) != b"GGUF":
                return out
            (version,) = struct.unpack("<I", f.read(4))
            out["version"] = version
            struct.unpack("<Q", f.read(8))  # tensor_count
            (kv_count,) = struct.unpack("<Q", f.read(8))
            for _ in range(min(kv_count, 512)):
                key = _read_string(f)
                (vtype,) = struct.unpack("<I", f.read(4))
                if vtype == _STR:
                    val = _read_string(f)
                    if not wanted or key in wanted:
                        out[key] = val
                else:
                    _skip_value(f, vtype)
    except Exception:
        return out
    return out


def _guess_params(name: str, size_mb: float, bits: float) -> float:
    m = re.search(r"(\d+(?:\.\d+)?)\s*B(?:[-_]?A\d+(?:\.\d+)?B)?", name, re.I)
    if m:
        try:
            return float(m.group(1))
        except ValueError:
            pass
    # Estimate from file size and bits-per-weight: params ≈ size / (bits/8).
    if bits > 0:
        return max(0.1, (size_mb * 1024 * 1024 * 8) / (bits * 1e9))
    return 0.0


def _guess_quant(name: str) -> str:
    low = name.lower()
    for token in sorted(_BITS, key=len, reverse=True):
        if token in low:
            return token
    return "unknown"


def inspect(path: Path) -> ModelInfo | None:
    stem = path.stem.lower()
    if "mmproj" in stem or stem.endswith(".mmproj"):
        return None  # vision projector, not a language model
    try:
        size = path.stat().st_size
    except OSError:
        return None
    if size < 2 * 1024 * 1024:  # ignore stubs / broken files
        return None
    name = path.stem
    quant = _guess_quant(name)
    bits = _BITS.get(quant, 0.0)
    meta = read_gguf_meta(path, keys={
        "general.architecture", "general.name", "general.file_type",
    })
    arch = str(meta.get("general.architecture", "")).lower()
    if arch == "clip":
        return None  # vision encoder
    pretty = str(meta.get("general.name", name))
    params = _guess_params(name, size / (1024 * 1024), bits)
    if not bits and params:
        # Fall back to size/params if the quant name is unknown.
        bits = (size * 8) / (params * 1e9)
    # Reject truncated files: a real model's size must match its claim.
    if bits and params:
        implied = (size * 8) / (bits * 1e9)
        if implied < 0.5 * params:      # far smaller than it should be
            return None
    return ModelInfo(path=path, name=pretty, arch=arch, params_b=params,
                     quant=quant, bits=bits, size_bytes=size)


def _dirs(models_dir: Path, extra: Iterable[str] = ()) -> list[Path]:
    found = [models_dir]
    for raw in extra:
        p = Path(raw)
        found.append(p)
    return [d for d in found if d.is_dir()]


def scan(models_dir: Path, extra: Iterable[str] = ()) -> list[ModelInfo]:
    models: list[ModelInfo] = []
    seen: set[str] = set()
    for d in _dirs(models_dir, extra):
        for path in sorted(d.rglob("*.gguf")):
            key = path.name.lower()
            if key in seen:
                continue
            info = inspect(path)
            if info:
                seen.add(key)
                models.append(info)
    return models


def rank(models: list[ModelInfo], budget_bytes: int) -> list[ModelInfo]:
    return sorted(models, key=lambda m: m.score(budget_bytes), reverse=True)


def pick_best(models: list[ModelInfo], budget_bytes: int) -> ModelInfo | None:
    ranked = rank(models, budget_bytes)
    return ranked[0] if ranked and ranked[0].score(budget_bytes) > 0 else None
