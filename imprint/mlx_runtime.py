"""Model provisioning and inference for Apple Silicon."""
from __future__ import annotations

import hashlib
import platform
import sys
from pathlib import Path
from types import SimpleNamespace


def enabled() -> bool:
    return sys.platform == "darwin" and platform.machine() == "arm64"


HELPER = ("mlx-community/Qwen3.5-4B-4bit", "0e7ffd5c629ef7719d4cbc04069232580bfa9d9c")
MOE = ("mlx-community/Qwen3.5-35B-A3B-4bit", "1e20fd8d42056f870933bf98ca6211024744f7ec")
EMBEDDING = ("Qwen/Qwen3-Embedding-0.6B", "97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3")


def model_path(repo: str, revision: str) -> Path:
    from . import config
    key = hashlib.sha256(f"{repo}@{revision}".encode()).hexdigest()[:32]
    return config.get_data_dir() / "models" / "mlx" / key / "ready"


def snapshot(repo: str, revision: str, target: Path, *, progress=None) -> Path:
    """Download only model data. Publish the directory after the snapshot completes."""
    from filelock import FileLock
    from huggingface_hub import snapshot_download
    from . import config

    target.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(str(target.parent / ".download.lock")):
        if not target.is_dir():
            staging = target.with_name("download")
            patterns = ["*.json", "*.jinja", "*.safetensors", "*.model", "*.txt", "*.tiktoken", "tokenizer*.bin"]
            options = {}
            if progress:
                from tqdm import tqdm
                from threading import Lock

                # Hub snapshots aggregate byte counts in a shared tqdm instance.
                report_lock = Lock()

                class Progress(tqdm):
                    def display(self, *args, **kwargs):
                        pass

                    def update(self, n=1):
                        with report_lock:
                            super().update(n)
                            if self.unit == "B" and self.desc.startswith("Reconstructing"):
                                progress(self.n, self.total or 0)

                options["tqdm_class"] = Progress
            snapshot_download(repo, revision=revision, local_dir=staging, token=config.hub_token(),
                              allow_patterns=patterns, **options)
            if not (staging / "config.json").is_file() or not list(staging.glob("*.safetensors")):
                raise ValueError(f"{repo} has no MLX model configuration or Safetensors weights")
            staging.rename(target)
    return target


def check():
    import mlx.core as mx
    import mlx_lm

    return mx.metal.is_available()


def device(cpu: bool = False):
    import mlx.core as mx

    return mx.cpu if cpu or not mx.metal.is_available() else mx.gpu


