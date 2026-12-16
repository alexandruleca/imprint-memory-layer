"""Optional Romanian and English microphone recognition on the local CPU.

Choosing the model in Settings downloads it in the background, and the choice
says how far that is or why it failed (ADR 0472)."""
from __future__ import annotations

import argparse
import threading
from pathlib import Path

import httpx

from . import audio_ingest as audio

BACKEND = audio.EEK_WHISPER
MODEL = audio.MODELS[BACKEND]
SETTINGS = ("voice.stt_backend", "audio.model")  # each can choose it, over one copy of the files

_starting = threading.Lock()
_downloading = False
_state = ""  # the download's percentage, or why the last one failed


class SetupError(Exception):
    """The selected model is unavailable. Keep the question out of other engines."""


def samples(pcm: bytes):
    """Echo's validated 24 kHz mono PCM16 to Whisper's 16 kHz float32, in memory."""
    import av
    import numpy as np

    frame = av.AudioFrame(format="s16", layout="mono", samples=len(pcm) // 2)
    frame.sample_rate = 24000
    frame.planes[0].update(pcm)
    resampler = av.AudioResampler(format="flt", layout="mono", rate=audio.RATE)
    frames = resampler.resample(frame) + resampler.resample(None)
    if not frames:
        return np.empty(0, dtype=np.float32)
    return np.concatenate([item.to_ndarray().reshape(-1) for item in frames])


def installed() -> bool:
    """Quick presence check. Loading verifies all five hashes before use."""
    root = audio.model_root(MODEL)
    return all((root / name).is_file() for name in MODEL.files)


def chosen() -> bool:
    from .config_schema import resolve
    return any(resolve(key)[0] == BACKEND for key in SETTINGS)


def install(progress) -> Path:
    """Download and verify what is missing, or raise SetupError with what to do."""
    try:
        return audio.ensure_model(MODEL, progress=progress)
    except httpx.HTTPError as error:
        raise SetupError("Could not download Eek Whisper from Hugging Face. "
                         "Check the connection and try again.") from error
    except (OSError, ValueError) as error:
        raise SetupError(f"Could not install Eek Whisper. {error}") from error


def install_if_chosen(*, wait: bool = False) -> None:
    """Download the model when a setting chose it and its files are missing,
    in a daemon thread unless ``wait``. ``status`` reports it."""
    global _downloading, _state
    with _starting:
        if _downloading or not chosen() or installed():
            return
        _downloading, _state = True, ""

    def progress(stage, done=0, total=0, unit="bytes"):
        global _state
        if total:
            _state = f" ({done * 100 // total}%)"

    def run():
        global _downloading, _state
        failure = ""
        try:
            install(progress)
        except SetupError as error:
            failure = str(error)
        except Exception as error:  # noqa: BLE001 - the choice in Settings says why
            failure = f"Could not install Eek Whisper. {type(error).__name__}: {error}"
        with _starting:
            _downloading, _state = False, failure and failure.rstrip(".") + "."

    if wait:
        run()
    else:
        threading.Thread(target=run, name="install-eek-whisper", daemon=True).start()


def status() -> tuple[str, bool]:
    """Why the chosen model is not in use yet, empty once its files are here,
    and whether it is downloading now."""
    if _downloading:
        return f"Downloading Eek Whisper{_state}.", True
    if installed():
        return "", False
    return _state or "Eek Whisper is not downloaded yet.", False


class Recognizer:
    """One local model per active session, also serializing cancelled calls
    that are still finishing in a worker thread."""
    def __init__(self):
        self.lock = threading.Lock()
        self.model = None

    def prepare(self) -> None:
        """Load before opening the microphone so the first phrase need not wait for verification."""
        with self.lock:
            if self.model is None:
                try:
                    from faster_whisper import WhisperModel
                    root = audio.ensure_model(MODEL, progress=lambda *a, **kw: None, download=False)
                    self.model = WhisperModel(str(root), device="cpu", compute_type="int8",
                                              cpu_threads=4, num_workers=1, local_files_only=True)
                except (ImportError, OSError, RuntimeError, ValueError) as error:
                    raise SetupError("Echo could not load Eek Whisper. Check the installation with "
                                     "python -m imprint.dictation install or choose LFM in Settings.") from error

    def transcribe(self, pcm: bytes) -> str:
        data = samples(pcm)
        if not len(data):
            return ""
        self.prepare()
        with self.lock:
            parts, _ = self.model.transcribe(data, task="transcribe", beam_size=1, best_of=1,
                                             temperature=0.0, without_timestamps=True, vad_filter=True,
                                             condition_on_previous_text=False)
            text = "".join(part.text for part in parts)
        return " ".join(audio.SPEAKER_TAG.sub("", text).split())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["install"])
    parser.parse_args()

    def progress(phase, done=0, total=0, unit="bytes"):
        if total:
            print(f"\rDownloaded {done:,} of {total:,} bytes", end="", flush=True)

    try:
        root = install(progress)
    except SetupError as error:
        parser.exit(1, f"\n{error}\n")
    print(f"\nVerified Eek Whisper at {root}")


if __name__ == "__main__":
    main()
