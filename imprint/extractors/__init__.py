"""Document + URL extractors.

Each extractor takes a file path (or raw bytes / URL) and returns an
ExtractedDoc(text, mime, metadata). Heavy third-party deps (pypdf,
python-docx, trafilatura, rapidocr) are *optional*: a missing import
raises ExtractorUnavailable, and the caller skips with a warning rather
than crashing the whole ingest run.

Public entry points:

    dispatch_by_ext(path)      → route file path to extractor by extension
    dispatch_by_mime(mime, data, source_url="")
                               → route raw bytes by Content-Type (URL path)
    available_extensions()     → set of extensions we can handle
    is_doc_extension(ext)      → True if ext routes to a doc extractor
                                 (i.e. needs binary read + decode)
"""

from __future__ import annotations

import locale
import os
from dataclasses import dataclass, field
from typing import Callable


class ExtractorUnavailable(RuntimeError):
    """Raised when an extractor's optional dep isn't installed."""


class OcrRuntimeMissing(ExtractorUnavailable):
    """Missing bundled OCR dependencies; eligible for one bootstrap attempt."""


class ExtractionError(RuntimeError):
    """Raised when extraction of an otherwise-supported file fails."""


class UnreadableDocument(ExtractionError):
    """The bytes are not a valid file of their format: empty, truncated, or
    another kind of file under this extension. The bytes alone decide it, so
    ingestion records it like a document without text (ADR 0156)."""


class DocumentTooLarge(ValueError):
    """A document over ingest.max_doc_size_mb; refused before it is read."""


def max_doc_bytes() -> int:
    """ingest.max_doc_size_mb in bytes (MiB, like audio.max_file_size_mb)."""
    from ..config_schema import resolve
    try:
        return int(resolve("ingest.max_doc_size_mb")[0]) * 1024 * 1024
    except (TypeError, ValueError) as e:
        raise DocumentTooLarge(f"invalid ingest.max_doc_size_mb: {e}") from e


@dataclass
class ExtractedDoc:
    text: str
    mime: str = ""
    metadata: dict = field(default_factory=dict)
    # If set, overrides default chunker dispatch (e.g. force "prose" on .pdf).
    chunk_mode: str | None = None


# Extractors may return a single doc or a list (e.g. one per conversation
# in a ChatGPT export).  Callers should normalise via _normalize_result().
ExtractorResult = ExtractedDoc | list[ExtractedDoc]


# ── Extractor registry ─────────────────────────────────────────
# Each callable: (path: str) -> ExtractorResult. Registered on import of
# the submodule. Kept as a plain dict so unavailable extractors can be
# registered lazily (stub raises ExtractorUnavailable at call time).

_BY_EXT: dict[str, Callable[[str], ExtractorResult]] = {}
_BY_MIME: dict[str, Callable[[bytes, str], ExtractorResult]] = {}


def register_ext(ext: str, fn: Callable[[str], ExtractorResult]) -> None:
    _BY_EXT[ext.lower()] = fn


def register_mime(mime: str, fn: Callable[[bytes, str], ExtractorResult]) -> None:
    _BY_MIME[mime.lower()] = fn


def available_extensions() -> set[str]:
    return set(_BY_EXT.keys())


# Extensions that our own registry knows about. Callers (cli_index) use
# this to decide "should I route through the extractor layer instead of
# doing the legacy plain text read?"
DOC_EXTENSIONS: set[str] = {
    ".pdf", ".docx", ".doc",
    ".pptx", ".xlsx", ".csv", ".tsv",
    ".epub", ".rtf",
    ".html", ".htm",
    ".eml", ".mbox",
    ".json", ".jsonc",
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tiff", ".tif", ".webp",
}
from ..audio_ingest import AUDIO_EXTENSIONS
DOC_EXTENSIONS |= AUDIO_EXTENSIONS


def is_doc_extension(ext: str) -> bool:
    return ext.lower() in DOC_EXTENSIONS


def _normalize_result(result: ExtractorResult) -> list[ExtractedDoc]:
    """Ensure extractor output is always a list."""
    if isinstance(result, list):
        return result
    return [result]


def _with_ocr_repair(extract):
    try:
        return extract()
    except OcrRuntimeMissing:
        if os.environ.get("IMPRINT_OCR_REPAIR_REQUEST") == "1":
            import sys
            print("OCR runtime missing; pausing ingestion for automatic bootstrap…", file=sys.stderr, flush=True)
            # The CLI must let this worker exit and release the queue lock
            # before bootstrap can hold it and replace the runtime.
            raise SystemExit(75)
        raise


