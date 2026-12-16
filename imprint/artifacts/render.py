"""The viewer pages Imprint shows Versions that are not pages through
(ADR 0407): Markdown rendered with GitHub's tables and strikethrough, Mermaid
diagrams, highlighted code, and SVG drawings and images, each a small HTML
page served from the Artifact origin under the same policy as a page.

Markdown and code are rendered here, so they read without a network; only a
diagram needs Mermaid, loaded from jsDelivr at a pinned version and checked
against its hash. Without it the diagram's source is shown.

A Demo (ADR 0419) is shown through Imprint's player (``demo_player.js`` and
``demo_player.css``) on rrweb's replayer, a pinned copy shipped with Imprint
(``vendor/``), all inline in the page, so it plays offline and inside a
Public link's bundle alike. The player reads ``demo.json`` and the events
beside it, and the presented Version's files under ``presented/``.
"""

from __future__ import annotations

import hashlib
import html
import math
from pathlib import Path, PurePosixPath

from .deck import shows_itself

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


# rrweb's replayer, pinned (ADR 0419): @rrweb/replay 2.4.0's
# dist/replay.umd.min.cjs and dist/style.min.css, unchanged, from the npm
# tarball whose integrity is
# sha512-Czh3EA5gVVi597MXc1dqdOrMw0bSUWy6UJ5xB1vQQ7TVDETWZp0fkI/2apK1F37dk4lzDaMRWmjrXLLjZy0s7Q==.
# Its licence is in THIRD_PARTY_LICENSES.md. Imprint serves it from its own
# files, never from a CDN.
RRWEB_VERSION = '2.4.0'
_VENDOR = Path(__file__).with_name('vendor')
RRWEB_REPLAY = _VENDOR / f'rrweb-replay-{RRWEB_VERSION}.umd.min.cjs'
RRWEB_REPLAY_SHA256 = 'a00646547cfc8bc7d1c45b274532921587c6938b27471583c79055adb466788f'
RRWEB_REPLAY_CSS = _VENDOR / f'rrweb-replay-{RRWEB_VERSION}.style.min.css'
RRWEB_REPLAY_CSS_SHA256 = '334d222824ebab92111f7db3231829847443a86ae26326cf4f68d5c5fdee40f9'
DEMO_PLAYER = Path(__file__).with_name('demo_player.js')
DEMO_PLAYER_CSS = Path(__file__).with_name('demo_player.css')
_demo: dict = {'page': None}


def _pinned(path: Path, sha256: str) -> str:
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != sha256:
        raise RuntimeError(f'{path.name} is not the pinned rrweb {RRWEB_VERSION} replayer')
    return data.decode('ascii')


def _inline(text: str, closing: str) -> str:
    """Text to put inside an inline element that ``closing`` ends."""
    if closing in text.lower() or '<!--' in text:
        raise RuntimeError(f'Istaryo cannot inline a file holding {closing} or <!--')
    return text


def demo(title: str) -> str:
    """The Demo player's page (ADR 0419): the replayer and the player inline,
    the replayer inside a function that hides module loaders from its UMD
    wrapper and keeps it off the page's globals, so the player finds it as
    ``vendor.rrwebReplay``. The player loads ``demo.json`` beside the page."""
    if _demo['page'] is None:
        style = _inline(_pinned(RRWEB_REPLAY_CSS, RRWEB_REPLAY_CSS_SHA256) + '\n'
                        + DEMO_PLAYER_CSS.read_text(encoding='utf-8'), '</style')
        script = _inline('(function(){var vendor={};(function(define,module,exports){\n'
                         + _pinned(RRWEB_REPLAY, RRWEB_REPLAY_SHA256) + '\n}).call(vendor);\n'
                         + DEMO_PLAYER.read_text(encoding='utf-8') + '\n})();', '</script')
        _demo['page'] = (f'<style>{style}</style></head><body>'
                         '<script data-imprint-demo data-entry="demo.json" data-presented="presented/">'
                         f'{script}</script></body></html>\n')
    return ('<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>{html.escape(title)}</title>' + _demo['page'])


