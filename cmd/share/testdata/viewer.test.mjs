import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {openLink, relayOrigin, roleOf} from '../address.mjs';

const vector = JSON.parse(readFileSync(new URL('./viewer-vector.json', import.meta.url)));
const {id, tag, relay, key} = vector;
const suffix = 'quentistaryo.com';
const viewer = 'https://v-' + id + '-' + tag + '.' + suffix;
const address = viewer + '/?r=' + encodeURIComponent(relay) + '#v=2&key=' + key;

test('external origin and capability bind the relay and canonical key before transport', async () => {
  const result = await openLink(new URL(address), suffix);
  assert.equal(result.page, viewer.replace('.quent', '-p.quent'));
  assert.equal(result.bundle, relay + '/api/public-links/v2/' + id + '/bundle');
  assert.equal(result.present, result.bundle.replace('https:', 'wss:').replace('bundle', 'present'));
  assert.equal(result.id, id);
  for (const bad of [address + 'x', address.slice(0,-1)+'9', address.replace(tag, 'a'.repeat(26)),
    address.replace('sync.', 'fake.'), address.replace('v=2', 'v=1'), address.replace('#', '&r=x#'),
    address.replace('#', '&unknown=x#'),address.replace(tag,tag+'-p'),address.replace(key,'B'+key.slice(1)),
    address.replace('.com/', '.com.evil/'), address.replace('#', '&title=bad%0Avalue#')]) {
    await assert.rejects(openLink(new URL(bad), suffix));
  }
  assert.throws(() => roleOf(viewer.slice(8)+'.evil',suffix));
});

test('public HTTPS origins have a single spelling', () => {
  assert.equal(relayOrigin('HTTPS://Sync.Example.COM:443/'), 'https://sync.example.com');
  assert.equal(relayOrigin('https://sync.example.com:8443'), 'https://sync.example.com:8443');
  for (const name of ['127.1','[::1]','home.local','a.localhost','user@a.com','a.com?','a.com#x',
    'a.com:65536','a.com:00','a.com/x','a.com.','a.com\n','a.com\\@b.com','x.0xFF','a.home.arpa']) {
    assert.throws(() => relayOrigin('https://' + name), name);
  }
});
