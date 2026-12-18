"""Model connections: the model servers and company APIs the person added.

A connection is a name, an address, a model and two limits, kept in
``connections.json`` in the data directory. Its key never goes in that file:
it is in the system's keychain on Windows and macOS, and in an owner-only
file elsewhere or when the keychain refuses it. Nothing here returns a key to
a caller that shows it; ``public`` says only whether there is one.

Chat and Echo use the connection ``chat.connection`` names while
``chat.provider`` is ``connection``; session recaps do the same with
``summarizer.connection`` and ``summarizer.provider``.
"""
from __future__ import annotations

import ipaddress
import json
import logging
import os
import sys
import tempfile
import threading
import uuid
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from . import config, config_schema
from .text_files import read_text

log = logging.getLogger("imprint.connections")

PROVIDER = "connection"
SERVICE = "Istaryo model connection"
# The settings a job chooses its connection with: (provider, connection).
JOBS = {"chat": ("chat.provider", "chat.connection"), "recaps": ("summarizer.provider", "summarizer.connection")}

CONTEXT = 65536
# A thinking model's reasoning counts towards its reply, so this is well above
# what chat.max_tokens gives the local model.
MAX_TOKENS = 4096
NAME_CHARS = 60
KEY_CHARS = 1000  # Windows keeps at most 2,560 bytes, as UTF-16
CHECK_TIMEOUT = 10
CONNECT_TIMEOUT = 5
PROBE_TIMEOUT = 3
WAKE_TIMEOUT = 300  # a large model on a busy disk takes minutes to load


@dataclass(frozen=True)
class Kind:
    title: str
    url: str = ""  # a company's own address; a server's is the person's
    key_env: str = ""  # used when the connection has no key of its own


KINDS = {
    "server": Kind("Your own or another server"),
    "anthropic": Kind("Anthropic (Claude)", "https://api.anthropic.com/v1", "ANTHROPIC_API_KEY"),
    "openai": Kind("OpenAI", "https://api.openai.com/v1", "OPENAI_API_KEY"),
    "gemini": Kind("Google Gemini", "https://generativelanguage.googleapis.com/v1beta/openai", "GOOGLE_API_KEY"),
}


@dataclass(frozen=True)
class Connection:
    id: str
    name: str
    kind: str
    url: str
    model: str
    context: int = CONTEXT
    max_tokens: int = MAX_TOKENS
    key_in: str = ""  # "keychain", "file", or "" without a key

    @property
    def host(self) -> str:
        return urlsplit(self.url).hostname or self.url

    @property
    def place(self) -> str:
        """Where its messages go, in plain words."""
        return f"{self.name} ({self.host})" if self.kind == "server" else f"{self.name} ({KINDS[self.kind].title})"


# ── The list ─────────────────────────────────────────────────

_lock = threading.RLock()


def _path() -> Path:
    return config.get_data_dir() / "connections.json"


def _keys_path() -> Path:
    return config.get_data_dir() / "connection-keys.json"


def _read(path: Path) -> dict:
    try:
        found = json.loads(read_text(path))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:
        raise ValueError(f"cannot read {path}: {error}") from error
    if not isinstance(found, dict):
        raise ValueError(f"{path} must hold a JSON object")
    return found


