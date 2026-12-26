"""Download failures are described by trusted templates, never by extractor output."""
import errno
import re
import time
from email.utils import parsedate_to_datetime
from urllib.parse import unquote

PLATFORMS = ('YouTube', 'TikTok', 'Instagram')
SECRET = re.compile(r'(?i)cookie|authorization|password|token|sessionid|sid\b|signature|api.key|credential|secret|(?:^|[-_])(auth|key|sig|expire[sd]?)$')

def clean(value):
    if isinstance(value, dict):
        return {clean(str(k)): clean(v) for k,v in value.items()
                if not SECRET.search(str(k)) or (str(k).endswith('tokens') and type(v) is int) or (str(k).endswith('_session') and isinstance(v,bool))}
    if isinstance(value, (tuple,list)):
        return [clean(x) for x in value]
    if not isinstance(value, str):
        return value if value is None or isinstance(value,(bool,int,float)) else clean(str(value))
    text = re.sub(r'\x1b\[[0-9;]*m', '', value)
    probe = unquote(unquote(text))
    if (probe.count('\t')>=5 or re.search(r'(?i)netscape http cookie|#httponly_|\b(?:cookies?|authorization|bearer|password|sessionid|[a-z_]*token|signature|expire[sd]?|key|auth|sig|sid|secret|credential|x-goog-\w+|x-amz-\w+)["\x27\s]*[:= ]|hf_[a-z0-9]+|[?&][^ \n]+=',probe)
            or re.search(r'\b[\w.-]+=[^\s]+',probe)):
        return '[скрыто]'
    if probe != text and '://' in probe:
        return '[URL]'
    return re.sub(r'(?i)(?:[\w+.-]+:)?//\S+', '[URL]', text)

def sanitize_result(data):
    for k in ('title','warnings','errors','metrics','detail','error'):
        if k in data:
            data[k]=clean(data[k])
    for event in data.get('events',()):
        for k in ('warnings','errors'):
            if k in event:
                event[k]=clean(event[k])
    return data

def validate_sessions(opt, platform):
    for name in PLATFORMS:
        flag=opt.get(name.lower()+'_session',False)
        if type(flag) is not bool or (flag and platform!=name):
            raise ValueError(f'Локальная сессия предназначена только для {name}.')

MESSAGES = {
 'bot_check': ('Требуется подтверждение, что запрос не от бота. Полный ролик без авторизации недоступен.', 'Подтвердите доступ в браузере. Своя сессия не гарантирует загрузку.'),
 'auth_required': ('Требуется вход в аккаунт.', 'Проверьте вход и разрешения в браузере.'),
 'http_403': ('HTTP 403. Сервер отклонил загрузку.', 'Проверьте доступ к ролику в браузере и версию загрузчика.'),
 'format_unavailable': ('Нет подходящих медиадорожек.', 'Проверьте доступные форматы, FFmpeg и компоненты JavaScript.'),
 'rate_limited': ('Платформа ограничила частоту запросов.', 'Повторите позже.'),
 'transient_network': ('Временный сбой сети или сервера.', 'Проверьте соединение и повторите позже.'),
 'cookies_missing': ('Локальная сессия {p} отсутствует.', 'Поместите свой файл {file} в папку данных или отключите сессию.'),
 'cookies_invalid': ('Нет действующих cookies этого сайта или неверный формат.', 'Проверьте домен, срок и формат Netscape в {file}.'),
 'cookie_decrypt_failed': ('Не удалось расшифровать сессию браузера.', 'Используйте собственный файл {file} в формате Netscape.'),
 'js_runtime_missing': ('Нет совместимой среды JavaScript.', 'Установите Node.js 24 или совместимый Deno.'),
 'ejs_missing': ('Не найден совместимый yt-dlp-ejs.', 'Обновите приложение вместе с компонентом EJS.'),
 'version_too_old': ('Версия загрузчика устарела.', 'Обновите Video2Context или установите зависимости из requirements.txt.'),
 'private': ('Видео закрыто владельцем.', 'Проверьте права доступа.'),
 'members_only': ('Видео доступно только участникам.', 'Уточните условия доступа у владельца.'),
 'age_restricted': ('Видео имеет возрастные ограничения.', 'Проверьте правила платформы.'),
 'drm': ('Контент защищён DRM.', 'Защищённые дорожки не поддерживаются.'),
 'geo_restricted': ('Видео недоступно в вашем регионе.', 'Проверьте региональную доступность.'),
 'tiktok_challenge': ('TikTok не предоставил данные ролика.', 'Проверьте доступ в браузере и полную ссылку TikTok.'),
 'disk_space': ('Недостаточно места на диске.', 'Освободите место в папке данных.'),
 'captions_missing': ('YouTube не вернул публичные субтитры.', 'Вставьте расшифровку с таймкодами.'),
 'unknown': ('Не удалось загрузить видео.', 'Проверьте ссылку и доступность источника.'),
}

