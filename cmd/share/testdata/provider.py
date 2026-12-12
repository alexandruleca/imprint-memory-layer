"""A stand-in device for the Public link browser test (browser.mjs).

It builds bundles with the device's own encoder (imprint/artifacts/bundle.py)
and the test vectors in tests/fixtures, connects to the relay's /_share as a
share provider with the websockets client devices use, announces every link
and answers the relay's gets as ADR 0412 says: a head, the bundle in binary
frames of at most 64 KiB cut without regard to its 65,552-byte chunks, and
end. It prints one JSON line naming the links once they are announced.

    python cmd/share/testdata/provider.py ws://127.0.0.1:8431/_share
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from imprint.artifacts import bundle as B  # noqa: E402 - the device's encoder, from this checkout

from websockets.asyncio.client import connect  # noqa: E402

FRAME = 64 * 1024
# The brief link's bundle expires this long after the device makes it.
BRIEF_SECONDS = 8

PROBE_HTML = '''<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Probe</title>
<link rel="stylesheet" href="style.css">
<script src="app.js"></script>
</head>
<body>
<h1>Probe</h1>
<pre id="out"></pre>
</body>
</html>
'''

# What a page may try against the viewer and the visitor; the test reads the
# results from the frame.
PROBE_JS = '''(async () => {
  const out = {};
  try { out.fetch = (await (await fetch('data/info.json')).json()).message; } catch (e) { out.fetch = 'error ' + e; }
  try {
    out.dotted = (await (await fetch('docs/.imprint-view.html')).text()).includes('dotted path served');
  } catch (e) { out.dotted = 'error ' + e; }
  out.missing = (await fetch('no/such/file.js')).status;
  try { out.parentDom = typeof window.parent.document.body.innerHTML; } catch (e) { out.parentDom = 'blocked ' + e.name; }
  try { out.parentHref = window.parent.location.href; } catch (e) { out.parentHref = 'blocked ' + e.name; }
  try { window.top.location.href = 'https://example.com/'; out.topNavigation = 'attempted'; }
  catch (e) { out.topNavigation = 'blocked ' + e.name; }
  try { out.popup = window.open('https://example.com/') === null ? 'blocked' : 'opened'; }
  catch (e) { out.popup = 'blocked ' + e.name; }
  try { await fetch('https://example.com/'); out.otherOrigin = 'reached'; } catch (e) { out.otherOrigin = 'blocked'; }
  out.referrer = document.referrer;
  out.origin = location.origin;
  out.controlled = !!navigator.serviceWorker.controller;
  // A page posing as its bootstrap must not replace itself with an error.
  window.parent.postMessage({type: 'failed', reason: 'service-worker'}, '*');
  document.getElementById('out').textContent = JSON.stringify(out);
  document.body.dataset.done = '1';
})();
'''


def _secret(label: str) -> bytes:
    return hashlib.sha256(f'imprint share browser test: {label}'.encode()).digest()


def _vector(name: str) -> dict:
    data = json.loads((ROOT / 'tests' / 'fixtures' / name).read_text())
    return {'key': data['key'], 'proof': data['proof'], 'id': data['link'], 'bundle': base64.b64decode(data['bundle'])}


def _probe_bundle(key: bytes, expires_at: int) -> bytes:
    files = {
        'index.html': PROBE_HTML.encode(),
        'app.js': PROBE_JS.encode(),
        'style.css': b'body { font-family: sans-serif; } pre { white-space: pre-wrap; }\n',
        'data/info.json': json.dumps({'message': 'fetched through the service worker'}).encode(),
        'docs/.imprint-view.html': b'<!doctype html><meta charset="utf-8"><p>dotted path served</p>\n',
    }
    types = {'index.html': 'text/html', 'app.js': 'text/javascript', 'style.css': 'text/css',
             'data/info.json': 'application/json', 'docs/.imprint-view.html': 'text/html'}
    header = {'format': B.FORMAT, 'title': 'Probe', 'kind': 'page', 'number': 1, 'entry': 'index.html',
              'expires_at': expires_at,
              'files': [{'path': path, 'type': types[path], 'size': len(data), 'sha256': hashlib.sha256(data).hexdigest()}
                        for path, data in files.items()]}
    return B.seal(B._packed(header, list(files.values())), key)


def _probe() -> dict:
    key, proof = _secret('probe key'), _secret('probe proof')
    return {'key': B.b64(key), 'proof': B.b64(proof), 'id': B.link_id(proof), 'bundle': _probe_bundle(key, 1797638400)}


def _brief() -> dict:
    """The probe under a link whose bundle, made at each get, expires soon."""
    key, proof = _secret('brief key'), _secret('brief proof')
    return {'key': B.b64(key), 'proof': B.b64(proof), 'id': B.link_id(proof), 'bundle': b'', 'mode': 'brief', 'secret': key}


def _variant(base: dict, label: str, bundle: bytes, mode: str = 'serve') -> dict:
    proof = _secret(label)
    return {'key': base['key'], 'proof': B.b64(proof), 'id': B.link_id(proof), 'bundle': bundle, 'mode': mode}


def links() -> dict[str, dict]:
    page = _vector('share-bundle-v1.json')
    view = _vector('share-bundle-v1-view.json')
    tampered = bytearray(page['bundle'])
    tampered[24 + 1000] ^= 0x01
    found = {
        'page': page,
        # Both vectors share their secrets: the view's bundle goes out under
        # a proof of its own, opened with the same key.
        'view': _variant(view, 'view', view['bundle']),
        'probe': _probe(),
        # One bit flipped inside the first chunk.
        'tampered': _variant(page, 'tampered', bytes(tampered)),
        # Cut after its first chunk, which was sealed as not the last.
        'truncated': _variant(page, 'truncated', page['bundle'][:24 + B.CHUNK + B.TAG]),
        'gone': _variant(page, 'gone', b'', 'gone'),
        'brief': _brief(),
        # Served once, then revoked: 410.
        'revocable': _variant(page, 'revocable', page['bundle'], 'once'),
        # Served once, then answered by a device that lacks it: 404.
        'lacking': _variant(page, 'lacking', page['bundle'], 'once-404'),
        # Served, then taken down by the relay's operator, then back (ADR 0414).
        'takedown': _variant(page, 'takedown', page['bundle']),
    }
    for link in found.values():
        link.setdefault('mode', 'serve')
    return found


async def answer(ws, req: int, link: dict | None) -> None:
    if link is not None and link['mode'] in ('once', 'once-404'):
        link['mode'] = 'gone' if link['mode'] == 'once' else 'missing'
        data = link['bundle']
    elif link is not None and link['mode'] == 'brief':
        data = _probe_bundle(link['secret'], int(time.time()) + BRIEF_SECONDS)
    elif link is None or link['mode'] != 'serve':
        status = 404 if link is None or link['mode'] == 'missing' else 410
        await ws.send(json.dumps({'type': 'head', 'req': req, 'status': status, 'size': 0}))
        await ws.send(json.dumps({'type': 'end', 'req': req}))
        return
    else:
        data = link['bundle']
    await ws.send(json.dumps({'type': 'head', 'req': req, 'status': 200, 'size': len(data)}))
    for at in range(0, len(data), FRAME):
        await ws.send(req.to_bytes(4, 'big') + data[at:at + FRAME])
    await ws.send(json.dumps({'type': 'end', 'req': req}))


async def main(url: str) -> None:
    found = links()
    by_id = {link['id']: link for link in found.values()}
    async with connect(url, max_size=None) as ws:
        await ws.send(json.dumps({'type': 'announce', 'proofs': [link['proof'] for link in found.values()]}))
        print(json.dumps({name: {'id': link['id'], 'key': link['key']} for name, link in found.items()}), flush=True)
        running: dict[int, asyncio.Task] = {}
        async for message in ws:
            command = json.loads(message)
            if command['type'] == 'get':
                running[command['req']] = asyncio.create_task(answer(ws, command['req'], by_id.get(command['link'])))
            elif command['type'] == 'cancel':
                task = running.pop(command['req'], None)
                if task is not None and not task.done():
                    task.cancel()
                    await ws.send(json.dumps({'type': 'end', 'req': command['req']}))
            print(json.dumps({'relay': command}), file=sys.stderr, flush=True)


if __name__ == '__main__':
    asyncio.run(main(sys.argv[1]))
