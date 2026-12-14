"""Explicit provisioning and private inference for Supertonic speech."""
from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
from pathlib import Path
import struct
import tempfile
import urllib.request

from . import voice_runtime, voice_setup
from .downloads import expected_digest, verify_archive, verify_once
from .supertonic_worker import INPUT_RATE, MAX_SAMPLES
from .voice_memory import VoiceMemoryError

REPO = "supertone-oss-archive/supertonic-3"
REVISION = "aafc6e32416a594460b32413efc49d7fe4ce6d46"
ASSETS = {
    "onnx/duration_predictor.onnx": 3700147,
    "onnx/text_encoder.onnx": 36416150,
    "onnx/tts.json": 8253,
    "onnx/unicode_indexer.json": 277676,
    "onnx/vector_estimator.onnx": 256534781,
    "onnx/vocoder.onnx": 101424195,
    "voice_styles/F1.json": 292046,
    "voice_styles/M1.json": 291748,
    "voice_styles/M2.json": 292055,
}
GUIDE = "Follow the Supertonic setup in the Echo voice guide, or select LFM in Settings."
OUTPUT_RATE = 24000


def model_root(runtime: Path | None = None) -> Path:
    return (runtime or voice_setup.runtime_root()) / "supertonic-3" / REVISION


def interpreter() -> Path:
    venv = model_root().parent / "venv"
    path = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not path.is_file():
        raise VoiceMemoryError(f"Supertonic’s Python environment is missing. {GUIDE}")
    # Do not resolve symlinks: a venv's Python may link to the system Python.
    return path


def verify_assets(root: Path) -> None:
    for asset, size in ASSETS.items():
        path = root / asset
        if not path.is_file() or path.stat().st_size != size:
            raise ValueError(f"Missing or incomplete Supertonic asset {asset}")
        verify_once(path, expected_digest("supertonic-3", REVISION, asset))


def install(root: Path) -> None:
    from filelock import FileLock

    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with FileLock(str(root / ".install.lock")):
        for asset, size in ASSETS.items():
            target = root / asset
            expected = expected_digest("supertonic-3", REVISION, asset)
            if target.is_file() and target.stat().st_size == size:
                try:
                    verify_once(target, expected)
                except ValueError:
                    pass  # Replace a damaged file only after the new copy verifies.
                else:
                    continue
            target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            print(f"Downloading {asset} ({size:,} bytes)", flush=True)
            with tempfile.NamedTemporaryFile(dir=target.parent, suffix=".part", delete=False) as output:
                temporary = Path(output.name)
            try:
                url = f"https://huggingface.co/{REPO}/resolve/{REVISION}/{asset}"
                received = 0
                with temporary.open("wb") as stream, urllib.request.urlopen(url, timeout=180) as response:
                    while chunk := response.read(1024 * 1024):
                        received += len(chunk)
                        if received > size:
                            raise ValueError(f"Supertonic asset exceeds pinned size: {asset}")
                        stream.write(chunk)
                if received != size:
                    raise ValueError(f"Incomplete Supertonic download: {asset}")
                verify_archive(temporary, expected)
                os.replace(temporary, target)
            finally:
                temporary.unlink(missing_ok=True)
        verify_assets(root)


def pcm24k(waveform: bytes) -> bytes:
    import av

    frame = av.AudioFrame(format="flt", layout="mono", samples=len(waveform) // 4)
    frame.sample_rate = INPUT_RATE
    frame.planes[0].update(waveform)
    resampler = av.AudioResampler(format="s16", layout="mono", rate=OUTPUT_RATE)
    return b"".join(memoryview(item.planes[0])[:item.samples * 2]
                    for item in resampler.resample(frame) + resampler.resample(None))


class SpeechWorker:
    """One local child with one in-flight phrase on private pipes."""

    def __init__(self) -> None:
        self.process: asyncio.subprocess.Process | None = None
        self.lock = asyncio.Lock()

    async def _stop(self) -> None:
        process, self.process = self.process, None
        if process and process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
            await process.communicate()  # Drain the private pipe even if its reader paused on a full buffer.

    async def stop(self) -> None:
        async with self.lock:
            await self._stop()

    async def _start(self, threads: int) -> asyncio.subprocess.Process:
        if self.process is not None and self.process.returncode is None:
            return self.process
        python = interpreter()
        root = model_root()
        try:
            await asyncio.to_thread(verify_assets, root)
        except (OSError, ValueError) as error:
            raise VoiceMemoryError(f"Supertonic assets need attention. {error}. {GUIDE}") from error
        environment = voice_runtime.child_environment()
        environment["HF_HUB_OFFLINE"] = "1"
        self.process = await asyncio.create_subprocess_exec(
            str(python), "-I", "-u", str(Path(__file__).with_name("supertonic_worker.py")),
            str(root), str(threads), env=environment, stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            **voice_runtime.child_options(),
        )
        if await self.process.stdout.readline() != b"ready\n":
            raise VoiceMemoryError(f"Supertonic could not start in its Python environment. {GUIDE}")
        return self.process

    async def synthesize(self, phrase: str, look: str, language: str, threads: int) -> bytes:
        async with self.lock:
            try:
                process = await self._start(threads)
                process.stdin.write(json.dumps([phrase, look, language]).encode("ascii") + b"\n")
                await process.stdin.drain()
                count, = struct.unpack("<I", await process.stdout.readexactly(4))
                if not 0 < count <= MAX_SAMPLES:
                    raise ValueError("Invalid sample count")
                waveform = await process.stdout.readexactly(count * 4)
                return await asyncio.to_thread(pcm24k, waveform)
            except (asyncio.CancelledError, VoiceMemoryError):
                await self._stop()
                raise
            except (OSError, EOFError, ValueError, ImportError) as error:
                await self._stop()
                raise VoiceMemoryError(f"Supertonic could not synthesize this phrase. {GUIDE}") from error

    async def stream(self, phrase: str, look: str, language: str, threads: int):
        audio = await self.synthesize(phrase, look, language, threads)
        # One second per event keeps the existing playback credit bound useful.
        chunk_size = OUTPUT_RATE * 2
        for offset in range(0, len(audio), chunk_size):
            yield {"type": "audio", "data": base64.b64encode(audio[offset:offset + chunk_size]).decode("ascii"),
                   "sample_rate": OUTPUT_RATE, "format": "pcm16"}


def main() -> None:
    parser = argparse.ArgumentParser(description="Provision Istaryo Echo’s optional Supertonic assets")
    parser.add_argument("command", choices=["install"])
    parser.add_argument("--runtime-dir", type=Path, help="The same runtime directory Echo uses")
    arguments = parser.parse_args()
    try:
        root = model_root(arguments.runtime_dir.expanduser().resolve() if arguments.runtime_dir else None)
        install(root)
        print(f"Supertonic assets verified. Create the separate Python environment at {root.parent / 'venv'}")
    except (OSError, ValueError) as error:
        parser.exit(1, f"Could not install Supertonic assets: {error}\n")


if __name__ == "__main__":
    main()
