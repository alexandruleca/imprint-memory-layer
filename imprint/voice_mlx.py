"""Echo's Apple Silicon speech worker, using the existing authenticated SSE protocol."""
from __future__ import annotations

import base64
import hmac
from http.server import BaseHTTPRequestHandler, HTTPServer
import io
import json
import os
from pathlib import Path
import socket
import sys
import threading
import wave

from . import mlx_runtime
from .voice_memory import VoiceMemoryError

MODEL = ("mlx-community/LFM2.5-Audio-1.5B-4bit", "55d4de65fa10fa935561aaaa995271d8b8ff2ee0")
TOTAL_BYTES = 1_798_000_000


def verify(root: Path) -> Path:
    path = root / "mlx" / MODEL[1] / "ready"
    if not all((path / name).is_file() for name in (
        "config.json", "model.safetensors", "tokenizer-e351c8d8-checkpoint125.safetensors",
        "audio_detokenizer/model.safetensors",
    )):
        raise VoiceMemoryError("Set up the MLX voice model from Echo settings.")
    return path


def install(root: Path, *, progress=None) -> None:
    if progress:
        progress({"stage": "downloading"})
    def report(done, _total):
        if progress:
            progress({"stage": "downloading", "downloaded": done})

    mlx_runtime.snapshot(*MODEL, root / "mlx" / MODEL[1] / "ready", progress=report if progress else None)
    verify(root)


class Speech:
    def __init__(self, path: Path):
        from mlx_audio.sts.models.lfm_audio import LFM2AudioModel, LFM2AudioProcessor

        self.model = LFM2AudioModel.from_pretrained(str(path))
        self.processor = LFM2AudioProcessor.from_pretrained(str(path))

    def stream(self, request: dict):
        import mlx.core as mx
        import numpy as np
        from mlx_audio.sts.models.lfm_audio import ChatState, LFMModality
        from mlx_audio.sts.models.lfm_audio.model import AUDIO_EOS_TOKEN, AUDIO_START_TOKEN, IM_END_TOKEN

        system, user = (message["content"] for message in request["messages"])
        state = ChatState(self.processor)
        state.new_turn("system")
        state.add_text(system)
        state.end_turn()
        state.new_turn("user")
        if isinstance(user, str):
            state.add_text(user)
        else:
            data = base64.b64decode(user[0]["input_audio"]["data"], validate=True)
            with wave.open(io.BytesIO(data), "rb") as wav:
                if wav.getnchannels() != 1 or wav.getsampwidth() != 2 or wav.getframerate() != 24000 or wav.getnframes() > 720000:
                    raise ValueError("Expected at most 30 seconds of mono PCM16 at 24 kHz")
                samples = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2").astype(np.float32) / 32768
            state.add_audio(mx.array(samples), sample_rate=24000)
        state.end_turn()
        state.new_turn("assistant")
        modalities = request["modalities"]
        tts = modalities == ["audio"]
        generation = self.model.generate_interleaved if len(modalities) == 2 else self.model.generate_sequential
        kwargs = {"audio_temperature": 0.8 if tts else 1.0, "audio_top_k": 64 if tts else 4} if "audio" in modalities else {}
        frames, text = [], []

        def audio():
            codes = mx.stack(frames, axis=1)[None, :]
            samples = np.array(self.processor.decode_audio(codes).astype(mx.float32))
            pcm = (np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes()
            frames.clear()
            return {"audio": {"format": "pcm", "sample_rate": 24000, "data": base64.b64encode(pcm).decode("ascii")}}

        tokens = generation(**dict(state), max_new_tokens=min(512, int(request["max_tokens"])), **kwargs)
        try:
            for token, modality in tokens:
                if modality == LFMModality.TEXT and "text" in modalities:
                    token_id = token.item()
                    if token_id not in (IM_END_TOKEN, AUDIO_START_TOKEN):
                        text.append(token_id)
                elif modality == LFMModality.AUDIO_OUT and "audio" in modalities:
                    if token[0].item() != AUDIO_EOS_TOKEN:
                        frames.append(token)
                    if len(frames) >= 10:
                        yield audio()
            if frames:
                yield audio()
            if text:
                yield {"content": self.processor.tokenizer.decode(text, skip_special_tokens=True).strip()}
        finally:
            tokens.close()


def serve(path: Path, listener: socket.socket, token: str) -> None:
    speech = Speech(path)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def authorized(self):
            if not self.headers.get("Origin") and hmac.compare_digest(
                self.headers.get("Authorization", "").encode(), f"Bearer {token}".encode()
            ):
                return True
            self.send_error(403)
            return False

        def do_GET(self):
            if self.authorized():
                self.send_response(200 if self.path == "/health" else 404)
                self.end_headers()

        def event(self, event):
            self.wfile.write(f"data: {event}\n\n".encode())
            self.wfile.flush()

        def do_POST(self):
            if not self.authorized():
                return
            if self.path != "/v1/chat/completions":
                self.send_error(404)
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                self.send_error(400)
                return
            if not 0 < length <= 2_100_000:
                self.send_error(413)
                return
            self.connection.settimeout(90)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            try:
                request = json.loads(self.rfile.read(length))
                stream = speech.stream(request)
                try:
                    for delta in stream:
                        self.event(json.dumps({"choices": [{"delta": delta}]}))
                finally:
                    stream.close()
                self.event("[DONE]")
            except OSError:
                # The owner closed the connection to cancel this turn.
                return
            except Exception:
                self.event('{"error":"Voice inference failed"}')

    class SpeechServer(HTTPServer):
        def get_request(self):
            connection, address = super().get_request()
            connection.settimeout(5)
            return connection, address

        def handle_error(self, request, client_address):
            # The worker does not log requests or private input.
            pass

    with SpeechServer(listener.getsockname(), Handler, bind_and_activate=False) as server:
        server.socket.close()
        server.socket = listener
        server.serve_forever()


if __name__ == "__main__":
    def watch_owner():
        sys.stdin.buffer.read(1)
        os._exit(0)

    threading.Thread(target=watch_owner, daemon=True).start()
    serve(Path(sys.argv[1]), socket.socket(fileno=int(sys.argv[2])),
          os.environ.pop("IMPRINT_VOICE_BACKEND_TOKEN"))
