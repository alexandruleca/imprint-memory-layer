"""Network and browser boundaries for local Imprint services."""
from ipaddress import ip_address
from urllib.parse import urlsplit


def loopback_address(address: str) -> bool:
    """Check a literal peer/bind IP without trusting DNS or forwarded headers."""
    try:
        ip = ip_address(address)
        mapped = getattr(ip, 'ipv4_mapped', None)
        return (mapped or ip).is_loopback
    except ValueError:
        return False


def local_origin(origin: str) -> bool:
    try:
        url = urlsplit(origin)
        # Accessing .port also rejects malformed port strings.
        _ = url.port
        return (url.scheme == 'http' and url.hostname in {'127.0.0.1', 'localhost', '::1'}
                and not url.username and not url.password and url.path in {'', '/'}
                and not url.query and not url.fragment)
    except ValueError:
        return False


def local_host(host: str) -> bool:
    """Reject rebinding hosts even when a browser omits Origin on a GET."""
    if not host or any(character in host for character in '/?#@\\'):
        return False
    return local_origin('http://' + host)


def own_origin(origin: str, host: str) -> bool:
    """True when a browser Origin is the listener's own: http:// and the loopback Host
    the request was sent to. A page on another port of this machine is another origin (ADR 0355)."""
    return local_host(host) and origin == 'http://' + host


# No page of another origin may embed the dashboard in a frame; its own pages may (ADR 0359).
FRAME_ANCESTORS = "frame-ancestors 'self'"
FRAME_HEADERS = (('Content-Security-Policy', FRAME_ANCESTORS), ('X-Frame-Options', 'SAMEORIGIN'))


def framing_headers(headers: list[tuple[bytes, bytes]]) -> list[tuple[bytes, bytes]]:
    """``headers`` of an HTTP response with the dashboard's framing rule:
    added where absent, and ``frame-ancestors`` joined to a policy that has none."""
    out, present = [], set()
    for name, value in headers:
        lower = name.lower()
        if lower == b'content-security-policy' and b'frame-ancestors' not in value.lower():
            value = value.rstrip(b'; ') + b'; ' + FRAME_ANCESTORS.encode()
        present.add(lower)
        out.append((name, value))
    return out + [(name.lower().encode(), value.encode()) for name, value in FRAME_HEADERS
                  if name.lower().encode() not in present]


class NoFraming:
    """ASGI middleware that puts ``framing_headers`` on every HTTP response
    the app it wraps sends, refusals included."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            await self.app(scope, receive, send)
            return

        async def framed(message):
            if message['type'] == 'http.response.start':
                message = {**message, 'headers': framing_headers(list(message.get('headers', [])))}
            await send(message)

        await self.app(scope, receive, framed)


# Sec-Fetch-Site values of a request the person or the listener's own pages made:
# `same-origin`, and `none` for what the person opened (an address, a bookmark).
_OWN_SITE = frozenset({'same-origin', 'none'})


def from_another_site(headers) -> bool:
    """True when a browser marks the request as made by a page of another site:
    a Sec-Fetch-Site other than `same-origin` or `none`, such as `cross-site` or
    `same-site`, which it sends with or without an Origin (ADR 0367). Clients
    other than browsers send no such header."""
    value = headers.get('sec-fetch-site')
    return value is not None and value.strip().lower() not in _OWN_SITE


def opens_a_page(method: str, path: str, headers) -> bool:
    """True for a top-level navigation to one of the listener's pages, as a link
    from elsewhere opens it; an address under /api/ is never a page (ADR 0367)."""
    return (method in ('GET', 'HEAD') and path != '/api' and not path.startswith('/api/')
            and headers.get('sec-fetch-mode') == 'navigate' and headers.get('sec-fetch-dest') == 'document')
