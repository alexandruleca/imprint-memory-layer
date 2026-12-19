// Run the exact deployed entry point. Replace only the HTTPS origin.
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {test} = require('node:test');
const {Miniflare, Response} = require('miniflare');

test('workerd shares verified files across links and fails closed on a cold miss', async t => {
  const {current, releases} = await import('../dist/viewer/gateway.mjs');
  const suffix = 'quentistaryo.com';
  const bucket = 'https://test.nbg1.your-objectstorage.com';
  const root = 'https://v-' + 'a'.repeat(24) + '-' + 'b'.repeat(26) + '.' + suffix + '/';
  let loads = 0, down = false;
  const worker = new Miniflare({
    cf: false, modules: true, scriptPath: 'dist/viewer/worker.mjs', compatibilityDate: '2026-01-01',
    bindings: {VIEWER_HOST: suffix, BUCKET_ORIGIN: bucket, LEGACY: 'off'},
    async outboundService(request) {
      loads++;
      if (down) return new Response('', {status:500});
      const path = new URL(request.url).pathname;
      const name = path.split('/').pop();
      assert.equal(request.url, bucket + '/releases/' + current + '/' + name);
      assert(!request.headers.has('cookie') && !request.headers.has('authorization'));
      return new Response(readFileSync('dist/viewer' + path),
        {headers:{'Content-Type': releases[current].files[name].mime}});
    },
  });
  t.after(() => worker.dispose());
  async function fetch(url, options) {
    const response = await worker.dispatchFetch(url, options);
    const text = await response.text();
    if (response.headers.get('x-viewer-cache') === 'MISS') {
      const cache = (await worker.getCaches()).default;
      const name = new URL(url).pathname.split('/').pop() || 'viewer.html';
      const key = 'https://viewer-cache.' + suffix + '/releases/' + current + '/' +
        name + '/' + releases[current].files[name].sha256;
      const deadline = Date.now() + 5000;
      while (!await cache.match(key)) {
        assert(Date.now() < deadline, 'cache write timed out');
        await new Promise(resolve => setTimeout(resolve, 20));
      }
    }
    return {text, status:response.status, headers:response.headers};
  }
  const query = '?r=https%3A%2F%2Fsync.relay.example.com';
  const first = await fetch(root + query + '&title=Notes&description=Plan',
    {headers:{cookie:'secret', authorization:'secret'}});
  assert.equal(first.headers.get('x-viewer-cache'), 'MISS');
  assert.match(first.text, /Notes/);
  down = true;
  const next = await fetch(root.replace('v-a','v-c') + query.replace('sync','other'));
  assert.equal(next.headers.get('x-viewer-cache'), 'HIT');
  assert.match(next.headers.get('content-security-policy'), /other\.relay/);
  assert.doesNotMatch(next.text, /Notes/);
  assert.equal(loads, 1);
  const url = root + '.imprint/viewer/' + current + '/viewer.js';
  assert.equal((await fetch(url)).status, 503);
  down = false;
  assert.equal((await fetch(url)).headers.get('x-viewer-cache'), 'MISS');
  assert.equal((await fetch(url.replace('v-a','v-d'))).headers.get('x-viewer-cache'), 'HIT');
  assert.equal(loads, 3);
});
