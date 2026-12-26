"""Deterministic study exports: evidence selection, explicit URLs and tentative topics.

No network, external model, execution or verification of the video's claims.
"""
from collections import Counter
from ipaddress import ip_address
import json
from math import ceil, log, sqrt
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
# Require a hostname in an explicit URL, a www. address, or a public-looking
# bare domain with a path. Avoid matching email suffixes, file names and owner/repo guesses.
_DOMAIN_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_BARE_TLD = r"(?:com|org|net|edu|gov|mil|io|dev|app|ai|co|me|info|biz|tech|cloud|online|site|[a-z]{2})"
_BARE_HOST = rf"(?:{_DOMAIN_LABEL}\.)+{_BARE_TLD}"
_URL_BODY = r"[^\s<>\"'`\\\[\]{}]"
_URL_TAIL = _URL_BODY + "+"
_BARE_URL = rf"(?:www\.{_BARE_HOST}(?![\w:@-]|\.[\w-])(?:[/?#]{_URL_BODY}*)?|{_BARE_HOST}/{_URL_BODY}*)"
_URL = re.compile(rf"(?<![\w./@:-])(?:https?://{_URL_TAIL}|{_BARE_URL})", re.I)
# Context can contain URLs that extraction rejected (unknown schemes, credentials,
# bare hosts with unusual ports, or query-only addresses). Redact these as well.
_CONTEXT_HOST = rf"(?:{_DOMAIN_LABEL}\.)+[a-z]{{2,63}}"
_CONTEXT_BARE = (rf"(?:[^\s<>\"'`\\\[\]{{}}/@]+@)?{_CONTEXT_HOST}"
                 rf"(?::\d+)?[/?#]{_URL_BODY}*")
_CONTEXT_URL = re.compile(rf"(?<![\w./@:-])(?:[a-z][a-z0-9+.-]*://{_URL_TAIL}"
                          rf"|{_CONTEXT_BARE}|{_BARE_URL})", re.I)
_HOST = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?", re.I)
_OWNER = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,37}[a-z0-9])?", re.I)
_REPO = re.compile(r"[a-z0-9_.-]{1,100}", re.I)
_GITHUB_RESERVED = set("""about account accounts actions apps collections codespaces contact dashboard
    enterprise enterprises events explore features issues join login logout marketplace new notifications
    organizations orgs pricing pulls readme search security sessions settings signup site sponsors
    stars topics trending users""".split())

# Stable IDs for downstream consumers; these are word hints, not verified descriptions.
# Match whole words/terms (not arbitrary substrings or a URL's query string).
_TOPIC_RULES = (
    ("animation", "Анимация и графика", (
        ("animation", r"animations?|animated|animate|gsap|motion|lottie|webgl|threejs"),
        ("анимация / анімація", r"анимац\w*|анімац\w*|animacj\w*"),
    )),
    ("ui", "Интерфейсы и фронтенд", (
        ("frontend / ui", r"front[- ]?end|ui|ux|css|html|tailwindcss|tailwind|bootstrap|react|vue|svelte|shadcn"),
        ("интерфейс / інтерфейс", r"интерфейс\w*|інтерфейс\w*|фронтенд\w*|interfejs\w*"),
    )),
    ("api", "API и интеграции", (
        ("api / integrations", r"apis?|rest|graphql|openapi|webhooks?|integrations?"),
        ("интеграции / інтеграції", r"интеграц\w*|інтеграц\w*|integracj\w*"),
    )),
    ("devtools", "Инструменты разработки", (
        ("dev tools / cli", r"dev[- ]?tools?|cli|linters?|eslint|debuggers?|testing|pytest|docker|webpack|vite|ci[- ]?cd|sdk"),
        ("отладка / тестирование", r"отлад\w*|тестирован\w*|налагоджен\w*|testowan\w*"),
    )),
    ("ai", "ИИ и машинное обучение", (
        ("ai / ml", r"ai|ml|llms?|machine[- ]learning|whisper|transformers?|pytorch"),
        ("машинное обучение / нейросеть", r"нейросет\w*|нейромереж\w*|машинн\w*\s+обучен\w*|штучн\w*\s+інтелект\w*"),
    )),
    ("data", "Данные и базы данных", (
        ("database / sql", r"databases?|sql|sqlite|postgres(?:ql)?|mysql|mongodb|orm|analytics"),
        ("базы данных / бази даних", r"баз\w*\s+данн\w*|баз\w*\s+даних|baz\w*\s+danych"),
    )),
    ("learning", "Обучение и документация", (
        ("learning / tutorials", r"tutorials?|courses?|learn|lessons?|docs|documentation"),
        ("обучение / навчання", r"обучен\w*|навчан\w*|курс\w*|документац\w*|szkolen\w*"),
    )),
)
_TOPIC_PATTERNS = {
    key: tuple((label, re.compile(r"(?<![^\W_])(?:" + pattern + r")(?![^\W_])", re.I))
               for label, pattern in rules)
    for key, _, rules in _TOPIC_RULES
}
_TOPIC_LABELS = {key: label for key, label, _ in _TOPIC_RULES}
_TOPIC_LABELS.update({"ambiguous": "Неоднозначная тема", "uncategorized": "Без категории"})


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


