'use strict';

const $ = id => document.getElementById(id);
const text = (id, value) => { $(id).textContent = value ?? ''; };
const show = (id, yes) => { $(id).hidden = !yes; };
const states = {
  queued: 'В очереди', running: 'Обработка на сервере', cancelling: 'Остановка',
  cancelled: 'Отменено', interrupted: 'Прервано', failed: 'Ошибка',
  partial: 'Частично готово', completed: 'Готово'
};
const docNames = {
  'notes.md': 'Ключевые фрагменты (извлечённые из видео)',
  'transcript.txt': 'Расшифровка с таймкодами',
  'resources.md': 'Найденные ресурсы по темам (предварительная классификация)',
  'full.md': 'Полный контекст'
};
const docLabels = {
  'notes.md': 'Конспект', 'transcript.txt': 'Расшифровка',
  'resources.md': 'Ресурсы', 'full.md': 'Контекст'
};
const active = new Set(['queued', 'running', 'cancelling']);
const done = new Set(['completed', 'partial']);
const DEFAULT_UPLOAD_LIMIT = 95 * 1024 * 1024;
let uploadLimit = DEFAULT_UPLOAD_LIMIT;
let pendingSubmission = null;
let jobs = [], current = null, loaded = null, polling = false, selectedFile = null, backendConnected = true;
let docGeneration = 0, detailGeneration = 0, pollTimer = null, pollAgain = false;

function time(ms) {
  const s = Math.max(0, Math.floor(Number(ms || 0) / 1000));
  return [Math.floor(s / 60), s % 60].map(x => String(x).padStart(2, '0')).join(':');
}
function connection(online) {
  const el = $('connection');
  el.classList.toggle('online', online);
  el.classList.toggle('offline', !online);
  text('connection', online ? 'Сервер подключён' : 'Нет связи');
}
async function api(path, method = 'GET', body = null, headers = {}) {
  const res = await fetch('/api/' + path, {
    method,
    headers: {
      'X-V2C': '1',
      ...headers,
      ...(body && !(body instanceof Blob) ? { 'Content-Type': 'application/json' } : {})
    },
    body: body === null ? null : body instanceof Blob ? body : JSON.stringify(body),
    cache: 'no-store',
    credentials: 'same-origin'
  });
  if (!res.ok) {
    let message = 'Ошибка сервера ' + res.status;
    try { message = (await res.json()).error || message; } catch {}
    if (res.status === 401 && path !== 'login') {
      sessionLost();
    }
    const error = Error(message);
    error.status = res.status;
    throw error;
  }
  return res.headers.get('Content-Type')?.includes('application/json') ? res.json() : res.text();
}
function notice(message) {
  text('notice', message);
  show('notice', !!message);
}
function formStatus(message) {
  text('create-status', message);
  show('create-status', !!message);
}
function sessionLost() {
  pendingSubmission = null;
  current = null;
  loaded = null;
  jobs = [];
  docGeneration++;
  detailGeneration++;
  clearTimeout(pollTimer);
  $('jobs').replaceChildren();
  $('video').removeAttribute('src');
  $('video').load();
  $('frames').replaceChildren();
  text('doc', '');
  text('project-title', '');
  show('workspace', false);
  show('boot', false);
  show('login', true);
  $('password').focus();
}
function readProjectHash() {
  const match = /^#project-([a-f0-9]{32})$/.exec(location.hash);
  return match?.[1] || null;
}
function replaceHash(value) {
  window.history.replaceState(null, '', location.pathname + location.search + value);
}
function uploadLimitLabel() {
  const size = uploadLimit / (1024 * 1024);
  return size.toLocaleString('ru-RU', {maximumFractionDigits: 2}) + ' МБ';
}
function uploadHint() {
  return 'До ' + uploadLimitLabel();
}
function updateUploadLimit(value) {
  uploadLimit = Number.isSafeInteger(value) && value > 0
    ? Math.min(value, DEFAULT_UPLOAD_LIMIT)
    : DEFAULT_UPLOAD_LIMIT;
  if (!selectedFile) text('file-name', uploadHint());
}
let ownerManaged = false;
function availability(connected) {
  backendConnected = connected;
  $('submit').disabled = !connected;
  $('file').disabled = !connected;
  $('search').disabled = !connected;
  show('logout', connected && !ownerManaged);
  show('reconnect', !connected);
  $('server-note').classList.toggle('unavailable', !connected);
  text('server-note-title', connected ? 'Обработка на сервере' : 'Сервер обработки не подключён');
  text('server-note-message', connected
    ? 'Ничего не нужно устанавливать. Задачи выполняются удалённо и не требуют мощности вашего компьютера.'
    : 'Интерфейс сайта доступен, но запуск анализа пока невозможен. Для обработки требуется подключить сервер.');
}
function backendUnavailable() {
  clearTimeout(pollTimer);
  jobs = [];
  availability(false);
  show('boot', false);
  show('login', false);
  show('workspace', true);
  home(false);
  text('connection', 'Сервер не подключён');
  $('connection').classList.remove('online');
  $('connection').classList.add('offline');
  notice('Сервер обработки не подключён. Вставить ссылку можно, но запустить анализ пока нельзя.');
}
async function enter() {
  availability(true);
  show('boot', false);
  show('login', false);
  show('workspace', true);
  const last = readProjectHash();
  home(false);
  await poll();
  if (last && jobs.some(j => j.id === last)) await open(last, false);
  else replaceHash('');
}
async function boot() {
  show('boot', true);
  show('login', false);
  show('workspace', false);
  show('retry', false);
  text('boot-title', 'Подключаемся к серверу…');
  text('boot-message', 'Если сервер был неактивен, подключение может занять больше времени.');
  try {
    const s = await api('session');
    ownerManaged = s.owner_managed === true;
    updateUploadLimit(s.max_upload_bytes);
    if (s.backend_connected === false) backendUnavailable();
    else if (s.authenticated) await enter();
    else {
      show('boot', false);
      show('login', true);
      $('password').focus();
    }
  } catch (e) {
    show('retry', true);
    text('boot-title', 'Сервер недоступен');
    text('boot-message', 'Не удалось подключиться. Попробуйте снова.');
  }
}
$('retry').onclick = boot;
$('reconnect').onclick = boot;
$('login-form').onsubmit = async e => {
  e.preventDefault();
  text('login-error', '');
  $('login-submit').disabled = true;
  try {
    await api('login', 'POST', { password: $('password').value });
    $('password').value = '';
    await enter();
  } catch (err) {
    text('login-error', err.message);
  } finally { $('login-submit').disabled = false; }
};
$('logout').onclick = async () => {
  try {
    await api('logout', 'POST', {});
    replaceHash('');
    sessionLost();
  } catch (e) { notice(e.message); }
};

