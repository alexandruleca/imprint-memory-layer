"""Export only the trusted static assets, their gateway and notices."""
import argparse
import gzip
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import tarfile

SOURCE = Path('cmd/share')
GATEWAY = Path('viewer')
OUT = Path('dist/viewer')
VIEWER = ('viewer.html', 'viewer.js', 'canvas-view.js', 'comment.js', 'present.js')
PAGE = ('bootstrap.html', 'bootstrap.js', 'canvas.js', 'deck.js', 'pin.js', 'sw.js', 'present.js',
        'replica', 'replica.js', 'rrweb-replay.js', 'rrweb-replay.css')
RENAMED = {'replica': 'replica.html', 'rrweb-replay.js': 'vendor/rrweb/replay.umd.min.cjs',
           'rrweb-replay.css': 'vendor/rrweb/style.min.css'}
MIME = {'.js': 'text/javascript', '.css': 'text/css', '.html': 'text/html'}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def asset(name, prefix, parser):
    source = SOURCE / RENAMED.get(name, name)
    data = source.read_bytes()
    if name in ('bootstrap.js', 'bootstrap.html', 'viewer.html', 'replica'):
        data = re.sub(rb'(?<=["\'])/(?:\.imprint/)?(?=[a-z-]+\.(?:js|css)["\'])', prefix.encode(), data)
    if name in ('viewer.js', 'bootstrap.js', 'sw.js', 'replica.js'):
        data = (f"'use strict';\nconst ExternalViewer = (() => {{\n{parser}\n"
                f"return {{openLink, pairedViewer, path: '{prefix}'}};\n}})();\n").encode() + data
    return data


def build(version, commit, retained):
    if not re.fullmatch('[a-zA-Z0-9][a-zA-Z0-9._-]{0,80}', version):
        raise SystemExit('Invalid release name')
    parser = (SOURCE / 'address.mjs').read_text(encoding='utf-8')
    gateway = (GATEWAY / 'gateway.mjs').read_text(encoding='utf-8')
    objects = {}
    files = {}
    for key in sorted(set(VIEWER + PAGE)):
        data = asset(key, f'/.imprint/viewer/{version}/', parser.replace('export ', ''))
        objects[f'releases/{version}/{key}'] = data
        mime = MIME[Path(key).suffix or '.html']
        files[key] = dict(roles=[r for r, group in [('viewer', VIEWER), ('page', PAGE)] if key in group],
                          mime=mime + '; charset=utf-8', immutable=mime != 'text/html' and key != 'sw.js',
                          size=len(data), sha256=digest(data))
    manifest = dict(release=version, commit=commit, files=files)
    manifests = {version: manifest}
    for path in retained:
        older = json.loads(path.read_bytes())
        if older['release'] in manifests:
            raise SystemExit('Release IDs must be unique')
        manifests[older['release']] = older
    objects[f'releases/{version}/manifest.json'] = (json.dumps(manifest, indent=2) + '\n').encode()
    module = (parser + '\nexport const current = ' + json.dumps(version) +
              ';\nexport const releases = ' + json.dumps(manifests) + ';\n' + gateway)
    # workerd treats all named exports as entry points. Only Node needs those names.
    objects['gateway.mjs'] = module.encode()
    objects['worker.mjs'] = re.sub(r'^export (?!default )', '', module, flags=re.MULTILINE).encode()
    for name in ['server.mjs', 'wrangler.toml']:
        objects[name] = (GATEWAY / name).read_bytes()
    objects['LICENSE'] = Path('LICENSE').read_bytes()
    objects['rrweb-LICENSE'] = (SOURCE / 'vendor/rrweb/LICENSE').read_bytes()
    objects['SHA256SUMS'] = ''.join(f'{digest(data)}  {name}\n' for name, data in sorted(objects.items())).encode()
    archive = Path(f'dist/istaryo-viewer-{version}.tar.gz')
    archive.parent.mkdir(exist_ok=True)
    with archive.open('wb') as out, gzip.GzipFile(filename='', mode='wb', fileobj=out, mtime=0) as zipped, \
            tarfile.open(fileobj=zipped, mode='w') as tar:
        for name, data in sorted(objects.items()):
            dest = OUT / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    print(digest(archive.read_bytes()), archive)


if __name__ == '__main__':
    args = argparse.ArgumentParser()
    args.add_argument('--release', required=True)
    args.add_argument('--retain', type=Path, action='append', default=[])
    options = args.parse_args()
    build(options.release, subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip(), options.retain)
