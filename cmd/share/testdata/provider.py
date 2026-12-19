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
    # Keep checking the original vector, then renew the browser fixture
    # with a fresh nonce so its dated expiry cannot break the live test.
    key = B.unb64(data['key'])
    header, files = B.unpack(B.open_sealed(base64.b64decode(data['bundle']), key))
    header['expires_at'] = int(time.time()) + 86400
    return {'key': data['key'], 'proof': data['proof'], 'id': data['link'],
            'bundle': B.seal(B._packed(header, list(files.values())), key)}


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
    return {'key': B.b64(key), 'proof': B.b64(proof), 'id': B.link_id(proof), 'bundle': _probe_bundle(key, int(time.time()) + 86400)}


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
    found.update(comment_links())  # Visitor Comments (ADR 0417), below
    found.update(demo_links())  # Demos (ADR 0419), below
    by_id = {link['id']: link for link in found.values()}
    async with connect(url, max_size=None) as ws:
        await ws.send(json.dumps({'type': 'announce', 'proofs': [link['proof'] for link in found.values()]}))
        print(json.dumps({name: {'id': link['id'], 'key': link['key']} for name, link in found.items()}), flush=True)
        running: dict[int, asyncio.Task] = {}
        async for message in ws:
            command = json.loads(message)
            if command['type'] == 'get':
                running[command['req']] = asyncio.create_task(answer(ws, command['req'], by_id.get(command['link'])))
                await commenting_get(ws, by_id.get(command['link']), found)
            elif command['type'] == 'comment':
                running[command['req']] = asyncio.create_task(answer_comment(ws, command, by_id))
            elif command['type'] == 'cancel':
                task = running.pop(command['req'], None)
                if task is not None and not task.done():
                    task.cancel()
                    await ws.send(json.dumps({'type': 'end', 'req': command['req']}))
            print(json.dumps({'relay': command}), file=sys.stderr, flush=True)


# ── Visitor Comments (ADR 0417) ──
#
# Links whose Versions are real Artifacts of every Kind, in a data folder of
# this run's own: their bundles are packed and sealed by the device's code,
# and their Comments opened, checked and stored by the device's own
# visitor_comments, as the dashboard server's share provider does. Each
# Comment is printed as a JSON line {"comment": {...}} for the test to read.
# A few links act out what a visitor must see: "comment-vanish" is withdrawn
# once its page is served (no device online) and announced again when the
# "comment-return" link is asked for; "comment-ended" is revoked once served.

COMMENT_PAGE = (
    '<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Pricing</title>'
    '<style>body{font-family:sans-serif;margin:2rem}.card{border:1px solid #ccc;padding:1rem;width:16rem}</style>'
    '</head><body><main><h1>Pricing</h1><div class="card"><h2>Team</h2><p id="total">Total 27,500</p></div>'
    '<p>Plans renew every month.</p></main></body></html>')
COMMENT_FILES = {
    'canvas': {
        'board.json': json.dumps({
            'screens': [dict(id='home', title='Home', file='home.html', x=0, y=0, page='Shop', width=320, height=540,
                             links=[dict(selector='#next', to='basket')]),
                        dict(id='basket', title='Basket', file='basket.html', x=380, y=0, page='Shop', width=320, height=540)],
            'notes': [dict(id='note', page='Shop', x=0, y=600, text='Check prices')]}),
        'home.html': '<!doctype html><body><button id="next">Buy</button></body>',
        'basket.html': '<!doctype html><body><h1>Your basket</h1></body>'},
    'deck': {'index.html': '<!doctype html><html><head><meta charset="utf-8"><style>'
                           'section{background:#e8f0fa;color:#172541;font:42px sans-serif;padding:80px}'
                           '#cost{background:#d4ede6}</style></head><body>'
                           '<section id="start"><h1>Overview</h1></section>'
                           '<section id="cost"><h1>Pricing</h1></section>'
                           '<section id="end"><h1>Next steps</h1></section></body></html>',
             'notes.json': '{"cost":"speaker-only-marker"}'},
    'page': {'index.html': COMMENT_PAGE},
    'document': {'notes.md': '# Launch notes\n\nWe ship on **Monday** after the review.\n\nThe review is on Friday.\n'},
    'code': {'total.py': 'def total(prices):\n    """The sum of the plan prices."""\n    return sum(prices)\n'},
    'diagram': {'flow.mmd': 'graph TD\n  Draft --> Review\n  Review --> Ship\n'},
    'svg': {'logo.svg': '<svg xmlns="http://www.w3.org/2000/svg" width="240" height="160" viewBox="0 0 240 160">'
                        '<rect width="240" height="160" fill="#7c3aed"/><circle cx="120" cy="80" r="40" fill="#fff"/></svg>'},
}


