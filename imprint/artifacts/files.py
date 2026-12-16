"""What a Version may hold, and how its files come in (ADR 0410).

A file's path inside an Artifact is relative, with ``/`` between plain
segments. Text arrives inline; any other file arrives as a path on this
device that the MCP server reads (``local_files``), inside the roots the
caller allows (the session's project folder and the temp folder) and never
in a hidden folder or a file whose name marks it as holding secrets. A text
file that holds what Imprint's redaction rules take for a credential refuses
the publish.
"""

from __future__ import annotations

import base64
import hashlib
import json
import mimetypes
import os
import re
import subprocess
import sys
from pathlib import Path, PurePosixPath

from . import canvas, deck as Deck, local_files


MAX_FILE = 25 * 1024 * 1024
MAX_VERSION = 50 * 1024 * 1024
MAX_FILES = 200
MAX_PATH = 240

# The Kinds a Version can be today, and the ones reserved for later (ADR 0406,
# amended by ADR 0457 for decks and ADR 0469 for canvases).
KINDS = ('page', 'document', 'diagram', 'svg', 'image', 'code', 'deck', canvas.KIND)
RESERVED_KINDS = ()
# A Demo, a saved Presentation (ADR 0419): Imprint makes its Versions when the
# person saves one, so agents never publish it. Every Kind an Artifact shows as.
DEMO = 'demo'
SHOWN_KINDS = (*KINDS, DEMO)
# Where a page may load scripts, styles, fonts and images from besides its
# own files (ADR 0407); the imprint-artifacts skill names each one.
CDNS = ('https://cdnjs.cloudflare.com', 'https://cdn.jsdelivr.net', 'https://unpkg.com',
        'https://fonts.googleapis.com', 'https://fonts.gstatic.com')

_KIND_BY_SUFFIX = {
    '.html': 'page', '.htm': 'page',
    '.md': 'document', '.markdown': 'document',
    '.mmd': 'diagram', '.mermaid': 'diagram',
    '.svg': 'svg',
    '.png': 'image', '.jpg': 'image', '.jpeg': 'image', '.gif': 'image', '.webp': 'image', '.avif': 'image',
}
_IMAGE_SUFFIXES = {suffix for suffix, kind in _KIND_BY_SUFFIX.items() if kind == 'image'}

_TYPES = {
    '.md': 'text/markdown', '.markdown': 'text/markdown', '.mmd': 'text/plain', '.mermaid': 'text/plain',
    '.js': 'text/javascript', '.mjs': 'text/javascript', '.css': 'text/css', '.json': 'application/json',
    '.svg': 'image/svg+xml', '.webp': 'image/webp', '.avif': 'image/avif', '.wasm': 'application/wasm',
    '.ts': 'text/plain', '.tsx': 'text/plain', '.jsx': 'text/plain', '.py': 'text/plain', '.go': 'text/plain',
    '.rs': 'text/plain', '.sh': 'text/plain', '.yaml': 'text/plain', '.yml': 'text/plain', '.toml': 'text/plain',
    '.woff2': 'font/woff2', '.woff': 'font/woff', '.ttf': 'font/ttf', '.otf': 'font/otf',
}

_SEGMENT = re.compile(r'^[A-Za-z0-9_][A-Za-z0-9._-]{0,99}$')


def clean_path(value: str) -> str:
    """A file's path inside an Artifact, or ValueError saying what is wrong."""
    text = str(value or '').strip()
    if not text or len(text) > MAX_PATH or '\\' in text or text.startswith('/'):
        raise ValueError(f'{value!r} is not a file path inside an Artifact: use relative paths such as '
                         f'"index.html" or "img/logo.png", at most {MAX_PATH} characters')
    parts = text.split('/')
    if any(not _SEGMENT.match(part) for part in parts):
        raise ValueError(f'{text!r}: each part of a path starts with a letter, digit or _ and holds only '
                         'letters, digits, ".", "_" and "-"')
    return text


def kind_of(entry: str) -> str:
    """The Kind an entry file makes a Version by its name: a page, document,
    diagram, svg or image, else code."""
    return _KIND_BY_SUFFIX.get(PurePosixPath(entry).suffix.lower(), 'code')


# A media type as a response header may carry it: type/subtype in RFC 6838's
# characters, nothing after.
MEDIA_TYPE = re.compile(r'[a-z0-9][a-z0-9!#$&^_.+-]{0,126}/[a-z0-9][a-z0-9!#$&^_.+-]{0,126}')