# The size a still of a board is drawn at (a thumbnail's, ADR 0409), the room around the page in it, and a note's width.
STILL = (1280, 800)
_EDGE = 32
_NOTE = 300
_BOARD = """<style>
html, body { margin: 0; height: 100%; overflow: hidden; background: #f5f5f5; }
main { position: absolute; transform-origin: 0 0; font: 24px/1.375 system-ui, sans-serif; }
iframe, p { position: absolute; margin: 0; box-sizing: border-box; }
iframe { border: 0; background: #fff; box-shadow: 0 0 0 2px #d4d4d4, 0 12px 40px -8px rgb(0 0 0 / .25); }
p { width: 300px; padding: 16px; border-radius: 8px; background: #fef3c7; color: #451a03; white-space: pre-wrap; overflow-wrap: anywhere; }
</style>"""


def canvas_index(design: dict, title: str) -> str:
    """A readable entry even on a relay whose viewer predates canvases."""
    from .files import clean_path

    links = ''.join(f'<li>{html.escape(s["page"])} · <a href="{clean_path(s["file"])}">'
                    f'{html.escape(s["title"])}</a> ({s["width"]} × {s["height"]})</li>'
                    for s in design['screens'])
    notes = ''.join(f'<p>{html.escape(n["page"])} · {html.escape(n["text"])}</p>' for n in design.get('notes', []))
    return _page(title, f'<h1>{html.escape(title)}</h1><ol>{links}</ol>{notes}')


def board(design: dict, title: str) -> str:
    """The first page of a canvas, whole, as one still picture: its screens
    in frames of their own and its notes, without the dashboard's controls.
    The dashboard draws the board itself; this page is for thumbnails."""
    page = design['screens'][0]['page']
    screens = [s for s in design['screens'] if s['page'] == page]
    notes = [n for n in design.get('notes', []) if n['page'] == page]
    boxes = [(s['x'], s['y'], s['width'], s['height']) for s in screens]
    for note in notes:  # as tall as its text, by the dashboard's estimate (canvas-board.ts)
        lines = sum(max(1, math.ceil(len(line) / 22)) for line in note['text'].split('\n'))
        boxes.append((note['x'], note['y'], _NOTE, 32 + 33 * lines))
    left, top = min(b[0] for b in boxes), min(b[1] for b in boxes)
    width, height = max(b[0] + b[2] for b in boxes) - left, max(b[1] + b[3] for b in boxes) - top
    scale = min(1, (STILL[0] - 2 * _EDGE) / width, (STILL[1] - 2 * _EDGE) / height)
    x, y = (STILL[0] - width * scale) / 2, (STILL[1] - height * scale) / 2
    drawn = [f'<iframe sandbox="allow-scripts" src="{html.escape(s["file"], quote=True)}" title="{html.escape(s["title"], quote=True)}" '
             f'width="{s["width"]}" height="{s["height"]}" style="left:{s["x"] - left}px;top:{s["y"] - top}px"></iframe>' for s in screens]
    drawn += [f'<p style="left:{n["x"] - left}px;top:{n["y"] - top}px">{html.escape(n["text"])}</p>' for n in notes]
    return ('<!DOCTYPE html>\n<html><head><meta charset="utf-8">'
            f'<title>{html.escape(title)}</title>{_BOARD}</head><body>'
            f'<main style="left:{x:.2f}px;top:{y:.2f}px;transform:scale({scale:.6f})">{"".join(drawn)}</main></body></html>\n')


def view(kind: str, entry: str, data: bytes, title: str) -> str | None:
    """The viewer page of a Version's entry, or None for a page or deck,
    which shows itself."""
    if shows_itself(kind):
        return None
    if kind == 'demo':
        return demo(title)
    if kind in ('svg', 'image'):
        return figure(entry, title)
    text = data.decode('utf-8', errors='replace')
    if kind == 'document':
        return markdown(text, title)
    if kind == 'diagram':
        return diagram(text, title)
    return code(text, PurePosixPath(entry).name, title)
