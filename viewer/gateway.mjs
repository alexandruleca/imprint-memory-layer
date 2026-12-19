// The exporter prepends address.mjs and the trusted release manifests.
// No request-derived host, path, headers or query reach Object Storage.
const cdns = 'https://cdnjs.cloudflare.com https://cdn.jsdelivr.net https://unpkg.com https://fonts.googleapis.com https://fonts.gstatic.com';
const baseHeaders = {
  'Cache-Control': 'no-store, no-transform',
  'Referrer-Policy': 'no-referrer',
  'X-Robots-Tag': 'noindex, nofollow',
  'X-Content-Type-Options': 'nosniff',
  'Permissions-Policy': 'camera=(), microphone=(), geolocation=(), payment=(), usb=()',
  'Content-Security-Policy': "default-src 'none'; frame-ancestors 'none'",
};
function refuse(status) {
  return new Response(null, {status, headers: baseHeaders});
}

function select(request, env) {
  const url = new URL(request.url);
  if (url.protocol !== 'https:' || url.username || url.password || url.hash) throw Error();
  const role = roleOf(url.host, env.VIEWER_HOST);
  const viewer = role.role === 'viewer';
  let release = current, key;
  if (url.pathname === '/') key = viewer ? 'viewer.html' : 'bootstrap.html';
  else if (url.pathname === '/sw.js') key = 'sw.js';
  else {
    const m = /^\/\.imprint\/viewer\/([A-Za-z0-9._-]+)\/([A-Za-z0-9.-]+)$/.exec(url.pathname);
    if (!m || m[2] === 'viewer.html') throw Error();
    [, release, key] = m;
  }
  if (!Object.hasOwn(releases, release)) throw Error();
  const files = releases[release].files;
  if (!Object.hasOwn(files, key) || !files[key].roles.includes(role.role)) throw Error();
  const params = key === 'viewer.html' ? routing(url) : null;
  if (!params && url.href.includes('?')) throw Error();
  return {role, params, release, key, file: files[key]};
}

function security({role, params, release, key, file}) {
  const headers = {...baseHeaders, 'Content-Type': file.mime};
  const common = "default-src 'none'; base-uri 'none'; object-src 'none'; form-action 'none'; ";
  const prefix = role.page + '/.imprint/viewer/' + release + '/';
  if (role.role === 'viewer') {
    headers['X-Frame-Options'] = 'DENY';
    headers['Cross-Origin-Opener-Policy'] = 'same-origin';
    if (params) headers['Content-Security-Policy'] = common +
      "script-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; img-src 'self' data:; " +
      'connect-src ' + params.relay + ' wss:' + params.relay.slice(6) + '; frame-src ' + role.page + ';';
  } else if (key === 'bootstrap.html') {
    headers['Content-Security-Policy'] = common + "worker-src 'self'; script-src " + prefix + 'bootstrap.js; frame-ancestors ' + role.viewer;
  } else if (key === 'replica') {
    headers['Content-Security-Policy'] = common + 'script-src ' +
      ['rrweb-replay.js','present.js','replica.js'].map(name => prefix + name).join(' ') +
      "; style-src 'self' 'unsafe-inline' blob: " + cdns + "; font-src 'self' data: blob: " + cdns +
      "; img-src 'self' data: blob: " + cdns + "; media-src 'self' data: blob:; frame-ancestors " + role.viewer +
      '; sandbox allow-scripts allow-same-origin';
  } else if (key === 'sw.js') {
    headers['Service-Worker-Allowed'] = '/';
  }
  if (file.immutable) {
    headers['Cross-Origin-Resource-Policy'] = 'same-origin';
    headers['Cache-Control'] = 'public, max-age=31536000, immutable, no-transform';
  }
  return headers;
}

function escapeText(text) {
  return text.replace(/[&<>"']/g, c => ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]));
}

function viewerHTML(bytes, params, host) {
  // One pass. Replacement text cannot become another placeholder or markup.
  const text = new TextDecoder().decode(bytes);
  const replacements = {
    'Shared with Istaryo': params.title,
    'Open a shared Artifact in your browser with Istaryo.': params.description,
  };
  return text.replace(/Shared with Istaryo|Open a shared Artifact in your browser with Istaryo\./g,
    value => escapeText(replacements[value] || value))
    .replace('<head>', '<head><meta name="viewer-host" content="' + host + '">');
}

async function verified(response, file) {
  if (response.status !== 200 || response.redirected ||
      response.headers.get('Content-Type')?.split(';')[0] !== file.mime.split(';')[0]) throw Error();
  const reader = response.body.getReader();
  const bytes = new Uint8Array(file.size);
  let length = 0;
  for (;;) {
    const {value, done} = await reader.read();
    if (done) break;
    if (length + value.length > bytes.length) {
      await reader.cancel();
      throw Error();
    }
    bytes.set(value, length);
    length += value.length;
  }
  const digest = new Uint8Array(await crypto.subtle.digest('SHA-256', bytes));
  if (length !== file.size || Array.from(digest, b => b.toString(16).padStart(2,'0')).join('') !== file.sha256) throw Error();
  return bytes;
}

async function object(route, env, load, cache, ctx) {
  const {key, file, release} = route;
  const path = '/releases/' + release + '/' + key;
  // A common per-zone key across links, with no visitor data. Only cache
  // verified bytes. Never put the assembled response or its CSP here.
  const cacheKey = new Request('https://viewer-cache.' + env.VIEWER_HOST + path + '/' + file.sha256);
  if (cache) {
    const hit = await cache.match(cacheKey).catch(() => undefined);
    if (hit) return {bytes: await verified(hit, file), result: 'HIT'};
  }
  if (!/^https:\/\/[a-z0-9][a-z0-9-]{1,61}[a-z0-9]\.[a-z0-9-]+\.your-objectstorage\.com$/.test(env.BUCKET_ORIGIN)) throw Error();
  const upstream = await load(new Request(env.BUCKET_ORIGIN + path, {redirect:'manual', credentials:'omit'}));
  const bytes = await verified(upstream, file);
  if (cache) {
    const write = cache.put(cacheKey, new Response(bytes, {headers: {
      'Content-Type': file.mime, 'Cache-Control':'public, max-age=31536000, immutable, no-transform',
    }})).catch(() => undefined);
    if (ctx) ctx.waitUntil(write);
    else await write;
  }
  return {bytes, result: cache ? 'MISS' : 'BYPASS'};
}

export async function serve(request, env, load, cache, ctx) {
  let route;
  try {
    route = select(request, env);
  } catch {
    return refuse(404);
  }
  if (!['GET','HEAD'].includes(request.method)) return refuse(405);
  try {
    const {bytes, result} = await object(route, env, load, cache, ctx);
    const headers = security(route);
    headers['X-Viewer-Cache'] = result;
    headers['X-Viewer-Release'] = route.release;
    const body = route.params ? viewerHTML(bytes, route.params, env.VIEWER_HOST) : bytes;
    return new Response(request.method === 'HEAD' ? null : body, {headers});
  } catch {
    return refuse(503);
  }
}

export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);
    const [label, ...suffix] = url.host.split('.');
    if (env.LEGACY === 'on' && suffix.join('.') === env.VIEWER_HOST &&
        /^[a-z2-7]{24}(-p)?$/.test(label)) return fetch(request);
    return serve(request, env, fetch, caches.default, ctx);
  },
};