def media_type(path: str) -> str:
    suffix = PurePosixPath(path).suffix.lower()
    if suffix in _TYPES:
        return _TYPES[suffix]
    guessed, _ = mimetypes.guess_type(path)
    return guessed or 'application/octet-stream'


def as_text(data: bytes) -> str | None:
    """The file's text when it is UTF-8 text, else None."""
    if b'\0' in data[:8192]:
        return None
    try:
        return data.decode('utf-8')
    except UnicodeDecodeError:
        return None


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def check_kind(kind: str, entry: str, data: bytes) -> str:
    """The Version's Kind: the one given, else the entry's; ValueError when
    the entry cannot be shown as that Kind."""
    given = (kind or '').strip().lower()
    if given in RESERVED_KINDS:
        raise ValueError(f'{given} is not available yet: it comes with design mockups')
    if given == DEMO:
        raise ValueError('A Demo is saved from a Presentation on the dashboard; it cannot be published')
    if given and given not in KINDS:
        raise ValueError(f'Kind must be one of {", ".join(KINDS)}')
    found = given or kind_of(entry)
    suffix = PurePosixPath(entry).suffix.lower()
    if found == 'image':
        if suffix not in _IMAGE_SUFFIXES:
            raise ValueError(f'{entry} is not an image Istaryo can show (png, jpg, gif, webp, avif)')
    elif as_text(data) is None:
        raise ValueError(f'{entry} is not UTF-8 text, so it cannot be the entry of a {found}')
    if found == canvas.KIND and entry != canvas.ENTRY:
        raise ValueError(f'A canvas needs {canvas.ENTRY} as its entry.')
    if found == Deck.KIND:
        if suffix not in ('.html', '.htm'):
            raise ValueError(f'{entry} is not HTML, so it cannot be the entry of a deck')
        Deck.check_entry(data)
    return found


def read_local(local: str, roots: list[str]) -> bytes:
    """The bytes of one file on this device that a publish names; see
    ``read_locals``."""
    return read_locals([local], roots)[0]


def read_locals(named: list[str], roots: list[str]) -> list[bytes]:
    """The bytes of the files on this device that a publish names, in order,
    or ValueError: each must be a regular file inside one of ``roots``,
    reached through no hidden folder, and not named like a secret. What comes
    back was read from the file that was checked, whatever the session does
    to its folders meanwhile (ADR 0456)."""
    from ..wsl_paths import native_path
    if not roots:
        raise ValueError('This session has no project folder, so files can only be sent inline')
    places: dict[str | None, list[tuple[int, str, str]]] = {}
    for index, local in enumerate(named):
        raw = str(local or '').strip()
        if not raw:
            raise ValueError('A file path is empty')
        try:
            path = native_path(raw)
        except ValueError as error:
            raise ValueError(f'{raw}: no such file ({error})') from None
        distribution, path = _located(path)
        places.setdefault(distribution, []).append((index, raw, path))
    rooted: dict[str | None, list[str]] = {}
    for root in roots:
        try:
            distribution, path = _located(native_path(root))
        except ValueError:
            continue
        rooted.setdefault(distribution, []).append(path)
    found: dict[int, bytes] = {}
    for distribution, files in places.items():
        wanted = [(raw, path) for _, raw, path in files]
        allowed = rooted.get(distribution, [])
        if distribution is None:
            data = local_files.read(wanted, allowed, MAX_FILE, MAX_VERSION)
        else:
            data = _read_inside(distribution, wanted, allowed)
        found.update(zip((index for index, _, _ in files), data))
    return [found[index] for index in range(len(named))]


def _located(path: str) -> tuple[str | None, str]:
    """(None, the path), or for a path in a WSL distribution on a Windows
    runtime (the distribution's name in lower case, its Linux path). A path
    here that leads into a distribution counts as one there, and a relative
    one starts in the folder this process runs in."""
    if sys.platform != 'win32':
        return None, path
    found = _on_share(os.path.join(os.getcwd(), path))
    if found is None:
        try:
            found = _on_share(str(Path(path).expanduser().resolve(strict=True)))
        except (OSError, RuntimeError, ValueError):
            pass
    return (found[0].lower(), found[1]) if found else (None, path)


def _on_share(path: str) -> tuple[str, str] | None:
    """``windows_to_linux``, for a path with the prefix of a full one too."""
    from ..wsl_paths import windows_to_linux
    full = '\\\\?\\UNC\\'
    return windows_to_linux('\\\\' + path[len(full):] if path.upper().startswith(full) else path)


