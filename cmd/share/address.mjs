// Shared by the static gateway and the external edition of cmd/share.
// Validate the original spelling before URL can remove controls or paths.
export function relayOrigin(input) {
  if (typeof input !== 'string' || /[^\x21-\x7e]/.test(input)) throw Error('origin');
  const match = /^https:\/\/([a-z0-9.-]+)(?::([1-9]\d{0,4}))?\/?$/i.exec(input);
  if (!match) throw Error('origin');
  const [, raw, port] = match;
  const host = raw.toLowerCase();
  if (host.length > 226 || !/\.[a-z]{2,63}$/.test(host) ||
      /\.(localhost|local|internal|home|lan|corp|private|invalid|onion|alt|home\.arpa)$/.test(host) ||
      host.split('.').some(s => !/^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/.test(s) || s.startsWith('xn--')) ||
      Number(port) > 65535) throw Error('origin');
  return 'https://' + host + (port && port !== '443' ? ':' + port : '');
}

export function roleOf(host, suffix) {
  const label = host.split('.')[0];
  const matched = /^v-([a-z2-7]{24})-([a-z2-7]{26})(-p)?$/.exec(label);
  if (!matched || host !== label + '.' + suffix || suffix.split(':')[0].length > 197 ||
      relayOrigin('https://' + suffix) !== 'https://' + suffix) throw Error('host');
  const base = 'https://v-' + matched[1] + '-' + matched[2];
  return {id: matched[1], tag: matched[2], role: matched[3] ? 'page' : 'viewer',
    viewer: base + '.' + suffix, page: base + '-p.' + suffix};
}

// The public query is the only per-link input the gateway needs.
export function routing(url) {
  const params = url.searchParams;
  if (/%(?![0-9a-f]{2})/i.test(url.search) || url.search.includes('&&') || url.search.endsWith('&')) throw Error('query');
  for (const [k,v] of params) {
    if (!['r','title','description'].includes(k) || params.getAll(k).length !== 1 ||
        /[\x00-\x1f\x7f-\x9f\ufffd]/.test(v)) throw Error('query');
  }
  const title = params.get('title'), description = params.get('description');
  if (title !== null || description !== null) {
    if (!title?.trim() || !description?.trim() || [...title].length > 100 ||
        [...description].length > 200) throw Error('preview');
  }
  return {relay: relayOrigin(params.get('r')), title, description};
}

async function originTag(id, relay, key) {
  const prefix = new TextEncoder().encode(['istaryo-viewer-origin-v2', id, relay, ''].join('\0'));
  const hash = new Uint8Array(await crypto.subtle.digest('SHA-256', new Uint8Array([...prefix, ...key])));
  const alphabet = 'abcdefghijklmnopqrstuvwxyz234567';
  let bits = 0, pending = 0, tag = '';
  for (const byte of hash.slice(0, 16)) {
    pending = (pending << 8) | byte;
    bits += 8;
    while (bits >= 5) tag += alphabet[(pending >>> (bits -= 5)) & 31];
  }
  return tag + alphabet[(pending << (5 - bits)) & 31];
}

export async function openLink(url, suffix) {
  const {id, tag, role, page, viewer} = roleOf(url.host, suffix);
  const match = /^#v=2&key=([A-Za-z0-9_-]{42}[AEIMQUYcgkosw048])$/.exec(url.hash);
  if (!match || role !== 'viewer' || url.origin !== viewer || url.pathname !== '/' ||
      url.username || url.password) throw Error('capability');
  const {relay} = routing(url);
  const raw = Uint8Array.from(atob(match[1].replace(/-/g, '+').replace(/_/g, '/') + '='), c => c.charCodeAt(0));
  if (raw.length !== 32 || await originTag(id, relay, raw) !== tag) throw Error('capability');
  const api = relay + '/api/public-links/v2/' + id + '/';
  return {id, page, raw, bundle: api + 'bundle', comment: api + 'comment', present: 'wss:' + api.slice(6) + 'present'};
}

export function pairedViewer(location) {
  const match = roleOf(location.host, location.host.slice(location.host.indexOf('.') + 1));
  if (match.role !== 'page' || location.origin !== match.page) throw Error('page');
  return match.viewer;
}
