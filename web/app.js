'use strict';
const $=id=>document.getElementById(id);
let jobs=[],current=null,doc='notes.md',loaded=null,polling=false,selectedFile=null,docGeneration=0,detailGeneration=0;
const states={queued:'В очереди',running:'Обработка',cancelling:'Остановка',cancelled:'Отменено',interrupted:'Прервано',failed:'Ошибка',partial:'Частично готово',completed:'Готово'};
const docNames={'notes.md':'Ключевые фрагменты (извлечённые из видео)','transcript.txt':'Расшифровка с таймкодами','resources.md':'Найденные ресурсы','full.md':'Полный контекст'};
const active=new Set(['queued','running','cancelling']);
const done=new Set(['completed','partial']);
const text=(id,value)=>{$(id).textContent=value??''};
const show=(id,yes)=>{$(id).hidden=!yes};
const time=ms=>{const s=Math.floor(ms/1000);return [Math.floor(s/60),s%60].map(x=>String(x).padStart(2,'0')).join(':')};
async function api(path,method='GET',body=null,headers={}){
  const res=await fetch('/api/'+path,{method,headers:{'X-V2C':'1',...headers,...(body && !(body instanceof Blob)?{'Content-Type':'application/json'}:{})},body:body===null?null:body instanceof Blob?body:JSON.stringify(body),cache:'no-store'});
  if(!res.ok){
    let message='Ошибка сервера '+res.status;
    try{message=(await res.json()).error||message}catch{}
    if(res.status===401 && path!=='login'){
      current=null;show('workspace',false);show('login',true);$('password').focus();
    }
    throw Error(message);
  }
  return res.headers.get('Content-Type')?.includes('application/json')?res.json():res.text();
}
function notice(message){text('notice',message);show('notice',!!message)}
async function boot(){
  try{const s=await api('session');show('login',!s.authenticated);show('workspace',s.authenticated);if(s.authenticated)await poll()}catch(e){show('login',true);text('login-error',e.message)}
}
$('login-form').onsubmit=async e=>{e.preventDefault();text('login-error','');try{await api('login','POST',{password:$('password').value});$('password').value='';show('login',false);show('workspace',true);home();await poll()}catch(err){text('login-error',err.message)}};
$('logout').onclick=async()=>{try{await api('logout','POST',{});current=null;loaded=null;jobs=[];$('jobs').replaceChildren();$('video').removeAttribute('src');$('video').load();$('frames').replaceChildren();text('doc','');text('project-title','');show('workspace',false);show('login',true)}catch(e){notice(e.message)}};
function home(){current=null;loaded=null;detailGeneration++;docGeneration++;show('create',true);show('project',false);text('breadcrumb','Новый проект');notice('');renderJobs()}
$('new').onclick=home;
function renderJobs(){
 const q=$('search').value.toLowerCase(),list=$('jobs');list.replaceChildren();text('job-count',jobs.length);
 for(const j of jobs.filter(j=>(j.title+' '+j.source).toLowerCase().includes(q))){
  const b=document.createElement('button'),title=document.createElement('span'),state=document.createElement('small');b.type='button';b.classList.toggle('active',j.id===current);title.textContent=j.title;state.textContent=states[j.state]||j.state;b.append(title,state);b.onclick=()=>open(j.id);list.append(b)
 }
}
$('search').oninput=renderJobs;
$('url').oninput=()=>{if($('url').value){selectedFile=null;$('file').value='';text('file-name','До 256 МБ')}const url=$('url').value;let yt=false;try{yt=['youtube.com','www.youtube.com','m.youtube.com','music.youtube.com','youtu.be'].includes(new URL(url).hostname)}catch{}show('caps-row',yt);if(!yt)$('caps').checked=false};
$('file').onchange=()=>{selectedFile=$('file').files[0]||null;if(selectedFile){$('url').value='';show('caps-row',false);$('caps').checked=false;text('file-name',selectedFile.name)}};
$('paste').onclick=async()=>{try{$('url').value=await navigator.clipboard.readText();$('url').dispatchEvent(new Event('input'))}catch{$('url').focus()}};
$('create-form').onsubmit=async e=>{
 e.preventDefault();text('create-error','');if(!$('url').value.trim()&&!selectedFile){text('create-error','Добавьте ссылку или файл.');return}
 $('submit').disabled=true;
 try{
  let source={url:$('url').value.trim()};
  if(selectedFile){text('create-error','Загрузка файла на сервер…');const f=await api('uploads','POST',selectedFile,{'X-Filename':encodeURIComponent(selectedFile.name)});source={upload:f.id}}
  const j=await api('jobs','POST',{...source,mode:$('mode').value,model:$('model').value,language:$('lang').value,ocr_lang:$('ocr').value,captions_only:$('caps').checked,refresh:$('refresh').checked,request_id:crypto.randomUUID()});
  text('create-error','');await open(j.id);if(j.reused)notice('Открыт ранее созданный проект. Повторный анализ не запускался.');await poll()
 }catch(err){text('create-error',err.message)}finally{$('submit').disabled=false}
};
async function open(id){
 current=id;loaded=null;docGeneration++;show('create',false);show('project',true);show('results',false);show('download',false);notice('');text('project-title','Загрузка…');text('source','');text('error','');text('status','Загрузка…');$('video').removeAttribute('src');$('video').load();text('breadcrumb','Проект');renderJobs();
 try{await refresh()}catch(e){notice(e.message)}
}
async function refresh(){
 if(!current)return;const id=current,gen=++detailGeneration;const j=await api('jobs/'+id);
 if(current!==id||gen!==detailGeneration)return;
 text('project-title',j.title);text('source',j.source);text('status',states[j.state]||j.state);text('stage',j.stage||'');text('error',j.error||'');show('cancel',active.has(j.state));show('progress',active.has(j.state));
 if(j.total>0){$('progress').max=j.total;$('progress').value=Math.min(j.completed,j.total)}else $('progress').removeAttribute('value');
 if(done.has(j.state)){
  show('results',true);show('download',true);$('download').href='/api/jobs/'+id+'/export';
  if(loaded!==id+':'+j.seq){loaded=id+':'+j.seq;await renderResult(j,id)}
 }
}
async function renderResult(j,id){
 const box=$('metrics');box.replaceChildren();
 for(const [label,value] of [['Видео',time(j.duration_ms)],['Обработка',j.metrics?.elapsed_s!=null?j.metrics.elapsed_s.toFixed(1)+' с':'—'],['Кадры',String(j.metrics?.frames_saved??0)]]){
  const item=document.createElement('div'),v=document.createElement('strong'),l=document.createElement('small');item.className='metric';v.textContent=value;l.textContent=label;item.append(v,l);box.append(item)
 }
 const warning=(j.warnings||[]).join('\n');text('warnings',warning);show('warnings',!!warning);
 show('video',j.has_media);show('no-media',!j.has_media);if(j.has_media)$('video').src='/api/jobs/'+id+'/media';
 await loadDoc('notes.md');
 const frames=await api('jobs/'+id+'/frames');if(current!==id)return;
 $('frames').replaceChildren();for(const ms of frames.slice(0,100)){
  const fig=document.createElement('figure'),img=document.createElement('img'),caption=document.createElement('figcaption');img.loading='lazy';img.alt='Кадр '+time(ms);img.src='/api/jobs/'+id+'/frames/'+ms;caption.textContent=time(ms);fig.append(img,caption);$('frames').append(fig)
 }
}
async function loadDoc(name){
 const id=current,gen=++docGeneration;doc=name;text('doc-title',docNames[name]);text('doc','Загрузка…');
 document.querySelectorAll('[data-doc]').forEach(b=>b.classList.toggle('active',b.dataset.doc===name));
 try{const value=await api('jobs/'+id+'/documents/'+name);if(id===current&&gen===docGeneration)text('doc',value)}catch(e){if(id===current&&gen===docGeneration)text('doc',e.message)}
}
document.querySelectorAll('[data-doc]').forEach(b=>b.onclick=()=>loadDoc(b.dataset.doc));
$('copy').onclick=async()=>{try{await navigator.clipboard.writeText($('doc').textContent);notice('Документ скопирован.')}catch{notice('Выделите текст и скопируйте вручную.')}};
$('cancel').onclick=async()=>{if(current)try{await api('jobs/'+current+'/cancel','POST',{});await poll()}catch(e){notice(e.message)}};
async function poll(){
 if(polling||$('workspace').hidden)return;polling=true;
 try{jobs=await api('jobs');text('connection','Сервер подключён');renderJobs();await refresh()}catch(e){text('connection','Нет связи');if(!$('workspace').hidden)notice(e.message)}finally{polling=false}
}
setInterval(poll,2000);document.addEventListener('visibilitychange',()=>{if(!document.hidden)poll()});
if('serviceWorker' in navigator)navigator.serviceWorker.register('/sw.js').catch(()=>{});
boot();