# Runs local_files inside a distribution: its text comes in the request, so
# the version that runs is this runtime's and nothing is quoted on the way.
_INSIDE = ("import json, sys; request = json.load(sys.stdin.buffer); names = {'__name__': 'local_files'}; "
           "exec(request['code'], names); json.dump(names['answer'](request), sys.stdout)")


def _read_inside(distribution: str, files: list[tuple[str, str]], roots: list[str]) -> list[bytes]:
    """``local_files.read`` inside a WSL distribution, as its default user,
    as the share would read them. Through the share neither the check nor the
    opened file says which file the distribution opened (ADR 0456)."""
    request = json.dumps({'code': Path(local_files.__file__).read_text(encoding='utf-8'), 'files': files,
                          'roots': roots, 'file_limit': MAX_FILE, 'total_limit': MAX_VERSION})
    options = {'creationflags': subprocess.CREATE_NO_WINDOW} if sys.platform == 'win32' else {}
    try:
        done = subprocess.run(['wsl.exe', '-d', distribution, '--exec', 'python3', '-I', '-c', _INSIDE],
                              input=request.encode('ascii'), capture_output=True, timeout=120, check=False,
                              env={**os.environ, 'WSL_UTF8': '1'}, **options)
        reply = json.loads(done.stdout) if done.returncode == 0 else {}
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        raise ValueError(f'{files[0][0]} could not be read inside {distribution}: {error}') from None
    if 'refused' in reply:
        raise ValueError(reply['refused'])
    if len(reply.get('files', ())) != len(files):
        # wsl.exe says what went wrong on either stream.
        said = ' '.join((done.stderr.strip() or done.stdout).decode('utf-8', 'replace').split())[-300:]
        needs = ', which needs python3 for this' if 'python3' in said else ''
        raise ValueError(f'{files[0][0]} could not be read inside {distribution}{needs}: '
                         f'{said or "it gave no answer"}')
    return [base64.b64decode(data) for data in reply['files']]


# confstr's _CS_DARWIN_USER_TEMP_DIR in <unistd.h>: the per-user temp folder.
DARWIN_USER_TEMP_DIR = 65537


def session_roots(project_dir: str | None) -> list[str]:
    """Where a publish may read files from: the session's project folder
    (its repository or the folder of its .imprint/workspace.json, never just
    the folder the client started in) and the temp folders: this system's,
    /tmp, which agents use whatever TMPDIR says, and a WSL client's /tmp.
    On macOS also the person's own temp folder, which TMPDIR names: a client
    that starts the server with a minimal environment leaves TMPDIR out.
    Called once, as the session starts, and resolved then: a root a session
    later replaces with a link is none (ADR 0456)."""
    import tempfile
    roots = [tempfile.gettempdir()]
    if sys.platform == 'darwin':
        try:
            own = os.confstr(DARWIN_USER_TEMP_DIR)
        except (OSError, ValueError):
            own = None
        if own:
            roots.append(own)
    if os.name == 'posix':
        roots.append('/tmp')
    roots = [os.path.realpath(root) for root in ([project_dir] if project_dir else []) + roots]
    if os.environ.get('IMPRINT_WSL_DISTRO'):
        roots.append('/tmp')  # in the client's distribution, where this system resolves nothing
    return list(dict.fromkeys(roots))


def refuse_credentials(texts: dict[str, str]) -> None:
    """ValueError naming the first text file that holds what looks like a
    credential (ADR 0410); a Version never carries a redacted file."""
    if not texts:
        return
    from .. import redaction
    paths = list(texts)
    for path, redacted in zip(paths, redaction.redact_all([texts[p] for p in paths])):
        if redacted != texts[path]:
            found = ', '.join(sorted(redaction.kinds(redacted) - redaction.kinds(texts[path])))
            raise ValueError(f'{path} holds what looks like a credential ({found or "secret"}). '
                             'Nothing was published: remove it, or load it at run time from somewhere the '
                             'person controls.')


def check_limits(files: dict[str, int]) -> None:
    """ValueError when a Version's files (path → size) break a limit."""
    if not files:
        raise ValueError('A Version needs at least one file')
    if len(files) > MAX_FILES:
        raise ValueError(f'{len(files)} files; a Version may hold at most {MAX_FILES}')
    for path, size in files.items():
        if size > MAX_FILE:
            raise ValueError(f'{path} is {size:,} bytes; a file may hold at most {MAX_FILE:,}')
    total = sum(files.values())
    if total > MAX_VERSION:
        raise ValueError(f'The Version holds {total:,} bytes; at most {MAX_VERSION:,}')
