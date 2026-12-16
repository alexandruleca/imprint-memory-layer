"""Optional Romanian and English microphone recognition on the local CPU."""
from __future__ import annotations

import argparse
import threading

import httpx

from . import audio_ingest as audio

BACKEND = audio.EEK_WHISPER
MODEL = audio.MODELS[BACKEND]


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
        root = audio.ensure_model(MODEL, progress=progress)
    except httpx.HTTPError:
        parser.exit(1, "\nCould not download Eek Whisper from Hugging Face. Check the connection and try again.\n")
    except (OSError, ValueError) as error:
        parser.exit(1, f"\nCould not install Eek Whisper. {error}\n")
    print(f"\nVerified Eek Whisper at {root}")


if __name__ == "__main__":
    main()
