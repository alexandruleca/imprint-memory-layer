// Bind only on loopback behind a trusted TLS terminator preserving Host.
import {createServer} from 'node:http';
import {readFile} from 'node:fs/promises';
import {serve, releases} from './gateway.mjs';

const env = {VIEWER_HOST: process.env.VIEWER_HOST, BUCKET_ORIGIN:'https://local.files.your-objectstorage.com'};
if (!env.VIEWER_HOST) throw Error('Set VIEWER_HOST to the exact public viewer suffix');
async function local(request) {
  const path = new URL(request.url).pathname;
  const [, , id, name] = path.split('/');
  return new Response(await readFile(new URL('.' + path,import.meta.url)),
    {headers:{'Content-Type': releases[id].files[name].mime}});
}
createServer(async (req,res) => {
  try {
    if (!req.url.startsWith('/') || /\/\.{1,2}(\/|$)|\\|%/.test(req.url.split('?')[0])) throw Error();
    const response = await serve(new Request('https://'+req.headers.host+req.url,{method:req.method}), env, local);
    res.writeHead(response.status,Object.fromEntries(response.headers));
    res.end(Buffer.from(await response.arrayBuffer()));
  } catch {
    res.writeHead(400).end();
  }
}).listen(Number(process.env.PORT || 8080),'127.0.0.1');
