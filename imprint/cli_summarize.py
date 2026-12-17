"""Local-LLM session summarizer.

Reads a client transcript, extracts decisions/patterns/bugs via
a single LLM call, and stores them as memories plus one `type:summary`
record. Runs on Stop hook only when ``summarizer.enabled`` is true.

Defaults to the shared local GGUF helper so the feature is zero-API-cost.
Remote providers (anthropic/openai/gemini) are opt-in and will warn when
invoked.

Usage:
    python -m imprint.cli_summarize <transcript_path> [--project <name>]
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from imprint import config_schema
from imprint import transcripts
from imprint import vectorstore as vs

_SUMMARIZER_PROMPT = (
    "Summarize this session transcript. Extract structured entries.\n\n"
    "Return ONLY a JSON object with these keys (each a short list, can be empty):\n"
    '  "decisions": [{ "content": str, "why": str }, ...]   // explicit choices the user/assistant made\n'
    '  "bugs":      [{ "content": str, "why": str }, ...]   // root causes of problems encountered\n'
    '  "patterns":  [{ "content": str, "why": str }, ...]   // reusable techniques surfaced\n'
    '  "facts":     [{ "subject": str, "predicate": str, "object": str }, ...]  // durable facts (subj predicate obj)\n'
    '  "summary":   str                                      // 2-4 sentence recap of the session\n'
    "\n"
    "Rules:\n"
    "- Only include items that will be useful in a FUTURE unrelated session.\n"
    "- Skip per-session trivia, tool outputs, and step-by-step narration.\n"
    "- No markdown, no code fences, no surrounding text — JSON object only.\n\n"
    "Transcript:\n"
)


def _estimate_tokens(text: str) -> int:
    return len(text) // 4


def _extract_transcript_text(path: Path, max_tokens: int) -> str:
    """Keep the newest messages, including turns that have no reply yet."""
    entries: list[str] = []
    if not path.exists():
        return ""
    for record in transcripts.records(path):
        message = transcripts.message(record, legacy=True)
        if message:
            role, text = message
            if text := text.strip():
                entries.append(f"{role.upper()}:\n{text}")

    # Drop oldest entries until under budget
    joined = "\n\n".join(entries)
    if _estimate_tokens(joined) <= max_tokens:
        return joined
    kept: list[str] = []
    tok = 0
    for e in reversed(entries):
        etok = _estimate_tokens(e)
        if tok + etok > max_tokens:
            break
        kept.append(e)
        tok += etok
    kept.reverse()
    return "\n\n".join(kept)


def _local_ready() -> bool:
    """Whether the model on this computer can write a recap without a download."""
    from .tagger import _resolve_tagger_model_path
    path, error = _resolve_tagger_model_path()
    return not error and path is not None and path.exists()


def _call_summarizer_llm(full_input: str) -> str:
    """Call the configured summarizer provider. Returns raw text (expected JSON).

    The one place the summarizer hands text to a model: every provider
    receives the transcript with its secrets redacted (ADR 0060)."""
    from .redaction import redact
    full_input = redact(full_input)
    provider = config_schema.resolve("summarizer.provider")[0] or "local"
    model = config_schema.resolve("summarizer.model")[0] or "qwen3.5:4b"
    base_url = config_schema.resolve("summarizer.base_url")[0]

    if provider == "connection":
        from . import connections
        if problem := connections.missing("recaps"):
            raise RuntimeError(problem)
        found = connections.chosen("recaps")
        stand_in = config_schema.resolve("summarizer.fallback")[0] and _local_ready()
        client = connections.client(found)
        if stand_in:
            # Long enough for a server that must load its model first, and not twice.
            client = client.with_options(timeout=connections.patience(connections.WAKE_TIMEOUT), max_retries=0)
        try:
            # Streamed, so that the limit is on silence and not on a slow server's whole recap. A thinking
            # model spends part of its reply on reasoning, so it gets the connection's own allowance.
            with connections.complete(client, model=found.model, max_tokens=max(1500, found.max_tokens), stream=True,
                                      messages=[{"role": "user", "content": full_input}]) as stream:
                return "".join(chunk.choices[0].delta.content or "" for chunk in stream if chunk.choices)
        except Exception as error:
            if not (stand_in and connections.unavailable(error)):
                raise RuntimeError(connections.explain(found, error)) from error
            print(f"istaryo summarizer: {connections.explain(found, error)}, so the model on this computer writes this recap.",
                  file=sys.stderr)
            provider = "local"

    if provider == "local":
        from .tagger import _load_tagger_model
        from .local_llm import complete, INFERENCE_LOCK
        llm, error = _load_tagger_model()
        if error or llm is None:
            raise RuntimeError(error or "Local summarizer unavailable")
        entry = {"type": "object", "properties": {"content": {"type": "string"}, "why": {"type": "string"}},
                 "required": ["content", "why"], "additionalProperties": False}
        fact = {"type": "object", "properties": {key: {"type": "string"} for key in ("subject", "predicate", "object")},
                "required": ["subject", "predicate", "object"], "additionalProperties": False}
        schema = {"type": "object", "properties": {
            **{key: {"type": "array", "items": entry, "maxItems": 8} for key in ("decisions", "bugs", "patterns")},
            "facts": {"type": "array", "items": fact, "maxItems": 8}, "summary": {"type": "string"}},
            "required": ["decisions", "bugs", "patterns", "facts", "summary"], "additionalProperties": False}
        with INFERENCE_LOCK:
            # Preserve instructions and the newest transcript tokens. The estimate
            # used during extraction can underestimate code/multilingual input.
            if full_input.startswith(_SUMMARIZER_PROMPT):
                body = full_input[len(_SUMMARIZER_PROMPT):]
                tokens = llm.tokenize(body.encode(), add_bos=False)
                overhead = len(llm.tokenize(_SUMMARIZER_PROMPT.encode(), add_bos=False)) + 512
                budget = llm.n_ctx() - 1500 - overhead
                if budget < 1:
                    raise ValueError("Local summarizer context is too small")
                if len(tokens) > budget:
                    body = llm.detokenize(tokens[-budget:]).decode("utf-8", errors="replace")
                full_input = _SUMMARIZER_PROMPT + body
            return complete(llm, full_input, max_tokens=1500, schema=schema)

    is_remote = provider in ("anthropic", "openai", "gemini")
    if is_remote:
        print(
            f"istaryo summarizer: using REMOTE provider '{provider}' — this spends API tokens.",
            file=sys.stderr,
        )

    if provider == "anthropic":
        key = os.environ.get("ANTHROPIC_API_KEY")
        if not key:
            raise RuntimeError("ANTHROPIC_API_KEY is not set")
        import anthropic
        client = anthropic.Anthropic(api_key=key)
        resp = client.messages.create(
            model=model,
            max_tokens=1500,
            messages=[{"role": "user", "content": full_input}],
        )
        return resp.content[0].text if resp.content else ""

    # OpenAI-compatible path (ollama, vllm, openai, gemini)
    key_env_map = {"openai": "OPENAI_API_KEY", "gemini": "GOOGLE_API_KEY"}
    api_key = os.environ.get(key_env_map.get(provider, ""), "no-key-needed")

    default_urls = {
        "ollama": "http://localhost:11434/v1",
        "vllm":   "http://localhost:8000/v1",
        "openai": None,
        "gemini": "https://generativelanguage.googleapis.com/v1beta/openai",
    }
    url = base_url or default_urls.get(provider)

    import openai
    kwargs: dict = {"api_key": api_key}
    if url:
        kwargs["base_url"] = url
    client = openai.OpenAI(**kwargs)
    resp = client.chat.completions.create(
        model=model,
        max_tokens=1500,
        messages=[{"role": "user", "content": full_input}],
    )
    return resp.choices[0].message.content if resp.choices else ""


def _parse_json_lenient(text: str) -> dict:
    """Strip fences / leading text; return parsed dict or {}."""
    if not text:
        return {}
    s = text.strip()
    if s.startswith("```"):
        s = s.split("\n", 1)[-1]
        if s.endswith("```"):
            s = s[: s.rfind("```")]
    # Drop anything before first {
    i = s.find("{")
    j = s.rfind("}")
    if i == -1 or j == -1 or j <= i:
        return {}
    try:
        return json.loads(s[i : j + 1])
    except json.JSONDecodeError:
        return {}


def summarize_transcript(
    transcript_path: str | Path,
    project: str = "",
) -> dict:
    """Run the summarizer. Stores memories. Returns parse result + counts."""
    if not config_schema.resolve("summarizer.enabled")[0]:
        return {"status": "disabled"}

    path = Path(transcript_path)
    min_msgs = int(config_schema.resolve("summarizer.min_messages")[0] or 5)
    max_in_tok = int(config_schema.resolve("summarizer.max_input_tokens")[0] or 5000)

    body = _extract_transcript_text(path, max_in_tok)
    if not body or body.count("\nUSER:") + body.count("USER:\n") < min_msgs:
        return {"status": "skipped", "reason": "too-short"}

    raw = _call_summarizer_llm(_SUMMARIZER_PROMPT + body)
    parsed = _parse_json_lenient(raw)
    if not parsed:
        return {"status": "failed", "reason": "the model did not answer with the JSON it was asked for", "raw_preview": raw[:200]}

    session_id = path.stem or "session"
    source = f"session/{session_id}"

    counts = {"decisions": 0, "bugs": 0, "patterns": 0, "facts": 0}
    for key, mem_type in [
        ("decisions", "decision"),
        ("bugs", "bug"),
        ("patterns", "pattern"),
    ]:
        for item in parsed.get(key, []) or []:
            if not isinstance(item, dict):
                continue
            content = item.get("content", "").strip()
            if not content:
                continue
            why = item.get("why", "").strip()
            full = f"{content}\n\nWhy: {why}" if why else content
            vs.store(
                content=full,
                project=project,
                type=mem_type,
                source=source,
                tags={},
                origin="model-summary",
            )
            counts[key] += 1

    # Store the raw summary blurb so future `search` gets a dense hit
    summary = (parsed.get("summary") or "").strip()
    if summary:
        vs.store(
            content=summary,
            project=project,
            type="summary",
            source=source,
            tags={},
            origin="model-summary",
        )

    # Facts → kg
    from . import imprint_graph as kg
    for f in parsed.get("facts", []) or []:
        if not isinstance(f, dict):
            continue
        subj = f.get("subject", "").strip()
        pred = f.get("predicate", "").strip()
        obj = f.get("object", "").strip()
        if subj and pred and obj:
            kg.add(subject=subj, predicate=pred, object=obj, source=source)
            counts["facts"] += 1

    return {"status": "ok", "counts": counts}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("transcript", help="Path to transcript .jsonl")
    ap.add_argument("--project", default="", help="Project label for stored memories")
    args = ap.parse_args()

    result = summarize_transcript(args.transcript, project=args.project)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