def _chunks(text):
    """Split long OCR and speech losslessly into bounded, literal text excerpts."""
    if len(text) <= MAX_HIGHLIGHT_CHARS:
        return [text]
    chunks = []
    for paragraph in re.split(r"\n+|(?<=[.!?…])\s+", text):
        paragraph = paragraph.strip()
        while len(paragraph) > MAX_HIGHLIGHT_CHARS:
            # Keep rows and sentences together where possible, splitting very long
            # lines at the last available whitespace (or at the character limit).
            end = MAX_HIGHLIGHT_CHARS
            space = max(paragraph.rfind(" ", 0, end + 1), paragraph.rfind("\t", 0, end + 1))
            if space >= end // 2:
                end = space
            chunks.append(paragraph[:end])
            paragraph = paragraph[end:].lstrip()
        if paragraph:
            chunks.append(paragraph)
    return chunks


def _candidates(events):
    candidates = []
    for event in events:
        if event["kind"] not in ("speech", "screen_text"):
            continue
        for chunk in _chunks(event["text"].strip()):
            words = _words(chunk)
            if words:
                # Preserve all occurrences here: repeated evidence contributes to
                # the document frequency and remains intact in the source exports.
                candidates.append((event, chunk, words))
    return candidates


def _note_key(text):
    return " ".join(text.casefold().split())


def _template_key(text):
    # Differences in numeric values aren't lost in raw events. Group variants only
    # for the diversity cap applied to the short notes, keeping negation and words.
    return re.sub(r"\d+(?:[.,]\d+)*", "<number>", _note_key(text))


