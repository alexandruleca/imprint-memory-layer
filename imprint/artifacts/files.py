"""What a Version may hold, and how its files come in (ADR 0410).

A file's path inside an Artifact is relative, with ``/`` between plain
segments. Text arrives inline; any other file arrives as a path on this
device that the MCP server reads, inside the roots the caller allows (the
session's project folder and the temp folder) and never in a hidden folder
or a file whose name marks it as holding secrets. A text file that holds
what Imprint's redaction rules take for a credential refuses the publish.
"""

from __future__ import annotations

import fnmatch
import hashlib
import mimetypes
import os
import re
import sys
from pathlib import Path, PurePosixPath

from . import deck as Deck


MAX_FILE = 25 * 1024 * 1024
MAX_VERSION = 50 * 1024 * 1024
MAX_FILES = 200
MAX_PATH = 240

# The Kinds a Version can be today, and the ones reserved for later (ADR 0406,
# amended by ADR 0457 for deck).
KINDS = ('page', 'document', 'diagram', 'svg', 'image', 'code', 'deck')
RESERVED_KINDS = ('canvas',)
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

# Files a path may never name, by their name: keys, certificates, password
# stores and environment files.
_SECRET_NAMES = ('.env', '.env.*', '*.env', '*.pem', '*.key', '*.p12', '*.pfx', '*.jks', '*.keystore',
                 '*.kdbx', 'id_rsa*', 'id_dsa*', 'id_ecdsa*', 'id_ed25519*', 'credentials', 'credentials.*',
                 '*.ovpn', '.netrc', '.npmrc', '.pypirc', '.git-credentials')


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
    if found == Deck.KIND:
        if suffix not in ('.html', '.htm'):
            raise ValueError(f'{entry} is not HTML, so it cannot be the entry of a deck')
        Deck.check_entry(data)
    return found


def _secret_named(name: str) -> bool:
    lowered = name.lower()
    return any(fnmatch.fnmatchcase(lowered, pattern) for pattern in _SECRET_NAMES)


def read_local(local: str, roots: list[str]) -> bytes:
    """The bytes of a file on this device that a publish names, or
    ValueError: it must be a regular file inside one of ``roots``, reached
    through no hidden folder, and not named like a secret."""
    from ..wsl_paths import native_path
    if not roots:
        raise ValueError('This session has no project folder, so files can only be sent inline')
    raw = str(local or '').strip()
    if not raw:
        raise ValueError('A file path is empty')
    try:
        target = Path(native_path(raw)).expanduser().resolve(strict=True)
    except (OSError, ValueError) as error:
        raise ValueError(f'{raw}: no such file ({error})') from None
    for root in roots:
        try:
            base = Path(native_path(root)).expanduser().resolve(strict=True)
            if _too_wide(base):
                continue
            relative = target.relative_to(base)
        except (OSError, ValueError):
            continue
        if any(part.startswith('.') for part in relative.parts):
            raise ValueError(f'{raw} is inside a hidden folder or is a hidden file; publish it from elsewhere')
        if _secret_named(target.name):
            raise ValueError(f'{raw} is named like a file that holds secrets; it cannot be published')
        if not target.is_file():
            raise ValueError(f'{raw} is not a file')
        size = target.stat().st_size
        if size > MAX_FILE:
            raise ValueError(f'{raw} is {size:,} bytes; a file may hold at most {MAX_FILE:,}')
        return target.read_bytes()
    raise ValueError(f'{raw} is outside this session\'s project folder and the temp folder')


def _too_wide(root: Path) -> bool:
    """A filesystem or drive root, a home folder or one holding the home
    folder: a session started there (a desktop app starts servers in /)
    would open every file of the person's to a publish. The usual home
    layouts count too, so a WSL distribution's home reached as a
    \\\\wsl.localhost path is one."""
    parts = [part.lower() for part in root.relative_to(root.anchor).parts]
    if not parts or parts == ['root'] or (parts[0] in ('home', 'users') and len(parts) <= 2):
        return True
    try:
        return Path.home().resolve().is_relative_to(root)
    except (OSError, RuntimeError):
        return False


# confstr's _CS_DARWIN_USER_TEMP_DIR in <unistd.h>: the per-user temp folder.
DARWIN_USER_TEMP_DIR = 65537


def session_roots(project_dir: str | None) -> list[str]:
    """Where a publish may read files from: the session's project folder
    (its repository or the folder of its .imprint/workspace.json, never just
    the folder the client started in) and the temp folders: this system's,
    /tmp, which agents use whatever TMPDIR says, and a WSL client's /tmp.
    On macOS also the person's own temp folder, which TMPDIR names: a client
    that starts the server with a minimal environment leaves TMPDIR out."""
    import tempfile
    roots = [project_dir] if project_dir else []
    roots.append(tempfile.gettempdir())
    if sys.platform == 'darwin':
        try:
            own = os.confstr(DARWIN_USER_TEMP_DIR)
        except (OSError, ValueError):
            own = None
        if own:
            roots.append(own)
    if os.name == 'posix' or os.environ.get('IMPRINT_WSL_DISTRO'):
        roots.append('/tmp')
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
