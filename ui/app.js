'use strict';
const $=id=>document.getElementById(id), txt=(id,t)=>$(id).textContent=t;
const paths={plus:'M12 5v14M5 12h14',folder:'M3 19V5h7l3 3h8v11z',link:'M9 15l6-6M11 6l2-2a5 5 0 0 1 7 7l-3 3M13 18l-2 2a5 5 0 0 1-7-7l3-3',arrow:'M3 12h17m-6-6 6 6-6 6',layers:'M2 7l10-5 10 5-10 5zM2 12l10 5 10-5M2 17l10 5 10-5',scan:'M3 8V3h5m8 0h5v5m0 8v5h-5M8 21H3v-5M2 12h20',mic:'M9 5a3 3 0 0 1 6 0v6a3 3 0 0 1-6 0zM5 10v1a7 7 0 0 0 14 0v-1M12 18v4',gear:'M10 2h4l1 3 3-1 3 4-2 3v2l2 3-3 4-3-1-1 3h-4l-1-3-3 1-3-4 2-3v-2L3 8l3-4 3 1zM15 12a3 3 0 1 0-6 0 3 3 0 0 0 6 0',sliders:'M2 7h5m4 0h11M2 17h11m4 0h5M7 5h4v4H7zM13 15h4v4h-4z',out:'M4 13v7h16v-7M12 3v12M7 10l5 5 5-5'};
document.querySelectorAll('i').forEach(el=>el.innerHTML='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="'+paths[el.dataset.i]+'"/></svg>');
let current='',data,visible=[],files={},lastList='',jobs=[],loading=false,selected=-1;
const states={queued:'В очереди',running:'Обработка',cancelling:'Остановка',cancelled:'Отменено',interrupted:'Прервано',failed:'Ошибка',partial:'Частично',completed:'Готово'};
const stages={import:'Чтение источника',download:'Загрузка',audio:'Звук',asr:'Речь',screen:'Экран',subtitles:'Субтитры',hash:'Проверка файла',cache:'Проверка кэша'};
const kinds={speech:'Речь',screen_text:'Экран',visual_change:'Действие',sound:'Звук',gap:'Пробел'};
const clock=n=>[Math.floor(n/3600000),Math.floor(n/60000)%60,Math.floor(n/1000)%60].map(a=>String(a).padStart(2,'0')).join(':');
function node(parent,tag,t,click){let e=document.createElement(tag);e.textContent=t;if(click)e.onclick=click;parent.append(e);return e}
class ConnectionError extends Error{}
let disconnected=false,noticeTimer,pollTimer,failedPolls=0;
function connection(ok){
 if(ok===!disconnected)return;
 disconnected=!ok;
 clearTimeout(noticeTimer);
 const banner=$('connection');
 banner.hidden=false;banner.classList.toggle('ok',ok);$('reconnect').hidden=ok;
 txt('connectionText',ok?'Связь с приложением восстановлена.':
 'Нет связи с Video2Context. Пробуем подключиться снова. Если приложение закрылось, скопируйте несохранённый текст и запустите Video2Context ещё раз.');
 if(ok){
  noticeTimer=setTimeout(()=>{banner.hidden=true},4000);
  if($('output').open&&$('output').dataset.retry==='1')render();
 }
}
async function api(op,p={},file=null){
 // Only time out reads. A slow upload, native file picker or write may still succeed.
 const limit={list:8000,result:30000,prefs:!Object.keys(p).length?8000:0}[op];
 const ctl=new AbortController(),timer=limit&&setTimeout(()=>ctl.abort(),limit);
 let res,obj;
 try{
  res=await fetch(op,{method:'POST',signal:ctl.signal,headers:{'X-V2C':'1',...(file?{'X-Ext':'.'+file.name.split('.').pop().toLowerCase()}:{})},body:file||JSON.stringify(p)});
  obj=await res.json();
 }catch(err){
  connection(false);
  throw new ConnectionError('Нет ответа от Video2Context. Дождитесь восстановления связи и повторите действие.');
 }finally{clearTimeout(timer)}
 if(!res.ok)throw Error(obj.error);return obj
}
function note(title,message,ok='Хорошо',draft=null){
 const d=$('note');if(d.open)return Promise.resolve(null);
 txt('subject',title);txt('msg',message);txt('ok',ok);$('draft').hidden=draft===null;$('draft').value=draft||'';d.returnValue='';d.showModal();
 return new Promise(resolve=>{d.onclose=()=>resolve(d.returnValue==='ok'?draft===null?true:$('draft').value:null)})
}
$('dismiss').onclick=()=>$('note').close();$('ok').onclick=()=>$('note').close('ok');
window.onunhandledrejection=e=>{
 if(e.reason instanceof ConnectionError){e.preventDefault();return}
 note('Не удалось выполнить действие',e.reason?.message||String(e.reason))
};
document.querySelectorAll('.close').forEach(b=>b.onclick=()=>b.closest('dialog').close());
for(let [code,label] of Object.entries({ru:'Русский',en:'Английский',uk:'Українська',pl:'Polski',es:'Español'}))for(let id of ['lang','ocr'])$(id).add(new Option(label,code));
function theme(){
 const dark=$('theme').value==='dark'||($('theme').value==='auto'&&matchMedia('(prefers-color-scheme: dark)').matches);
 document.documentElement.classList.toggle('dark',dark);document.body.classList.toggle('still',$('motion').checked);
 const c=$('wave').getContext('2d');c.clearRect(0,0,1360,160);
 for(let i=0;i<137;i++){
  const x=i-68, a=Math.abs(x), bump=(u,w)=>Math.exp(-((x-u)**2)/w);
  let h=(5+78*bump(-18,60)+42*bump(-35,40)+57*bump(6,140)+85*bump(22,25)+38*bump(37,76)+26*bump(-6,35))*(.36+.56*Math.abs(Math.sin(x*17.27+.6)));
  c.fillStyle=a<27?'#f75c29':dark?'#aaaab4':'#38383d';c.globalAlpha=a<27?1:Math.max(.09,1-(a-26)/43);
  c.beginPath();c.roundRect(677+x*9.8,80-h,6,2*h,3);c.fill()
 }
}
api('prefs').then(o=>{$('theme').value=o.theme||'dark';$('motion').checked=!!o.motion;theme()});
for(const id of ['theme','motion'])$(id).onchange=()=>{theme();return api('prefs',{theme:$('theme').value,motion:$('motion').checked})};
theme();matchMedia('(prefers-color-scheme: dark)').onchange=theme;
$('settings').onclick=$('local').onclick=async()=>{
 const checks=await api('check');$('checks').replaceChildren();for(const [k,v] of Object.entries(checks.versions))node($('checks'),'p',k+' · '+(v||'не установлен'));
 if(checks.component_issue)node($('checks'),'p',checks.component_issue+' · Обновите Video2Context или компоненты JavaScript.');
 delete checks.versions;delete checks.component_issue;
 for(const [k,v] of Object.entries(checks))node($('checks'),'p',k==='home'?'Данные · '+v:k+'   ·   '+(v?'обнаружен':'не найден'));$('prefs').showModal()
};
$('menu').onclick=()=>document.body.classList.toggle('open');
document.querySelector('main').addEventListener('click',e=>{if(e.target.id!=='menu')document.body.classList.remove('open')});
function page(id,title){
 for(let name of ['home','status','review'])$(name).hidden=name!==id;
 txt('crumb',title);document.body.classList.remove('open');$('video').pause()
}
function home(){current='';data=null;lastList='';page('home','Новое видео');$('src').focus()}
$('new').onclick=()=>{home();$('src').value='';sourceChanged()};
function pasteCaptions(){
 txt('importProblem','');$('captions').showModal();$('transcript').focus()
}
$('pasteText').onclick=pasteCaptions;
$('importCaptions').onsubmit=async e=>{
 e.preventDefault();
 const text=$('transcript').value.trim();
 if(!text)return txt('importProblem','Вставьте текст с таймкодами.');
 $('submitText').disabled=true;txt('importProblem','Импортируем текст…');
 try{
  const source=await api('upload',{},new File([text],'transcript.txt',{type:'text/plain;charset=utf-8'}));
  const id=await api('run',{source,options:{mode:'speech',allow_download:false},request_id:crypto.randomUUID()});
  if($('captions').open){$('captions').close();await openJob(id)}
  await poll()
 }catch(err){txt('importProblem',err.message)}
 finally{$('submitText').disabled=false}
};
$('pick').onclick=async()=>{const p=await api('pick');if(p){$('src').value=p;sourceChanged()}};
document.ondragover=e=>{e.preventDefault();document.body.classList.add('drop')};
document.ondragleave=()=>document.body.classList.remove('drop');
document.ondrop=async e=>{
 e.preventDefault();document.body.classList.remove('drop');const file=e.dataTransfer.files[0];if(!file)return;
 if(/cookies\.txt$/i.test(file.name))return note('Файл сессии','Не импортируйте cookies как текст. Используйте настройку сессии для ссылки.');
 if(!await note('Добавить файл?',file.name+' · Копия останется в локальной папке imports. Чтобы работать с оригиналом, нажмите «Выбрать файл».','Добавить'))return;
 home();txt('hint','Копирование…');try{$('src').value=await api('upload',{},file);sourceChanged();txt('hint',file.name)}catch(err){txt('hint','Проверьте файл');throw err}
};
function onlineSource(source){
 try{const u=new URL(source);if(!['http:','https:'].includes(u.protocol))return '';
 const host=u.hostname.toLowerCase();
 if(['youtube.com','www.youtube.com','m.youtube.com','music.youtube.com','youtu.be'].includes(host))return 'YouTube';
 if(['tiktok.com','www.tiktok.com','m.tiktok.com','vm.tiktok.com','vt.tiktok.com'].includes(host))return 'TikTok';
 if(host==='instagram.com'||host==='www.instagram.com')return 'Instagram Reels';
 return 'other';}catch{return ''}
}
function sourceChanged(){
 const source=$('src').value.trim(),platform=onlineSource(source);
 const sub=!platform&&/\.(srt|vtt|txt)$/i.test(source);
 $('capsrow').hidden=platform!=='YouTube';
 const site=sessionSite(platform);
 $('tikrow').hidden=$('tikHelp').hidden=!site;
 if($('tikSession').dataset.source!==source){
  $('tikSession').checked=false;$('capsOnly').checked=false;$('tikSession').dataset.source=source
 }
 txt('sessionLabel','Использовать мою сессию '+platform+' для этого задания');
 txt('tikHelp','Файл '+site+'.cookies.txt (Netscape) в папке данных из настроек открывает доступ к аккаунту. Не передавайте его. Удалите после работы. Доступ не гарантирован.'+(site==='tiktok'?' Нужна полная ссылка.':''));
 const only=!$('capsrow').hidden&&$('capsOnly').checked;
 $('dlrow').hidden=!source||sub||only;
 $('modeTitle').hidden=$('modes').hidden=sub||only;
 txt('hint',sub?'Субтитры с таймкодами. Загрузка моделей не нужна.':platform==='YouTube'?'Публичное видео YouTube. Можно выбрать только субтитры.':platform==='TikTok'||platform==='Instagram Reels'?'Публичное видео '+platform+'. Доступность зависит от платформы.':platform?'Поддерживаются YouTube, TikTok и Instagram Reels.':'Публичная ссылка или локальный файл (видео, аудио, SRT / VTT / TXT)');
 txt('dltext','Загрузить Whisper '+$('model').selectedOptions[0].text+' с Hugging Face, если модели нет на ПК');
}
$('src').oninput=$('model').onchange=$('capsOnly').onchange=sourceChanged;
$('create').onsubmit=async e=>{
 e.preventDefault();const source=$('src').value.trim(),sub=!onlineSource(source)&&/\.(srt|vtt|txt)$/i.test(source);
 const options={mode:sub?'speech':new FormData(e.target).get('mode'),language:$('lang').value,ocr_lang:$('ocr').value,model:$('model').value,device:$('device').value,vision:$('vision').checked,start_ms:+$('start').value*1000,end_ms:+$('end').value*1000};
 if(options.end_ms&&options.end_ms<=options.start_ms)return note('Проверьте интервал','Конец должен быть позже начала.');
 if(!$('capsrow').hidden&&$('capsOnly').checked){
  options.captions_only=true;
 }else if(!sub){
 const ck=await api('check');
 if(!ck.av&&!/\.wav$/i.test(source))return note('Нужны компоненты для видео','Запустите Install.cmd из папки приложения. Субтитры SRT и VTT уже можно обрабатывать.');
 options.allow_download=$('dl').checked;
 }
 const site=sessionSite(onlineSource(source));
 if(site&&$('tikSession').checked)options[site+'_session']=true;
 $('tikSession').checked=false;
 $('run').disabled=true;
 try{
  const id=await api('run',{source,options,request_id:crypto.randomUUID()});
  await openJob(id);await poll()
 }finally{$('run').disabled=false}
};
async function openJob(id){
 current=id;data=null;lastList='';selected=-1;page('status','Обработка');txt('status','Подготовка…');await status(jobs.find(j=>j.id===id))
}
function sessionSite(platform){
 return ({YouTube:'youtube',TikTok:'tiktok','Instagram Reels':'instagram'})[platform]||''
}
function failureView(j){
 const d=j.detail||{},o=j.options||{},actions=d.actions||[];
 return {text:d.code?'['+d.code+'] '+d.message+' '+(d.suggested_action||d.hint||''):j.error||'',
  retry:d.retryable!==false,label:d.code==='rate_limited'?'Повторить позже':'Повторить',
  session:actions.includes('session'),captions:actions.includes('captions')&&!o.captions_only,mode:o.mode||'balanced'}
}
function restoreForm(j,path,captions=false){
 const o=j.options||{};
 home();$('src').value=path;sourceChanged();
 $('tikSession').checked=false;
 $('capsOnly').checked=!$('capsrow').hidden&&captions;
 for(const input of document.querySelectorAll('input[name="mode"]'))input.checked=input.value===failureView(j).mode;
 for(const [id,key] of Object.entries({lang:'language',ocr:'ocr_lang',device:'device',model:'model'}))if(o[key])$(id).value=o[key];
 $('start').value=(o.start_ms||0)/1000;$('end').value=(o.end_ms||0)/1000;
 $('vision').checked=!!o.vision;$('dl').checked=!!o.allow_download;sourceChanged()
}
async function status(j){
 if(!j||data||current!==j.id)return;
 if(['partial','completed'].includes(j.state)){
 const r=await api('result',{id:j.id});if(current!==j.id)return;data=r;$('subset').checked=false;review();return
 }
 const box=$('status');box.replaceChildren();txt('crumb',states[j.state]);
 const view=failureView(j);
 box.dataset.state=j.state;
 node(box,'h2',states[j.state]);
 node(box,'p',j.title).className='jobTitle';
 if(['queued','running','cancelling'].includes(j.state)){
 node(box,'p',(stages[j.stage]||j.stage||'Подготовка')+(j.total?' · '+j.completed+' / '+j.total:''));
 let pr=node(box,'progress','');if(j.total){pr.max=j.total;pr.value=j.completed}
 node(box,'button','Отменить',()=>api('cancel',{id:j.id}))
 }else{
  if(view.text)node(box,'p',view.text);
  const controls=node(box,'div','');controls.className='jobActions';
  if(view.session)node(controls,'button','Своя сессия…',()=>{restoreForm(j,j.source,j.options.captions_only);$('tikSession').focus()});
  if(view.captions)node(controls,'button','Только субтитры…',()=>restoreForm(j,j.source,true));
  if(view.retry)node(controls,'button',view.label,async e=>{const b=e.currentTarget;b.disabled=true;try{await openJob(await api('retry',{id:j.id}))}finally{b.disabled=false}}).className='primary';
  node(controls,'button','Видео или субтитры…',async()=>{const path=await api('pick');if(path)restoreForm(j,path)});
  node(controls,'button','Вставить расшифровку',pasteCaptions);
  node(controls,'button','Изменить источник',()=>{restoreForm(j,j.source||'',j.options?.captions_only);$('src').select()})
 }
}
// The list read doubles as a heartbeat. Resume immediately after browser suspension.
async function poll(){
 if(loading)return;loading=true;
 clearTimeout(pollTimer);
 try{
 jobs=await api('list');let key=JSON.stringify(jobs)+current;
 if(key!==lastList){lastList=key;$('jobs').replaceChildren();if(!jobs.length)node($('jobs'),'small','Здесь появятся обработанные видео');
 for(let j of jobs){let b=node($('jobs'),'button',j.title,()=>openJob(j.id));b.title=j.title+' · '+states[j.state];b.dataset.state=j.state;b.setAttribute('aria-label',b.title);if(current===j.id)b.className='active'}
 if(current)await status(jobs.find(j=>j.id===current))}
 failedPolls=0;connection(true);
 }catch(err){
  lastList='';failedPolls++;connection(false);
  if(!(err instanceof ConnectionError))console.error(err);
 }finally{
  loading=false;
  const delay=document.hidden?25000:failedPolls?Math.min(8000,1000*2**Math.min(3,failedPolls-1)):1400;
  pollTimer=setTimeout(poll,delay)
 }
}
$('reconnect').onclick=poll;
document.addEventListener('visibilitychange',poll);
document.addEventListener('resume',poll);
for(const name of ['focus','pageshow','online'])window.addEventListener(name,poll);
poll();
function review(){
 page('review',data.title);txt('title',data.title);txt('warning',data.warnings.join('\n'));$('search').value='';$('filter').value='';
 const v=$('video');v.hidden=!data.video_path;$('frame').hidden=true;txt('noVideo',v.hidden?'Импортированы только субтитры. Видео не приложено.':'');
 if(!v.hidden)v.src='stream?id='+encodeURIComponent(current);else v.removeAttribute('src');
 v.onerror=()=>{if(data?.video_path){v.hidden=true;txt('noVideo','Формат недоступен для воспроизведения. Выберите событие с кадром.')}};
 const c=$('track').getContext('2d');c.clearRect(0,0,900,110);
 for(let e of data.events){let i=Object.keys(kinds).indexOf(e.kind);c.fillStyle=['#ed673c','#389f85','#777dcc','#c5a133','#888'][i];c.fillRect(e.start_ms/data.duration_ms*900,i*22+3,Math.max(3,(e.end_ms-e.start_ms)/data.duration_ms*900),16)}
 seek(0);events()
}
function seek(ms){txt('time',clock(ms)+' / '+clock(data.duration_ms));if(!$('video').hidden)$('video').currentTime=ms/1000}
$('video').ontimeupdate=()=>{if(!data)return;const t=$('video').currentTime*1000;txt('time',clock(t)+' / '+clock(data.duration_ms));for(let el of $('events').children){let e=data.events[el.dataset.idx];if(e)el.classList.toggle('active',e.start_ms<=t&&t<e.end_ms)}};
$('track').onclick=e=>seek(e.offsetX/$('track').clientWidth*data.duration_ms);
function events(){
 const box=$('events'),q=$('search').value.toLowerCase(),f=$('filter').value;box.replaceChildren();visible=[];
 data.events.forEach((e,i)=>{
 if(!e.text.toLowerCase().includes(q)||(f&&e.kind!==f&&!(f==='gap'&&e.warnings?.length)))return;visible.push(i);
 const div=node(box,'div','');div.className='event';div.dataset.idx=i;
 node(div,'button',clock(e.start_ms)+' · '+(kinds[e.kind]||e.kind),()=>{
 seek(e.start_ms);for(let b of box.children)b.classList.toggle('active',b===div);
 const ref=e.evidence_refs?.findLast(s=>/^frame:\d+$/.test(s));$('frame').hidden=true;
 if($('video').hidden&&ref){$('frame').src='frame?id='+encodeURIComponent(current)+'&ms='+ref.slice(6);$('frame').onload=()=>$('frame').hidden=false}
 });
 node(div,'button','Изменить',async()=>{
  const id=current;let draft=e.text,message=clock(e.start_ms);
  while(current===id){
   draft=await note('Правка текста',message,'Сохранить',draft);
   if(!draft?.trim()||current!==id)return;
   try{await api('edit',{id,index:i,text:draft});if(current===id){e.text=draft;events()}return}
   catch(err){message='Сохранение не подтверждено. '+err.message}
  }
 });
 node(div,'div',e.text);if(e.warnings?.length)node(div,'small',e.warnings.join(' · '))
 });
 txt('count',visible.length+' из '+data.events.length);if(!visible.length)node(box,'p','Нет подходящих событий')
}
$('search').oninput=$('filter').onchange=events;
$('reset').onclick=async()=>{if(await note('Вернуть оригинал?','Все ручные правки этого проекта будут отменены.','Вернуть')){await api('edit',{id:current,reset:true});await openJob(current)}};
const documents={
 'notes.md':['Конспект','Локальная выборка ключевых фрагментов; это не сгенерированный ИИ пересказ.'],
 'transcript.txt':['Полная расшифровка','Распознанная речь с таймкодами в обработанном интервале.'],
 'resources.md':['Ресурсы','Найденные в распознанном тексте ссылки; без проверки в интернете.'],
 'resources.json':['Ресурсы (JSON)','Структурированные данные для других приложений.'],
 'compact.md':['Компактный контекст','Документ с уменьшенным количеством повторов для ИИ-ассистента.'],
 'full.md':['Полный контекст','Все распознанные события речи и экрана.'],
 'speech.srt':['Субтитры','Файл субтитров с таймкодами.'],
 'report.json':['Отчёт обработки','Покрытие, предупреждения и параметры.'],
 'events.jsonl':['События (JSONL)','Поток распознанных событий для других приложений.']
};
const params=()=>({id:current,budget:Number($('budget').value),...($('subset').checked?{indices:visible}:{})});
function preview(){const name=$('format').value,s=files[name]||'';$('preview').value=s;txt('documentHint',documents[name]?.[1]||'');txt('stats',s.length+' симв.  ·  ≈ '+Math.ceil(new TextEncoder().encode(s).length/3)+' токенов · оценка по размеру UTF-8')}
let renderId=0,preferredDocument='notes.md';
async function render(preferred){
 const seq=++renderId,old=typeof preferred==='string'?preferred:$('format').value||preferredDocument;
 preferredDocument=old;
 delete $('output').dataset.retry;
 $('copy').disabled=$('save').disabled=true;
 $('preview').value='';txt('documentHint','');txt('stats','Подготовка…');$('format').replaceChildren();
 try{
  if(!$('budget').validity.valid||$('budget').value==='')throw Error('Введите целое число от 0.');
  const result=await api('export',params());
  if(seq!==renderId)return;
  files=result;
  const names=[...Object.keys(documents),...Object.keys(files).filter(name=>!(name in documents))].filter(name=>Object.prototype.hasOwnProperty.call(files,name));
  for(const name of names)$('format').add(new Option(documents[name]?documents[name][0]+' · '+name:name,name));
  $('format').value=names.includes(old)?old:names.includes('notes.md')?'notes.md':names.includes('compact.md')?'compact.md':names[0]||'';preferredDocument=$('format').value;preview();
  $('copy').disabled=$('save').disabled=false;
 }catch(err){if(seq===renderId){
  if(err instanceof ConnectionError)$('output').dataset.retry='1';
  txt('stats',err.message);
 }}
}
function openOutput(name){$('output').showModal();render(name)}
$('export').onclick=()=>openOutput('notes.md');
document.querySelectorAll('[data-document]').forEach(button=>button.onclick=()=>{$('subset').checked=false;openOutput(button.dataset.document)});
$('budget').oninput=$('subset').onchange=render;$('format').onchange=()=>{preferredDocument=$('format').value;preview()};
$('copy').onclick=async()=>{await navigator.clipboard.writeText($('preview').value);txt('copy','Скопировано');setTimeout(()=>txt('copy','Копировать текст'),1300)};
$('save').onclick=async()=>{if(await api('save',params()))$('output').close()};
document.onkeydown=e=>{
 if(document.querySelector('dialog[open]'))return;
 if(e.ctrlKey&&['KeyO','KeyS','KeyF','Enter'].includes(e.code)){
 e.preventDefault();if(e.code==='KeyO'){home();$('pick').click()}if(e.code==='KeyS'&&data)$('export').click();if(e.code==='KeyF'&&data)$('search').focus();if(e.code==='Enter'&&!current)$('create').requestSubmit()
 }
 if(e.code==='Space'&&data&&!$('video').hidden&&e.target===document.body){e.preventDefault();$('video').paused?$('video').play():$('video').pause()}
};
const studioId=location.hash.slice(1);
if(/^[a-f0-9]{32}$/.test(studioId)){
 const pingStudio=()=>api('studio',{client:studioId,ready:true}).catch(()=>{});
 pingStudio();setInterval(pingStudio,20000);
 window.addEventListener('pageshow',pingStudio);
 window.addEventListener('pagehide',()=>fetch('studio',{method:'POST',headers:{'X-V2C':'1'},keepalive:true,body:JSON.stringify({client:studioId,closed:true})}).catch(()=>{}));
}
