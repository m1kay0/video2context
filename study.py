"""Local, deterministic study exports: evidence selection and explicit URL extraction.

No network, external model, execution or inference about the video's claims.
"""
from collections import Counter
from ipaddress import ip_address
import json
from math import ceil, log1p, sqrt
import re
from urllib.parse import urlsplit, urlunsplit


MAX_HIGHLIGHTS = 12
MAX_HIGHLIGHT_CHARS = 700
_WORD = re.compile(r"[^\W_]+(?:[-'][^\W_]+)*", re.UNICODE)
_STOP = set("""
    this that with from into than then they there here have has had were will would could should
    about your what where which when been these those some more only just also don't does not very
    для того это этой этот такие такой вещи если чтобы потому когда можно нужно будет есть быть
    как вот так там ещё при что который которые они она уже после перед из-за
    для того це ці цей якщо щоб тому коли можна треба буде щоб є вже який яка які
    jest tego oraz który które tutaj więc także jeśli gdzie przez będzie
""".split())
_CUE = re.compile(r"\b(?:important|recommend|because|therefore|result|warning|avoid|use|must|step|"
                  r"важн\w*|рекоменд\w*|использ\w*|результат\w*|предупрежд\w*|"
                  r"сохран\w*|единиц\w*|выбер\w*|ошиб\w*|важлив\w*|використ\w*|"
                  r"результат\w*)\b", re.I)
# Only explicit URLs and bare GitHub paths; no owner/repo guessing from ordinary text.
_URL = re.compile(r"(?<![\w./@:-])(?:https?://|(?:www\.)?github\.com/)[^\s<>\"'`\\\[\]{}]+", re.I)
_HOST = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?", re.I)
_OWNER = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,37}[a-z0-9])?", re.I)
_REPO = re.compile(r"[a-z0-9_.-]{1,100}", re.I)
_GITHUB_RESERVED = set("""about account accounts actions apps collections codespaces contact dashboard
    enterprise enterprises events explore features issues join login logout marketplace new notifications
    organizations orgs pricing pulls readme search security sessions settings signup site sponsors
    stars topics trending users""".split())