class MediaDownloadError(RuntimeError):
    def __init__(self,platform,code,retry_after=None):
        self.platform=platform
        self.code=code
        self.retryable=code in ('transient_network','rate_limited')
        self.retry_after=retry_after
        message,hint=MESSAGES[code]
        self.message=platform+'. '+message.format(p=platform)
        file=platform.lower()+'.cookies.txt'
        self.actions=[]
        hint=hint.format(file=file)
        if code in ('bot_check','auth_required','http_403','tiktok_challenge'):
            self.actions.append('session')
            hint+=' Включите свою сессию ('+file+').'
        if platform=='YouTube' and code in ('bot_check','auth_required','http_403','format_unavailable'):
            self.actions.append('captions')
            hint+=' Можно выбрать «Только субтитры», если они публичны.'
        if not self.retryable and code!='disk_space':
            self.actions.append('local')
            hint+=' Или выберите разрешённый локальный файл.'
        if retry_after:
            hint+=f' Подождите минимум {retry_after} с.'
        self.hint=self.suggested_action=hint
        super().__init__(self.message+' '+hint)

    def __str__(self):
        return self.message+' '+self.suggested_action

    def detail(self,stage):
        return dict(vars(self),stage=clean(stage))

RULES = [
 ('disk_space',r'no space|disk full|недостаточно места'),
 ('cookie_decrypt_failed',r'dpapi|decrypt|keyring'),
 ('cookies_missing',r'cookies?.*(?:missing|not found|no such file)'),
 ('cookies_invalid',r'netscape|invalid cookie|cookies?.*(?:invalid|expired)'),
 ('drm',r'\bdrm\b'),
 ('members_only',r'members?[- ]only|join this channel|subscribers? only'),
 ('age_restricted',r'age[- ]restrict|confirm your age|age verification|age.gated'),
 ('geo_restricted',r'geo[- ]restrict|not available in your country|not available in your region|geoblock'),
 ('private',r'\bprivate\b'),
 ('bot_check',r'not a bot|confirm you.re human|bot.check|captcha|unusual traffic'),
 ('rate_limited',r'\b429\b|too many requests|rate[- _]?limit'),
 ('auth_required',r'sign[- ]?in|log[- ]?in|authentication required|unauthorized|\b401\b'),
 ('http_403',r'\b403\b|forbidden'),
 ('version_too_old',r'outdated|version too old|please update yt-dlp'),
 ('ejs_missing',r'\bejs\b|yt.dlp.ejs|challenge solver'),
 ('js_runtime_missing',r'javascript runtime|js runtime|no supported javascript|node.js.*required|deno.*missing'),
 ('format_unavailable',r'no (?:video |audio |suitable )?formats?|requested format|format.*not available'),
 ('transient_network',r'\b(?:50[0234]|52[0-4])\b|dns|timed? ?out|connection (reset|aborted|refused)|getaddrinfo|resolve host|name resolution|temporarily unavailable|name or service not known'),
]

def classify_download_error(exc, platform):
    if isinstance(exc,MediaDownloadError):
        return exc
    import math
    stack=[exc]
    seen=set()
    delay=getattr(exc,"v2c_retry_after",None)
    messages=[]
    while stack and len(seen)<12:
        e=stack.pop()
        if e is None or id(e) in seen:
            continue
        seen.add(id(e))
        messages.append(str(e).lower())
        if getattr(e,'errno',None)==errno.ENOSPC:
            messages.append('no space')
        if isinstance(e,(TimeoutError,ConnectionError)):
            messages.append('timeout')
        for attr in ('status','code','status_code'):
            status=getattr(e,attr,None)
            if isinstance(status,int):
                messages.append(str(status))
        for attr in ('response','cause','__cause__','__context__','reason'):
            stack.append(getattr(e,attr,None))
        info=getattr(e,'exc_info',None)
        if isinstance(info,tuple) and len(info)>1:
            stack.append(info[1])
        headers=getattr(e,'headers',None) or {}
        val=headers.get('Retry-After',headers.get('retry-after')) if hasattr(headers,'get') else None
        match=re.search(r'retry-after\s*:\s*([^\r\n]+)',str(e),re.I)
        if val is None and match:
            val=match[1]
        if val is not None:
            try:
                sec=int(val) if str(val).isdigit() else math.ceil(parsedate_to_datetime(str(val)).timestamp()-time.time())
                delay=max(delay or 0,sec)
            except (TypeError,ValueError,OverflowError,OSError):
                pass
    msg=' '.join(messages)
    code=next((k for k,pattern in RULES if re.search(pattern,msg)), 'unknown')
    if platform=='TikTok' and code=='unknown' and re.search('challenge|rehydration|unable to extract data',msg):
        code='tiktok_challenge'
    return MediaDownloadError(platform,code,delay if code in ('rate_limited','transient_network') else None)
