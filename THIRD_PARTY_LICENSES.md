# Third-Party Licenses

Imprint is licensed under [Apache 2.0](LICENSE). This document lists third-party dependencies and their licenses.

Most dependencies are installed by `uv`/`go mod` at user install time or downloaded at runtime (Qdrant binary, Python interpreter, embedding model weights). Two third-party components are **redistributed in binary form**: rrweb's replayer, embedded in the `imprint` binary of every release and Docker image, the relay's included, and Astral's `uv`, inside every release archive — see [Bundled Binaries](#bundled-binaries) below. This file is provided as a courtesy reference for license audits.

## Go Dependencies

From [go.mod](go.mod):

| Package | License | Source |
|---|---|---|
| `nhooyr.io/websocket` | MIT | https://github.com/coder/websocket |

## Python Dependencies

Split across [requirements/base.txt](requirements/base.txt), the CPU build of ONNX Runtime in [requirements/cpu.txt](requirements/cpu.txt), and one model runtime that depends on the platform. Windows and Linux get llama.cpp's binding from [requirements/llm.txt](requirements/llm.txt) or its GPU build [requirements/llm-gpu.txt](requirements/llm-gpu.txt), chosen by the install profile. Apple Silicon gets MLX from [requirements/mlx.txt](requirements/mlx.txt) instead, and setup removes llama.cpp's binding there ([ADR 0404](docs/adr/0404-apple-silicon-models-run-on-mlx.md)). Every installation has base, cpu and one model runtime; each `.txt` file's `.lock.txt` beside it pins the versions installed:

| Package | License | Profile | Source |
|---|---|---|---|
| `fastmcp` | Apache 2.0 | base | https://github.com/jlowin/fastmcp |
| `qdrant-client` | Apache 2.0 | base | https://github.com/qdrant/qdrant-client |
| `onnxruntime` | MIT | cpu | https://github.com/microsoft/onnxruntime |
| `faster-whisper` (including its bundled Silero VAD v6 model, MIT) | MIT | cpu | https://github.com/SYSTRAN/faster-whisper (Silero: https://github.com/snakers4/silero-vad) |
| `ctranslate2` | MIT | cpu | https://github.com/OpenNMT/CTranslate2 |
| `tokenizers` | Apache 2.0 | base | https://github.com/huggingface/tokenizers |
| `huggingface-hub` | Apache 2.0 | base | https://github.com/huggingface/huggingface_hub |
| `numpy` | BSD-3-Clause | base | https://github.com/numpy/numpy |
| `anthropic` | MIT | base | https://github.com/anthropics/anthropic-sdk-python |
| `openai` | Apache 2.0 | base | https://github.com/openai/openai-python |
| `rapidocr` (including bundled PP-OCR models) | Apache 2.0 | base | https://github.com/RapidAI/RapidOCR |
| `pypdfium2` | Apache 2.0 / BSD-3-Clause, bundled PDFium and third-party notices in wheel | base | https://github.com/pypdfium2-team/pypdfium2 |
| `pytesseract` | Apache 2.0 | base (custom language compatibility) | https://github.com/madmaze/pytesseract |
| `spake2` | MIT | base | https://github.com/warner/python-spake2 |
| `llama-cpp-python` | MIT | llm or llm-gpu (Windows, Linux) | https://github.com/abetlen/llama-cpp-python |
| `mlx` | MIT | mlx (Apple Silicon) | https://github.com/ml-explore/mlx |
| `mlx-lm` | MIT | mlx (Apple Silicon) | https://github.com/ml-explore/mlx-lm |
| `mlx-audio` | MIT | mlx (Apple Silicon) | https://github.com/Blaizzy/mlx-audio |
| `llguidance` | MIT | mlx (Apple Silicon) | https://github.com/guidance-ai/llguidance |
| `kreuzberg` | **ELv2** (not OSI open-source) | opt-in (`ingest.use_kreuzberg=true`) | https://pypi.org/project/kreuzberg/ |

