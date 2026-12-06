"""Lossless file and conversation spans.

Both entry points preserve the complete source text using paragraph/line cuts
and bounded overlap (`source_memory.spans`; ADRs 0081 and 0082).
"""

from __future__ import annotations

import os

# Extensions read as code: they get the code size target (`chunker.size_code`).
_CODE_LANG = {
    ".py": "python",
    ".ts": "typescript", ".tsx": "tsx",
    ".js": "javascript", ".jsx": "jsx", ".mjs": "javascript",
    ".go": "go",
    ".rs": "rust",
    ".java": "java",
    ".kt": "kotlin",
    ".rb": "ruby",
    ".php": "php",
    ".cs": "c_sharp",
    ".cpp": "cpp", ".cc": "cpp", ".cxx": "cpp",
    ".c": "c", ".h": "c",
    ".hpp": "cpp",
    ".swift": "swift",
    ".sh": "bash", ".bash": "bash", ".zsh": "bash",
    ".sql": "sql",
    ".vue": "vue",
    ".svelte": "svelte",
    ".scala": "scala",
    ".lua": "lua",
}


def chunk_file(content: str, rel_path: str, chunk_mode: str | None = None) -> list[tuple[str, int]]:
    """Split file into chunks. Returns list of (chunk_text, chunk_index).

    Each chunk is prefixed with `[rel_path]\\n` so embedding sees context.

    ``chunk_mode`` overrides ext-based dispatch: "code" for code-like content,
    "prose" for text whose extension would read as code. ``None`` selects the
    code/prose size target from the filename extension.
    """
    from .source_memory import spans
    ext = os.path.splitext(rel_path)[1].lower()
    prefix = f"[{rel_path}]\n"
    code = chunk_mode == "code" or (chunk_mode is None and ext in _CODE_LANG)
    return [(prefix + content[start:end], i)
            for i, (start, end) in enumerate(spans(content, code=code, prefix=prefix))]


def chunk_conversation(content: str) -> list[str]:
    """Split an exchange at paragraph/line boundaries without model inference.

    The full readable event transcript remains reconstructable.
    """
    from .source_memory import spans
    return [content[start:end] for start, end in spans(content)]
