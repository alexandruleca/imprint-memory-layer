"""Public address contract shared by settings, the person and Artifact sync."""
from __future__ import annotations

import base64
import hashlib
import re
from urllib.parse import urlencode

OFFICIAL = 'quentistaryo.com'
_LABEL = re.compile(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?')
_PRIVATE = {'localhost', 'local', 'internal', 'home', 'lan', 'corp', 'private', 'invalid', 'onion', 'alt'}


def authority(raw: str, limit: int = 197) -> str:
    if isinstance(raw, str) and raw.isascii():
        name, sep, port = raw.lower().partition(':')
        labels = name.split('.')
        if (len(name) <= limit and len(labels) >= 2 and re.fullmatch('[a-z]{2,63}', labels[-1])
                and labels[-1] not in _PRIVATE and not name.endswith('.home.arpa')
                and all(_LABEL.fullmatch(s) and not s.startswith('xn--') for s in labels)
                and (not sep or (re.fullmatch('[1-9][0-9]{0,4}', port) and int(port) <= 65535))):
            return name if not sep or port == '443' else name + ':' + port
    raise ValueError('Expected a public ASCII DNS name with an optional port')


def origin(raw: str) -> str:
    if not isinstance(raw, str) or raw[:8].lower() != 'https://':
        raise ValueError('An external viewer requires a public HTTPS relay')
    return 'https://' + authority(raw[8:].removesuffix('/'), 226)


def preview_fields(value: dict | None) -> dict:
    if value is None:
        return {}
    if isinstance(value, dict) and value.keys() == {'title', 'description'}:
        for field, limit in [('title', 100), ('description', 200)]:
            text = value[field]
            if (not isinstance(text, str) or not text.strip() or len(text) > limit
                    or re.search(r'[\x00-\x1f\x7f-\x9f\ud800-\udfff\ufffd]', text)):
                raise ValueError(f'Public {field} must be a single line of 1 to {limit} characters')
        return dict(value)
    raise ValueError('A public preview takes a title and a description')


def external(link: str, key: str, relay: str, viewer: str, preview: dict | None) -> str:
    from .artifacts.bundle import unb64
    raw = unb64(key)
    if len(raw) != 32 or not re.fullmatch('[a-z2-7]{24}', link):
        raise ValueError('Invalid Public link')
    relay = origin(relay)
    payload = b'\0'.join([b'istaryo-viewer-origin-v2', link.encode(), relay.encode(), raw])
    tag = base64.b32encode(hashlib.sha256(payload).digest()[:16]).decode().lower().rstrip('=')
    query = urlencode({'r': relay, **preview_fields(preview)})
    return f'https://v-{link}-{tag}.{authority(viewer)}/?{query}#v=2&key={key}'


def valid_route(data: dict, external_link: bool) -> bool:
    try:
        if 'preview' in data and not preview_fields(data['preview']):
            return False
        fmt = data.get('link_format', 1)
        if type(fmt) is not int:
            return False
        if not external_link:
            return fmt == 1 and 'viewer_host' not in data and 'relay_origin' not in data
        return (fmt == 2 and authority(data.get('viewer_host')) == data['viewer_host']
                and origin(data.get('relay_origin')) == data['relay_origin'])
    except ValueError:
        return False
