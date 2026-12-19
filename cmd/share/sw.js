'use strict';
// The service worker of a Public link's page origin (ADR 0412). It answers
// the page's requests for its own files from the Cache Storage the bootstrap
// filled, with the Artifact origin's policy, so pages that load or fetch
// their own files work as they do on the dashboard. The page itself and the
// bootstrap's script come from the relay, as do the replica's files of a
// Presentation; requests to other origins go out as the page's policy allows.
//
// The page opens only in its viewer's frame: a navigation of any other kind,
// such as the page's address opened in a tab, gets a refusal, never the page
// without the viewer's banner. Once the link's expiry passes, the worker
// serves nothing more and removes the files and itself.
const CACHE = 'imprint-share';
const MANIFEST = '/.imprint/manifest';
// The CDNs an Artifact may load from: imprint/artifacts/files.py CDNS.
const CDNS = 'https://cdnjs.cloudflare.com https://cdn.jsdelivr.net https://unpkg.com ' +
  'https://fonts.googleapis.com https://fonts.gstatic.com';
const MEDIA = /^[a-z0-9][a-z0-9!#$&^_.+-]{0,126}\/[a-z0-9][a-z0-9!#$&^_.+-]{0,126}$/;
// The relay's own files: the bootstrap, and the replica of a Presentation
// (ADR 0418), which reads the files from the cache itself.
const RELAY_PATHS = new Set(['/', '/.imprint/bootstrap.js', '/.imprint/replica', '/.imprint/replica.js',
  '/.imprint/present.js', '/.imprint/rrweb-replay.js', '/.imprint/rrweb-replay.css']);
RELAY_PATHS.add('/.imprint/deck.js');
RELAY_PATHS.add('/.imprint/canvas.js');
RELAY_PATHS.add('/.imprint/pin.js'); // the pin tool the bootstrap adds to the pages (ADRs 0417, 0425)

const LABEL = self.location.hostname.split('.')[0];
const VIEWER = typeof ExternalViewer !== 'undefined' ? ExternalViewer.pairedViewer(self.location) : self.location.protocol + '//' + LABEL.replace(/-p$/, '') +
  self.location.hostname.slice(LABEL.length) + (self.location.port ? ':' + self.location.port : '');

// imprint/artifacts/origin.py policy() with this origin as the Version's
// folder, framed by the link's viewer alone, and the frame's own sandbox.
const POLICY = [
  "default-src 'none'",
  `script-src 'self' 'unsafe-inline' 'unsafe-eval' ${CDNS}`,
  `style-src 'self' 'unsafe-inline' ${CDNS}`,
  `font-src 'self' data: ${CDNS}`,
  `img-src 'self' data: blob: ${CDNS}`,
  "media-src 'self' data: blob:",
  "worker-src 'self' blob:",
  "connect-src 'self'",
  "form-action 'none'",
  "base-uri 'none'",
  `frame-ancestors ${VIEWER}`,
  'sandbox allow-scripts allow-same-origin',
].join('; ');

function headers(type) {
  let media = String(type || '').split(';')[0].trim().toLowerCase();
  if (!MEDIA.test(media)) media = 'application/octet-stream';
  if (media.startsWith('text/') || ['application/javascript', 'application/json', 'image/svg+xml'].includes(media)) {
    media += '; charset=utf-8';
  }
  return {
    'Content-Type': media,
    'Content-Security-Policy': POLICY,
    'X-Content-Type-Options': 'nosniff',
    'Referrer-Policy': 'no-referrer',
    'X-Robots-Tag': 'noindex, nofollow',
    'Cache-Control': 'no-store',
  };
}

function refuse(status, text) {
  return new Response(text + '\n', {status, headers: headers('text/plain')});
}

// expired is whether the files the bootstrap recorded may no longer be
// shown: past the expiry it recorded with them, in this browser's clock as
// the viewer corrected it by the relay's, or with no expiry recorded. With
// no record at all, the bootstrap may be filling the cache right now.
async function expired(cache) {
  const found = await cache.match(MANIFEST);
  if (!found) return false;
  let manifest = null;
  try {
    manifest = await found.json();
  } catch {
    manifest = null;
  }
  return !manifest || !Number.isFinite(manifest.expires) || Date.now() >= manifest.expires;
}

async function forget() {
  await caches.delete(CACHE);
  await self.registration.unregister();
}

async function answer(request, url) {
  if (request.method !== 'GET' && request.method !== 'HEAD') {
    return refuse(405, 'Shared pages are read, never changed');
  }
  const cache = await caches.open(CACHE);
  if (await expired(cache)) {
    await forget();
    return refuse(410, 'This link has expired');
  }
  // /.imprint/ holds the bootstrap's own records, never a file of the page.
  const found = url.pathname.startsWith('/.imprint/') ? undefined : await cache.match(url.origin + url.pathname);
  if (!found) return refuse(404, 'Not found');
  return new Response(request.method === 'HEAD' ? null : found.body,
    {status: 200, headers: headers(found.headers.get('Content-Type'))});
}

self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', (event) => event.waitUntil(self.clients.claim()));
self.addEventListener('fetch', (event) => {
  const request = event.request;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin || RELAY_PATHS.has(url.pathname)) return;
  // Retained releases have distinct paths, including for tabs open across updates.
  if (typeof ExternalViewer !== 'undefined' && url.pathname.startsWith('/.imprint/viewer/')) return;
  if (request.mode === 'navigate' && request.destination !== 'iframe') {
    event.respondWith(refuse(403, 'This page opens only inside its Public link'));
    return;
  }
  event.respondWith(answer(request, url));
});
