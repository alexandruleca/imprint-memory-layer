import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {serve, current, releases} from '../dist/viewer/gateway.mjs';

const suffix = 'quentistaryo.com';
const id = 'a'.repeat(24);
const label = 'v-' + id + '-' + 'b'.repeat(26);
const root = 'https://' + label + '.' + suffix + '/';
const page = root.replace(label, label + '-p');
const base = root + '?r=https%3A%2F%2Fsync.example.com%3A9443';
const pinned = '.imprint/viewer/' + current + '/';
const env = {VIEWER_HOST: suffix, BUCKET_ORIGIN: 'https://test.nbg1.your-objectstorage.com'};
function get(url, options = {}, fetcher) {
  return serve(new Request(url,options), env, fetcher || (async request => {
    assert.equal(request.headers.get('cookie'), null);
    assert.equal(request.headers.get('authorization'), null);
    assert.equal(request.redirect, 'manual');
    const key = request.url.split('/').pop();
    assert.equal(request.url, env.BUCKET_ORIGIN + '/releases/' + current + '/' + key);
    const file = releases[current].files[key];
    return new Response(readFileSync('dist/viewer/releases/' + current + '/' + key), {headers:{'Content-Type':file.mime}});
  }));
}

test('chat crawlers read escaped opt-out preview fields from the first HTML response', async () => {
  const title = 'Știință & <script>alert("x")</script>';
  const response = await get(base + '&title=' + encodeURIComponent(title) + '&description=Plan%20nou',
    {headers:{cookie:'secret', authorization:'secret'}});
  const html = await response.text();
  assert.equal(response.status, 200);
  assert.match(html,/property="og:title" content="Știință &amp; &lt;script&gt;/);
  assert.match(html,/name="twitter:description" content="Plan nou"/);
  assert.ok(!html.includes(title));
  assert.ok(!html.includes('secret'));
  assert.ok(html.includes(pinned + 'viewer.js'));
  assert.ok(response.headers.get('Content-Security-Policy').includes('connect-src https://sync.example.com:9443 wss://sync.example.com:9443;'));
  const generic = await get(base);
  assert.match(await generic.text(),/property="og:title" content="Shared with Istaryo"/);
  assert.equal((await get(base,{method:'HEAD'})).status,200);
});

test('roles and routes are closed and storage errors never proxy to a relay', async () => {
  let calls = 0;
  const fail = async () => { calls++; return Response.redirect('https://sync.example.com'); };
  for (const bad of [root,base+'&r=x',root+'?r=https://localhost',root+'viewer.js?x',root+'sw.js',
    root+pinned+'sw.js', page+pinned+'viewer.js',page+'?r=https://a.com',page+'/.imprint/secret',
    root+pinned+'%2fviewer.js',root+pinned+'constructor',root.replace(label,'random'),base.replace(suffix,suffix+'.evil')]) {
    assert.equal((await get(bad,{},fail)).status,404,bad);
  }
  assert.equal((await get(base,{method:'POST'},fail)).status,405);
  assert.equal(calls,0);
  assert.equal((await get(base,{},fail)).status,503);
  assert.equal(calls,1);
  assert.equal((await get(base,{},async () => new Response('forged',{headers:{'Content-Type':'text/html'}}))).status,503);
  for (const [role,host] of [['viewer',root],['page',page]]) {
    for (const key of Object.keys(releases[current].files)) {
      if (!releases[current].files[key].roles.includes(role) || key === 'viewer.html') continue;
      const response = await get(host+pinned+key);
      assert.equal(response.status,200,key);
      if (key === 'sw.js') assert.equal(response.headers.get('Service-Worker-Allowed'),'/');
      if (key==='bootstrap.html'||key==='replica') assert.ok(response.headers.get('Content-Security-Policy').includes('frame-ancestors '+root.slice(0,-1)));
    }
  }
});

test('two links and different relay origins reuse only the verified object', async () => {
  const values = new Map();
  const cache = {async match(k) {return values.get(k.url)?.clone();}, async put(k,v) {values.set(k.url,v);}};
  let calls = 0;
  async function load() {
    calls++;
    return new Response(readFileSync('dist/viewer/releases/' + current + '/viewer.html'), {headers:{'Content-Type':'text/html'}});
  }
  const first = await serve(new Request(base+'&title=Private&description=Notes'),env,load,cache);
  assert.match(await first.text(),/Private/);
  const next = await serve(new Request(base.replace(id,'b'.repeat(24)).replace('sync.','other.')),env,load,cache);
  assert.equal(next.headers.get('X-Viewer-Cache'),'HIT');
  assert.match(next.headers.get('Content-Security-Policy'),/other\.example/);
  assert.doesNotMatch(await next.text(),/Private|Notes/);
  assert.equal(calls,1);
});

test('the bootstrap, worker and replica stay on the selected release', async () => {
  const script = async name => (await get(page + pinned + name)).text();
  const bootstrap = await script('bootstrap.js');
  assert.ok(bootstrap.includes('/' + pinned + 'sw.js'));
  for (const name of ['bootstrap.html', 'replica']) {
    const html = await script(name);
    const dependencies = [...html.matchAll(/(?:src|href)="([^"]+)"/g)];
    assert.ok(dependencies.length);
    for (const [, path] of dependencies) {
      assert.ok(path.startsWith('/' + pinned), path);
      assert.equal((await get(page + path.slice(1))).status,200);
    }
  }
  assert.match((await get(page + pinned + 'sw.js')).headers.get('Cache-Control'), /no-store/);
  assert.match((await get(root + pinned + 'viewer.js')).headers.get('Cache-Control'), /immutable/);
  assert.equal((await get(page + pinned.replace(current,'missing') + 'sw.js')).status,404);
});