def _write(path: Path, value: dict) -> None:
    """Replace the file whole; ``mkstemp`` makes it readable by its owner only."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as file:
            file.write((json.dumps(value, indent=2, ensure_ascii=False) + "\n").encode())
        os.replace(name, path)
    except BaseException:
        Path(name).unlink(missing_ok=True)
        raise


def _parse(row: Any) -> Connection | None:
    if not isinstance(row, dict):
        return None
    try:
        found = Connection(**{name: row[name] for name in Connection.__dataclass_fields__ if name in row})
    except TypeError:
        return None
    return found if found.kind in KINDS else None


def every() -> list[Connection]:
    """The connections, in the order they were added."""
    rows = _read(_path()).get("connections", [])
    return [found for row in rows if (found := _parse(row))] if isinstance(rows, list) else []


def get(id: str) -> Connection | None:
    return next((found for found in every() if found.id == id), None) if id else None


def chosen(job: str) -> Connection | None:
    """The connection a job uses, or None when it uses something else or the
    one it names cannot be used (``missing`` says why)."""
    provider, connection = JOBS[job]
    if config_schema.resolve(provider)[0] != PROVIDER:
        return None
    try:
        return get(str(config_schema.resolve(connection)[0]))
    except ValueError as error:
        log.warning("%s", error)
        return None


def missing(job: str) -> str | None:
    """Why a job set to use a connection cannot, or None."""
    if config_schema.resolve(JOBS[job][0])[0] != PROVIDER or chosen(job) is not None:
        return None
    try:
        every()
    except ValueError as error:
        return f"The model connections cannot be used: {error}"
    return "The model connection chosen here no longer exists. Choose another in Settings, under Model connections"


def used_by(id: str) -> list[str]:
    return [job for job in JOBS if (found := chosen(job)) is not None and found.id == id]


def _store(connections: list[Connection]) -> None:
    _write(_path(), {"connections": [asdict(found) for found in connections]})


# ── Keys ─────────────────────────────────────────────────────

def _keychain():
    """The system's keychain, or None to use the owner-only file. Linux
    always uses the file: its keyrings need an unlocked desktop session, and
    the server often runs without one."""
    if sys.platform not in ("win32", "darwin"):
        return None
    try:
        import keyring
        found = keyring.get_keyring()
        return found if found.priority > 0 else None
    except Exception:  # noqa: BLE001 — a keychain that cannot start is one we do without
        return None


def _key_name(found: Connection) -> str:
    """What a key is kept under: its connection and the server it was entered
    for. Whoever still holds the connection as it was before its address and
    key changed then finds no key, rather than the new server's."""
    scheme, host, port = origin(found.url)
    return f"{found.id} {scheme}://{host}:{port}"


def _save_key(found: Connection, key: str) -> str:
    """Store the key and say where it went. A key that was in the keychain
    is only ever replaced there, so that none is left behind in it."""
    chain, name = _keychain(), _key_name(found)
    if chain is not None:
        try:
            chain.set_password(SERVICE, name, key)
            _drop_from_file(name)
            return "keychain"
        except Exception as error:  # noqa: BLE001 — said in the log and in the dashboard, which shows where a key is
            if found.key_in == "keychain":
                raise ValueError("The system keychain did not take the new key. Unlock it and try again") from error
            log.warning("the system keychain did not take a connection's key (%s); it goes in %s",
                        type(error).__name__, _keys_path())
    _write(_keys_path(), {**_read(_keys_path()), name: key})
    return "file"


def _drop_from_file(name: str) -> None:
    keys = _read(_keys_path())
    if keys.pop(name, None) is not None:
        _write(_keys_path(), keys)


def _delete_key(found: Connection) -> None:
    """Delete the key, or raise ValueError where it is still there afterwards.
    A data directory copied from another computer names a key this keychain
    never had, which is as good as deleted."""
    if found.key_in == "keychain" and (chain := _keychain()) is not None:
        try:
            if chain.get_password(SERVICE, _key_name(found)) is not None:
                chain.delete_password(SERVICE, _key_name(found))
        except Exception as error:  # noqa: BLE001 — locked, or refused
            raise ValueError("The system keychain did not let the key be deleted. Unlock it and try again") from error
    _drop_from_file(_key_name(found))


class KeyUnavailable(ValueError):
    """A connection has a saved key that cannot be read."""


def key_of(found: Connection) -> str:
    """The connection's key: its own, else its company's environment
    variable, else "". For a request to that connection only, and never a key
    entered for another server since ``found`` was read."""
    gone = (f"The key of {found.name} for {found.host} is not there. If you just changed the connection, ask again. "
            "Otherwise enter it again in Settings, under Model connections")
    if found.key_in == "keychain":
        chain = _keychain()
        try:
            key = chain.get_password(SERVICE, _key_name(found)) if chain is not None else None
        except Exception as error:  # noqa: BLE001
            log.warning("the system keychain did not give a connection's key (%s)", type(error).__name__)
            raise KeyUnavailable(f"The key of {found.name} could not be read from the system keychain. Unlock it and ask again, "
                                 "or enter it again in Settings, under Model connections") from error
        if not key:
            raise KeyUnavailable(gone)
        return key
    if found.key_in == "file":
        key = _read(_keys_path()).get(_key_name(found))
        if not key:
            raise KeyUnavailable(gone)
        return str(key)
    return os.environ.get(KINDS[found.kind].key_env, "") if KINDS[found.kind].key_env else ""