function home(updateHash = true, scroll = false) {
  current = null;
  loaded = null;
  detailGeneration++;
  docGeneration++;
  $('video').removeAttribute('src');
  $('video').load();
  $('frames').replaceChildren();
  show('create', true);
  show('project', false);
  notice(backendConnected ? '' : 'Сервер обработки не подключён. Вставить ссылку можно, но запустить анализ пока нельзя.');
  if (updateHash) replaceHash('');
  renderJobs();
  if (scroll) window.scrollTo({ top: 0, behavior: 'smooth' });
}
$('new').onclick = () => home(true, true);
$('back-home').onclick = () => home(true, true);
$('brand-home').onclick = e => { e.preventDefault(); home(true, true); };
$('library-link').onclick = () => $('library').scrollIntoView({ behavior: 'smooth', block: 'start' });

function renderJobs() {
  const q = $('search').value.trim().toLowerCase();
  const list = $('jobs');
  const filtered = jobs.filter(j => ((j.title || '') + ' ' + (j.source || '')).toLowerCase().includes(q));
  list.replaceChildren();
  text('job-count', backendConnected ? jobs.length : '—');
  text('nav-count', backendConnected ? jobs.length : '—');
  if (!backendConnected) {
    show('library-empty', true);
    $('library-empty').querySelector('strong').textContent = 'Библиотека недоступна';
    $('library-empty').querySelector('p').textContent = 'Подключите сервер обработки, чтобы открыть проекты и результаты.';
    return;
  }
  show('library-empty', !filtered.length);
  if (!filtered.length) {
    $('library-empty').querySelector('strong').textContent = jobs.length ? 'Ничего не найдено' : 'Пока нет обработанных видео';
    $('library-empty').querySelector('p').textContent = jobs.length ? 'Попробуйте другой запрос.' : 'Добавьте первую ссылку, и проект появится здесь.';
  }
  for (const j of filtered) {
    const b = document.createElement('button');
    const title = document.createElement('span');
    const state = document.createElement('small');
    b.type = 'button';
    b.className = 'job';
    b.dataset.state = j.state;
    b.classList.toggle('active', j.id === current);
    title.className = 'job-title';
    title.textContent = j.title || j.source || 'Видео';
    state.className = 'job-state';
    state.textContent = states[j.state] || j.state;
    b.append(title, state);
    b.onclick = () => open(j.id);
    list.append(b);
  }
}
$('search').oninput = renderJobs;
function updateSource() {
  if ($('url').value) {
    selectedFile = null;
    $('file').value = '';
    text('file-name', uploadHint());
  }
  let yt = false;
  try {
    yt = ['youtube.com','www.youtube.com','m.youtube.com','music.youtube.com','youtu.be'].includes(new URL($('url').value.trim()).hostname);
  } catch {}
  show('caps-row', yt);
  if (!yt) $('caps').checked = false;
  text('submit-label', selectedFile ? 'Загрузить и анализировать' : 'Анализировать видео');
}
$('url').oninput = () => { updateSource(); text('create-error',''); };
$('file').onchange = () => {
  selectedFile = $('file').files[0] || null;
  if (selectedFile) {
    $('url').value = '';
    text('file-name', selectedFile.name);
  } else text('file-name', uploadHint());
  updateSource();
  text('create-error', selectedFile && selectedFile.size > uploadLimit
    ? 'Файл превышает лимит ' + uploadLimitLabel() + '.' : '');
};
$('paste').onclick = async () => {
  try {
    $('url').value = await navigator.clipboard.readText();
    updateSource();
    $('url').focus();
  } catch { $('url').focus(); }
};
function validUrl(url) {
  try { return ['http:', 'https:'].includes(new URL(url).protocol); }
  catch { return false; }
}
$('create-form').onsubmit = async e => {
  e.preventDefault();
  text('create-error','');
  formStatus('');
  if (!backendConnected) { text('create-error','Сервер обработки не подключён.'); return; }
  const url = $('url').value.trim();
  if (!url && !selectedFile) { text('create-error','Добавьте ссылку или выберите файл.'); $('url').focus(); return; }
  if (!selectedFile && !validUrl(url)) { text('create-error','Введите корректную ссылку на видео.'); $('url').focus(); return; }
  if (selectedFile && selectedFile.size > uploadLimit) { text('create-error','Файл превышает лимит ' + uploadLimitLabel() + '.'); return; }
  $('submit').disabled = true;
  try {
    let source = {url};
    if (selectedFile) {
      formStatus('Загружаем файл на сервер…');
      const f = await api('uploads', 'POST', selectedFile, {'X-Filename': encodeURIComponent(selectedFile.name)});
      source = {upload: f.id};
    }
    formStatus('Отправляем задачу на сервер…');
    const options = {
      ...source,
      mode: $('mode').value,
      model: $('model').value,
      language: $('lang').value,
      ocr_lang: $('ocr').value,
      captions_only: $('caps').checked,
      refresh: $('refresh').checked
    };
    const signature = JSON.stringify(options);
    if (pendingSubmission?.signature !== signature) {
      pendingSubmission = {signature, id: crypto.randomUUID()};
    }
    const j = await api('jobs', 'POST', {...options, request_id: pendingSubmission.id});
    pendingSubmission = null;
    formStatus('');
    await open(j.id);
    if (j.reused) notice('Открыт ранее созданный проект. Повторный анализ не запускался.');
    await poll();
  } catch (err) {
    if (err.status >= 400 && err.status < 500 && err.status !== 429) pendingSubmission = null;
    text('create-error', err.message);
    formStatus('');
  } finally { $('submit').disabled = !backendConnected; }
};

