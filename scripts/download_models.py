"""Download the models Javes needs (Stage 1 / Stage 4).

Downloads a GGUF brain, a Piper voice, and openWakeWord's bundled wake-word
model. Whisper models are fetched automatically by faster-whisper on first use.

Run:  python scripts/download_models.py             # all
      python scripts/download_models.py --brain     # just the LLM
      python scripts/download_models.py --piper     # just the voice
      python scripts/download_models.py --wakeword  # just the wake word

On a slow or unstable connection, set an alternate index with JAVES_HF_ENDPOINT,
for example a HuggingFace mirror, and the downloader will use it.
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODELS = ROOT / "models"

# The 1B Q4 model is the default: it fits in ~2 GB of RAM and is good enough
# for tool calls when paired with the reflex layer. A 3B model is a drop-in
# upgrade for 8 GB machines; see README.md.
BRAIN = {
    "path": MODELS / "llm" / "Llama-3.2-1B-Instruct-Q4_K_M.gguf",
    "url": "https://huggingface.co/bartowski/Llama-3.2-1B-Instruct-GGUF/resolve/main/"
           "Llama-3.2-1B-Instruct-Q4_K_M.gguf",
    "size_mb": 770,
    "min_bytes": 760_000_000,
}

PIPER = [
    {
        "path": MODELS / "piper" / "en_US-amy-medium.onnx",
        "url": "https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/amy/medium/"
               "en_US-amy-medium.onnx",
        "min_bytes": 60_000_000,
    },
    {
        "path": MODELS / "piper" / "en_US-amy-medium.onnx.json",
        "url": "https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/amy/medium/"
               "en_US-amy-medium.onnx.json",
        "min_bytes": 1_000,
    },
]

# openWakeWord ships a pre-trained "hey jarvis" model. It is the closest
# out-of-the-box match for Javes; a custom "hey javes" model can be trained and
# dropped into models/wakeword/ (see README.md).
WAKEWORD = {
    "path": MODELS / "wakeword" / "hey_jarvis_v0.1.onnx",
}


def _endpoint(url: str) -> str:
    base = os.environ.get("JAVES_HF_ENDPOINT") or os.environ.get("HF_ENDPOINT")
    if base and "huggingface.co" in url:
        return url.replace("https://huggingface.co", base.rstrip("/"))
    return url


def download(url: str, dest: Path, min_bytes: int = 0, validate=None) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and dest.stat().st_size >= max(min_bytes, 1):
        if validate is None or validate(dest):
            print(f"  exists: {dest} ({dest.stat().st_size // 1024} KB)")
            return
        print(f"  existing file failed validation, re-downloading: {dest.name}")
        dest.unlink()

    url = _endpoint(url)
    print(f"  downloading: {dest.name}\n    from {url}")
    tmp = dest.with_suffix(dest.suffix + ".part")
    # Resume an interrupted download even if it was saved under its final name.
    if dest.exists() and not tmp.exists() and dest.stat().st_size < min_bytes:
        print(f"  resuming from partial file ({dest.stat().st_size // 1024} KB)")
        dest.rename(tmp)

    # Resume support: keep trying, continuing from where we left off, until the
    # file is complete or we give up. This survives a flaky connection.
    for attempt in range(1, 21):
        have = tmp.stat().st_size if tmp.exists() else 0
        headers = {"User-Agent": "Mozilla/5.0"}
        if have:
            headers["Range"] = f"bytes={have}-"
        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                total = int(r.headers.get("Content-Length", 0))
                if have and r.status == 200:
                    # Server ignored Range: start clean.
                    have = 0
                    tmp.unlink(missing_ok=True)
                expected = have + total
                mode = "ab" if have else "wb"
                with open(tmp, mode) as f:
                    done = have
                    while True:
                        chunk = r.read(1024 * 256)
                        if not chunk:
                            break
                        f.write(chunk)
                        done += len(chunk)
                        if expected:
                            pct = done * 100 // expected
                            sys.stdout.write(f"\r    {pct:3d}%  {done // 1024 // 1024} MB")
                            sys.stdout.flush()
            size = tmp.stat().st_size
            if expected and size < expected:
                print(f"\n    partial ({size // 1024} KB of {expected // 1024} KB), resuming...")
                continue
            if min_bytes and size < min_bytes:
                print(f"\n    file too small ({size} < {min_bytes}), retrying...")
                continue
            dest.unlink(missing_ok=True)
            tmp.rename(dest)
            if validate is not None and not validate(dest):
                print(f"\n  downloaded file failed validation, retrying: {dest.name}")
                dest.unlink()
                continue
            print(f"\n  done: {dest} ({size // 1024 // 1024} MB)")
            return
        except Exception as exc:
            print(f"\n    attempt {attempt} failed: {exc}")
            continue

    print(f"  GAVE UP after retries. Partial file kept at: {tmp}")
    print("  Tip: set JAVES_HF_ENDPOINT to a mirror, or download in a browser and"
          f" place it at:\n    {dest}")


def _is_gguf(path: Path) -> bool:
    try:
        with open(path, "rb") as f:
            return f.read(4) == b"GGUF"
    except OSError:
        return False


def _install_wakeword() -> None:
    """Copy openWakeWord's bundled model into the project if available."""
    try:
        import openwakeword
        from pathlib import Path as _Path

        src = (_Path(openwakeword.__file__).parent / "resources" / "models"
               / "hey_jarvis_v0.1.onnx")
    except Exception:
        src = None
    dest = WAKEWORD["path"]
    if dest.exists():
        print(f"  exists: {dest}")
        return
    if src is None or not src.exists():
        print("  openWakeWord bundled model not found; skipping wake word.")
        print("  Install requirements first, then re-run this script.")
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dest)
    print(f"  installed: {dest} (openWakeWord 'hey jarvis' model)")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--brain", action="store_true")
    ap.add_argument("--piper", action="store_true")
    ap.add_argument("--wakeword", action="store_true")
    args = ap.parse_args()
    do_all = not (args.brain or args.piper or args.wakeword)

    if args.brain or do_all:
        print(f"Brain model (~{BRAIN['size_mb']} MB):")
        download(BRAIN["url"], BRAIN["path"], min_bytes=BRAIN["min_bytes"],
                 validate=_is_gguf)
    if args.piper or do_all:
        print("Piper voice (Amy, medium):")
        for item in PIPER:
            download(item["url"], item["path"], min_bytes=item["min_bytes"])
    if args.wakeword or do_all:
        print("Wake word:")
        _install_wakeword()
    print("\nNote: Whisper models download automatically the first time voice runs.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
