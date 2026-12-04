"""Core voice loop (Stage 3).

The full JARVIS cycle:

    wake word -> record -> Whisper STT -> brain -> tool router ->
    permission check -> tool run -> Piper TTS -> speaker

Every hardware access is behind a capability check. On WSL2, where audio does
not exist, ``available()`` is False and Javes runs in text mode instead of
crashing.
"""

from __future__ import annotations

import queue
import tempfile
import threading
import time
import wave
from pathlib import Path
from typing import Callable

from core.platform_detect import detect
from security.emergency import EmergencyStopError, get_emergency_stop

SAMPLE_RATE = 16000
_WHISPER = None
_WAKEWORD = None


class VoiceUnavailable(RuntimeError):
    pass


def available() -> bool:
    return detect().audio


def _check_stop() -> None:
    """Cooperative cancellation: raise if Emergency Stop is active."""
    stop = get_emergency_stop()
    if stop is not None and stop.stopped:
        raise EmergencyStopError("Emergency Stop active: audio operation cancelled")


def _load_whisper(model: str, compute_type: str):
    global _WHISPER
    if _WHISPER is None:
        from faster_whisper import WhisperModel

        _WHISPER = WhisperModel(model, device="cpu", compute_type=compute_type)
    return _WHISPER


def transcribe(audio_path: str, model: str = "tiny.en", compute_type: str = "int8") -> str:
    wm = _load_whisper(model, compute_type)
    segments, _info = wm.transcribe(audio_path, beam_size=1)
    return " ".join(seg.text.strip() for seg in segments).strip()


def record_until_silence(
    max_seconds: float = 15.0,
    silence_seconds: float = 1.2,
    sample_rate: int = SAMPLE_RATE,
) -> str:
    """Record from the mic until the user stops speaking. Returns a WAV path."""
    if not available():
        raise VoiceUnavailable("no audio device available")
    import numpy as np
    import sounddevice as sd

    q: queue.Queue = queue.Queue()
    frames: list = []

    def callback(indata, frame_count, time_info, status):
        q.put(indata.copy())

    with sd.InputStream(samplerate=sample_rate, channels=1, dtype="float32", callback=callback):
        silent = 0.0
        total = 0.0
        while total < max_seconds:
            _check_stop()
            try:
                data = q.get(timeout=1.0)
            except queue.Empty:
                continue
            frames.append(data)
            block = len(data) / float(sample_rate)
            total += block
            if float(np.sqrt(np.mean(data ** 2))) < 0.01:
                silent += block
                if silent >= silence_seconds and total > 0.5:
                    break
            else:
                silent = 0.0

    if not frames:
        raise VoiceUnavailable("no audio was captured from the microphone")
    audio = np.concatenate(frames, axis=0)
    tmp = Path(tempfile.NamedTemporaryFile(prefix="javes_", suffix=".wav", delete=False).name)
    with wave.open(str(tmp), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes((audio * 32767).astype("int16").tobytes())
    return str(tmp)


def speak(text: str, voice_model: str, sample_rate: int = SAMPLE_RATE) -> None:
    """Text to speech with Piper, played through the speaker.

    Supports both Piper releases: older builds write into a wave file, newer
    builds (1.x) return a stream of ``AudioChunk`` objects.
    """
    if not available():
        raise VoiceUnavailable("no audio device available")
    from piper import PiperVoice

    voice = PiperVoice.load(voice_model)
    out = Path(tempfile.NamedTemporaryFile(prefix="javes_tts_", suffix=".wav", delete=False).name)
    try:
        try:
            chunks = list(voice.synthesize(text))
        except TypeError:
            with wave.open(str(out), "wb") as wf:
                voice.synthesize(text, wf)  # legacy Piper API
        else:
            first = chunks[0] if chunks else None
            if first is not None:
                with wave.open(str(out), "wb") as wf:
                    wf.setnchannels(first.sample_channels)
                    wf.setsampwidth(first.sample_width)
                    wf.setframerate(first.sample_rate)
                    for chunk in chunks:
                        wf.writeframes(chunk.audio_int16_bytes)
        _play_wav(str(out), sample_rate)
    finally:
        out.unlink(missing_ok=True)


def _play_wav(path: str, sample_rate: int) -> None:
    import numpy as np
    import sounddevice as sd

    with wave.open(path, "rb") as wf:
        frames = wf.readframes(wf.getnframes())
        audio = np.frombuffer(frames, dtype="int16")
        rate = wf.getframerate()
    sd.play(audio, samplerate=rate)
    # Interruptible playback: poll rather than blocking in sd.wait().
    deadline = time.monotonic() + len(audio) / float(rate) + 5.0
    try:
        while time.monotonic() < deadline:
            stream = sd.get_stream()
            if stream is None or not getattr(stream, "active", False):
                break
            _check_stop()
            time.sleep(0.05)
    finally:
        sd.stop()


def resolve_wakeword_model(model_path: str | None) -> str | None:
    """Return a usable wake-word model path, falling back to openWakeWord's own."""
    if model_path:
        p = Path(model_path).expanduser()
        if p.is_file():
            return str(p)
    try:
        import openwakeword

        bundled = (Path(openwakeword.__file__).parent / "resources" / "models"
                   / "hey_jarvis_v0.1.onnx")
        if bundled.exists():
            return str(bundled)
    except Exception:
        pass
    return None


def listen_for_wakeword(model_path: str, threshold: float = 0.6, chunk: int = 1280) -> bool:
    """Block until the wake word is heard. Returns True when triggered."""
    if not available():
        raise VoiceUnavailable("no audio device available")
    import numpy as np
    import sounddevice as sd
    from openwakeword.model import Model

    resolved = resolve_wakeword_model(model_path)
    if resolved is None:
        raise VoiceUnavailable("no wake-word model found")
    model = Model(wakeword_model_paths=[resolved])
    with sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="int16",
                        blocksize=chunk) as stream:
        while True:
            _check_stop()
            audio, _ = stream.read(chunk)
            preds = model.predict(np.squeeze(audio))
            if any(score >= threshold for score in preds.values()):
                return True