async function open(id, updateHash = true) {
  current = id;
  loaded = null;
  docGeneration++;
  detailGeneration++;
  if (updateHash) replaceHash('#project-' + id);
  show('create', false);
  show('project', true);
  show('results', false);
  show('download', false);
  show('cancel', false);
  show('delete-job', false);
  show('progress', false);
  notice('');
  text('project-title','Загрузка…');
  text('source','');
  text('error','');
  text('status','Загрузка…');
  text('stage','');
  $('video').removeAttribute('src');
  $('video').load();
  $('frames').replaceChildren();
  window.scrollTo({top: 0});
  renderJobs();
  try { await refresh(); } catch (e) { notice(e.message); }
}
async function refresh() {
  if (!current) return;
  const id = current, gen = ++detailGeneration;
  const j = await api('jobs/' + id);
  if (current !== id || gen !== detailGeneration) return;
  text('project-title', j.title);
  text('source', j.source);
  text('status', states[j.state] || j.state);
  text('stage', j.stage || '');
  text('error', j.error || '');
  show('cancel', active.has(j.state));
  show('delete-job', true);
  show('progress', active.has(j.state));
  if (j.total > 0) {
    $('progress').max = j.total;
    $('progress').value = Math.max(0, Math.min(j.completed, j.total));
  } else $('progress').removeAttribute('value');
  if (done.has(j.state)) {
    show('results', true);
    show('download', true);
    $('download').href = '/api/jobs/' + id + '/export';
    if (loaded !== id + ':' + j.seq) {
      loaded = id + ':' + j.seq;
      try { await renderResult(j, id); }
      catch (err) { if (current === id) { loaded = null; throw err; } }
    }
  }
}
function renderTabs(files) {
  // Select documents actually advertised by the API, not unimplemented placeholders.
  const allowed = new Set(files || Object.keys(docNames));
  const names = Object.keys(docNames).filter(n => allowed.has(n));
  const tabs = $('tabs');
  tabs.replaceChildren();
  for (const name of names) {
    const b = document.createElement('button');
    b.type = 'button';
    b.dataset.doc = name;
    b.textContent = docLabels[name] || name;
    b.onclick = () => loadDoc(name);
    tabs.append(b);
  }
  return names.includes('notes.md') ? 'notes.md' : names[0];
}
async function renderResult(j, id) {
  const box = $('metrics');
  box.replaceChildren();
  for (const [label, value] of [
    ['Видео',time(j.duration_ms)],
    ['Обработка',Number.isFinite(j.metrics?.elapsed_s) ? j.metrics.elapsed_s.toFixed(1)+' с' : '—'],
    ['Кадры',String(j.metrics?.frames_saved ?? 0)]
  ]) {
    const item = document.createElement('div'), v = document.createElement('strong'), l = document.createElement('small');
    item.className = 'metric'; v.textContent = value; l.textContent = label;
    item.append(v,l); box.append(item);
  }
  const warning = (j.warnings || []).join('\n');
  text('warnings', warning);
  show('warnings', !!warning);
  show('video', j.has_media);
  show('no-media', !j.has_media);
  if (j.has_media) $('video').src = '/api/jobs/' + id + '/media';
  const first = renderTabs(j.documents);
  if (first) await loadDoc(first);
  else { text('doc-title','Документы'); text('doc','Документы недоступны.'); }
  if (current !== id) return;
  const frames = await api('jobs/' + id + '/frames');
  if (current !== id) return;
  $('frames').replaceChildren();
  show('no-frames', !frames.length);
  for (const ms of frames.slice(0,100)) {
    const fig = document.createElement('figure'), img = document.createElement('img'), caption = document.createElement('figcaption');
    img.loading = 'lazy'; img.alt = 'Кадр ' + time(ms);
    img.src = '/api/jobs/' + id + '/frames/' + ms;
    caption.textContent = time(ms);
    fig.append(img,caption);
    $('frames').append(fig);
  }
}
async function loadDoc(name) {
  const id = current, gen = ++docGeneration;
  if (!id) return;
  text('doc-title', docNames[name] || name);
  text('doc','Загрузка…');
  document.querySelectorAll('[data-doc]').forEach(b => {
    b.classList.toggle('active', b.dataset.doc === name);
    b.setAttribute('aria-pressed', String(b.dataset.doc === name));
  });
  try {
    const value = await api('jobs/' + id + '/documents/' + name);
    if (id === current && gen === docGeneration) text('doc', value);
  } catch (e) {
    if (id === current && gen === docGeneration) text('doc', e.message);
  }
}
$('copy').onclick = async () => {
  try { await navigator.clipboard.writeText($('doc').textContent); notice('Документ скопирован.'); }
  catch { notice('Выделите текст и скопируйте вручную.'); }
};
$('cancel').onclick = async () => {
  if (!current) return;
  try { await api('jobs/' + current + '/cancel', 'POST', {}); await poll(); }
  catch (e) { notice(e.message); }
};

