// Same-origin gateway for the separately hosted Video2Context interface.
// The build script replaces the ASSETS placeholder with the project's real web assets.
const ASSETS = /* V2C_ASSETS */ {};
const apiPath = /^\/api\/(?:session|login|logout|uploads|jobs(?:\/[a-f0-9]{32}(?:\/(?:cancel|usage|export|media|frames(?:\/\d+)?|documents\/[a-zA-Z0-9_.-]+))?)?)$/;

const CONTRACT = /* V2C_CONTRACT */ {"version":"2.0.0-alpha.4","max_upload":99614720};
const MAX_UPLOAD = CONTRACT.max_upload;
const VERSION = CONTRACT.version;
const common = {
  'Cache-Control': 'no-store',
  'X-Content-Type-Options': 'nosniff',
  'Referrer-Policy': 'no-referrer',
  'X-Frame-Options': 'DENY'
};
function json(value, status=200) {
  return new Response(JSON.stringify(value), {status, headers:{...common,'Content-Type':'application/json; charset=utf-8'}});
}
function backendOrigin(env) {
  if (!env.V2C_BACKEND_ORIGIN) return null;
  try {
    const u = new URL(env.V2C_BACKEND_ORIGIN);
    if(u.protocol!=='https:' || u.username || u.password || u.pathname!=='/' || u.search || u.hash) return null;
    return u.origin;
  } catch {return null;}
}
function appSession(cookie) {
  if(!cookie) return '';
  // Do not leak authentication cookies belonging to the website hosting provider.
  const entries = cookie.split(';').map(x=>x.trim()).filter(x=>/^v2c_session=[A-Za-z0-9_.%~=-]+$/.test(x));
  return entries.length === 1 ? entries[0] : '';
}
function setCookies(headers){
  return typeof headers.getSetCookie==='function' ? headers.getSetCookie() :
    typeof headers.getAll==='function' ? headers.getAll('Set-Cookie') :
    [headers.get('Set-Cookie')].filter(Boolean);
}
export default {
  async fetch(request,env) {
    const url = new URL(request.url);
    const path = url.pathname;
    if(path.startsWith('/api/')) {
      if(!apiPath.test(path) || url.search) return json({error:'Неизвестный запрос.'},404);
      // Never use the backend credential for an anonymous visitor or a different
      // account, even if the Site's visibility is changed in the future.
      const ownerManaged=Boolean(env.V2C_BACKEND_PASSWORD && env.V2C_OWNER_EMAIL);
      if(ownerManaged && (request.headers.get('oai-authenticated-user-email')||'').toLowerCase()!==env.V2C_OWNER_EMAIL.toLowerCase()) return json({error:'Доступ только владельцу.'},403);
      const isDelete = request.method==='DELETE' && /^\/api\/jobs\/[a-f0-9]{32}$/.test(path);
      const isMutation = request.method==='POST' || isDelete;
      if(!isMutation && !['GET','HEAD'].includes(request.method)) return json({error:'Метод не поддерживается.'},405);
      if(isMutation && (request.headers.get('Origin')!==url.origin || request.headers.get('X-V2C')!=='1')) {
        return json({error:'Запрос отклонён.'},403);
      }
      if(path==='/api/uploads' && isMutation && Number(request.headers.get('Content-Length')||0)>MAX_UPLOAD) return json({error:'Файл превышает лимит сайта 95 МБ.'},413);
      const backend=backendOrigin(env);
      if(!backend) {
        if(path==='/api/session' && request.method==='GET') return json({authenticated:false,backend_connected:false,version:VERSION,max_upload_bytes:MAX_UPLOAD});
        return json({error:'Облачный сервер обработки пока не подключён. Локальная обработка не запускается.'},503);
      }
      const headers = new Headers();
      for(const field of ['Content-Type','X-V2C','X-Filename','Range','Accept']) {
        const value=request.headers.get(field);
        if(value) headers.set(field,value);
      }
      let body = null;
      if(isMutation) {
        if(path==='/api/uploads') body=request.body;
        else {
          if(Number(request.headers.get('Content-Length')||0)>32768) return json({error:'Слишком большой запрос.'},413);
          // Small JSON requests use a fixed-size buffer so Flask receives a Content-Length.
          body=await request.arrayBuffer();
          if(body.byteLength>32768) return json({error:'Слишком большой запрос.'},413);
        }
      }
      const cookie=appSession(request.headers.get('Cookie'));
      if(cookie) headers.set('Cookie',cookie);
      if(isMutation) headers.set('Origin',backend);
      try {
        const upstream=await fetch(backend+path,{method:request.method,headers,
          ...(isMutation?{body}:{}),redirect:'manual'});
        if(upstream.status>=300 && upstream.status<400) return json({error:'Сервер вернул неожиданный редирект.'},502);
        if(path==='/api/session' && request.method==='GET' && upstream.ok){
          let state=await upstream.json();
          let loginCookies=[];
          if(ownerManaged && !state.authenticated) {
            const login=await fetch(backend+'/api/login',{method:'POST',
              headers:{Origin:backend,'X-V2C':'1','Content-Type':'application/json'},
              body:JSON.stringify({password:env.V2C_BACKEND_PASSWORD}),redirect:'manual'});
            if(!login.ok) return json({authenticated:false,backend_connected:false,version:VERSION,max_upload_bytes:MAX_UPLOAD});
            loginCookies=setCookies(login.headers).filter(entry=>/^v2c_session=/.test(entry) && !/;\s*Domain=/i.test(entry));
            if(loginCookies.length!==1) return json({authenticated:false,backend_connected:false,version:VERSION,max_upload_bytes:MAX_UPLOAD});
            state={...state,authenticated:true};
          }
          const result=json({...state, owner_managed:ownerManaged, backend_connected:true,max_upload_bytes:Math.min(MAX_UPLOAD,Number(state.max_upload_bytes)||MAX_UPLOAD)});
          for(const entry of loginCookies) result.headers.append('Set-Cookie',entry);
          return result;
        }
        const responseHeaders=new Headers(common);
        for(const field of ['Content-Type','Content-Disposition','Content-Range','Accept-Ranges','Content-Length','X-Request-ID']) {
          const value=upstream.headers.get(field);
          if(value) responseHeaders.set(field,value);
        }
        for(const entry of setCookies(upstream.headers)){
          if(/^v2c_session=/.test(entry) && !/;\s*Domain=/i.test(entry)) responseHeaders.append('Set-Cookie',entry);
        }
        return new Response(upstream.body,{status:upstream.status,headers:responseHeaders});
      } catch {
        if(path==='/api/session' && request.method==='GET') return json({authenticated:false,backend_connected:false,version:VERSION,max_upload_bytes:MAX_UPLOAD});
        return json({error:'Облачный сервер недоступен. Попробуйте позже.'},503);
      }
    }
    const asset=ASSETS[path==='/'?'/index.html':path];
    if(!asset||!['GET','HEAD'].includes(request.method)) return new Response('Not found',{status:404,headers:common});
    const body=asset.binary ? Uint8Array.from(atob(asset.body),c=>c.charCodeAt(0)) : asset.body;
    return new Response(request.method==='HEAD'?null:body,{headers:{...common,'Content-Type':asset.mime,
      'Content-Security-Policy':"default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'; img-src 'self' data:; media-src 'self'; style-src 'self'; script-src 'self'; connect-src 'self'; worker-src 'self'"}});
  }
};