class TextModel:
    _imprint_unbatched = True

    def __init__(self, path: Path, context: int, gpu_layers: int):
        import mlx.core as mx
        from mlx_lm import load

        if not path.is_dir():
            raise ValueError("Apple Silicon requires a local MLX Safetensors model directory")
        self.device = device(gpu_layers == 0)
        self.context = context
        self.grammar_tokenizer = None
        with mx.stream(mx.default_stream(self.device)):
            self.model, self.tokenizer = load(str(path), trust_remote_code=False)
        self._imprint_formatter(messages=[{"role": "user", "content": "Hello"}])

    def n_ctx(self):
        return self.context

    def tokenize(self, text: bytes, *, add_bos: bool, special: bool):
        return self.tokenizer.encode(text.decode(), add_special_tokens=add_bos)

    def _imprint_formatter(self, *, messages, tools=None):
        prompt = self.tokenizer.apply_chat_template(
            messages, tools=tools, tokenize=False, add_generation_prompt=True, enable_thinking=False
        )
        return SimpleNamespace(prompt=prompt)

    def grammar_processor(self, schema, prompt_size):
        import json
        import mlx.core as mx
        import numpy as np
        from llguidance import LLMatcher, LLTokenizer

        eos = self.tokenizer.eos_token_id
        if eos not in self.tokenizer.eos_token_ids:
            eos = min(self.tokenizer.eos_token_ids)
        if self.grammar_tokenizer is None:
            self.grammar_tokenizer = LLTokenizer(self.tokenizer.backend_tokenizer.to_str(), eos_token=eos)
        matcher = LLMatcher(self.grammar_tokenizer, LLMatcher.grammar_from_json_schema(json.dumps(schema)))
        consumed = prompt_size

        def apply(tokens, logits):
            nonlocal consumed
            if len(tokens) > consumed and not matcher.is_stopped():
                if not matcher.consume_tokens(tokens[consumed:].tolist()) and matcher.is_error():
                    raise ValueError(f"Local JSON generation failed: {matcher.get_error()}")
                consumed = len(tokens)
            if matcher.is_stopped() and matcher.is_accepting() and not matcher.is_error():
                # MLX LM computes the following step before yielding the
                # sampled token, including when that token is the EOS.
                return mx.where(mx.arange(logits.shape[-1]) == eos, logits, -float("inf"))
            bits = np.unpackbits(np.frombuffer(matcher.compute_bitmask(), dtype=np.uint8), bitorder="little")
            width = logits.shape[-1]
            allowed = np.zeros(width, dtype=bool)
            count = min(width, len(bits))
            allowed[:count] = bits[:count]
            if matcher.is_error() or not allowed.any():
                raise ValueError(f"Local JSON grammar has no valid next token: {matcher.get_error()}")
            return mx.where(mx.array(allowed), logits, -float("inf"))

        return apply

    def generate(self, prompt, max_tokens, temperature, before, deadline, schema=None):
        import mlx.core as mx
        from mlx_lm import stream_generate
        from mlx_lm.sample_utils import make_sampler

        processors = [self.grammar_processor(schema, len(prompt))] if schema else None
        with mx.stream(mx.default_stream(self.device)):
            tokens = stream_generate(self.model, self.tokenizer, prompt, max_tokens=max_tokens,
                                     stream=mx.default_stream(self.device), logits_processors=processors,
                                     sampler=make_sampler(temp=temperature, top_p=0.95, top_k=40),
                                     prompt_progress_callback=lambda *_: before(deadline))
            try:
                for response in tokens:
                    before(deadline)
                    if response.text:
                        yield response.text
            finally:
                tokens.close()


class EmbeddingModel:
    def __init__(self, *, download: bool = True):
        from . import config

        if config.MODEL_FAMILY != "qwen3" or config.POOLING not in ("auto", "last"):
            raise ValueError("Apple Silicon embeddings require a Qwen3 embedding checkpoint with last-token pooling")
        if config.MODEL_FILE:
            raise ValueError("Apple Silicon embeddings require model.file=auto and Safetensors weights")
        path = model_path(config.MODEL_NAME, config.MODEL_REVISION)
        if download:
            snapshot(config.MODEL_NAME, config.MODEL_REVISION, path)
        elif not path.is_dir():
            from .embeddings import ModelNotDownloaded
            raise ModelNotDownloaded("The MLX embedding checkpoint is not downloaded on this device. "
                                     "Storing a memory, ingesting, learning, or reindexing downloads it.")
        import mlx.core as mx
        from mlx_lm.models.qwen3 import ModelArgs, Qwen3Model
        from mlx_lm.utils import load_model, load_tokenizer

        self.device = device(config.DEVICE == "cpu")
        self.on_gpu = self.device == mx.gpu
        with mx.stream(mx.default_stream(self.device)):
            self.backbone, metadata = load_model(path, get_model_classes=lambda config: (Qwen3Model, ModelArgs))
        self.tokenizer = load_tokenizer(path, eos_token_ids=metadata["eos_token_id"])

    def embed(self, texts):
        import mlx.core as mx
        import numpy as np
        from . import config

        eos = self.tokenizer.eos_token_id
        tokens = [self.tokenizer.encode(t, add_special_tokens=False)[:config.MAX_SEQ_LENGTH - 1] + [eos]
                  for t in texts]
        width = max(map(len, tokens))
        # Causal attention makes right padding invisible at each selected EOS.
        with mx.stream(mx.default_stream(self.device)):
            batch = mx.array([row + [eos] * (width - len(row)) for row in tokens])
            hidden = self.backbone(batch)
            pooled = hidden[mx.arange(len(tokens)), mx.array([len(row) - 1 for row in tokens])]
            return np.array(pooled.astype(mx.float32))

    def close(self):
        """Give the memory back: MLX keeps the buffers of freed arrays to
        use again until its cache is cleared."""
        import mlx.core as mx

        self.backbone = self.tokenizer = None
        mx.clear_cache()