def _time(ms):
    minutes, rem = divmod(ms, 60000)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02}:{minutes:02}:{rem // 1000:02}.{rem % 1000:03}"


def _span(event):
    return f"{_time(event['start_ms'])}–{_time(event['end_ms'])}"


def _literal(value):
    # Treat source content as literal text, never as Markdown instructions/embeds.
    return "\n".join("    " + line for line in str(value).replace("\r\n", "\n").replace("\r", "\n").split("\n"))


def _words(text):
    return [word for word in _WORD.findall(text.casefold()) if len(word) > 2 and word not in _STOP]


def _evidence(event):
    return {"event_id": event["id"], "kind": event["kind"], "source": event["source"],
            "start_ms": event["start_ms"], "end_ms": event["end_ms"]}


def _candidates(events):
    # Exact repeated text is omitted from the short notes; differing numbers and negation are not merged.
    candidates, seen = [], set()
    for event in events:
        if event["kind"] not in ("speech", "screen_text"):
            continue
        text = event["text"].strip()
        if not text:
            continue
        chunks = [text]
        if len(text) > MAX_HIGHLIGHT_CHARS and event["kind"] == "speech":
            chunks = re.split(r"(?<=[.!?…])\s+|\n+", text)
        for chunk in chunks:
            chunk = chunk.strip()
            key = " ".join(chunk.casefold().split())
            words = _words(chunk)
            if key in seen or len(chunk) > MAX_HIGHLIGHT_CHARS or not words:
                continue
            seen.add(key)
            candidates.append((event, chunk, words))
    return candidates


def _highlights(events):
    """Score lexical salience within chronological bands; select literal excerpts."""
    candidates = _candidates(events)
    if not candidates:
        return []
    df = Counter(word for _, _, words in candidates for word in set(words))

    def score(candidate):
        _, excerpt, words = candidate
        unique = set(words)
        salience = sum(log1p(df[word]) for word in unique) / len(unique)
        length = min(len(unique), 12) / 12
        return (salience + length + bool(_CUE.search(excerpt)) * .8
                + bool(re.search(r"\d", excerpt)) * .45 + bool(_URL.search(excerpt)) * .6)

    count = min(MAX_HIGHLIGHTS, max(1, ceil(sqrt(len(candidates)))))
    if len(candidates) <= 4:
        return [(event, text) for event, text, _ in candidates]
    # Partition by elapsed time, selecting at most one excerpt per populated band.
    start = candidates[0][0]["start_ms"]
    end = max(event["end_ms"] for event, _, _ in candidates)
    bands = {}
    for candidate in candidates:
        band = min(count - 1, (candidate[0]["start_ms"] - start) * count // max(1, end - start))
        if band not in bands or score(candidate) > score(bands[band]):
            bands[band] = candidate
    return [(bands[band][0], bands[band][1]) for band in sorted(bands)]


def _clean_url(raw):
    raw = raw.rstrip(".,;!?…»”’")
    while raw.endswith(")") and raw.count(")") > raw.count("("):
        raw = raw[:-1].rstrip(".,;!?…»”’")
    if not raw.lower().startswith(("https://", "http://")):
        raw = "https://" + raw
    try:
        parsed = urlsplit(raw)
        host = parsed.hostname
        # Strict public-looking DNS host, no embedded credentials, nonstandard ports or IP literals.
        if (not host or parsed.username is not None or parsed.password is not None or
                parsed.port not in (None, 80 if parsed.scheme == "http" else 443) or
                not _HOST.fullmatch(host) or host.endswith((".local", ".localhost", ".internal", ".test", ".invalid"))):
            return None
        try:
            ip_address(host)
        except ValueError:
            pass
        else:
            return None
    except (ValueError, UnicodeError):
        return None
    host = host.casefold()
    path = parsed.path
    # Explicit, validated GitHub owner/repository paths collapse subpages and .git aliases.
    if host in ("github.com", "www.github.com"):
        parts = path.split("/")[1:]
        if len(parts) >= 2:
            owner, repo = parts[:2]
            if repo.lower().endswith(".git"):
                repo = repo[:-4]
            if (_OWNER.fullmatch(owner) and owner.casefold() not in _GITHUB_RESERVED and
                    _REPO.fullmatch(repo) and repo not in (".", "..")):
                return "github_repository", f"https://github.com/{owner.casefold()}/{repo.casefold()}"
    # Remove query strings/fragments: signed parameters and private tokens must not enter the index.
    return "website", urlunsplit((parsed.scheme, host, path or "/", "", ""))


def _resources(events):
    found = {}
    for event in events:
        if event["kind"] not in ("speech", "screen_text"):
            continue
        event_urls = set()
        for match in _URL.finditer(event["text"]):
            detected = _clean_url(match.group(0))
            if not detected or detected in event_urls:
                continue
            event_urls.add(detected)
            kind, url = detected
            entry = found.setdefault(detected, {"kind": kind, "url": url, "verified": False, "mentions": []})
            entry["mentions"].append(_evidence(event))
    return list(found.values())


def render(events, source, title, warnings=(), state=None):
    """Build independent study views from normalized speech/OCR events."""
    origin = _literal(f"{title}\nИсточник — {source}") + "\n\n"
    resources = _resources(events)
    notes = ["# Быстрый конспект\n\nАвтоматическая локальная выборка фрагментов речи и OCR. "
             "Это не ИИ-пересказ: фразы взяты из исходных событий, могут содержать ошибки распознавания. "
             "Таймкоды обозначают интервал события.\n\n", origin]
    excerpts = _highlights(events)
    if state == "partial":
        notes.append("**Обработка завершена частично.** Не все данные исходного видео доступны.\n\n")
    if warnings:
        notes.append("## Предупреждения обработки\n\n")
        notes.append("\n".join(_literal(warning) for warning in warnings) + "\n\n")
    if excerpts:
        notes.append("## Ключевые фрагменты\n\n")
        for event, text in excerpts:
            label = "Речь" if event["kind"] == "speech" else "Экран (OCR)"
            notes.extend([_literal(f"{_span(event)} · {label} · [{event['id']}]"), "\n",
                          _literal(text), "\n\n"])
    else:
        notes.append("Нет фрагментов, подходящих для краткой выборки. Проверьте полный документ.\n\n")
    gaps = sum(event["kind"] == "gap" for event in events)
    if gaps:
        notes.append(f"Внимание: отмечено пропусков обработки — {gaps}.\n\n")
    notes.append(f"Найдено явных ссылок: {len(resources)}. См. resources.md; "
                 "полная речь — transcript.txt, полные события — full.md.\n")

    index = ["# Найденные ресурсы\n\nЯвные ссылки из речи и текста на экране. "
             "Существование и содержимое не проверялись. Параметры запроса и фрагменты URL удалены; "
             "ссылки GitHub по возможности сведены к адресу репозитория. "
             "Проверьте ссылку и исходный фрагмент перед переходом.\n\n", origin]
    if not resources:
        index.append("Явных ссылок не обнаружено.\n")
    for kind, heading in (("github_repository", "GitHub-репозитории"), ("website", "Сайты")):
        group = [resource for resource in resources if resource["kind"] == kind]
        if group:
            index.append(f"## {heading}\n\n")
        for resource in group:
            index.append(_literal(resource["url"]) + "\n\n")
            for mention in resource["mentions"]:
                label = "Речь" if mention["kind"] == "speech" else "Экран (OCR)"
                index.append(_literal(f"{_span(mention)} · {label} · [{mention['event_id']}] · {mention['source']}") + "\n")
            index.append("\n")

    speech = [event for event in events if event["kind"] == "speech" and event["text"].strip()]
    transcript = ("\n\n".join(f"[{_span(event)}]\n{event['text'].strip()}" for event in speech) + "\n"
                  if speech else "Речь не обнаружена в доступных событиях.\n")
    return {"notes.md": "".join(notes), "resources.md": "".join(index),
            "resources.json": json.dumps({"v": 1, "source": source, "resources": resources},
                                         ensure_ascii=False, indent=2) + "\n",
            "transcript.txt": transcript}