class VoiceLoop:
    """Ties the voice stages together and calls back into the main app."""

    def __init__(self, cfg, on_utterance: Callable[[str], str], on_approval: Callable[[str], bool]):
        self.cfg = cfg
        self.on_utterance = on_utterance
        self.on_approval = on_approval

        def stop_audio() -> None:
            try:
                import sounddevice as sd
                sd.stop()
            except Exception:
                pass  # reported by Emergency Stop's callback error handling

        get_emergency_stop().register_callback("voice_audio", stop_audio, timeout=2.0)

    def spoken_approval(self, request) -> bool:
        """PermissionManager approver: ask out loud, fall back to the keyboard."""
        if hasattr(request, "describe"):
            question = request.describe()
        else:
            question = str(request)
        voice_model = self.cfg.get("voice.piper_voice")
        try:
            speak(f"{question}. Please say yes or no.", voice_model)
            wav = record_until_silence(max_seconds=6)
            try:
                answer = transcribe(wav, self.cfg.get("voice.whisper_model"),
                                    self.cfg.get("voice.whisper_compute_type")).lower()
            finally:
                Path(wav).unlink(missing_ok=True)
        except Exception as exc:
            print(f"[approval] {question} (voice unavailable: {exc})")
            try:
                answer = input("approve? yes/no: ").strip().lower()
            except (EOFError, KeyboardInterrupt):
                answer = "no"
        approved = any(w in answer for w in ("yes", "yeah", "yep", "approve", "ok", "do it"))
        try:
            speak("Approved." if approved else "Cancelled.", voice_model)
        except Exception:
            pass
        return approved

    def run(self) -> None:
        cfg = self.cfg
        wake_model = cfg.get("voice.wakeword_model")
        voice_model = cfg.get("voice.piper_voice")
        print("Javes listening for wake word... (Ctrl+C to stop)")
        while True:
            try:
                _check_stop()
                listen_for_wakeword(wake_model, cfg.get("voice.wakeword_threshold", 0.6))
                speak("Yes?", voice_model)
                wav = record_until_silence(
                    max_seconds=cfg.get("voice.max_record_seconds", 15),
                    silence_seconds=cfg.get("voice.silence_seconds", 1.2),
                )
                try:
                    text = transcribe(wav, cfg.get("voice.whisper_model"),
                                      cfg.get("voice.whisper_compute_type"))
                finally:
                    Path(wav).unlink(missing_ok=True)
                if not text:
                    continue
                reply = self.on_utterance(text)
                speak(reply, voice_model)
            except KeyboardInterrupt:
                print("\nJaves voice loop stopped.")
                break
            except VoiceUnavailable as exc:
                print(f"voice unavailable: {exc}")
                break
            except EmergencyStopError as exc:
                print(f"\n{exc}")
                break
            except Exception as exc:
                # A flaky mic / missing model must not kill the assistant.
                print(f"voice loop error: {type(exc).__name__}: {exc}")
                continue
