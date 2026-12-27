import assert from 'node:assert/strict';
import worker from './site_proxy.mjs';
const request=(path,init={})=>new Request('https://v2c.example'+path,init);
let res=await worker.fetch(request('/api/session'),{});
assert.equal(res.status,200);assert.equal((await res.json()).backend_connected,false);
res=await worker.fetch(request('/api/jobs'),{});
assert.equal(res.status,503);
res=await worker.fetch(request('/api/login',{method:'POST',headers:{Origin:'https://evil.example','X-V2C':'1'}}),{V2C_BACKEND_ORIGIN:'https://backend.example'});
assert.equal(res.status,403);
const seen=[];
globalThis.fetch=async (url,options)=>{
  seen.push({url,options});
  return new Response('{"ok":true}',{headers:{'Content-Type':'application/json','Set-Cookie':'v2c_session=token; Secure; HttpOnly; SameSite=Strict; Path=/'}});
};
res=await worker.fetch(request('/api/login',{method:'POST',headers:{Origin:'https://v2c.example','X-V2C':'1',Cookie:'host_cookie=secret; v2c_session=abc; other=private','Content-Type':'application/json'},body:'{}'}),{V2C_BACKEND_ORIGIN:'https://backend.example'});
assert.equal(res.status,200);
assert.equal(seen[0].options.headers.get('Cookie'),'v2c_session=abc');
assert.equal(seen[0].options.headers.get('Origin'),'https://backend.example');
assert.equal(seen[0].options.redirect,'manual');
assert.match(res.headers.get('Set-Cookie'),/^v2c_session=token/);
assert.equal(res.headers.get('Cache-Control'),'no-store');
globalThis.fetch=async()=>new Response(null,{status:302,headers:{Location:'https://evil.example'}});
res=await worker.fetch(request('/api/jobs'),{V2C_BACKEND_ORIGIN:'https://backend.example'});
assert.equal(res.status,502);
assert.equal(res.headers.get('Location'),null);
console.log('Cloud proxy tests passed');
const managed={V2C_BACKEND_ORIGIN:'https://backend.example',V2C_BACKEND_PASSWORD:'test-private-machine-key',V2C_OWNER_EMAIL:'owner@example.test'};
res=await worker.fetch(request('/api/session'),managed);
assert.equal(res.status,403);
res=await worker.fetch(request('/api/jobs',{headers:{'oai-authenticated-user-email':'other@example.test'}}),managed);
assert.equal(res.status,403);
let called=0;
globalThis.fetch=async (url,options)=>{
  called++;
  if(url.endsWith('/api/session'))return new Response('{"authenticated":false,"backend_connected":true}',{headers:{'Content-Type':'application/json'}});
  assert.equal(url,'https://backend.example/api/login');
  assert.equal(JSON.parse(options.body).password,'test-private-machine-key');
  return new Response('{"ok":true}',{headers:{'Set-Cookie':'v2c_session=secretcookie; Secure; HttpOnly; SameSite=Strict; Path=/'}});
};
res=await worker.fetch(request('/api/session',{headers:{'oai-authenticated-user-email':'owner@example.test'}}),managed);
assert.equal(called,2);
assert.equal(res.status,200);
assert.equal((await res.json()).authenticated,true);
assert.match(res.headers.get('Set-Cookie'),/^v2c_session=secretcookie/);
console.log('Owner-only automatic sign-in: passed');

const ownerHeaders = {Origin:'https://v2c.example','X-V2C':'1'};
const jobPath = '/api/jobs/' + 'a'.repeat(32);
const backend = {V2C_BACKEND_ORIGIN:'https://backend.example'};
let forwarded = 0;
globalThis.fetch = async (url, options) => {
  forwarded++;
  assert.equal(options.headers.get('Origin'), 'https://backend.example');
  return new Response('{"ok":true}');
};
assert.equal((await worker.fetch(request(jobPath, {method:'DELETE'}), backend)).status,403);
assert.equal((await worker.fetch(request('/api/session', {method:'DELETE',headers:ownerHeaders}), backend)).status,405);
assert.equal((await worker.fetch(request(jobPath, {method:'DELETE',headers:ownerHeaders}), backend)).status,200);
assert.equal(forwarded,1);
const cap = 95 * 1024 * 1024;
for (const [size, status] of [[cap-1,200],[cap,200],[cap+1,413]]) {
  const headers = {...ownerHeaders,'Content-Length':String(size)};
  assert.equal((await worker.fetch(request('/api/uploads',{method:'POST',headers}),backend)).status,status);
}
assert.equal(forwarded,3);

assert.equal((await worker.fetch(request(jobPath+'/usage', {method:'POST', body:'{}'}), backend)).status,403);
assert.equal((await worker.fetch(request(jobPath+'/usage',
  {method:'POST', headers:ownerHeaders, body:'{"billed_seconds":2}'}),backend)).status,200);