def _png(width: int, height: int) -> bytes:
    """A plain orange picture as a PNG."""
    import struct
    import zlib

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))
    rows = b''.join(b'\x00' + b'\xd9\x77\x06' * width for _ in range(height))
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(rows)) + chunk(b'IEND', b''))


def comment_links() -> dict[str, dict]:
    import os
    import tempfile
    os.environ['IMPRINT_DATA_DIR'] = tempfile.mkdtemp(prefix='imprint-share-comments-')
    os.environ.pop('IMPRINT_WORKSPACE', None)
    from imprint import artifacts
    from imprint.artifacts import links as L, share_provider as P
    from imprint.tasks.actors import agent
    actor = agent('conversation:share-browser-test', name='artificer', client='claude-code')
    folder = Path(os.environ['IMPRINT_DATA_DIR']) / 'upload'
    folder.mkdir()
    (folder / 'photo.png').write_bytes(_png(240, 160))
    made = {}
    for name, files, paths in [*((f'comment-{kind}', files, None) for kind, files in COMMENT_FILES.items()),
                               ('comment-image', None, {'photo.png': str(folder / 'photo.png')}),
                               ('comment-vanish', COMMENT_FILES['page'], None),
                               ('comment-ended', COMMENT_FILES['page'], None)]:
        state = artifacts.create(title=f'Comments test: {name}', description='A page for the share browser test.',
                                 files=files, paths=paths, roots=[str(folder)], actor=actor,
                                 **({'kind': name[8:]} if name in ('comment-deck', 'comment-canvas') else {}))
        made[name] = (state, L.create(state['id'], host='share.localhost'))
    items = {item['link']: item for item in L.answerable('default')}
    found = {}
    for name, (state, created) in made.items():
        item = items[created['link']]
        status, plain = P.answer(item)
        assert status == 200, (name, status)
        found[name] = {'key': item['key'], 'proof': item['proof'], 'id': created['link'], 'mode': 'serve',
                       'bundle': B.seal(plain, B.unb64(item['key'])), 'item': item, 'kind': state['kind']}
    found['comment-vanish']['then'] = 'withdraw'
    found['comment-ended']['then'] = 'revoke'
    # Asked for, it brings comment-vanish back and answers 404.
    proof = _secret('comment return')
    found['comment-return'] = {'key': found['comment-page']['key'], 'proof': B.b64(proof), 'id': B.link_id(proof),
                               'bundle': b'', 'mode': 'missing', 'then': 'return'}
    for name, link in found.items():
        link['name'] = name
    return found


async def commenting_get(ws, link: dict | None, found: dict[str, dict]) -> None:
    """What a comment link does once a visitor asked for its page."""
    then = (link or {}).get('then')
    if then == 'return':
        await ws.send(json.dumps({'type': 'announce', 'proofs': [found['comment-vanish']['proof']]}))
        return
    if then is not None:
        del link['then']  # once
    if then == 'withdraw':
        await ws.send(json.dumps({'type': 'withdraw', 'proofs': [link['proof']]}))
    elif then == 'revoke':
        from imprint.artifacts import links as L
        await asyncio.to_thread(L.revoke, link['item']['artifact'], link['id'])


