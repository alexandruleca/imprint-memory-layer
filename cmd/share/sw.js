'use strict';
// The service worker of a Public link's page origin (ADR 0412). It answers
// the page's requests for its own files from the Cache Storage the bootstrap
// filled, with the Artifact origin's policy, so pages that load or fetch
// their own files work as they do on the dashboard. The page itself and the
// bootstrap's script come from the relay; requests to other origins go out
// as the page's policy allows.
const CACHE = 'imprint-share';
// The CDNs an Artifact may load from: imprint/artifacts/files.py CDNS.
const CDNS = 'https://cdnjs.cloudflare.com https://cdn.jsdelivr.net https://unpkg.com ' +
  'https://fonts.googleapis.com https://fonts.gstatic.com';
const MEDIA = /^[a-z0-9][a-z0-9!#$&^_.+-]{0,126}\/[a-z0-9][a-z0-9!#$&^_.+-]{0,126}$/;
const RELAY_PATHS = new Set(['/', '/.imprint/bootstrap.js']);

const LABEL = self.location.hostname.split('.')[0];
const VIEWER = self.location.protocol + '//' + LABEL.replace(/-p$/, '') +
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

async function answer(request, url) {
  if (request.method !== 'GET' && request.method !== 'HEAD') {
    return refuse(405, 'Shared pages are read, never changed');
  }
  // /.imprint/ holds the bootstrap's own records, never a file of the page.
  const found = url.pathname.startsWith('/.imprint/') ? undefined
    : await (await caches.open(CACHE)).match(url.origin + url.pathname);
  if (!found) return refuse(404, 'Not found');
  return new Response(request.method === 'HEAD' ? null : found.body,
    {status: 200, headers: headers(found.headers.get('Content-Type'))});
}

self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', (event) => event.waitUntil(self.clients.claim()));
self.addEventListener('fetch', (event) => {
  const url = new URL(event.request.url);
  if (url.origin !== self.location.origin || RELAY_PATHS.has(url.pathname)) return;
  event.respondWith(answer(event.request, url));
});