# ── Changes ──────────────────────────────────────────────────

def _clean_url(raw: Any) -> str:
    url = str(raw or "").strip().rstrip("/")
    if not url:
        raise ValueError("Enter the server's address, such as http://192.168.1.20:8000/v1")
    try:
        parts = urlsplit(url)
        parts.port  # noqa: B018 — raises on a port that is no number
    except ValueError:
        raise ValueError("That address is not valid") from None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("The address must start with http:// or https://")
    if parts.username or parts.password or parts.query or parts.fragment:
        raise ValueError("Leave the key and anything after ? or # out of the address: the key has its own field")
    return url


def _clean_name(raw: Any) -> str:
    name = " ".join(str(raw or "").split())
    if not name:
        raise ValueError("Give the connection a name")
    if len(name) > NAME_CHARS:
        raise ValueError(f"Keep the name under {NAME_CHARS + 1} characters")
    return name


def _clean_key(raw: Any) -> str:
    key = str(raw).strip()
    if len(key) > KEY_CHARS or not key.isascii() or any(ch.isspace() or not ch.isprintable() for ch in key):
        raise ValueError("That does not look like a key: it has spaces or characters a key cannot hold")
    return key


def _whole(raw: Any, low: int, high: int, what: str) -> int:
    try:
        if isinstance(raw, bool) or int(raw) != float(raw) or not low <= int(raw) <= high:
            raise ValueError
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"{what} must be a whole number from {low:,} to {high:,}") from None
    return int(raw)


def origin(url: str) -> tuple:
    parts = urlsplit(url)
    return parts.scheme, parts.hostname, parts.port or {"https": 443, "http": 80}.get(parts.scheme)


def _cleaned(fields: dict, before: Connection | None) -> Connection:
    kind = str(fields.get("kind") or (before.kind if before else "server"))
    if kind not in KINDS:
        raise ValueError("Unknown kind of connection")

    def given(name, default):
        return fields[name] if fields.get(name) not in (None, "") else (getattr(before, name) if before else default)

    model = str(given("model", "")).strip()
    if not model or len(model) > 300:
        raise ValueError("Enter the model's name, as the server calls it")
    url = KINDS[kind].url or _clean_url(given("url", ""))
    context = _whole(given("context", CONTEXT), 2048, 10_000_000, "The context")
    max_tokens = _whole(given("max_tokens", MAX_TOKENS), 64, 1_000_000, "The longest reply")
    if max_tokens > context // 2:
        raise ValueError("The longest reply must be at most half of the context")
    return Connection(before.id if before else uuid.uuid4().hex, _clean_name(given("name", "")), kind, url, model,
                      context, max_tokens, before.key_in if before else "")


def save(fields: dict, id: str | None = None) -> Connection:
    """Add a connection, or change the one named, and have the jobs in
    ``use`` use it. ``key`` in ``fields`` sets its key, "" removes it, and leaving it out keeps it, but only while the
    address stays on the same server: a key is never sent somewhere the
    person did not enter it for. Raises KeyError and ValueError."""
    from .dispatch import stopgaps
    stopgaps.refuse_dispatched("changing a model connection")
    with _lock:
        known = every()
        before = next((found for found in known if found.id == id), None)
        if id is not None and before is None:
            raise KeyError("That connection no longer exists")
        found = _cleaned(fields, before)
        if any(other.name.casefold() == found.name.casefold() and other.id != found.id for other in known):
            raise ValueError(f"There is already a connection named {found.name}")
        use_for = fields.get("use") or []
        if not isinstance(use_for, list) or not all(isinstance(job, str) and job in JOBS for job in use_for):
            raise ValueError("Unknown use of a connection")
        key, moved = fields.get("key"), before is None or _key_name(before) != _key_name(found)
        if key is None and before is not None and before.key_in and origin(before.url) != origin(found.url):
            raise ValueError("The address changed, so enter the key again")
        if key is not None:
            key = _clean_key(key)
            if key:
                found = replace(found, key_in=_save_key(found, key))
            elif before is not None:
                _delete_key(before)
                found = replace(found, key_in="")
        try:
            _store([found if other.id == found.id else other for other in known] if before else [*known, found])
            if key and moved and before is not None and before.key_in:
                try:
                    _delete_key(before)
                except ValueError:
                    _store(known)
                    raise
        except (OSError, ValueError):
            if key and moved:
                _delete_key(found)  # nothing lists it, so nothing could delete it later
            raise
        for job in use_for:
            use(job, found.id)
        return found