async def answer_comment(ws, command: dict, by_id: dict[str, dict]) -> None:
    from imprint.artifacts import visitor_comments as V
    link = by_id.get(command.get('link'))
    item = (link or {}).get('item')
    status, reason = await asyncio.to_thread(V.answer, item, command.get('link'), command.get('data'))
    try:
        plain = V.open_sealed(command.get('data'), B.unb64(item['key']), command['link']) if item else None
    except V.Refused:
        plain = None
    report = {'link': (link or {}).get('name'), 'status': status, 'reason': reason, 'plain': plain}
    if item and link['kind'] == 'deck' and status == 'accepted':
        from imprint import artifacts_tool
        report['details'] = artifacts_tool.read('get', artifact=item['artifact'], workspace='default')
    print(json.dumps({'comment': report}), flush=True)
    answer = {'type': 'commented', 'req': command['req'], 'status': status}
    if reason:
        answer['reason'] = reason
    await ws.send(json.dumps(answer))



# ── Demos (ADR 0419) ──
#
# A Demo saved by the device's own code from a Presentation of the Version in
# presentation.json, in comment_links' data folder: the page presented, then a
# second key batch for the visitor who joined, as the dashboard posts them,
# with a Chapter, a callout and the end. Its bundle is packed and sealed by the
# device: the player as its entry, demo.json, the events and the presented
# files under presented/.

def demo_links() -> dict[str, dict]:
    from imprint import artifacts
    from imprint.artifacts import demos, links as L, share_provider as P
    from imprint.tasks.actors import USER, agent
    recorded = json.loads((Path(__file__).with_name('presentation.json')).read_text())
    actor = agent('conversation:share-browser-test', name='artificer', client='claude-code')
    page = artifacts.create(title='Launch plan', description='The page a Demo replays in the share browser test.',
                            files={path: file['text'] for path, file in recorded['files'].items()}, actor=actor)
    events, joined = recorded['events'], recorded['joined']
    t0 = events[0]['timestamp']
    meta = {'k': 'meta', 'name': 'Alex', 'version': page['latest'], 'base': recorded['base'], 'page': 'index.html'}
    callout = {'k': 'annotation', 'id': 'a1', 'op': 'add', 'shape': 'callout', 'text': 'Our launch', 't': t0 + 500, 'to': None,
               'pin': {'type': 'element', 'path': 'section:nth-of-type(2) > h2:nth-of-type(1)', 'x': 0.5, 'y': 0.5}}
    pricing = {'k': 'chapter', 'title': 'Pricing', 't': t0 + 1500}
    rr = [{'k': 'rr', 'e': event} for event in events]
    batches = [
        {'key': True, 'events': [meta, *rr[:2], {'k': 'chapter', 'title': 'Overview', 't': t0}]},
        {'key': False, 'events': [*[e for e in rr[2:joined] if e['e']['timestamp'] < t0 + 500], callout]},
        {'key': False, 'events': [*[e for e in rr[2:joined] if t0 + 500 <= e['e']['timestamp'] < t0 + 1500], pricing]},
        {'key': False, 'events': [e for e in rr[2:joined] if e['e']['timestamp'] >= t0 + 1500]},
        {'key': True, 'events': [meta, *rr[joined:], callout, pricing]},
        {'key': False, 'events': [{'k': 'end', 'reason': 'stopped'}]},
    ]
    demo = demos.save(page['id'], batches, title='Launch walkthrough', actor=USER)['state']
    created = L.create(demo['id'], host='share.localhost')
    item = next(item for item in L.answerable('default') if item['link'] == created['link'])
    status, plain = P.answer(item)
    assert status == 200, status
    return {'demo': {'key': item['key'], 'proof': item['proof'], 'id': created['link'], 'mode': 'serve',
                     'bundle': B.seal(plain, B.unb64(item['key'])), 'item': item, 'kind': 'demo', 'name': 'demo'}}


if __name__ == '__main__':
    asyncio.run(main(sys.argv[1]))
