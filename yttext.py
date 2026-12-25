"""Import chronological YouTube caption text. No network or inference."""
import re
from pathlib import Path
CUE=re.compile(r'^\s*\[?(?:(\d{1,3}):)?(\d{1,3}):([0-5]\d)(?:[.,](\d{1,3}))?\]?(?:\s+|$)(.*)$')

def read_transcript(path,options,progress,cancelled):
    path=Path(path)
    if path.stat().st_size>16*1024*1024:
        raise ValueError('Файл расшифровки больше 16 МБ. Разделите его по времени.')
    raw=path.read_text(encoding='utf-8-sig')
    vid=re.search(r'(?m)^Video ID:\s*([\w-]{11})\s*$',raw)
    lang=re.search(r'(?m)^Language:\s*([a-zA-Z-]+)\s*$',raw)
    rows=[]
    for line in raw.splitlines():
        if cancelled():raise InterruptedError()
        m=CUE.match(line)
        if m:
            h,mi,sec,ms,caption=m.groups()
            t=(int(h or 0)*3600+int(mi)*60+int(sec))*1000+int((ms or '0').ljust(3,'0'))
            if rows and t<rows[-1][0]:
                raise ValueError('Таймкоды должны идти по порядку.')
            if rows and rows[-1][0]==t:rows[-1][1]+=' '+caption
            else:rows.append([t,caption])
        elif rows and line.strip():
            rows[-1][1]+=' '+line.strip()
    rows=[(t,s.strip()) for t,s in rows if s.strip()]
    if not rows:raise ValueError('Нет строк с таймкодами. Вставьте текст вида «0:02 Первая фраза».')
    lo=int(options.get('start_ms',0))
    hi=int(options.get('end_ms') or rows[-1][0]+3000)
    events=[]
    for i,(t,text) in enumerate(rows):
        end=min(rows[i+1][0] if i+1<len(rows) else t+3000,t+10000,hi)
        if end<=max(lo,t):continue
        events.append(dict(id=f't{i:06}',v=1,start_ms=max(t,lo),end_ms=end,kind='speech',
            source='youtube-auto' if 'Captions: auto-generated' in raw[:256] else 'transcript',
            text=text,evidence_refs=[f'cue:{i+1}'],confidence=None,warnings=[]))
    if not events:raise ValueError('Для выбранного интервала нет реплик.')
    progress('subtitles',len(rows),len(rows))
    return dict(title='YouTube · '+vid[1] if vid else 'Расшифровка · '+path.stem,
        video_path='',duration_ms=rows[-1][0]+3000,events=events,partial=False,
        warnings=['Текст с таймкодами. Аудио и кадры не проверялись. Окончания реплик и длительность текста приблизительны.'],
        metrics={'video_id':vid[1] if vid else None,'language':lang[1] if lang else None,
                 'cue_count':len(rows),'estimated_end':True})
