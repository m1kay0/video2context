import { spawn } from 'node:child_process';
import assert from 'node:assert/strict';
import { mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';

const [browser, origin, password, evidence] = process.argv.slice(2);
assert.equal(new URL(origin).hostname, '127.0.0.1');
const profile = await mkdtemp(join(tmpdir(), 'v2c-browser-'));
const chrome = spawn(browser, [
  '--headless=new', '--disable-gpu', '--disable-background-networking',
  '--disable-component-update', '--disable-sync', '--no-first-run',
  '--no-default-browser-check', '--no-proxy-server',
  '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1',
  '--remote-debugging-port=0', '--disable-dev-shm-usage',
  '--user-data-dir=' + profile, 'about:blank'
], { stdio: 'ignore' });
const exited = new Promise(resolve => { chrome.once('exit', resolve); chrome.once('error', resolve); });
let socket;
let sequence = 0;
const pending = new Map();

async function until(check, label) {
  for (let attempt = 0; attempt < 160; attempt++) {
    const value = await check();
    if (value) return value;
    await delay(50);
  }
  throw new Error('Timed out waiting for ' + label);
}
function command(method, params = {}) {
  const id = ++sequence;
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      pending.delete(id);
      reject(new Error('Timed out: ' + method));
    }, 5000);
    pending.set(id, response => {
      clearTimeout(timer);
      if (response.error) reject(new Error(response.error.message));
      else resolve(response.result);
    });
    socket.send(JSON.stringify({ id, method, params }));
  });
}
async function evaluate(expression) {
  const result = await command('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true });
  assert.equal(result.exceptionDetails, undefined, result.exceptionDetails?.text);
  return result.result.value;
}

try {
  const port = await until(async () => {
    try { return (await readFile(join(profile, 'DevToolsActivePort'), 'utf8')).split('\n')[0]; }
    catch (error) { if (error.code === 'ENOENT') return null; throw error; }
  }, 'Chromium debugging socket');
  const pages = await (await fetch('http://127.0.0.1:' + port + '/json/list')).json();
  socket = new WebSocket(pages.find(page => page.type === 'page').webSocketDebuggerUrl);
  await new Promise((resolve, reject) => {
    socket.addEventListener('open', resolve, { once: true });
    socket.addEventListener('error', reject, { once: true });
  });
  socket.addEventListener('message', event => {
    const response = JSON.parse(event.data);
    const callback = pending.get(response.id);
    if (callback) {
      pending.delete(response.id);
      callback(response);
    }
  });
  await command('Page.enable');
  await command('Emulation.setDeviceMetricsOverride', {
    width: 390, height: 844, deviceScaleFactor: 1, mobile: true
  });
  await command('Page.navigate', { url: origin });
  await until(() => evaluate("document.activeElement?.id === 'password'"), 'keyboard focus on password');
  assert.equal(await evaluate("document.querySelector('label[for=password]').textContent.trim().length > 0"), true);
  await evaluate(`document.querySelector('#password').value = ${JSON.stringify(password)};
                   document.querySelector('#login-form').requestSubmit()`);
  await until(() => evaluate("document.querySelector('#workspace')?.hidden === false"), 'authenticated workspace');
  assert.equal(await evaluate('document.documentElement.scrollWidth <= 390'), true);
  await evaluate(`(() => {
    const realFetch = window.fetch;
    window.lostResponse = false;
    window.fetch = async (...args) => {
      const result = await realFetch(...args);
      if (!window.lostResponse && args[0] === '/api/jobs' && args[1]?.method === 'POST') {
        window.lostResponse = true;
        throw Error('Simulated lost response');
      }
      return result;
    };
  })()`);
  const created = await evaluate(`(async () => {
    const src = document.querySelector('#file');
    const data = new DataTransfer();
    data.items.add(new File(['1\\n00:00:00,000 --> 00:00:02,000\\nLocal fixture\\n'], 'fixture.srt'));
    src.files = data.files;
    src.dispatchEvent(new Event('change'));
    document.querySelector('#submit').click();
    return true;
  })()`);
  assert.equal(created, true);
  await until(() => evaluate("window.lostResponse && !document.querySelector('#submit').disabled"), 'simulated lost response');
  await evaluate("document.querySelector('#submit').click()");
  await until(() => evaluate(`(async () => {
    const jobs = await (await fetch('/api/jobs')).json();
    return jobs.length === 1 && jobs[0]?.state === 'completed';
  })()`), 'real local job completion');
  await until(() => evaluate("document.querySelector('#delete-job')?.hidden === false"), 'visible delete control');
  await evaluate("window.confirm = () => true; document.querySelector('#delete-job').click()");
  await until(() => evaluate("fetch('/api/jobs').then(r => r.json()).then(jobs => jobs.length === 0)"), 'job deletion');
  await until(() => evaluate("!!navigator.serviceWorker.controller"), 'network-only service worker');
  assert.equal(await evaluate('caches.keys().then(keys => keys.length)'), 0);
  assert.equal(await evaluate("document.querySelector('link[rel=manifest]')?.getAttribute('href')"), '/manifest.webmanifest');
  await command('Page.setWebLifecycleState', { state: 'frozen' });
  await command('Page.setWebLifecycleState', { state: 'active' });
  assert.equal(await evaluate("document.querySelector('#workspace').hidden"), false);
  const manifest = await evaluate("fetch('/manifest.webmanifest').then(r => r.json())");
  assert.equal(manifest.display, 'standalone');
  assert.ok(manifest.icons.some(icon => icon.sizes === '192x192'));
  await command('Page.reload');
  await until(() => evaluate("document.querySelector('#workspace')?.hidden === false"), 'session restored after reload');
  await evaluate("fetch('/api/logout', {method:'POST', headers:{'X-V2C':'1'}})");
  assert.equal(await evaluate("fetch('/api/jobs').then(r => r.status)"), 401);
  await writeFile(evidence, '390px browser, focus, login, upload retry, deletion, PWA manifest and session lifecycle passed.', { flag: 'wx' });
} finally {
  socket?.close();
  chrome.kill();
  await exited;
  await rm(profile, { recursive: true, force: true, maxRetries: 10, retryDelay: 100 });
}