def _highlights(events):
    """Score by IDF and select chronological, diverse literal excerpts."""
    candidates = _candidates(events)
    if not candidates:
        return []
    df = Counter(word for _, _, words in candidates for word in set(words))
    total = len(candidates)

    def score(candidate):
        _, excerpt, words = candidate
        unique = set(words)
        salience = sum(log((total + 1) / (df[word] + 1)) + 1 for word in sorted(unique)) / len(unique)
        length = min(len(unique), 12) / 12
        return (salience + length + bool(_CUE.search(excerpt)) * .8
                + bool(re.search(r"\d", excerpt)) * .45 + bool(_URL.search(excerpt)) * .6)

    unique_count = len({_note_key(text) for _, text, _ in candidates})
    count = min(MAX_HIGHLIGHTS, max(1, ceil(sqrt(unique_count))))
    if unique_count <= 4:
        count = unique_count
    start = min(event["start_ms"] for event, _, _ in candidates)
    end = max(event["end_ms"] for event, _, _ in candidates)
    bands = {}
    scores = [score(candidate) for candidate in candidates]
    for i, candidate in enumerate(candidates):
        band = min(count - 1, (candidate[0]["start_ms"] - start) * count // max(1, end - start))
        bands.setdefault(band, []).append(i)
    for indices in bands.values():
        indices.sort(key=lambda i: (-scores[i], i))

    # Spread early choices over the source (first, last, then the largest remaining
    # gaps). This keeps coverage even when there are fewer templates than excerpts.
    priority, remaining = [], set(bands)
    while remaining:
        band = (min(remaining) if not priority else max(
            remaining, key=lambda b: (min(abs(b - p) for p in priority), -b)))
        priority.append(band)
        remaining.remove(band)

    selected, occupied, seen, templates = [], set(), set(), Counter()

    def choose(i, cap):
        key = _note_key(candidates[i][1])
        template = _template_key(candidates[i][1])
        if key in seen or templates[template] >= cap or len(selected) >= count:
            return False
        selected.append(i)
        seen.add(key)
        templates[template] += 1
        return True

    # Give every available template one chance before admitting a second variant.
    # A fallback allows multiple useful rows from a single long OCR event.
    ranked = sorted(range(total), key=lambda i: (-scores[i], i))
    for cap in (1, 2):
        for band in priority:
            if band not in occupied and len(selected) < count:
                for i in bands[band]:
                    if choose(i, cap):
                        occupied.add(band)
                        break
        for i in ranked:
            if len(selected) >= count:
                break
            choose(i, cap)
    selected.sort(key=lambda i: (candidates[i][0]["start_ms"], i))
    return [(candidates[i][0], candidates[i][1]) for i in selected]


def _link_details(raw):
    raw = raw.rstrip(".,;!?…»”’")
    while raw.endswith(")") and raw.count(")") > raw.count("("):
        raw = raw[:-1].rstrip(".,;!?…»”’")
    if not raw.lower().startswith(("https://", "http://")):
        if "://" in raw:
            return None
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
                root = f"https://github.com/{owner.casefold()}/{repo.casefold()}"
                suffix = "/".join(parts[2:])
                return "github_repository", root, root + ("/" + suffix if suffix else "")
    # Remove query strings/fragments: signed parameters and private tokens must not enter the index.
    url = urlunsplit((parsed.scheme, host, path or "/", "", ""))
    return "website", url, url


def _clean_url(raw):
    details = _link_details(raw)
    return details[:2] if details else None


def _safe_context(text):
    """Strip URL queries, fragments and rejected URLs before exporting excerpts."""
    def replace(match):
        details = _link_details(match.group(0))
        return details[2] if details else "[ссылка скрыта]"
    return _CONTEXT_URL.sub(replace, text)


def _topic_matches(text):
    """Return configured, safe rule labels, never arbitrary untrusted excerpt text."""
    for key, patterns in _TOPIC_PATTERNS.items():
        for label, pattern in patterns:
            if pattern.search(text):
                yield key, label


def _classify_resource(resource, context_signals):
    parsed = urlsplit(resource["url"])
    # Avoid interpreting the TLD (.ai, .ml, etc.) as a topic. For GitHub repositories
    # omit the owner: a developer's handle isn't evidence of the repository's purpose.
    if resource["kind"] == "github_repository":
        url_hint = parsed.path.rsplit("/", 1)[-1]
    else:
        url_hint = ".".join(parsed.hostname.split(".")[:-1]) + "/" + parsed.path
    signals = [{"category": key, "rule": rule, "source": "url"}
               for key, rule in _topic_matches(url_hint)]
    url_categories = {signal["category"] for signal in signals}
    signals.extend(context_signals.values())
    context_categories = {signal["category"] for signal in context_signals.values()}
    # A unique URL hint is preferred to a contextual hint. Ties are not guessed.
    strongest = url_categories or context_categories
    selected = (next(iter(strongest)) if len(strongest) == 1
                else "ambiguous" if strongest else "uncategorized")
    candidates = [key for key, _, _ in _TOPIC_RULES if key in (url_categories | context_categories)]
    resource.update({"category": selected, "category_label": _TOPIC_LABELS[selected],
                     "classification": {
                         "method": "keyword_heuristic_v1",
                         "verified": False,
                         "candidates": candidates,
                         "signals": signals,
                     }})


def _resources(events):
    found, contexts = {}, {}
    for event in events:
        if event["kind"] not in ("speech", "screen_text"):
            continue
        matches = list(_URL.finditer(event["text"]))
        for match in matches:
            details = _link_details(match.group(0))
            if not details:
                continue
            kind, url, mention_url = details
            detected = kind, url
            entry = found.setdefault(detected, {"kind": kind, "url": url, "verified": False,
                                                "mentions": [], "deep_links": []})
            if mention_url != url and mention_url not in entry["deep_links"]:
                entry["deep_links"].append(mention_url)
            # Sanitize the surrounding text before cutting the window; otherwise
            # a partial signed URL in a long event could survive redaction.
            before = _safe_context(event["text"][:match.start()])[-150:]
            after = _safe_context(event["text"][match.end():])[:150]
            context = " ".join((before + " " + mention_url + " " + after).split())
            # Multiple occurrences, even within a single event, remain separately
            # attributable to their place in the source event.
            entry["mentions"].append({**_evidence(event), "url": mention_url,
                                      "text_offset": match.start(), "context": context})
            # Do not attribute shared context to multiple links in one event.
            if len(matches) == 1:
                signals = contexts.setdefault(detected, {})
                for key, rule in _topic_matches(before + " " + after):
                    signals.setdefault((key, rule), {"category": key, "rule": rule,
                                                     "source": "single_link_context", "event_id": event["id"]})
    for detected, resource in found.items():
        _classify_resource(resource, contexts.get(detected, {}))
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
    notes.append(f"Найдено явных ссылок: {len(resources)}. См. resources.md "
                 "с предварительной группировкой по темам; "
                 "полная речь — transcript.txt, полные события — full.md.\n")

    index = ["# Найденные ресурсы\n\nЯвные ссылки из речи и текста на экране. "
             "Существование и содержимое не проверялись. Параметры запроса и фрагменты URL удалены; "
             "ссылки GitHub по возможности сведены к адресу репозитория, внутренние пути сохранены отдельно. "
             "Категории — неподтверждённая эвристика по ключевым словам в адресе и ближайшем контексте "
             "единственной ссылки; при неоднозначности сохраняются варианты, а не угадывается назначение. "
             "Проверьте ссылку и исходный фрагмент перед переходом.\n\n", origin]
    if not resources:
        index.append("Явных ссылок не обнаружено.\n")
    for kind, heading in (("github_repository", "GitHub-репозитории"), ("website", "Сайты")):
        group = [resource for resource in resources if resource["kind"] == kind]
        if group:
            index.append(f"## {heading}\n\n")
        for topic, topic_label in _TOPIC_LABELS.items():
            subset = [resource for resource in group if resource["category"] == topic]
            if subset:
                index.append(f"### {topic_label}\n\n")
            for resource in subset:
                index.append(_literal(resource["url"]) + "\n\n")
                if resource["deep_links"]:
                    index.append(_literal("Внутренние ссылки: " + "; ".join(resource["deep_links"])) + "\n")
                signals = resource["classification"]["signals"]
                if signals:
                    hints = [f"{_TOPIC_LABELS[signal['category']]} — {signal['rule']} "
                             f"({'адрес' if signal['source'] == 'url' else 'контекст [' + signal['event_id'] + ']'})"
                             for signal in signals]
                    index.append(_literal("Признаки: " + "; ".join(hints)) + "\n")
                for mention in resource["mentions"]:
                    label = "Речь" if mention["kind"] == "speech" else "Экран (OCR)"
                    index.append(_literal(f"{_span(mention)} · {label} · [{mention['event_id']}] · {mention['source']}") + "\n")
                    index.append(_literal("Контекст: " + mention["context"]) + "\n")
                index.append("\n")

    speech = [event for event in events if event["kind"] == "speech" and event["text"].strip()]
    transcript = ("\n\n".join(f"[{_span(event)}]\n{event['text'].strip()}" for event in speech) + "\n"
                  if speech else "Речь не обнаружена в доступных событиях.\n")
    return {"notes.md": "".join(notes), "resources.md": "".join(index),
            "resources.json": json.dumps({"v": 1, "source": source, "resources": resources},
                                         ensure_ascii=False, indent=2) + "\n",
            "transcript.txt": transcript}