def remove(id: str) -> list[str]:
    """Delete a connection and its key. The jobs that used it go back to this
    computer's model; returns them."""
    from .dispatch import stopgaps
    stopgaps.refuse_dispatched("removing a model connection")
    with _lock:
        found = get(id)
        if found is None:
            raise KeyError("That connection no longer exists")
        jobs = used_by(id)
        _delete_key(found)
        for job in jobs:
            provider, connection = JOBS[job]
            config_schema.set_value(provider, "local")
            config_schema.reset_value(connection)
        _store([other for other in every() if other.id != id])
        return jobs


def use(job: str, id: str) -> None:
    """Have a job use this connection."""
    if get(id) is None:
        raise KeyError("That connection no longer exists")
    provider, connection = JOBS[job]
    # The connection first, so the job never reads a provider without one.
    config_schema.set_value(connection, id)
    config_schema.set_value(provider, PROVIDER)


def private_address(host: str) -> bool:
    """Whether a host is this computer or on a network of the person's own,
    judged by its name or address alone."""
    if host == "localhost" or "." not in host and ":" not in host or host.endswith((".local", ".lan", ".internal", ".home.arpa")):
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    # 100.64.0.0/10 is what Tailscale and similar networks hand out.
    return address.is_private or address.is_loopback or address in ipaddress.ip_network("100.64.0.0/10")


def public(found: Connection) -> dict:
    """A connection as the dashboard shows it; never its key."""
    env = KINDS[found.kind].key_env
    row = asdict(found)
    row.update(kind_title=KINDS[found.kind].title, used_by=used_by(found.id), host=found.host,
               key_from_env=env if not found.key_in and env and os.environ.get(env) else "",
               # A key or a question crossing a network that is not the person's own, readable on the way.
               exposed=found.url.startswith("http://") and not private_address(found.host))
    return row


# ── Asking a server ──────────────────────────────────────────

def _headers(kind: str, key: str) -> dict[str, str]:
    if not key:
        return {}
    if kind == "anthropic":
        return {"x-api-key": key, "anthropic-version": "2023-06-01"}
    return {"Authorization": f"Bearer {key}"}


def _context_of(row: dict) -> int | None:
    """The context a server says a model has: vLLM, OpenRouter, Basalt and
    llama.cpp each name it differently."""
    meta = row.get("meta") if isinstance(row.get("meta"), dict) else {}
    for value in (row.get("max_model_len"), row.get("context_length"), row.get("max_input_tokens"), meta.get("n_ctx")):
        if type(value) is int and value > 0:
            return value
    return None


def models(kind: str, url: str, key: str, timeout: float) -> list[dict]:
    """The models a server lists: ``id``, its ``context`` when it says, and
    ``asleep`` when it says it must load the model first."""
    import httpx
    with httpx.Client(timeout=httpx.Timeout(timeout, connect=min(timeout, CONNECT_TIMEOUT))) as client:
        response = client.get(f"{url}/models", headers=_headers(kind, key))
    response.raise_for_status()
    rows = response.json()
    rows = rows.get("data") if isinstance(rows, dict) else None
    if not isinstance(rows, list):
        raise ValueError("no list of models")
    if any(isinstance(row, dict) and "asleep" in row for row in rows):
        _sleepers.add(url)
    return [{"id": row["id"].removeprefix("models/") if kind == "gemini" else row["id"],
             "context": _context_of(row), "asleep": row.get("asleep") is True}
            for row in rows[:2000] if isinstance(row, dict) and isinstance(row.get("id"), str)]


