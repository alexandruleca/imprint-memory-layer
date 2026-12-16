// A late visitor follows the deck in their own live copy. The recording
// supplies the required rrweb snapshot for the alternative Exact view.
import {createHash} from 'node:crypto';
import {readFileSync} from 'node:fs';
import {Device} from './present-device.mjs';

const recording = JSON.parse(readFileSync(new URL('./presentation.json', import.meta.url), 'utf8'));
const secret = (label) => createHash('sha256').update('deck browser test: ' + label).digest();

export async function checkDeckFollow({browser, port, host, check, waitFor, status}) {
  const version = 'v-slides1';
  const file = {type: 'text/html', text: '<!doctype html><body><section id="one">Welcome</section>' +
    '<section id="two">Pricing</section><section id="three">Terms</section></body>'};
  const device = new Device({linkKey: secret('key'), proof: secret('proof'), files: {'index.html': file},
    title: 'Plans', kind: 'deck', version, expiresAt: Math.floor(Date.now() / 1000) + 3600});
  await device.announce('ws://127.0.0.1:' + port + '/_share');
  const label = device.id;
  const context = await browser.newContext({viewport: {width: 390, height: 844}});
  try {
    await waitFor('the deck link', async () => (await status(label + '.' + host, '/bundle')) === 200);
    let chapter = {k: 'chapter', title: 'Pricing', slide: 'two', t: Date.now()};
    const key = () => {
      const session = recording.events.slice(recording.joined);
      const delta = Date.now() - session[0].timestamp;
      return device.send([{k: 'meta', name: 'Alex', version, base: recording.base, page: 'index.html'},
        ...session.map((e) => ({k: 'rr', e: {...e, timestamp: e.timestamp + delta}})), chapter], {key: true});
    };
    device.onSnapshot = key;
    device.present();
    await key();
    const page = await context.newPage();
    await page.goto('http://' + label + '.' + host + '/#' + secret('key').toString('base64url'));
    const frame = await waitFor('the deck entry', async () => page.frames().find(
      (f) => f.url() === 'http://' + label + '-p.' + host + '/index.html'));
    const current = async () => frame.locator('section[data-imprint-slide="on"]').getAttribute('id');
    await frame.waitForSelector('#two[data-imprint-slide="on"]', {timeout: 15000});
    check('a visitor joining late starts on the shown slide', await current() === 'two');
    await page.click('#present-follow');
    await page.click('#slide-prev');
    await frame.waitForSelector('#one[data-imprint-slide="on"]');
    chapter = {k: 'chapter', title: 'Terms', slide: 'three', t: Date.now()};
    await device.send([chapter]);
    await page.waitForFunction(() => document.getElementById('present-chapter').textContent.includes('Terms'));
    check('Follow off leaves the visitor on their own slide', await current() === 'one');
    await page.click('#present-follow');
    await frame.waitForSelector('#three[data-imprint-slide="on"]');
    check('Follow on catches up to the presenter', await current() === 'three');
    chapter = {k: 'chapter', title: 'Terms', slide: 'two', t: Date.now()};
    await device.send([chapter]);
    await frame.waitForSelector('#two[data-imprint-slide="on"]');
    check('another slide with the same title follows by id', await current() === 'two');
  } finally {
    device.stop();
    device.socket.close();
    await context.close();
  }
}
