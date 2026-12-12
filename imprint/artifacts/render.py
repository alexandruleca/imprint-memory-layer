"""The viewer pages Imprint shows Versions that are not pages through
(ADR 0407): Markdown rendered with GitHub's tables and strikethrough, Mermaid
diagrams, highlighted code, and SVG drawings and images, each a small HTML
page served from the Artifact origin under the same policy as a page.

Markdown and code are rendered here, so they read without a network; only a
diagram needs Mermaid, loaded from jsDelivr at a pinned version and checked
against its hash. Without it the diagram's source is shown.
"""

from __future__ import annotations

import html
from pathlib import PurePosixPath

MERMAID_VERSION = '12.4.1'
MERMAID_URL = f'https://cdn.jsdelivr.net/npm/mermaid@{MERMAID_VERSION}/dist/mermaid.min.js'
MERMAID_INTEGRITY = 'sha384-z0cuOi4jvuyyFKlaE/uufTDT1IuX+FasUgwIYWcQpTQbzihEruzZs4waB7YMxREO'

_STYLE = """
:root { color-scheme: light dark; --fg: #1f2328; --bg: #ffffff; --muted: #59636e; --line: #d1d9e0;
        --code: #f6f8fa; }
@media (prefers-color-scheme: dark) {
  :root { --fg: #e6edf3; --bg: #0d1117; --muted: #9198a1; --line: #3d444d; --code: #151b23; }
}
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--fg);
       font: 16px/1.6 -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif; }
main { max-width: 860px; margin: 0 auto; padding: 32px 24px 64px; overflow-wrap: anywhere; }
main.wide { max-width: none; padding: 0; }
a { color: #0969da; }
@media (prefers-color-scheme: dark) { a { color: #4493f8; } }
h1, h2 { border-bottom: 1px solid var(--line); padding-bottom: .3em; }
code, pre { font: 13.5px/1.5 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }
:not(pre) > code { background: var(--code); padding: .15em .35em; border-radius: 6px; }
pre { background: var(--code); padding: 14px 16px; border-radius: 8px; overflow: auto; }
table { border-collapse: collapse; display: block; overflow: auto; max-width: 100%; }
th, td { border: 1px solid var(--line); padding: 6px 13px; }
blockquote { margin: 0; padding: 0 1em; color: var(--muted); border-left: .25em solid var(--line); }
img { max-width: 100%; }
.figure { display: flex; align-items: center; justify-content: center; min-height: 100vh; padding: 16px; }
.figure img { max-height: calc(100vh - 32px); object-fit: contain; }
pre.mermaid { background: transparent; text-align: center; }
.source { margin: 0; border-radius: 0; min-height: 100vh; }
.source .hl { background: transparent; }
.source td.linenos { color: var(--muted); padding-right: 12px; user-select: none; border: 0; }
.source td.code, .source table, .source td { border: 0; padding: 0; }
"""

_MERMAID_START = """
<script src="{url}" integrity="{integrity}" crossorigin="anonymous"></script>
<script>
if (window.mermaid) {{
  mermaid.initialize({{ startOnLoad: true, securityLevel: 'strict',
    theme: matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'default' }});
}}
</script>
"""


def _pygments_style() -> str:
    from pygments.formatters import HtmlFormatter
    light = HtmlFormatter(style='default').get_style_defs('.hl')
    dark = HtmlFormatter(style='github-dark').get_style_defs('.hl')
    return f'{light}\n@media (prefers-color-scheme: dark) {{\n{dark}\n}}\n'


def _page(title: str, body: str, *, wide: bool = False, mermaid: bool = False, code: bool = False) -> str:
    style = _STYLE + (_pygments_style() if code else '')
    script = _MERMAID_START.format(url=MERMAID_URL, integrity=MERMAID_INTEGRITY) if mermaid else ''
    return ('<!DOCTYPE html>\n<html><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>{html.escape(title)}</title><style>{style}</style></head>'
            f'<body><main{" class=wide" if wide else ""}>{body}</main>{script}</body></html>\n')


def _highlight(source: str, *, name: str = '', language: str = '', numbered: bool = False) -> str:
    """Highlighted source by its language or its file's name; plain text
    when neither is known."""
    from pygments import highlight
    from pygments.formatters import HtmlFormatter
    from pygments.lexers import TextLexer, get_lexer_by_name, get_lexer_for_filename
    from pygments.util import ClassNotFound
    try:
        lexer = get_lexer_by_name(language) if language else get_lexer_for_filename(name, source)
    except ClassNotFound:
        lexer = TextLexer()
    return highlight(source, lexer, HtmlFormatter(cssclass='hl', linenos='table' if numbered else False))


def markdown(source: str, title: str) -> str:
    """A Markdown document: GitHub's tables and strikethrough, highlighted
    fences, and ``mermaid`` fences drawn as diagrams. Raw HTML is shown as
    text."""
    from markdown_it import MarkdownIt
    diagrams = []

    def fence(code: str, language: str, _attrs) -> str:
        language = (language or '').strip().split()[0] if language else ''
        if language == 'mermaid':
            diagrams.append(True)
            return f'<pre class="mermaid">{html.escape(code)}</pre>'
        return _highlight(code, language=language) if language else ''

    renderer = MarkdownIt('commonmark', {'html': False, 'linkify': False, 'typographer': False,
                                         'highlight': fence}).enable(['table', 'strikethrough'])
    body = renderer.render(source)
    return _page(title, body, mermaid=bool(diagrams), code=True)


def diagram(source: str, title: str) -> str:
    """A Mermaid diagram; its source while Mermaid cannot load."""
    return _page(title, f'<pre class="mermaid">{html.escape(source)}</pre>', mermaid=True)


def code(source: str, name: str, title: str) -> str:
    """A source file, highlighted by its name, with line numbers."""
    body = _highlight(source, name=name, numbered=True)
    return _page(title, f'<div class="source">{body}</div>', wide=True, code=True)


def figure(entry: str, title: str) -> str:
    """An image or SVG drawing, fitted to the frame. As an image an SVG runs
    no script."""
    name = html.escape(PurePosixPath(entry).name, quote=True)
    return _page(title, f'<div class="figure"><img src="{name}" alt="{html.escape(title, quote=True)}"></div>',
                 wide=True)


def view(kind: str, entry: str, data: bytes, title: str) -> str | None:
    """The viewer page of a Version's entry, or None for a page, which shows
    itself."""
    if kind == 'page':
        return None
    if kind in ('svg', 'image'):
        return figure(entry, title)
    text = data.decode('utf-8', errors='replace')
    if kind == 'document':
        return markdown(text, title)
    if kind == 'diagram':
        return diagram(text, title)
    return code(text, PurePosixPath(entry).name, title)