def check(fields: dict, id: str | None = None) -> dict:
    """Test an address and key as entered, before or after saving: ``ok``, a
    sentence for the person, and the models the server lists. A saved key is
    used only for the server it was entered for."""
    import httpx
    from .dispatch import stopgaps
    stopgaps.refuse_dispatched("testing a model connection")
    before = get(id) if id else None
    kind = str(fields.get("kind") or (before.kind if before else "server"))
    if kind not in KINDS:
        raise ValueError("Unknown kind of connection")
    url = KINDS[kind].url or _clean_url(fields.get("url") or (before.url if before else ""))
    key = fields.get("key")
    if key:
        key = _clean_key(key)
    elif key is None and before is not None and origin(before.url) == origin(url):
        key = key_of(before)
    elif KINDS[kind].key_env:
        key = os.environ.get(KINDS[kind].key_env, "")
    wanted = str(fields.get("model") or "").strip()

    def failed(text: str) -> dict:
        return {"ok": False, "text": text, "models": []}

    try:
        found = models(kind, url, key or "", CHECK_TIMEOUT)
    except httpx.HTTPStatusError as error:
        status = error.response.status_code
        if error.response.next_request is not None:
            return failed(f"That address only leads on to another one ({error.response.next_request.url.copy_with(path='/', query=None, fragment=None)}). "
                          "Enter that one instead: questions are not sent on.")
        if status in (401, 403):
            return failed("The server refused the key." if key else "The server needs a key.")
        if status == 404:
            return failed("There is a server at that address, but it lists no models there. "
                          "Most addresses end in /v1. If yours does not list its models, you can save it anyway.")
        return failed(f"The server answered with error {status}.")
    except (httpx.ConnectError, httpx.ConnectTimeout):
        return failed("Nothing answers at that address. Check that the server runs and that this computer can reach it.")
    except httpx.TimeoutException:
        return failed(f"The server did not answer within {CHECK_TIMEOUT} seconds.")
    except (httpx.HTTPError, ValueError):
        return failed("Something answers at that address, but not like a model server. Most addresses end in /v1.")
    rows = [{"id": row["id"], "context": row["context"]} for row in found]
    if wanted and not any(row["id"] == wanted for row in found):
        return {"ok": False, "text": f"The server answers, but has no model named {wanted}.", "models": rows}
    asleep = any(row["asleep"] for row in found if not wanted or row["id"] == wanted)
    count = f"{len(rows)} model{'' if len(rows) == 1 else 's'}"
    return {"ok": True, "models": rows,
            "text": f"Connected: {count} found." + (" The model is asleep and loads at the first question." if asleep else "")}


# ── Requests ─────────────────────────────────────────────────

def patience(seconds: float):
    """How long a request may be silent. An address where nothing answers is given up on sooner."""
    import openai
    return openai.Timeout(seconds, connect=min(seconds, CONNECT_TIMEOUT))


def client(found: Connection):
    """A client for this connection's address alone: a redirect is an error,
    not a reason to send the conversation to another server."""
    import openai
    timeout = patience(600)
    # Never retried unseen: the SDK would wait out a "limit reached" answer, which looks like a silent server.
    return openai.OpenAI(api_key=key_of(found) or "no-key-needed", base_url=found.url, max_retries=0, timeout=timeout,
                         http_client=openai.DefaultHttpxClient(follow_redirects=False, timeout=timeout))


# What a server refused, by (address, model): sent the way it wants from then on.
_ways: dict[tuple[str, str], set[str]] = {}


def complete(api, **request):
    """``chat.completions.create`` for models that differ in what they accept.
    Newer hosted models refuse ``max_tokens`` for ``max_completion_tokens``,
    and some any ``temperature``; each is changed once the server says so."""
    import openai
    ways = _ways.setdefault((str(getattr(api, "base_url", "")), str(request.get("model"))), set())

    def adapted() -> dict:
        sent = dict(request)
        if "max_completion_tokens" in ways and "max_tokens" in sent:
            sent["max_completion_tokens"] = sent.pop("max_tokens")
        if "no temperature" in ways:
            sent.pop("temperature", None)
        return sent

    while True:
        sent = adapted()
        try:
            return api.chat.completions.create(**sent)
        except openai.BadRequestError as error:
            said = str(error)
            if "max_completion_tokens" in said and "max_tokens" in sent:
                ways.add("max_completion_tokens")
            elif "temperature" in said and "temperature" in sent:
                ways.add("no temperature")
            else:
                raise


# ── When a server is away ────────────────────────────────────

class Silent(TimeoutError):
    """A server took a question and sent nothing back in the time it had."""


