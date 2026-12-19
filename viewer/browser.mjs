// Run from the repository root after make viewer-dist. The only TLS trust
// exception is the throwaway loopback proxy's exact public key.
import assert from 'node:assert/strict';
import {createHash, X509Certificate} from 'node:crypto';
import {execFileSync, spawn} from 'node:child_process';
import {once} from 'node:events';
import {createServer} from 'node:https';
import {request} from 'node:http';
import {connect} from 'node:net';
import {mkdtempSync, readFileSync, rmSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {createRequire} from 'node:module';
import {resolve} from 'node:path';
import {createInterface} from 'node:readline';
import {Device} from '../cmd/share/testdata/present-device.mjs';
import {serve, releases, current} from '../dist/viewer/gateway.mjs';

const external = process.env.LIVE_VIEWER === '1';
const dir = mkdtempSync(tmpdir() + '/viewer-browser-');
const {chromium} = createRequire(import.meta.url)(resolve(process.env.PLAYWRIGHT_PATH || 'imprint/ui/node_modules/playwright-core'));
const python = process.env.PYTHON || 'python3';
const relayName = 'sync.relay.example.com';
const port = Number(process.env.LOCAL_HTTPS_PORT || 19447);
const relayOrigin = 'https://' + relayName + ':' + port;
const suffix = external ? 'quentistaryo.com' : 'viewer.example.com:' + port;
const env = {VIEWER_HOST:suffix, BUCKET_ORIGIN:'https://test.nbg1.your-objectstorage.com'};
const children = [];
const recording = JSON.parse(readFileSync('cmd/share/testdata/presentation.json'));
const fixture = name => createHash('sha256').update('test-only external viewer ' + name).digest();
const device = new Device({linkKey:fixture('key'), proof:fixture('proof'), title:'Launch plan',
  files:recording.files, expiresAt:Math.floor(Date.now()/1000)+3600});
function address(id,key) {
  return execFileSync(python,['-c',
    'import sys;from imprint.public_link import external;print(external(*sys.argv[1:],None))',
    id,key,relayOrigin,suffix],{encoding:'utf8'}).trim();
}
const link = address(device.id,device.linkKey.toString('base64url'));
const viewer = new URL(link).hostname;
if (process.argv.includes('--hosts')) {
  console.log(viewer, viewer.replace('.'+suffix, '-p.'+suffix));
  rmSync(dir,{recursive:true});
  process.exit();
}
const paths = [];
let server, browser, mode = 'normal';
function child(command, args) {
  const proc = spawn(command,args,{stdio:['ignore','pipe','ignore']});
  children.push(proc);
  return proc;
}
async function waitFor(fn) {
  const end = Date.now() + 30000 * (Number(process.env.IMPRINT_TEST_TIME_SCALE) || (process.env.CI ? 3 : 1));
  while (Date.now() < end) {
    const result = await fn();
    if (result) return result;
    await new Promise(resolve => setTimeout(resolve,100));
  }
  throw Error('Condition timed out');
}
try {
  execFileSync('openssl',['req','-x509','-newkey','rsa:2048','-keyout',dir+'/key','-out',dir+'/cert',
    '-nodes','-days','1','-subj','/CN=viewer.example.com'],{stdio:'ignore'});
  const cert = readFileSync(dir+'/cert');
  const pin = createHash('sha256').update(new X509Certificate(cert).publicKey.export({format:'der',type:'spki'})).digest('base64');
  const api = port+1;
  if (!process.env.EXISTING_RELAY) child(process.env.RELAY || './build/imprint',['relay','--port',String(api),'--public-links','links.example.com',
    '--public-links-open','--public-links-api-origin',relayOrigin,'--public-links-viewer-host',suffix]);
  await waitFor(() => fetch('http://127.0.0.1:'+api+'/health').then(r=>r.ok,()=>false));
  const providerURL = 'ws://127.0.0.1:'+api+'/_share';
  await device.announce(providerURL);
  server = createServer({cert,key:readFileSync(dir+'/key')}, async (req,res) => {
    const host = req.headers.host;
    if (host === relayName+':'+port) {
      paths.push(req.url);
      if (mode !== 'normal') {
        res.writeHead(mode === 'redirect' ? 302 : 200, {
          'Access-Control-Allow-Origin':req.headers.origin, Location:'/malicious.js',
          'Content-Type': mode === 'html' ? 'text/html' : 'application/octet-stream',
        });
        res.end('<script>window.compromised = true</script>');
        return;
      }
      req.pipe(request({host:'127.0.0.1',port:api,path:req.url,headers:req.headers,method:req.method}, r => {
        res.writeHead(r.statusCode,r.headers); r.pipe(res);
      }));
      return;
    }
    const result = await serve(new Request('https://' + host + req.url),env,async request => {
      const file = new URL(request.url).pathname;
      const [, , id, name] = file.split('/');
      return new Response(readFileSync('dist/viewer'+file),{headers:{'Content-Type':releases[id].files[name].mime}});
    });
    res.writeHead(result.status,Object.fromEntries(result.headers));
    res.end(Buffer.from(await result.arrayBuffer()));
  });
  server.on('upgrade',(req,socket,head) => {
    paths.push(req.url);
    const upstream = connect(api,'127.0.0.1',() => {
      upstream.write('GET '+req.url+' HTTP/1.1\r\n'+Object.entries(req.headers).map(([k,v])=>k+': '+v).join('\r\n')+'\r\n\r\n');
      upstream.write(head); upstream.pipe(socket); socket.pipe(upstream);
    });
    socket.on('error',()=>upstream.destroy());
    upstream.on('error',()=>socket.destroy());
  });
  server.listen(port,'127.0.0.1');
  await once(server,'listening');
  browser = await chromium.launch({executablePath:process.env.CHROMIUM,
    args:['--no-proxy-server','--ignore-certificate-errors-spki-list='+pin,
      '--host-resolver-rules=MAP *.viewer.example.com 127.0.0.1, MAP '+relayName+' 127.0.0.1']});
  const context = await browser.newContext();
  if (external) {
    // The public staging origin talks to our loopback TLS proxy. Chromium
    // requires an explicit grant even when the certificate and CORS are valid.
    await context.grantPermissions(['local-network-access'], {origin: new URL(link).origin});
  }
  await context.addInitScript(() => {
    if (location.protocol === 'https:' && top === self) sessionStorage.setItem('imprint-presence', JSON.stringify({exact:true}));
  });
  const page = await context.newPage();
  const errors = [];
  const all = [];
  const delivered = [];
  page.on('response', r => {
    const url = new URL(r.url());
    if (url.hostname.endsWith('.' + suffix.split(':')[0]) && !r.fromServiceWorker() &&
        (url.pathname === '/' || url.pathname.startsWith('/.imprint/viewer/'))) {
      delivered.push(r.headers()['x-viewer-release']);
    }
  });
  page.on('pageerror',error=>errors.push(error.message));
  page.on('request',req=>all.push(req.url()));
  page.on('console',msg=>{if(msg.type()==='error') console.error(msg.text().split('#')[0].slice(0,160));});
  const response = await page.goto(link.replace('#v=2&key=', '#v=2&key=B').slice(0,-1));
  assert.equal(response.status(),200);
  assert.equal(response.headers()['x-viewer-release'],current);
  await page.waitForSelector('[data-state=address]');
  assert.equal(paths.length,0);
  for (mode of ['html','redirect','tamper']) {
    const before = paths.length;
    await page.goto('about:blank');
    await page.goto(link);
    await page.waitForSelector('[data-state=failed],[data-state=decrypt]');
    assert.ok(paths.slice(before).some(path => path.endsWith('/bundle')), 'test relay was not reached');
    assert.equal(page.frames().length,1);
    assert.equal(await page.evaluate(()=>window.compromised),undefined);
  }
  mode='normal';
  await page.reload();
  const frame = await waitFor(()=>page.frames().find(f=>f.url().endsWith('/index.html')));
  assert.equal(await frame.evaluate(()=>!!navigator.serviceWorker.controller),true);
  assert.equal(await frame.evaluate(()=>{try {return parent.location.hash;} catch {return 'isolated';}}),'isolated');
  await waitFor(()=>paths.some(s=>s.endsWith('/present')));
  device.onSnapshot = () => device.send([{k:'meta',name:'Alex',version:'v-demo0',base:recording.base},
    ...recording.events.slice(0,2).map(e=>({k:'rr',e}))],{key:true});
  device.present();
  await device.onSnapshot();
  const replica = await waitFor(()=>page.frames().find(f=>f.url().endsWith('/replica')));
  await replica.waitForSelector('.replayer-wrapper');
  if (!external) {
    const provider = child(python,['cmd/share/testdata/provider.py', providerURL]);
    const [line] = await once(createInterface({input:provider.stdout}),'line');
    const data = JSON.parse(line)['comment-page'];
    await page.goto(address(data.id,data.key));
    await page.click('#ic-comment');
    await page.fill('#ic-name','Visitor');
    await page.click('#ic-name-save');
    if (!await page.isVisible('#ic-text')) await page.click('#ic-whole');
    await page.fill('#ic-text','Test comment');
    await page.click('#ic-send');
    await page.waitForFunction(()=>document.querySelector('#ic-status')?.textContent.includes('Sent.'));
    assert.ok(paths.some(p=>p.endsWith('/comment')));
    assert.ok(all.every(s=>!s.includes(data.key)));
  }
  assert.ok(paths.every(path=>/^\/api\/public-links\/v2\/[a-z2-7]{24}\/(bundle|present|comment)$/.test(path)));
  assert.ok(all.every(s=>!s.includes(device.linkKey.toString('base64url'))));
  assert.ok(delivered.length >= 5 && delivered.every(v => v === current), 'unexpected viewer release');
  assert.deepEqual(errors,[]);
  console.log('PASS', external ? 'live viewer' : 'local viewer + Comments', 'tag, redirects, HTML, tamper, SW, isolation, WSS, replica');
} finally {
  if (browser) await browser.close();
  device.socket?.close();
  server?.close();
  for (const c of children) c.kill();
  rmSync(dir,{recursive:true,force:true});
}