def dispatch_by_ext(path: str, *, force: bool = False) -> list[ExtractedDoc]:
    """Route a file path to the matching extractor. Raises
    ExtractorUnavailable if the extractor's optional dep is missing.

    Always returns a list — extractors that split large files into
    logical pieces (e.g. one doc per conversation) produce multiple items.
    """
    ext = os.path.splitext(path)[1].lower()
    fn = _BY_EXT.get(ext)
    if fn is None:
        raise ExtractorUnavailable(f"no extractor registered for {ext!r}")
    # Checked before any extractor reads the file; audio has audio.max_file_size_mb.
    if ext not in AUDIO_EXTENSIONS:
        limit = max_doc_bytes()
        if os.path.getsize(path) > limit:
            raise DocumentTooLarge(f"Document exceeds ingest.max_doc_size_mb ({limit // 1048576} MiB); prior chunks retained")
    return _normalize_result(_with_ocr_repair(
        lambda: fn(path, force=force) if ext in AUDIO_EXTENSIONS else fn(path)))


def dispatch_by_mime(mime: str, data: bytes, source_url: str = "") -> list[ExtractedDoc]:
    """Route raw bytes (e.g. HTTP body) to an extractor by Content-Type.

    `mime` may include params (e.g. 'text/html; charset=utf-8'); we strip
    those and match on the bare type.

    Always returns a list.
    """
    base = mime.split(";", 1)[0].strip().lower()
    fn = _BY_MIME.get(base)
    if fn is None:
        # Family fallbacks
        if base.startswith("text/"):
            fn = _BY_MIME.get("text/*")
        elif base.startswith("image/"):
            fn = _BY_MIME.get("image/*")
    if fn is None:
        raise ExtractorUnavailable(f"no extractor registered for mime {base!r}")
    return _normalize_result(_with_ocr_repair(lambda: fn(data, source_url)))


# ── Plain-text extractor (always available) ────────────────────
# For the file extensions already handled by the legacy pipeline we
# register a thin wrapper so cli_index can route *everything* through
# the dispatcher uniformly. Same behavior as the old
# open(..., errors='ignore').read() path.

_TEXT_EXTS = {
    ".md", ".txt", ".rst", ".mdx",
    ".ts", ".tsx", ".js", ".jsx", ".mjs",
    ".py", ".go", ".rs", ".java", ".kt", ".swift", ".rb", ".php",
    ".sql", ".graphql", ".gql", ".proto", ".sh", ".bash", ".zsh",
    ".vue", ".svelte", ".cs", ".cpp", ".cc", ".cxx", ".c", ".h", ".hpp",
    ".scala", ".lua", ".yaml", ".yml", ".toml",
    # .json handled by json_doc.py with ChatGPT-export auto-detect
}

_PROSE_TEXT_EXTS = {".md", ".txt", ".rst", ".mdx"}


def read_text(path: str, newline: str | None = None) -> str:
    """A text file's words: UTF-8, or the system's own encoding for a file
    that is not (an older Windows program's), leaving out what neither reads."""
    try:
        with open(path, "r", encoding="utf-8", newline=newline) as f:
            return f.read()
    except UnicodeDecodeError:
        own = locale.getpreferredencoding(False)
        with open(path, "r", encoding=own, errors="ignore", newline=newline) as f:
            return f.read()


def _extract_text(path: str) -> ExtractedDoc:
    text = read_text(path)
    ext = os.path.splitext(path)[1].lower()
    mime = "text/markdown" if ext in {".md", ".mdx"} else "text/plain"
    return ExtractedDoc(text=text, mime=mime, metadata={}, chunk_mode=None)


for _e in _TEXT_EXTS:
    register_ext(_e, _extract_text)


# ── Register doc extractors ────────────────────────────────────
# Each submodule self-registers on import. Import order doesn't matter;
# failures to import the heavy dep at extraction time are handled per
# extractor (raising ExtractorUnavailable).
from . import pdf as _pdf       # noqa: E402,F401
from . import docx as _docx     # noqa: E402,F401
from . import office as _office # noqa: E402,F401
from . import epub as _epub     # noqa: E402,F401
from . import rtf as _rtf       # noqa: E402,F401
from . import html as _html     # noqa: E402,F401
from . import email as _email   # noqa: E402,F401
from . import image as _image   # noqa: E402,F401
from . import json_doc as _json_doc  # noqa: E402,F401
from . import audio as _audio    # noqa: E402,F401

# url extractor is callable directly, not via by-ext dispatch.
# extract_links_bs4 lives in url.py (avoids circular import) and is re-exported here.
from . import url as _url       # noqa: E402,F401
from .url import extract_links_bs4  # noqa: E402,F401

# kreuzberg self-registers when ingest.use_kreuzberg=true + dep installed.
from . import kreuzberg as _kreuzberg  # noqa: E402,F401


__all__ = [
    "ExtractedDoc",
    "ExtractorResult",
    "ExtractorUnavailable",
    "OcrRuntimeMissing",
    "ExtractionError",
    "UnreadableDocument",
    "DocumentTooLarge",
    "max_doc_bytes",
    "register_ext",
    "register_mime",
    "available_extensions",
    "is_doc_extension",
    "dispatch_by_ext",
    "dispatch_by_mime",
    "DOC_EXTENSIONS",
    "extract_links_bs4",
]