**Kreuzberg is not Apache/MIT.** Kreuzberg is published under the [Elastic License 2.0 (ELv2)](https://www.elastic.co/licensing/elastic-license). ELv2 permits internal and self-hosted use but **prohibits offering kreuzberg's functionality as a hosted/SaaS service** to third parties. Review the full ELv2 terms before enabling `ingest.use_kreuzberg=true` in a multi-tenant deployment. Imprint does not install kreuzberg by default — the user installs it explicitly with `pip install kreuzberg[all]` and opts in via config.

Document extractors (`pypdf`, `python-docx`, `python-pptx`, `openpyxl`, `ebooklib`, `striprtf`, `beautifulsoup4`, `httpx`, `trafilatura`), the FastAPI stack (`fastapi`, `uvicorn`), and OCR dependencies carry permissive licenses (MIT / BSD / Apache 2.0) — see each project's manifest for the exact terms. Transitive dependencies inherit their upstream licenses.

## Bundled Binaries

Embedded in the `imprint` binary, and so in every release archive and installer and in both Docker images ([`Dockerfile`](Dockerfile), the relay's, and [`Dockerfile.imprint`](Dockerfile.imprint)); `imprint relay` serves it to a Public link's visitors who follow a Presentation ([ADR 0418](docs/adr/0418-presentations-let-a-public-links-visitors-follow-the-person-live.md)):

| Component | License | Source | Pinned via |
|---|---|---|---|
| rrweb's replayer, `@rrweb/replay` 2.4.0: its `dist/replay.umd.min.cjs` and `dist/style.min.css`, unchanged | MIT | https://github.com/rrweb-io/rrweb (npm `@rrweb/replay@2.4.0`) | [`cmd/share/vendor/rrweb/`](cmd/share/vendor/rrweb/), embedded by [`cmd/relay_share_replica.go`](cmd/relay_share_replica.go), which records the npm tarball's integrity; `cmd/relay_share_replica_test.go` checks the files' SHA-256 |

Its licence is kept beside the files at [`cmd/share/vendor/rrweb/LICENSE`](cmd/share/vendor/rrweb/LICENSE) and reads:

```text
MIT License

Copyright (c) 2018 Contributors (https://github.com/rrweb-io/rrweb/graphs/contributors)

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

Shipped inside every `imprint-<os>-<arch>.{tar.gz,zip}` release archive at `bin/uv[.exe]`:

| Component | License | Source | Pinned via |
|---|---|---|---|
| `uv` (Astral) | Apache 2.0 **OR** MIT (dual) | https://github.com/astral-sh/uv | `UV_VERSION` in [Makefile](Makefile) / [scripts/fetch-uv.sh](scripts/fetch-uv.sh) |

uv is a statically-linked Rust binary that provisions Imprint's Python venv and installs wheels at first run. Because it is redistributed in binary form, downstream consumers of an Imprint release archive inherit uv's dual Apache-2.0-or-MIT grant. Full license texts are shipped inside every release archive at `licenses/uv/LICENSE-APACHE` and `licenses/uv/LICENSE-MIT` (mirrored from https://github.com/astral-sh/uv at the pinned `UV_VERSION`). No NOTICE file is required (uv's upstream ships none of substance).

## Vendored JavaScript

Shipped in the source tree and every release, served from Imprint's own files and never fetched from a CDN:

| Component | License | Source | Where |
|---|---|---|---|
| rrweb 2.4.0: `@rrweb/record` (the recorder) and `@rrweb/replay` (the replayer) | MIT | https://github.com/rrweb-io/rrweb, tags `@rrweb/record@2.4.0` and `rrweb@2.4.0` | The recorder's `dist/record.umd.min.cjs`, unchanged, at [`imprint/artifacts/vendor/rrweb-record-2.4.0.umd.min.cjs`](imprint/artifacts/vendor/rrweb-record-2.4.0.umd.min.cjs), which the Artifact origin adds to a page while the person presents it; the replayer's `dist/replay.umd.min.cjs` and `dist/style.min.css`, unchanged, at [`imprint/artifacts/vendor/rrweb-replay-2.4.0.umd.min.cjs`](imprint/artifacts/vendor/rrweb-replay-2.4.0.umd.min.cjs) and [`imprint/artifacts/vendor/rrweb-replay-2.4.0.style.min.css`](imprint/artifacts/vendor/rrweb-replay-2.4.0.style.min.css), which [`imprint/artifacts/render.py`](imprint/artifacts/render.py) inlines in a Demo's player page, on the dashboard and in a Public link's bundle ([ADR 0419](docs/adr/0419-a-demo-is-a-saved-presentation-kept-as-an-artifact.md)); the replayer in the relay's Public link viewer ([ADR 0418](docs/adr/0418-presentations-let-a-public-links-visitors-follow-the-person-live.md)) |

The recorder comes from the npm tarball of `@rrweb/record@2.4.0`, checked against the registry's integrity `sha512-YGBnyTvbqstR/3kiKpiHWGlq1qMVrXav2Fj6MUBfabhXpx7kJrCv0aAdbucHmcDjA4RY6gJglmbb0D9nnkNQJA==`; `imprint/artifacts/origin.py` pins the file's SHA-256 and refuses to serve another. The replayer's two files come from the npm tarball of `@rrweb/replay@2.4.0`, checked against the registry's integrity `sha512-Czh3EA5gVVi597MXc1dqdOrMw0bSUWy6UJ5xB1vQQ7TVDETWZp0fkI/2apK1F37dk4lzDaMRWmjrXLLjZy0s7Q==`; `imprint/artifacts/render.py` pins both files' SHA-256 and refuses to make a Demo's player page from others. Both packages are published under the rrweb repository's licence, which reads, at both tags:

```text
MIT License

Copyright (c) 2018 Contributors (https://github.com/rrweb-io/rrweb/graphs/contributors)

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## Runtime-Downloaded Binaries

Fetched on demand into the user's local data dir; not present in Imprint's release archive or Docker image:

| Component | License | Download source | Fetched by |
|---|---|---|---|
| Qdrant server binary (`v1.17.1` default) | Apache 2.0 | https://github.com/qdrant/qdrant/releases | [`imprint/qdrant_runner.py`](imprint/qdrant_runner.py) |
| CPython 3.12 interpreter | PSF License 2.0 (upstream) + MIT (python-build-standalone patches) | https://github.com/astral-sh/python-build-standalone/releases | `uv python install` on first `imprint bootstrap` |

## Optional External Binaries

Tools that users install separately and opt in via config; not bundled or downloaded by Imprint:

| Component | License | Source | Enabled by |
|---|---|---|---|
| `obscura` headless browser | Apache 2.0 | https://github.com/h4ckf0r0day/obscura | `ingest.use_obscura=true` + binary in PATH |

obscura is an external CLI binary that provides JS-rendered HTML extraction for `imprint ingest-url`. Imprint shells out to it via subprocess; it is never redistributed. Users download it from the project's GitHub releases and place it in their PATH. Its Apache 2.0 license imposes no constraints on Imprint's distribution.

## Runtime-Downloaded Model Weights

| Model | License | Source |
|---|---|---|
| **Qwen3-Embedding-0.6B** (default) | Apache-2.0 | https://huggingface.co/Qwen/Qwen3-Embedding-0.6B (GGUF: https://huggingface.co/Qwen/Qwen3-Embedding-0.6B-GGUF) |
| **Qwen3.5-4B** (optional local helper default) | Apache-2.0 | https://huggingface.co/Qwen/Qwen3.5-4B (GGUF: https://huggingface.co/unsloth/Qwen3.5-4B-GGUF) |
| **EmbeddingGemma-300M** (optional legacy model; needs a GGUF conversion) | [Gemma Terms of Use](https://ai.google.dev/gemma/terms) + [Prohibited Use Policy](https://ai.google.dev/gemma/prohibited_use_policy) | https://huggingface.co/google/embeddinggemma-300m |
| BGE-M3 (alternative) | MIT | https://huggingface.co/BAAI/bge-m3 |
| OpenAI Privacy Filter (opt-in, `redact.privacy_filter`) | Apache-2.0 | https://huggingface.co/openai/privacy-filter (code: https://github.com/openai/privacy-filter) |
| Whisper large-v3, CTranslate2 conversion (the default transcription model, ADR 0178) | MIT | https://huggingface.co/Systran/faster-whisper-large-v3 (pinned revision in [`imprint/audio_ingest.py`](imprint/audio_ingest.py); original weights: https://github.com/openai/whisper) |
| pyannote segmentation-3.0, ONNX export (telling voices apart in recordings, ADR 0180) | MIT, Copyright (c) 2023 CNRS | https://huggingface.co/pyannote/segmentation-3.0 (export: https://huggingface.co/csukuangfj/sherpa-onnx-pyannote-segmentation-3-0; pinned in [`imprint/diarize.py`](imprint/diarize.py)) |
| WeSpeaker ResNet34-LM (VoxCeleb), ONNX export (telling voices apart in recordings, ADR 0180) | [CC-BY-4.0](https://creativecommons.org/licenses/by/4.0/): "WeSpeaker ResNet34-LM" by the WeSpeaker team, trained on VoxCeleb; converted to ONNX by k2-fsa, used unmodified (an extra graph output is added in memory at load) | https://github.com/wenet-e2e/wespeaker (export: https://huggingface.co/csukuangfj/speaker-embedding-models; pinned in [`imprint/diarize.py`](imprint/diarize.py)) |
| Whisper `tiny.en`, CTranslate2 conversion (opt-in: downloaded when the user turns on "Hey Echo") | MIT | https://huggingface.co/Systran/faster-whisper-tiny.en (pinned revision in [`imprint/wake.py`](imprint/wake.py); original weights: https://github.com/openai/whisper) |

**Gemma is not Apache/MIT.** Users accept the Gemma Terms when downloading weights from HuggingFace. Imprint does not redistribute Gemma weights in source or Docker images. Switch to a differently-licensed model via `imprint config set model.name <repo>`.

## User-Supplied Services

These services are called via their official SDKs with user-supplied API keys. Their TOS binds the user directly, not imprint:

- **Anthropic API** — https://www.anthropic.com/legal/commercial-terms
- **OpenAI API** — https://openai.com/policies/terms-of-use
- **Google Gemini API** — https://ai.google.dev/gemini-api/terms
- **Ollama / vLLM** — self-hosted, user's own deployment

## Test Fixtures

`tests/fixtures/chat_templates/` holds published chat templates, verbatim, to test tool-call format detection and rendering. Like the rest of `tests/`, they stay in the source repository and are excluded from release archives (`.releaseignore`); the runtime never reads them. `sources.json` beside them records each one's repository, revision, file and SHA-256.

| Templates | License |
|---|---|
| Qwen3.5-4B (Qwen and Unsloth's GGUF), Qwen3-Coder-30B-A3B-Instruct, Qwen2.5-0.5B-Instruct, Qwen3-0.6B | Apache 2.0 |
| Mistral-7B-Instruct-v0.3, Mistral-Nemo-Instruct-2407 | Apache 2.0 |
| Phi-4-mini-instruct | MIT |
| Llama 3.2 1B Instruct, Llama 3.1 8B Instruct (read from bartowski's GGUFs; Meta's repositories are gated) | Llama 3.2 / Llama 3.1 Community License |

## Attribution Obligations Summary

Several secret-format patterns in `imprint/redaction.py` are adapted from the rule definitions of [gitleaks](https://github.com/gitleaks/gitleaks) (MIT, consulted at commit `5f6ec56`). Its license is retained at `licenses/gitleaks/LICENSE`.

`imprint/diarize.py` ports pyannote.audio 3.4.0's speaker diarization pipeline (the speaker-diarization-3.1 configuration) to numpy and ONNX Runtime: pyannote.audio is MIT licensed, Copyright (c) 2020- CNRS, and its notice is kept in that module's docstring. Its clustering reproduces SciPy's centroid linkage and flat clustering (BSD-3-Clause) without SciPy.

The dashboard vendors the static `shadcn@4.22.1` stylesheet at `imprint/ui/src/styles/shadcn.css` without its generator/runtime dependency tree. Its upstream MIT license is retained alongside it in `shadcn-LICENSE.txt`. The stylesheet's CSS body is copied from the pinned npm package; update it deliberately with the attribution intact.

| License | Applies to | Obligation met by |
|---|---|---|
| MIT / BSD-3-Clause | Python deps, `uv` (MIT branch), nhooyr/websocket, gitleaks rule patterns, rrweb | This file lists the packages + upstream repo URLs (where full LICENSE texts live); rrweb's licence text and copyright are quoted in [Vendored JavaScript](#vendored-javascript) |
| Apache 2.0 | Python deps, `uv` (Apache branch), Qdrant, obscura | Same + no modification to upstream code. uv is the only Apache-2.0 component we *redistribute* in binary form; we elect the MIT branch of its dual license to avoid the NOTICE redistribution requirement, but honor either at the recipient's choice |
| CC-BY-4.0 | WeSpeaker ResNet34-LM weights (downloaded at runtime) | Credit to the WeSpeaker team and VoxCeleb, the license link and the note that it is used unmodified, in the model table above. Imprint does not redistribute the weights |
| PSF License 2.0 | CPython (downloaded by uv on first run) | Pass-through; CPython is not redistributed by Imprint — `uv` fetches it from python-build-standalone on first bootstrap |
| Gemma Terms | EmbeddingGemma weights | Pass-through via HuggingFace click-through; noted in [README](README.md) and [docs/embeddings.md](docs/embeddings.md) |
| ELv2 (Elastic License 2.0) | `kreuzberg` (opt-in only) | User accepts ELv2 when they `pip install kreuzberg`. Imprint does not install or redistribute kreuzberg. SaaS/hosted deployments that expose kreuzberg's extraction to third parties must review ELv2 §2 restrictions before enabling `ingest.use_kreuzberg=true` |

If you redistribute imprint in a form that *bundles* additional components (e.g. a prebuilt Docker image with Qdrant baked in, a distribution that includes Gemma weights, or a snapshot archive that includes the provisioned `.venv/`), you inherit those components' attribution obligations and must include the corresponding LICENSE/NOTICE files in your distribution.