$('delete-job').onclick = async () => {
  if (!current || !confirm('Удалить задание и его результаты?')) return;
  try {
    const result = await api('jobs/' + current, 'DELETE');
    if (!result.deleted) notice('Остановка началась. Повторите удаление после остановки.');
    await poll();
  } catch (e) { notice(e.message); }
};

async function poll() {
  clearTimeout(pollTimer);
  if (polling) { pollAgain = true; return; }
  if (!backendConnected || $('workspace').hidden || document.hidden) return;
  polling = true;
  try {
    jobs = await api('jobs');
    connection(true);
    if (current && !jobs.some(job => job.id === current)) home();
    else renderJobs();
    await refresh();
  } catch (e) {
    connection(false);
    if (!$('workspace').hidden) notice(e.message);
  } finally {
    polling = false;
    if (pollAgain) {
      pollAgain = false;
      pollTimer = setTimeout(poll, 0);
    } else if (backendConnected && !$('workspace').hidden && !document.hidden) {
      // Only poll frequently while work is running. Processing stays in the server queue.
      pollTimer = setTimeout(poll, jobs.some(j => active.has(j.state)) ? 2000 : 10000);
    }
  }
}
document.addEventListener('visibilitychange', () => {
  if (!document.hidden) poll();
  else clearTimeout(pollTimer);
});
boot();

// Static shell only. The worker does not cache private documents or media.
if ('serviceWorker' in navigator) {
  navigator.serviceWorker.register('/sw.js').catch(() => {});
}