def failed(error: BaseException) -> bool:
    """Whether the connection itself refused or was lost, as opposed to a
    limit of this computer's, such as the time an answer may take."""
    import httpx
    import openai
    return isinstance(error, (openai.OpenAIError, httpx.TransportError, Silent, KeyUnavailable))


def unavailable(error: BaseException) -> bool:
    """Whether the server is away, overloaded or silent, so that the model on
    this computer may answer instead. A server that refuses what it was asked
    (a wrong key, an unknown model) is not away: the person must hear of it."""
    import httpx
    import openai
    if isinstance(error, openai.APIStatusError):
        return error.status_code in (502, 503, 504)
    return isinstance(error, (openai.APIConnectionError, httpx.TransportError, Silent))


# Addresses whose servers say whether their model is asleep.
_sleepers: set[str] = set()


def reach(found: Connection, every_server: bool = False) -> str:
    """``ready``, ``asleep`` (the server must load its model first) or
    ``unreachable``, as far as a quick look tells. Only servers on the
    person's own networks, and those known to sleep, are looked at before a
    question; any other counts as ready, and the question itself finds out."""
    import httpx
    if found.kind != "server" or not (every_server or private_address(found.host) or found.url in _sleepers):
        return "ready"
    try:
        rows = models(found.kind, found.url, key_of(found), PROBE_TIMEOUT)
    except (httpx.ConnectError, httpx.ConnectTimeout):
        return "unreachable"
    except httpx.HTTPStatusError as error:
        return "unreachable" if error.response.status_code in (502, 503, 504) else "ready"
    except (httpx.HTTPError, ValueError):
        return "ready"  # it is there; the question says what is wrong
    return "asleep" if any(row["asleep"] for row in rows if row["id"] == found.model) else "ready"


class Waking:
    """One request that makes a sleeping server load its model."""

    def __init__(self, found: Connection):
        self.done = threading.Event()
        threading.Thread(target=self._run, args=(found,), daemon=True, name="wake-model").start()

    def _run(self, found: Connection) -> None:
        try:
            complete(client(found).with_options(timeout=patience(WAKE_TIMEOUT)), model=found.model, max_tokens=1,
                     messages=[{"role": "user", "content": "Hello"}])
        except Exception as error:  # noqa: BLE001 — the next question says what is wrong
            log.warning("%s was asked to load its model: %s", found.name, explain(found, error))
        finally:
            self.done.set()


_waking: dict[tuple[str, str, str], Waking] = {}


def wake(found: Connection) -> Waking:
    """Have a sleeping server load its model; joins a request already doing so."""
    wanted = found.id, found.url, found.model
    with _lock:
        job = _waking.get(wanted)
        if job is None or job.done.is_set():
            job = _waking[wanted] = Waking(found)
        return job


def warm(found: Connection) -> None:
    """Wake the server if it says it is asleep, without waiting. For when a
    question is likely soon; a server that says nothing of sleep is only
    asked for its models, which costs nothing."""
    def look() -> None:
        if reach(found, every_server=True) == "asleep":
            wake(found)
    threading.Thread(target=look, daemon=True, name="warm-model").start()


def explain(found: Connection, error: Exception, partway: bool = False) -> str:
    """Why a connection did not answer, or stopped ``partway``, for the person."""
    import httpx
    import openai
    if isinstance(error, KeyUnavailable):
        return str(error)
    if isinstance(error, (openai.AuthenticationError, openai.PermissionDeniedError)):
        return f"{found.name} refused the key. Check it in Settings, under Model connections"
    if isinstance(error, openai.NotFoundError):
        return f"{found.name} has no model named {found.model}, or its address is wrong. Check both in Settings, under Model connections"
    if isinstance(error, openai.RateLimitError):
        return f"{found.name} says its limit is reached. Try again later, or check your plan there"
    if partway and isinstance(error, (openai.APIConnectionError, httpx.TransportError, TimeoutError)):
        return f"The connection to {found.name} was lost before the answer was finished"
    if isinstance(error, (openai.APITimeoutError, TimeoutError)):
        return f"{found.name} did not answer in time"
    if isinstance(error, (openai.APIConnectionError, httpx.TransportError)):
        return f"{found.name} cannot be reached at {found.host}"
    if isinstance(error, openai.APIStatusError):
        return f"{found.name} answered with error {error.status_code}"
    return f"{found.name} could not answer: {error}"
