import {createHash} from 'node:crypto';
import {Device} from './present-device.mjs';

const secret = label => createHash('sha256').update('canvas test: ' + label).digest();

export async function checkCanvasFollow({browser, port, host, check, waitFor, status}) {
  const version = 'v-canvas1';
  const screens = ['home', 'next'].map((id, i) => ({id, page:'Shop', title:id, file:id+'.html', x:i*400, y:0, width:320, height:540}));
  const files = {'index.html': {type:'text/html', text:'Shop'},
    'board.json': {type:'application/json', text:JSON.stringify({screens})}};
  for (const s of screens) files[s.file] = {type:'text/html', text:'<h1>'+s.title+'</h1>'};
  const device = new Device({linkKey:secret('key'), proof:secret('proof'), files, title:'Shop',
    kind:'canvas', version, expiresAt:Math.floor(Date.now()/1000)+3600});
  await device.announce('ws://127.0.0.1:' + port + '/_share');
  const context = await browser.newContext({viewport:{width:390,height:844}});
  try {
    await waitFor('the canvas link', async () => (await status(device.id + '.' + host, '/bundle')) === 200);
    let view = {page:'home', screen:'next', x:0, y:0, width:390, height:620};
    const key = () => device.send([{k:'meta', name:'Alex', version, base:'https://artifact.invalid/', page:'board.json'},
      {k:'canvas', view}], {key:true});
    device.onSnapshot = key;
    device.present();
    await key();
    const page = await context.newPage();
    page.setDefaultTimeout(15000);
    await page.goto('http://' + device.id + '.' + host + '/#' + secret('key').toString('base64url'));
    await page.locator('.canvas-alone iframe[title="next"]').waitFor();
    check('a late visitor follows the open canvas screen', !await page.isVisible('#present-exact'));
    view = {...view, screen:null};
    await device.send([{k:'canvas', view}]);
    const world = page.locator('.canvas-world [data-screen="home"]');
    await world.waitFor();
    const before = (await world.boundingBox()).x;
    view = {...view, x:200};
    await device.send([{k:'canvas', view}]);
    await waitFor('the board follows a pan', async () => (await world.boundingBox()).x < before - 30);
    await page.click('#present-follow');
    view = {...view, screen:'home'};
    await device.send([{k:'canvas', view}, {k:'chapter', title:'Return', t:Date.now()}]);
    await page.waitForFunction(() => document.getElementById('present-chapter').textContent.includes('Return'));
    check('Follow off leaves the board alone', await world.isVisible());
    await page.click('#present-follow');
    await page.locator('.canvas-alone iframe[title="home"]').waitFor();
  } finally {
    device.stop();
    device.socket.close();
    await context.close();
  }
}
