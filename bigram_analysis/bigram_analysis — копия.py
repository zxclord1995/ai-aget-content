#!/usr/bin/env python3
"""
bigram_analysis.py
==================

SEO-анализ страниц по биграммам: наша vs N конкурентов.

Вход:
  --input <dir>      Папка с подпапками our/ и competitors/
  ИЛИ
  --our <file>       (можно несколько -- хотя обычно одна)
  --competitor <f>   (несколько раз)

Выход в --output-dir:
  dashboard.html     Интерактивный дашборд (self-contained)
  analysis.xlsx      Полные данные + все контексты
  data.json          JSON со всеми вычисленными метриками
  dump/<label>.txt   (если --dump-text) — извлечённый текст для дебага

CLI:
  python bigram_analysis.py --input pages/freebets --output-dir out/freebets
  python bigram_analysis.py --our our.html --competitor c1.html --competitor c2.html \\
                            --output-dir out --dump-text

Зависимости:
  pip install trafilatura beautifulsoup4 lxml pymorphy3 razdel nltk scikit-learn \\
              openpyxl chardet
"""
import argparse
import json
import re
import statistics
import sys
import urllib.parse
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

import chardet
import trafilatura
from bs4 import BeautifulSoup, NavigableString, Comment
from nltk.collocations import BigramAssocMeasures, BigramCollocationFinder
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from razdel import sentenize, tokenize as razdel_tokenize
from sklearn.feature_extraction.text import TfidfVectorizer

import pymorphy3
MORPH = pymorphy3.MorphAnalyzer()

# ============================================================================
# CONFIG
# ============================================================================

# Базовый русский + английский стоп-лист.
# По умолчанию betting-domain и имена БК НЕ исключены — это будет опцией позже.
RU_STOP = {
    "и","в","во","не","что","он","на","я","с","со","как","а","то","все","она",
    "так","его","но","да","ты","к","у","же","вы","за","бы","по","только","ее",
    "мне","было","вот","от","меня","еще","нет","о","из","ему","теперь","когда",
    "даже","ну","вдруг","ли","если","уже","или","ни","быть","был","него","до",
    "вас","нибудь","опять","уж","вам","ведь","там","потом","себя","ничего","ей",
    "может","они","тут","где","есть","надо","ней","для","мы","тебя","их","чем",
    "была","сам","чтоб","без","будто","чего","раз","тоже","себе","под","будет",
    "ж","тогда","кто","этот","того","потому","этого","какой","совсем","ним",
    "здесь","этом","один","почти","мой","тем","чтобы","нее","сейчас","были",
    "куда","зачем","всех","никогда","можно","при","наконец","два","об","другой",
    "хоть","после","над","больше","тот","через","эти","нас","про","всего","них",
    "какая","много","разве","три","эту","моя","впрочем","хорошо","свою","этой",
    "перед","иногда","лучше","чуть","том","нельзя","такой","им","более","всегда",
    "конечно","всю","между","также","которые","которая","которого","которой",
    "ещё","ещё","всё","своей","своих","свои","своё","свой","наш","ваш",
    "это","весь","вся","всё","свой","который","также","однако","более","менее",
    "очень","просто","ещё","уже","так","тут","там","сам","сама","само","сами",
    "то","ту","те","тот","эта","эти","этот","этого","того","той","ту","все",
}
EN_STOP = {
    "the","a","an","and","or","but","if","then","is","are","was","were","be",
    "been","being","have","has","had","do","does","did","will","would","could",
    "should","may","might","must","can","this","that","these","those","i","you",
    "he","she","it","we","they","me","him","her","us","them","my","your","his",
    "its","our","their","of","in","on","at","to","for","with","by","from","as",
    "into","about","over","after","before","between","through","during","without",
    "within","along","across","behind","beyond","plus","versus","via","not","no",
    "nor","so","than","too","very","just","also","only","more","most","less","few",
}
STOP = RU_STOP | EN_STOP

# Токен:
#  - длина 3–30
#  - начинается с буквы или цифры (латиница/кириллица)
#  - содержит только буквы, цифры и дефис
#  - содержит хотя бы одну букву (отсекает чистые числа: 15000, 2026)
# Это даёт: cs2, 1xbet, bet365, pari, 100k. Отбрасывает: 15000, 2026, ----
TOKEN_RE = re.compile(r"^[a-zа-яё0-9][a-zа-яё0-9\-]+$", re.IGNORECASE)
HAS_LETTER_RE = re.compile(r"[а-яёa-z]", re.IGNORECASE)

# Per-domain селекторы для main content (когда trafilatura не справляется).
# Расширяется через --selectors <file.json> (на будущее, не в этом шаге).
DEFAULT_SELECTORS = {
    "legalbet.ru": ["main.site-content", "div.seo-text-container", "div.content-body"],
}

# Кэш лемматизации
_LEMMA_CACHE = {}

# Override-словарь для исправления ошибок pymorphy3 на тематических терминах.
# pymorphy3 не знает термины ниши, восстанавливает морфологию по правилам
# и иногда придумывает несуществующие нормальные формы.
# Расширять по мере обнаружения проблем.
LEMMA_FIX = {
    # ниша: беттинг / iGaming
    'фрибета': 'фрибет',      # 'фрибет/фрибету/фрибеты' → 'фрибета' (несуществующее ж.р.)
    'тоталый': 'тотал',       # 'тотал' → 'тоталый' (прилагательное, нет)
    'кэшбэка': 'кэшбэк',
    'кешбэка': 'кешбэк',
}

# Имена букмекеров и провайдеров — обходим pymorphy3, она ошибается на брендах:
# винлайн → винлайна, фонбет → фонбета, тенниси → теннися и т.п.
# Также объединяем латиницу/кириллицу: 'betboom' + 'бетбум' → одна лемма.
def _build_brand_aliases():
    """Для каждого бренда генерируем все падежные формы → канонический вариант."""
    # Базовые: каноническая форма + альтернативные написания (одна группа = одна лемма)
    BRAND_GROUPS = [
        # (канонический, [варианты написания])
        # Каноном выбран вариант который чаще встречается в русскоязычной нише
        ('винлайн',   ['винлайн', 'winline']),
        ('фонбет',    ['фонбет', 'fonbet']),
        ('бетсити',   ['бетсити', 'betcity']),
        ('BetBoom',   ['betboom', 'бетбум']),           # канон латиницей
        ('олимп',     ['олимп']),
        ('тенниси',   ['тенниси']),
        ('марафон',   ['марафон', 'marathon']),
        ('PARI',      ['pari', 'пари']),                 # канон латиницей
        ('париматч',  ['париматч', 'parimatch']),
        ('1xBet',     ['1xbet', '1хбет']),              # канон латиницей
        ('мелбет',    ['мелбет', 'melbet']),
        ('леон',      ['леон', 'leon']),
        ('балтбет',   ['балтбет', 'baltbet']),
        ('зенит',     ['зенит', 'zenit']),
        ('bet365',    ['bet365']),
        ('betway',    ['betway']),
        ('william',   ['william']),  # william hill — биграммой
        ('bwin',      ['bwin']),
        ('GGBet',     ['ggbet', 'gg.bet']),
        ('пинакл',    ['пинакл', 'pinnacle']),
        # ВАЖНО: сюда добавлять ТОЛЬКО уникальные имена брендов.
        # Обычные слова (например, «лига», «олимп» если в значении Олимпиады) — НЕ добавлять,
        # иначе они будут ошибочно считаться брендом во всех контекстах.
    ]
    aliases = {}
    # Падежные окончания для русских существительных м.р. неодуш.
    SUFFIXES = ['', 'а', 'у', 'е', 'ом', 'ов', 'ы', 'ам', 'ах', 'ами']
    for canonical, variants in BRAND_GROUPS:
        for v in variants:
            # Сам вариант → каноническая
            aliases[v.lower()] = canonical
            # Падежные формы (для русских вариантов)
            if not v.isascii():
                for s in SUFFIXES:
                    aliases[(v + s).lower()] = canonical
    return aliases

BRAND_ALIASES = _build_brand_aliases()
# Набор канонических форм брендов — для фильтра биграмм-перечислений
BRAND_CANONICAL = set(BRAND_ALIASES.values())

def lemmatize(word):
    # Сначала проверяем словарь брендов (обходим pymorphy3 для них)
    if word in BRAND_ALIASES:
        return BRAND_ALIASES[word]
    if word not in _LEMMA_CACHE:
        lem = MORPH.parse(word)[0].normal_form
        # Применяем override если pymorphy3 ошиблась
        _LEMMA_CACHE[word] = LEMMA_FIX.get(lem, lem)
    return _LEMMA_CACHE[word]

def is_valid_token(word):
    if not (3 <= len(word) <= 30):
        return False
    if not TOKEN_RE.match(word):
        return False
    if not HAS_LETTER_RE.search(word):
        return False
    if word in STOP:
        return False
    return True


# ============================================================================
# EXTRACT (шаг 3: table-split + per-domain selectors)
# ============================================================================

def detect_url(html):
    """Извлекает домен и полный URL из canonical/og:url. Возвращает dict или None.

    Поля:
      domain      — chess.com
      path        — /article/...
      full_url    — http(s)://chess.com/article/... — для href
      display     — chess.com/article/... — для отображения (без схемы)
      short_label — 'chess' (второй сегмент с конца, чтобы для sport.vbr.ru было 'vbr')
    """
    soup = BeautifulSoup(html, "lxml")
    for sel in ['link[rel="canonical"]', 'meta[property="og:url"]']:
        tag = soup.select_one(sel)
        if not tag:
            continue
        url = (tag.get('href') or tag.get('content', '') or '').strip()
        if not url:
            continue
        m = re.search(r'(https?)://(?:www\.)?([^/]+)(/.*)?', url)
        if m:
            scheme = m.group(1)
            domain = m.group(2)
            path = m.group(3) or '/'
            parts = domain.split('.')
            # Для bookmaker-ratings.ru → bookmaker-ratings
            # Для sport.vbr.ru → vbr
            # Для legalbet.ru → legalbet
            short_label = parts[-2] if len(parts) >= 2 else domain
            return {
                'scheme': scheme,
                'domain': domain,
                'path': path,
                'full_url': f"{scheme}://{domain}{path}",
                'display': f"{domain}{path}",
                'short_label': short_label,
            }
    return None

def detect_domain(html):
    """Совместимость со старым кодом — возвращает только домен."""
    info = detect_url(html)
    return info['domain'] if info else None

def try_custom_selector(html, selectors_map):
    """Пытается извлечь main content через per-domain селектор."""
    domain = detect_domain(html)
    if not domain:
        return "", None
    selectors = selectors_map.get(domain) or []
    if not selectors:
        return "", domain
    soup = BeautifulSoup(html, "lxml")
    for sel in selectors:
        node = soup.select_one(sel)
        if not node:
            continue
        # Снимаем noise tags внутри
        for t in node(["script","style","nav","footer","aside","header",
                       "form","noscript","iframe","svg"]):
            t.decompose()
        # Block-walk — единый примитив (берёт div/span, разрывает блоки)
        text = "\n".join(_walk_block_lines(node))
        if len(text) > 1000:
            return text, domain
    return "", domain

def _inject_table_separators(soup_or_tag):
    """
    Шаг 3: разрываем table-like контент перед get_text().
    После каждого <td>, <th>, <li>, <br>, <p>, <h1>..<h6> вставляем точку,
    чтобы razdel считал их отдельными предложениями.
    """
    BLOCK_TAGS = ['td', 'th', 'li', 'br', 'p', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'tr']
    for tag in soup_or_tag.find_all(BLOCK_TAGS):
        # Добавим точку с пробелом если её ещё нет
        if tag.string and not tag.string.rstrip().endswith(('.', '!', '?', ':', ';')):
            tag.append('. ')
        elif not tag.string:
            tag.append('. ')

def split_table_like_text(text):
    """
    Шаг 3 (часть 2): постобработка для trafilatura, которая возвращает текст
    без HTML-структуры. Заменяем явные табличные разделители на точки.
    """
    # 1. Пайпы (типичный разделитель ячеек таблицы или markdown)
    text = re.sub(r'\s*\|\s*', '. ', text)
    # 2. Типографские разделители колонок/маркеры
    text = re.sub(r'\s*[→•·▶►▸]\s*', '. ', text)
    # 3. Двойные переносы → точка с переносом
    text = re.sub(r'\n\s*\n', '.\n\n', text)
    # 4. Одиночный перенос без знака препинания + заглавная следом → точка
    text = re.sub(r'([^\s\.\!\?\;\:\,…])\n([А-ЯA-Z])', r'\1.\n\2', text)
    # 5. Несколько точек подряд → одна
    text = re.sub(r'\.{2,}', '.', text)
    return text

def _find_main_zone(soup):
    """Зона основного контента: <main> → role/id/class-аналоги → <body>."""
    zone = soup.find("main")
    if not zone:
        zone = soup.select_one(
            '[role="main"], #main, #content, .main-content, .content'
        )
    if not zone:
        zone = soup.find("body") or soup
    return zone

_BLOCK_TAGS = {"div","p","li","td","th","tr","blockquote","section","article",
               "ul","ol","dl","dd","dt","figure","figcaption","caption","table",
               "h1","h2","h3","h4","h5","h6","br","hr"}

def _walk_block_lines(node):
    """Обход ВСЕХ текстовых узлов с разрывом строки на блочных элементах.
    Берёт текст из <div>/<span> (div-вёрстки Next.js/Vue), не только из
    семантических p/li/td. Возвращает список строк (без дедупа)."""
    lines, buf = [], []
    def _flush():
        nonlocal buf
        if buf:
            line = re.sub(r"\s+", " ", " ".join(buf)).replace("\xa0", " ").strip()
            buf = []
            if len(line) >= 3:
                lines.append(line)
    for n in node.descendants:
        if isinstance(n, NavigableString) and not isinstance(n, Comment):
            s = str(n).strip()
            if s:
                buf.append(s)
        elif getattr(n, "name", None) in _BLOCK_TAGS:
            _flush()
    _flush()
    return lines

def _dedup_template_lines(text):
    """Глобальный дедуп шаблонных строк по маске цифр (\\d+ → '0'): строки,
    идентичные с точностью до чисел, схлопываются в первую. Снимает per-card
    повторы («Работает! проверено 1545 активаций за неделю» ×N, поля карточек
    «Мин. депозит», «Срок отыгрыша» ×16), которые консекутив-дедуп не ловит.
    Слова/бренды различают строки → таблицы сравнения с разными подписями
    сохраняются; режется только чистый шаблон, где меняется лишь число.

    Применяется единообразно ко всем путям извлечения (custom/trafilatura/walk),
    чтобы наша страница и конкуренты чистились одинаково — иначе gap нечестный."""
    seen, out = set(), []
    for line in text.split("\n"):
        s = line.strip()
        if len(s) < 3:
            continue
        key = re.sub(r"\d+", "0", s)
        if key not in seen:
            seen.add(key)
            out.append(s)
    return "\n".join(out)

def extract_main_zone(soup):
    """
    Полный обход зоны <main> через block-walk (берёт div/span-контент, который
    trafilatura теряет на div-вёрстках). БЕЗ дедупа — дедуп общий шаг ниже.

    Возвращает (text, zone_words):
      text       — сырой текст зоны (\\n между блоками)
      zone_words — сырой объём зоны get_text (знаменатель покрытия)
    """
    soup_copy = BeautifulSoup(str(soup), "lxml")
    for tag in soup_copy(["script","style","noscript","header","footer",
                          "nav","aside","form","iframe","svg"]):
        tag.decompose()
    zone = _find_main_zone(soup_copy)
    zone_words = len(zone.get_text(" ", strip=True).split())
    return "\n".join(_walk_block_lines(zone)), zone_words

def classify_layout(soup):
    """
    Листинг vs статья по сигнатуре повторяющихся карточек (порт детектора
    аудит-пайплайна). На листингах trafilatura теряет образовательный шлейф
    после карточек → для них принудительно берём полный обход зоны.
    """
    zone = _find_main_zone(soup)
    sigs = Counter()
    for tag in zone.find_all(["a","article","div","li"], recursive=True):
        cls = tag.get("class") or []
        if not cls:
            continue
        if any(re.search(r"filter|btn-|button|^header|^footer|^nav-", c, re.I)
               for c in cls):
            continue
        sigs[tag.name + "|" + " ".join(sorted(cls))] += 1
    POSITIVE = r"\b(bonus|offer|promo|product|tile|entry|card|cart|listing)\b"
    WEAK     = r"\b(item|article)\b"
    NEGATIVE = (r"\b(menu|breadcrumb|tab|filter|navigation|header|footer|"
                r"sidebar|widget|toolbar)\b")
    best_score, best_count = 0, 0
    for sig, count in sigs.most_common(15):
        if count < 5:
            break
        low = sig.lower()
        score = (2 * len(re.findall(POSITIVE, low))
                 + 1 * len(re.findall(WEAK, low))
                 - 3 * len(re.findall(NEGATIVE, low)))
        score += 2 if count >= 30 else 1 if count >= 15 else 0
        if score > best_score:
            best_score, best_count = score, count
    return "listing" if (best_score >= 2 and best_count >= 10) else "article"

def _zone_coverage(text, zone_words):
    """Доля извлечённого от видимого в зоне. None если зону не оценить."""
    if not zone_words:
        return None
    return round(len(text.split()) / zone_words, 3)

# Порог: если trafilatura забрала < этой доли зоны → считаем недозабором
TRAFILATURA_MIN_COVERAGE = 0.55

def smart_extract(html, selectors_map=None):
    """
    Извлечение основного контента с защитой от тихого недозабора.

    Конвейер:
      1) custom-селектор по домену (если задан и дал >5000 символов)
      2) trafilatura
      3) если layout=листинг ИЛИ trafilatura забрала < TRAFILATURA_MIN_COVERAGE
         от зоны <main> → берём полный обход зоны (extract_main_zone)
      4) иначе trafilatura (если >5000 символов)
      5) фоллбэк — всё равно обход зоны (лучше обрезки/пустоты)
    Во ВСЕХ ветках: дедуп шаблонных строк (_dedup_template_lines) + table-split.
    Дедуп единообразен → наша страница и конкуренты чистятся одинаково.

    Возвращает (text, method, domain, coverage):
      coverage — доля «дотянулись» (объём ДО дедупа / сырой объём зоны <main>).
                 Дедуп её не занижает. Видна в Сводке/stdout, в расчёте не участвует.
    """
    selectors_map = selectors_map or DEFAULT_SELECTORS
    soup = BeautifulSoup(html, "lxml")

    # Знаменатель покрытия + полный обход зоны (кандидат-фоллбэк)
    zone_text, zone_words = extract_main_zone(soup)

    def _finish(raw_text, method):
        # coverage по сырому reach, дедуп — только на возвращаемом тексте
        cov = _zone_coverage(raw_text, zone_words)
        return split_table_like_text(_dedup_template_lines(raw_text)), method, domain, cov

    # 1) Custom selector
    ctext, domain = try_custom_selector(html, selectors_map)
    if len(ctext) > 5000:
        return _finish(ctext, 'custom_selector')

    # 2) Trafilatura
    t = trafilatura.extract(
        html, include_comments=False, include_tables=True,
        favor_recall=True, deduplicate=True,
    ) or ""
    traf_words = len(t.split())

    # 3) Решение о фоллбэке на полный обход
    layout = classify_layout(soup)
    thin = zone_words > 200 and traf_words / max(zone_words, 1) < TRAFILATURA_MIN_COVERAGE
    if zone_words > 0 and (layout == 'listing' or thin):
        return _finish(zone_text, 'main_zone_walk')

    # 4) Trafilatura прошла
    if len(t) > 5000:
        return _finish(t, 'trafilatura')

    # 5) Фоллбэк: обход зоны всегда лучше, чем обрезанная trafilatura
    if zone_words > 0:
        return _finish(zone_text, 'main_zone_walk')
    return _finish(t, 'trafilatura')

def read_html_file(path):
    """
    Чтение HTML с chardet-детектом кодировки + errors='replace'.
    Автоматически распознаёт MHTML (Chrome 'Save as → Webpage Single File')
    и извлекает из него HTML-часть.
    """
    raw = Path(path).read_bytes()
    enc = chardet.detect(raw[:50000])['encoding'] or 'utf-8'
    try:
        text = raw.decode(enc, errors='replace')
    except (LookupError, TypeError):
        text = raw.decode('utf-8', errors='replace')
        enc = 'utf-8'

    # MHTML-детект: первые 2000 символов содержат email-заголовки
    head = text[:2000].lower()
    is_mhtml = (
        'mime-version:' in head
        and ('content-type: multipart/' in head or 'content-location:' in head)
    )
    if is_mhtml or str(path).lower().endswith(('.mhtml', '.mht')):
        import email
        msg = email.message_from_bytes(raw)
        for part in msg.walk():
            if part.get_content_type() == 'text/html':
                charset = part.get_content_charset() or 'utf-8'
                payload = part.get_payload(decode=True)
                if payload:
                    return payload.decode(charset, errors='replace'), f"mhtml({charset})"
        # MHTML без HTML-части — вернём как есть
        return text, enc + ' (mhtml без html)'

    return text, enc


# ============================================================================
# TOKENIZE & ANALYZE_PAGE (шаг 1: --dump-text)
# ============================================================================

def tokenize_text(text):
    """text -> (sentences_lemmas, sentences_orig). Биграммы потом не пересекают границы.
    Пост-обработка razdel: склеиваем смежные токены типа cs+2 → cs2, legal+15 → legal15
    (razdel расщепляет такие, нам нужно обратно для биграмм типа 'cs2 ставка').
    """
    sentences_lemmas = []
    sentences_orig = []
    for sent in sentenize(text):
        raw = sent.text.strip()
        if not raw:
            continue
        # Собираем razdel-токены с позициями
        rd = list(razdel_tokenize(raw))
        # Склеиваем смежные: если конец токена == начало следующего И один из них с цифрой
        merged = []
        i = 0
        while i < len(rd):
            cur = rd[i]
            text_cur = cur.text
            # Пробуем приклеить следующий
            while i + 1 < len(rd):
                nxt = rd[i + 1]
                # adjacent (нет пробела между)
                if cur.stop != nxt.start:
                    break
                # один из них с цифрой и оба алфанумерик
                combo = text_cur + nxt.text
                if not re.match(r'^[a-zа-яё0-9\-]+$', combo, re.IGNORECASE):
                    break
                if not (any(c.isdigit() for c in text_cur) or any(c.isdigit() for c in nxt.text)):
                    break
                text_cur = combo
                cur = type(cur)(cur.start, nxt.stop, text_cur)
                i += 1
            merged.append(text_cur)
            i += 1

        tokens = []
        for w in merged:
            w = w.lower()
            if not is_valid_token(w):
                continue
            lemma = lemmatize(w)
            if lemma in STOP or len(lemma) < 3:
                continue
            tokens.append(lemma)
        if len(tokens) >= 2:
            sentences_lemmas.append(tokens)
            sentences_orig.append(raw)
    return sentences_lemmas, sentences_orig

def extract_bigrams(sentences):
    """Извлечь биграммы внутри предложений.
    Пропускаем пары «бренд+бренд» — это артефакты перечислений типа
    «Фонбет, БЕТСИТИ, Балтбет», которые семантически не несут смысла."""
    out = []
    for sent in sentences:
        for i in range(len(sent) - 1):
            w1, w2 = sent[i], sent[i + 1]
            # Skip биграмм где оба слова — известные бренды (перечисление)
            if w1 in BRAND_CANONICAL and w2 in BRAND_CANONICAL:
                continue
            out.append((w1, w2))
    return out

def analyze_page(html_path, dump_dir=None, selectors_map=None, verbose=True):
    """
    Полный pipeline для одной страницы.
    dump_dir: если задан, записывается <label>.txt с извлечённым текстом (шаг 1).

    label / source / full_url берутся из canonical/og:url страницы, если найдены.
    Иначе fallback на имя файла.
    """
    html, enc = read_html_file(html_path)
    text, method, domain, coverage = smart_extract(html, selectors_map=selectors_map)

    sentences_lemmas, sentences_orig = tokenize_text(text)
    bigrams = extract_bigrams(sentences_lemmas)
    tokens = [t for s in sentences_lemmas for t in s]

    # Извлечение URL для красивых label и clickable ссылок в дашборде
    url_info = detect_url(html)
    if url_info:
        label = url_info['short_label']      # 'legalbet', 'metaratings', 'vbr'
        source = url_info['display']          # 'legalbet.ru/bonus/sets/free-bet/'
        full_url = url_info['full_url']       # 'https://legalbet.ru/bonus/sets/free-bet/'
    else:
        # Fallback на имя файла, плюс пытаемся достать домен из smart_extract
        label = Path(html_path).stem
        source = domain or label
        full_url = f"https://{domain}" if domain else None

    page = {
        "label": label,
        "path": str(html_path),
        "source": source,
        "full_url": full_url,
        "n_chars": len(text),
        "n_tokens": len(tokens),
        "n_sentences": len(sentences_lemmas),
        "sentences": sentences_lemmas,
        "raw_sentences": sentences_orig,
        "tokens": tokens,
        "bigram_counts": Counter(bigrams),
        "token_counts": Counter(tokens),
        "_extract_method": method,
        "_coverage": coverage,
        "_encoding": enc,
    }

    if dump_dir:
        dump_dir = Path(dump_dir)
        dump_dir.mkdir(parents=True, exist_ok=True)
        # Имя dump-файла — по label, но если есть конфликт (две страницы с одним label),
        # добавляем суффикс
        dump_path = dump_dir / f"{label}.txt"
        if dump_path.exists():
            dump_path = dump_dir / f"{label}__{Path(html_path).stem}.txt"
        header = (
            f"# bigram_analysis.py --dump-text\n"
            f"# label:       {label}\n"
            f"# source:      {source}\n"
            f"# full_url:    {full_url or '(не определён)'}\n"
            f"# path:        {html_path}\n"
            f"# encoding:    {enc}\n"
            f"# extract via: {method}\n"
            f"# coverage:    {f'{coverage:.0%}' if coverage is not None else 'n/a'} (извлечено / видимо в <main>)\n"
            f"# chars:       {len(text):,}\n"
            f"# sentences:   {len(sentences_lemmas):,}\n"
            f"# tokens:      {len(tokens):,}\n"
            f"# uniq bigrams: {len(page['bigram_counts']):,}\n"
            f"# ---------- BEGIN TEXT ----------\n\n"
        )
        dump_path.write_text(header + text, encoding='utf-8')
        page["_dump_file"] = dump_path.name

    if verbose:
        cov_str = f"{coverage:.0%}" if coverage is not None else "n/a"
        warn = "  ⚠ ТОНКОЕ ИЗВЛЕЧЕНИЕ" if (coverage is not None and coverage < 0.60) else ""
        print(f"  [{label}] via {method} (покрытие {cov_str}): {len(text):,} chars → "
              f"{len(sentences_lemmas):,} sent → {len(tokens):,} tok → "
              f"{len(page['bigram_counts']):,} uniq bigrams{warn}")
    return page


# ============================================================================
# AGGREGATE: gap_score, кластеризация, метрики
# ============================================================================

def compute_aggregates(our_pages, comp_pages, min_freq=2, top_n=300):
    """Возвращает (top_bigrams, universe_size).
    top_bigrams: list of dicts {bg, of, cf, cov, gapScore, by_competitor: {pid: count}}
    """
    our_total = Counter()
    for p in our_pages:
        our_total.update(p['bigram_counts'])
    comp_total = Counter()
    for p in comp_pages:
        comp_total.update(p['bigram_counts'])

    universe = set()
    all_pages = our_pages + comp_pages
    for p in all_pages:
        for bg, c in p['bigram_counts'].items():
            if c >= min_freq:
                universe.add(bg)

    n_comp = len(comp_pages)
    min_cov = max(2, n_comp - 1) if n_comp >= 3 else 1

    candidates = []
    for bg in universe:
        cf = comp_total[bg]
        if cf < min_freq:
            continue
        n_with = sum(1 for p in comp_pages if bg in p['bigram_counts'])
        if n_comp >= 3 and n_with < 2:
            continue
        of = our_total[bg]
        avg_comp_abs = cf / max(n_comp, 1)
        of_share = of / (of + max(avg_comp_abs, 0.5))
        gap_score = cf * (1 - of_share)

        # Нормированные значения (на 1000 слов) — единые с картой плотности
        our_tokens = sum(p['n_tokens'] for p in our_pages) or 1
        our_norm = (of / our_tokens) * 1000
        comp_norms = []
        for p in comp_pages:
            cnt = p['bigram_counts'].get(bg, 0)
            comp_norms.append((cnt / max(p['n_tokens'], 1)) * 1000)
        avg_comp_norm = sum(comp_norms) / len(comp_norms) if comp_norms else 0

        # Разрыв в виде "во сколько раз меньше/больше" (нормированно)
        if our_norm > 0:
            if our_norm < avg_comp_norm:
                ratio = avg_comp_norm / our_norm
                direction = "down"   # у нас меньше
            elif our_norm > avg_comp_norm:
                ratio = our_norm / max(avg_comp_norm, 0.0001)
                direction = "up"     # у нас больше
            else:
                ratio = 1.0
                direction = "equal"
        else:
            ratio = None
            direction = "absent"     # у нас нет

        entry = {
            "bg": " ".join(bg),
            "_bg_tuple": bg,
            "of": of,
            "cf": cf,
            "cov": n_with,
            "gapScore": gap_score,
            # Новые поля для понятного отображения
            "avg_comp_abs": round(avg_comp_abs, 1),
            "our_norm": round(our_norm, 2),
            "avg_comp_norm": round(avg_comp_norm, 2),
            "ratio": round(ratio, 1) if ratio is not None else None,
            "direction": direction,
            # Целевое значение в нашем масштабе (для v2 ТЗ)
            "target_abs": round(avg_comp_norm * our_tokens / 1000),
            "delta_abs": max(0, round(avg_comp_norm * our_tokens / 1000) - of),
        }
        for p in comp_pages:
            entry[p['label']] = p['bigram_counts'].get(bg, 0)
        candidates.append(entry)

    candidates.sort(key=lambda b: -b['gapScore'])
    return candidates[:top_n], len(universe)

def find_natural_form(bg_tuple, all_pages):
    """Возвращает наиболее частую исходную словоформу биграммы.
    Для леммы 'букмекерский контора' вернёт 'букмекерская контора' или
    'букмекерских контор' — что чаще встречается в реальных текстах.

    Если в текстах не найдено вхождений — fallback на лемму.
    """
    w1, w2 = bg_tuple
    forms = Counter()
    for page in all_pages:
        for idx, lemmas in enumerate(page['sentences']):
            for j in range(len(lemmas) - 1):
                if lemmas[j] == w1 and lemmas[j + 1] == w2:
                    # Восстанавливаем исходные формы из raw_sentence
                    raw = page['raw_sentences'][idx]
                    rd_tokens = []
                    for tok in razdel_tokenize(raw):
                        w = tok.text.lower()
                        if not is_valid_token(w):
                            continue
                        lemma = lemmatize(w)
                        if lemma in STOP or len(lemma) < 3:
                            continue
                        rd_tokens.append((tok.text, lemma))
                    for k in range(len(rd_tokens) - 1):
                        if rd_tokens[k][1] == w1 and rd_tokens[k + 1][1] == w2:
                            # Сохраняем оригинал, но в lowercase для агрегации
                            pair = f"{rd_tokens[k][0].lower()} {rd_tokens[k + 1][0].lower()}"
                            forms[pair] += 1
                            break
                    break  # один пример с предложения
    if forms:
        return forms.most_common(1)[0][0]
    return f"{w1} {w2}"  # fallback на лемму


def cluster_bigrams(bigrams, max_passes=5):
    """Кластеризация по самой редкой не-generic лемме с адаптивным порогом."""
    lemma_df = Counter()
    for b in bigrams:
        for w in set(b['_bg_tuple']):
            lemma_df[w] += 1

    def cluster_pass(generic_set):
        clusters = defaultdict(list)
        for i, b in enumerate(bigrams):
            words = set(b['_bg_tuple'])
            non_gen = [(w, lemma_df[w]) for w in words if w not in generic_set]
            if non_gen:
                key = min(non_gen, key=lambda x: x[1])[0]
            else:
                key = min(words, key=lambda w: lemma_df[w])
            clusters[key].append(i)
        return clusters

    generic = {w for w, df in lemma_df.items() if df > len(bigrams) * 0.10}
    for _ in range(max_passes):
        clusters = cluster_pass(generic)
        biggest_key = max(clusters, key=lambda k: len(clusters[k]))
        if len(clusters[biggest_key]) > len(bigrams) * 0.25:
            generic.add(biggest_key)
            continue
        break

    cluster_items = sorted(
        clusters.items(),
        key=lambda kv: -sum(bigrams[i]['gapScore'] for i in kv[1])
    )

    cluster_data = []
    bg_to_cluster = {}
    cid = 0
    for key, indices in cluster_items:
        if len(indices) == 1:
            continue
        c_id = f"c{cid:02d}"
        cid += 1
        cluster_data.append({"id": c_id, "title": key, "size": len(indices)})
        for i in indices:
            bg_to_cluster[i] = c_id

    n_singles = 0
    for i in range(len(bigrams)):
        if i not in bg_to_cluster:
            bg_to_cluster[i] = "other"
            n_singles += 1
    if n_singles:
        cluster_data.append({"id": "other", "title": "одиночки и общие", "size": n_singles})

    for i, b in enumerate(bigrams):
        b['cluster'] = bg_to_cluster[i]
    return cluster_data, sorted(generic)

def compute_tfidf(all_pages, top_n=10):
    docs = []
    for p in all_pages:
        parts = []
        for bg, c in p['bigram_counts'].items():
            parts.extend(["_".join(bg)] * c)
        docs.append(" ".join(parts))
    if not any(docs):
        return {p['label']: [] for p in all_pages}
    vec = TfidfVectorizer(token_pattern=r"\S+", min_df=1, max_df=0.95)
    try:
        tfidf = vec.fit_transform(docs)
    except ValueError:
        return {p['label']: [] for p in all_pages}
    terms = vec.get_feature_names_out()
    out = {}
    for i, p in enumerate(all_pages):
        scores = tfidf[i].toarray()[0]
        top_idx = scores.argsort()[::-1][:top_n]
        out[p['label']] = [
            [terms[idx].replace("_", " "), float(scores[idx])]
            for idx in top_idx if scores[idx] > 0
        ]
    return out

def compute_pmi(all_pages, top_n=10, min_freq=3):
    bam = BigramAssocMeasures()
    out = {}
    for p in all_pages:
        flat = p['tokens']
        if len(flat) < 50:
            out[p['label']] = []
            continue
        finder = BigramCollocationFinder.from_words(flat)
        finder.apply_freq_filter(min_freq)
        scored = finder.score_ngrams(bam.pmi)[:top_n]
        out[p['label']] = [[" ".join(bg), float(s)] for bg, s in scored]
    return out

def annotate_pmi_stars(bigrams, pmi_data, comp_labels):
    """Добавляет в каждую биграмму pmiCount и pmiStars (★ если в top-PMI у конкурентов)."""
    for b in bigrams:
        cnt = sum(
            1 for lbl in comp_labels
            if any(item[0] == b['bg'] for item in pmi_data.get(lbl, []))
        )
        b['pmiCount'] = cnt
        b['pmiStars'] = 2 if cnt >= 4 else 1 if cnt >= 2 else 0


# ============================================================================
# CONTEXTS: сбор примеров с центрированной обрезкой
# ============================================================================

def find_contexts(bg_tuple, page, max_n=5, max_chars=500):
    """Возвращает list оригинальных предложений где биграмма встречается.
    При обрезке — окно центрируется на биграмме (не режется с начала)."""
    w1, w2 = bg_tuple
    stem1 = w1[:max(4, len(w1) - 2)] if len(w1) > 4 else w1
    stem2 = w2[:max(4, len(w2) - 2)] if len(w2) > 4 else w2
    bg_re = re.compile(
        rf'\b\w*{re.escape(stem1)}\w*\s+\w*{re.escape(stem2)}\w*\b',
        re.IGNORECASE | re.UNICODE,
    )
    out = []
    for idx, lemmas in enumerate(page['sentences']):
        for j in range(len(lemmas) - 1):
            if lemmas[j] == w1 and lemmas[j + 1] == w2:
                raw = page['raw_sentences'][idx]
                if len(raw) <= max_chars:
                    out.append(raw)
                else:
                    m = bg_re.search(raw)
                    if m:
                        half = max_chars // 2
                        start = max(0, m.start() - half)
                        end = min(len(raw), m.end() + half)
                        if start > 0:
                            sp = raw.find(' ', start)
                            if sp != -1 and sp - start < 30:
                                start = sp + 1
                        prefix = "…" if start > 0 else ""
                        suffix = "…" if end < len(raw) else ""
                        out.append(prefix + raw[start:end].strip() + suffix)
                    else:
                        out.append(raw[:max_chars - 1] + "…")
                break
        if len(out) >= max_n:
            break
    return out

def collect_contexts(top_bigrams, all_pages, max_n=5, max_chars=500):
    """{bg_text: {page_label: [examples]}}"""
    out = {}
    for b in top_bigrams:
        bg_text = b['bg']
        bg_tuple = b['_bg_tuple']
        ctxs = {}
        for p in all_pages:
            examples = find_contexts(bg_tuple, p, max_n=max_n, max_chars=max_chars)
            if examples:
                ctxs[p['label']] = examples
        if ctxs:
            out[bg_text] = ctxs
    return out


# ============================================================================
# REPORT_XLSX
# ============================================================================

HEAD_FILL = PatternFill("solid", start_color="0D1117")
HEAD_FONT = Font(name="Calibri", bold=True, color="FFFFFF")
OUR_FILL = PatternFill("solid", start_color="D4F4DD")
DANGER_FILL = PatternFill("solid", start_color="FDD9D6")

def _xlsx_header(ws, headers):
    for c, h in enumerate(headers, 1):
        cell = ws.cell(1, c, h)
        cell.font = HEAD_FONT
        cell.fill = HEAD_FILL
        cell.alignment = Alignment(horizontal="left", vertical="center")
    ws.row_dimensions[1].height = 22

def build_xlsx(our_pages, comp_pages, top_bigrams, clusters_data,
               contexts_full, diag, output_path):
    """4 листа: Сводка, Точки роста, Контексты, Карта плотности."""
    all_pages = our_pages + comp_pages
    comp_labels = [p['label'] for p in comp_pages]

    wb = Workbook()
    # ----- Сводка -----
    ws = wb.active
    ws.title = "Сводка"
    _xlsx_header(ws, ["Тип", "Страница", "Источник", "Символов", "Слов (лемм)",
                      "Предложений", "Уникальных биграмм"])
    for r, p in enumerate(all_pages, 2):
        ws.cell(r, 1, "наша" if p in our_pages else "конкурент")
        ws.cell(r, 2, p['label'])
        ws.cell(r, 3, p.get('source', ''))
        ws.cell(r, 4, p['n_chars'])
        ws.cell(r, 5, p['n_tokens'])
        ws.cell(r, 6, p['n_sentences'])
        ws.cell(r, 7, len(p['bigram_counts']))
        if p in our_pages:
            for c in range(1, 8):
                ws.cell(r, c).fill = OUR_FILL
    for col, w in [("A", 12), ("B", 22), ("C", 26), ("D", 12),
                   ("E", 14), ("F", 14), ("G", 18)]:
        ws.column_dimensions[col].width = w
    ws.freeze_panes = "A2"

    # Диагностика — отдельный блок ниже
    r_diag = len(all_pages) + 3
    ws.cell(r_diag, 1, "Диагностика").font = Font(bold=True, size=12)
    diag_rows = [
        ("Покрытие словаря",  f"{diag['coverage_pct']}%", diag['coverage_sub']),
        ("Объём vs медиана",  f"{diag['density_pct']}%",  diag['density_sub']),
        ("Точек роста",       diag['gap_count'],          diag['gap_sub']),
        ("Вердикт",           "",                          diag['verdict']),
    ]
    for i, (k, v, sub) in enumerate(diag_rows, r_diag + 1):
        ws.cell(i, 1, k)
        ws.cell(i, 2, v)
        ws.cell(i, 3, sub)

    # ----- Точки роста -----
    ws = wb.create_sheet("Точки роста")
    headers = ["Биграмма", "Разрыв", "У них (сред.)", "У нас", "Охват",
               "Тема"] + [f"у {lbl}" for lbl in comp_labels]
    _xlsx_header(ws, headers)
    sorted_bgs = sorted(top_bigrams, key=lambda b: -b['gapScore'])
    cluster_title = {c['id']: c['title'] for c in clusters_data}
    for r, b in enumerate(sorted_bgs, 2):
        ws.cell(r, 1, b['bg'])
        # Разрыв в виде ×N↓ / (нет у нас) / ×N↑
        if b.get('direction') == 'absent':
            gap_str = '(нет у нас)'
        elif b.get('direction') == 'down':
            gap_str = f"×{b['ratio']:.1f}↓"
        elif b.get('direction') == 'up':
            gap_str = f"×{b['ratio']:.1f}↑"
        else:
            gap_str = '≈'
        ws.cell(r, 2, gap_str)
        ws.cell(r, 3, b.get('avg_comp_abs', round(b['cf'] / max(len(comp_pages), 1), 1)))
        ws.cell(r, 4, b['of'])
        ws.cell(r, 5, f"{b['cov']}/{len(comp_pages)}")
        ws.cell(r, 6, cluster_title.get(b.get('cluster'), "—"))
        for col_off, lbl in enumerate(comp_labels, 7):
            ws.cell(r, col_off, b.get(lbl, 0))
        if b['of'] == 0 and b['cf'] > 0:
            ws.cell(r, 4).fill = DANGER_FILL
    for col, w in [("A", 32), ("B", 12), ("C", 14), ("D", 10), ("E", 10),
                   ("F", 22)]:
        ws.column_dimensions[col].width = w
    for i in range(7, 7 + len(comp_labels)):
        ws.column_dimensions[get_column_letter(i)].width = 16
    ws.freeze_panes = "B2"

    # ----- Контексты (длинный формат) -----
    ws = wb.create_sheet("Контексты")
    _xlsx_header(ws, ["Биграмма", "Разрыв", "Страница", "Тип", "Источник", "Пример"])
    r = 2
    for b in sorted_bgs:
        ctxs = contexts_full.get(b['bg'], {})
        if not ctxs and b['of'] == 0:
            # Помечаем что у нас вообще нет
            our = our_pages[0] if our_pages else None
            if our:
                ws.cell(r, 1, b['bg'])
                ws.cell(r, 2, round(b['gapScore'], 1))
                ws.cell(r, 3, our['label'])
                ws.cell(r, 4, "наша")
                ws.cell(r, 5, our.get('source', ''))
                ws.cell(r, 6, "— биграмма не встречается —")
                ws.cell(r, 6).font = Font(italic=True, color="808080")
                for c in range(1, 7):
                    ws.cell(r, c).fill = DANGER_FILL
                r += 1
        for p in all_pages:
            examples = ctxs.get(p['label'], [])
            for ex in examples:
                ws.cell(r, 1, b['bg'])
                ws.cell(r, 2, round(b['gapScore'], 1))
                ws.cell(r, 3, p['label'])
                ws.cell(r, 4, "наша" if p in our_pages else "конкурент")
                ws.cell(r, 5, p.get('source', ''))
                ws.cell(r, 6, ex)
                if p in our_pages:
                    for c in range(1, 7):
                        ws.cell(r, c).fill = OUR_FILL
                r += 1
    for col, w in [("A", 28), ("B", 10), ("C", 20), ("D", 12),
                   ("E", 24), ("F", 90)]:
        ws.column_dimensions[col].width = w
    ws.freeze_panes = "A2"
    for row in ws.iter_rows(min_row=2, min_col=6, max_col=6):
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical="top")

    # ----- Карта плотности -----
    ws = wb.create_sheet("Карта плотности")
    top30 = sorted_bgs[:30]
    page_labels = [p['label'] for p in all_pages]
    _xlsx_header(ws, ["Биграмма", "Разрыв"] +
                 [f"{lbl} (на 1000 слов)" for lbl in page_labels])
    for r, b in enumerate(top30, 2):
        ws.cell(r, 1, b['bg'])
        ws.cell(r, 2, round(b['gapScore'], 1))
        for c_off, p in enumerate(all_pages, 3):
            cnt = b.get(p['label'], b['of'] if p in our_pages else 0)
            norm = round(1000 * cnt / max(p['n_tokens'], 1), 2)
            ws.cell(r, c_off, norm)
            if p in our_pages:
                ws.cell(r, c_off).fill = OUR_FILL
    for col, w in [("A", 32), ("B", 10)]:
        ws.column_dimensions[col].width = w
    for i in range(3, 3 + len(page_labels)):
        ws.column_dimensions[get_column_letter(i)].width = 22
    ws.freeze_panes = "C2"

    wb.save(output_path)


# ============================================================================
# REPORT_HTML
# ============================================================================

# Контент explainer'а (8 секций), привязан к данным
def _build_explainer_data(diag, universe_size, n_comp, top_n=30):
    return [
        {"title": "Биграмма", "paragraphs": [
            "Пара соседних слов после нормализации (лемматизации, удаления стоп-слов). Не пересекает границы предложений. Например: «букмекерская контора», «программа лояльности», «срок отыгрыша»."
        ]},
        {"title": "Universe (поле анализа)", "paragraphs": [
            f"Все биграммы со всех страниц, у которых частота <b>≥ 2 хотя бы у одной страницы</b>. Одиночные исключаются — они часто опечатки или артефакты парсинга. На текущем кейсе — <b>{universe_size}</b> биграмм."
        ]},
        {"title": "Общий словарь темы", "paragraphs": [
            f"Биграммы, которые встречаются <b>у всех {n_comp} конкурентов с частотой ≥ 2 у каждого</b>. Это то, что вся ниша считает обязательным."
        ]},
        {"title": "Покрытие словаря", "paragraphs": [
            "Доля биграмм общего словаря, которых у нас <b>не меньше медианы конкурентов</b>. " + diag.get('coverage_sub', '')
        ]},
        {"title": "Разрыв", "paragraphs": [
            "Во сколько раз меньше упоминаний биграммы у нас по сравнению со средним конкурентом, нормированно на 1000 слов текста.",
            "!ratio = avg_comp_norm / our_norm",
            "где our_norm = of × 1000 / (наши слова), avg_comp_norm — среднее по нормированным частотам конкурентов. Нормировка позволяет честно сравнивать страницы разной длины."
        ]},
        {"title": "Пример расчёта", "paragraphs": [
            "!У нас: 11 на 3337 слов = 3.3/1000<br>У конкурентов: 15/1075, 38/2890, 17/3507 = 13.95 + 13.15 + 4.85<br>Среднее на 1000 слов: 10.6<br><b>Разрыв: 10.6 / 3.3 = ×3.2↓</b>"
        ]},
        {"title": "Точка роста", "paragraphs": [
            f"Биграмма с разрывом &gt; 1 — значимое отставание. На странице — <b>{diag.get('gap_count', 0)}</b> точек роста. Топ-{top_n} закрывает <b>{diag.get('top_n_pct', 0)}%</b> всей дельты."
        ]},
    ]

def build_html_dashboard(data, output_path, xlsx_filename="analysis.xlsx"):
    """Подставляет данные в template и сохраняет HTML."""
    html = HTML_TEMPLATE
    # Сначала строковые замены
    meta = data['meta']
    replacements = {
        "__OUR_PATH__":         meta.get('our_path', ''),
        "__SUBTITLE__":         meta.get('subtitle', ''),
        "__OUR_URL_DISPLAY__":  meta.get('our_url_display', ''),
        "__COMPETITORS_NOTE__": meta.get('competitors_note', ''),
        "__MIN_FREQ__":         str(meta.get('min_freq', 2)),
        "__TOP_N__":            str(meta.get('top_n', 300)),
        "__XLSX_FILENAME__":    xlsx_filename,
    }
    for k, v in replacements.items():
        html = html.replace(k, v)

    # JSON-блоки (порядок важен — placeholder с ';' в конце)
    def js_dump(obj):
        return json.dumps(obj, ensure_ascii=False)

    # Очистим биграммы от служебного _bg_tuple перед сериализацией
    bigrams_clean = [{k: v for k, v in b.items() if not k.startswith('_')} for b in data['bigrams']]

    json_replacements = {
        "__PAGES_JSON__;":        f"{js_dump(data['pages'])};",
        "__POS_WEIGHTS_JSON__;":  "{};",  # не используется
        "__CLUSTERS_JSON__;":     f"{js_dump(data['clusters'])};",
        "__BIGRAMS_JSON__;":      f"{js_dump(bigrams_clean)};",
        "__TFIDF_JSON__;":        f"{js_dump(data.get('tfidf', {}))};",
        "__PMI_JSON__;":          f"{js_dump(data.get('pmi', {}))};",
        "__CONTEXTS_JSON__;":     f"{js_dump(data.get('contexts', {}))};",
    }
    for k, v in json_replacements.items():
        html = html.replace(k, v)

    # data-driven: DASHBOARD_DATA нужен для META/DIAG/EXPLAINER (новые render-функции)
    # Они читают из DASHBOARD_DATA, но его пока нет в template — определим перед остальными data.
    # Найдём место и вставим:
    inject = (
        "const DASHBOARD_DATA = " + js_dump({
            "meta": meta,
            "diag": data['diag'],
            "explainer": data.get('explainer', []),
        }) + ";\n"
    )
    # Вставляем перед первым const PAGES = [
    html = html.replace("const PAGES =", inject + "const PAGES =", 1)

    Path(output_path).write_text(html, encoding='utf-8')



# ============================================================================
# HTML_TEMPLATE (multi-line)
# ============================================================================
HTML_TEMPLATE = r'''
<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Bigram Analysis</title>
<style>
  :root {
    --bg-base: #0d1117;
    --bg-panel: #161b22;
    --bg-panel-2: #1c2128;
    --bg-hover: #21262d;
    --border: #30363d;
    --border-soft: #21262d;
    --text: #e6edf3;
    --text-soft: #8b949e;
    --text-faint: #6e7681;
    --text-mute: #4d5760;
    --accent: #58a6ff;
    --accent-soft: #1f6feb;
    --our: #3fb950;
    --our-soft: rgba(63, 185, 80, 0.18);
    --comp: #f78166;
    --comp-soft: rgba(247, 129, 102, 0.16);
    --gap: #d2a8ff;
    --gap-soft: rgba(210, 168, 255, 0.15);
    --warn: #d29922;
    --danger: #f85149;
    --mono: 'SF Mono', Menlo, Consolas, 'Liberation Mono', monospace;
  }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  html, body {
    background: var(--bg-base); color: var(--text);
    font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
    font-size: 13px; line-height: 1.5; -webkit-font-smoothing: antialiased; min-height: 100vh;
  }
  .mono { font-family: var(--mono); }
  .num  { font-variant-numeric: tabular-nums; }
  .muted { color: var(--text-soft); }
  .faint { color: var(--text-faint); }
  .wrap { max-width: 1320px; margin: 0 auto; padding: 0 20px; }
  header { border-bottom: 1px solid var(--border); padding: 20px 0 18px;
    background: linear-gradient(180deg, #11161d 0%, var(--bg-base) 100%); }
  .h-top { display: flex; justify-content: flex-end; align-items: baseline; flex-wrap: wrap; gap: 8px; }
  .h-tag { display: inline-block; padding: 2px 8px; background: var(--accent-soft); color: #fff;
    border-radius: 3px; font-family: var(--mono); font-size: 10px; letter-spacing: 0.04em; }
  h1 { margin-top: 10px; font-size: 22px; font-weight: 600; letter-spacing: -0.01em; }
  h1 .em { color: var(--accent); }
  .h-sub { margin-top: 4px; color: var(--text-soft); font-size: 13px; }
  .h-meta { margin-top: 12px; display: flex; gap: 18px; flex-wrap: wrap;
    font-family: var(--mono); font-size: 11px; color: var(--text-faint); }
  .h-meta span b { color: var(--text); font-weight: 500; }
  .diag { background: var(--bg-panel); border-bottom: 1px solid var(--border); padding: 18px 0; }
  .diag-grid { display: grid; grid-template-columns: 1fr; gap: 12px; }
  @media (min-width: 900px) { .diag-grid { grid-template-columns: repeat(3, 1fr) 1.4fr; } }
  .diag-cell { background: var(--bg-panel-2); border: 1px solid var(--border);
    border-radius: 6px; padding: 14px 16px; display: flex; flex-direction: column; gap: 4px; }
  .diag-cell.green  { border-left: 3px solid var(--our); }
  .diag-cell.yellow { border-left: 3px solid var(--warn); }
  .diag-cell.red    { border-left: 3px solid var(--danger); }
  .diag-label { font-size: 10px; text-transform: uppercase; letter-spacing: 0.08em; color: var(--text-faint); }
  .diag-val { font-size: 28px; font-weight: 600; font-variant-numeric: tabular-nums; line-height: 1; margin-top: 4px; }
  .diag-val.green  { color: var(--our); }
  .diag-val.yellow { color: var(--warn); }
  .diag-val.red    { color: var(--danger); }
  .diag-sub { font-size: 11px; color: var(--text-soft); font-family: var(--mono); margin-top: 2px; }
  .diag-summary {
    background: linear-gradient(135deg, rgba(210,168,255,0.08), rgba(247,129,102,0.08));
    border: 1px solid rgba(210,168,255,0.35); border-radius: 6px; padding: 14px 16px;
    display: flex; flex-direction: column; justify-content: center; gap: 6px;
  }
  .diag-verdict { font-size: 14px; font-weight: 600; color: var(--text); }
  .diag-detail { font-size: 12px; color: var(--text-soft); line-height: 1.45; }
  nav.tabs { background: var(--bg-base); border-bottom: 1px solid var(--border);
    position: sticky; top: 0; z-index: 30; }
  .tabs-inner { display: flex; overflow-x: auto; gap: 0; }
  .tab-btn { background: transparent; color: var(--text-soft); border: none;
    padding: 12px 16px; font-size: 13px; font-family: inherit; cursor: pointer;
    border-bottom: 2px solid transparent; white-space: nowrap;
    display: inline-flex; align-items: center; gap: 8px; transition: color .12s, border-color .12s; }
  .tab-btn:hover { color: var(--text); }
  .tab-btn .count { font-family: var(--mono); font-size: 10px; color: var(--text-faint);
    background: var(--bg-panel-2); padding: 2px 6px; border-radius: 8px; }
  .tab-btn.active { color: var(--text); border-bottom-color: var(--accent); }
  .tab-btn.active .count { background: var(--accent-soft); color: #fff; }
  .tab-btn.primary.active { border-bottom-color: var(--gap); }
  .tab-btn.primary.active .count { background: var(--gap); color: var(--bg-base); }
  main { padding: 24px 0 48px; }
  .tab-panel { display: none; }
  .tab-panel.active { display: block; }
  .panel { background: var(--bg-panel); border: 1px solid var(--border);
    border-radius: 6px; overflow: hidden; }
  .panel + .panel { margin-top: 20px; }
  .panel-head { padding: 12px 16px; border-bottom: 1px solid var(--border);
    display: flex; justify-content: space-between; align-items: center;
    flex-wrap: wrap; gap: 10px; background: var(--bg-panel-2); }
  .panel-title { font-size: 13px; font-weight: 600; }
  .panel-sub { font-size: 11px; color: var(--text-faint); margin-top: 2px; }
  .panel-body { padding: 16px; }
  .panel-body.flush { padding: 0; }
  .stat-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
    gap: 1px; background: var(--border); border: 1px solid var(--border);
    border-radius: 6px; overflow: hidden; }
  .stat-cell { background: var(--bg-panel); padding: 14px 16px; }
  .stat-label { font-size: 10px; color: var(--text-faint); text-transform: uppercase;
    letter-spacing: 0.08em; margin-bottom: 6px; }
  .stat-val { font-size: 22px; font-weight: 600; font-variant-numeric: tabular-nums; }
  .stat-val.accent { color: var(--accent); }
  .stat-val.gap-color { color: var(--gap); }
  .stat-sub { font-size: 11px; color: var(--text-soft); margin-top: 2px; font-family: var(--mono); }
  table { width: 100%; border-collapse: collapse; font-size: 12.5px; }
  .scroll-x { overflow-x: auto; }
  thead th { color: var(--text-faint); text-align: left; padding: 10px 12px;
    font-weight: 500; font-size: 11px; text-transform: uppercase; letter-spacing: 0.05em;
    background: var(--bg-panel-2); border-bottom: 1px solid var(--border); }
  thead th.sortable { cursor: pointer; user-select: none; }
  thead th.sortable:hover { color: var(--text); }
  thead th.sortable::after { content: ' ↕'; color: var(--text-mute); font-size: 10px; }
  thead th.sort-asc::after  { content: ' ↑'; color: var(--accent); }
  thead th.sort-desc::after { content: ' ↓'; color: var(--accent); }
  thead th.right { text-align: right; }
  thead th.center { text-align: center; }
  tbody td { padding: 8px 12px; border-bottom: 1px solid var(--border-soft); }
  tbody tr:last-child td { border-bottom: none; }
  tbody tr:hover { background: var(--bg-hover); }
  td.right { text-align: right; }
  td.center { text-align: center; }
  td.mono, .td-mono { font-family: var(--mono); font-size: 12px; }
  .tag { display: inline-flex; align-items: center; gap: 5px; padding: 2px 7px;
    border-radius: 10px; font-size: 10px; font-weight: 500;
    text-transform: uppercase; letter-spacing: 0.04em; }
  .tag-dot { width: 5px; height: 5px; border-radius: 50%; }
  .tag.our  { background: var(--our-soft);  color: var(--our);  }
  .tag.our  .tag-dot { background: var(--our); }
  .tag.comp { background: var(--comp-soft); color: var(--comp); }
  .tag.comp .tag-dot { background: var(--comp); }
  .tag.rank { background: var(--bg-panel-2); color: var(--text-soft); }
  .filters { display: flex; gap: 10px; flex-wrap: wrap; align-items: center; width: 100%; }
  .filter-input { background: var(--bg-base); border: 1px solid var(--border);
    color: var(--text); padding: 6px 10px; border-radius: 4px;
    font-size: 12px; font-family: inherit; min-width: 200px; }
  .filter-input::placeholder { color: var(--text-mute); }
  .filter-input:focus { outline: none; border-color: var(--accent); }
  .toggle { display: inline-flex; align-items: center; gap: 6px; padding: 5px 10px;
    background: var(--bg-base); border: 1px solid var(--border); border-radius: 4px;
    font-size: 11px; cursor: pointer; user-select: none; color: var(--text-soft); }
  .toggle:hover { color: var(--text); }
  .toggle input { accent-color: var(--accent); margin: 0; }
  .toggle.on { background: rgba(88,166,255,0.10); border-color: var(--accent); color: var(--text); }
  .btn { padding: 6px 12px; background: var(--accent-soft); color: #fff;
    border: 1px solid var(--accent); border-radius: 4px; font-size: 12px;
    font-family: inherit; cursor: pointer; display: inline-flex; align-items: center; gap: 6px; }
  .btn:hover { background: var(--accent); }
  .btn:disabled { opacity: 0.4; cursor: not-allowed; background: var(--bg-panel-2); border-color: var(--border); }
  .btn.ghost { background: transparent; border: 1px solid var(--border); color: var(--text-soft); }
  .btn.ghost:hover { background: var(--bg-hover); color: var(--text); }
  .cluster { border: 1px solid var(--border); border-radius: 6px;
    margin-top: 12px; overflow: hidden; background: var(--bg-panel); }
  .cluster:first-of-type { margin-top: 0; }
  .cluster-head { padding: 12px 16px; background: var(--bg-panel-2);
    border-bottom: 1px solid var(--border); cursor: pointer;
    display: flex; align-items: center; justify-content: space-between;
    gap: 12px; user-select: none; }
  .cluster-head:hover { background: var(--bg-hover); }
  .cluster.collapsed .cluster-body { display: none; }
  .cluster.collapsed .cluster-head { border-bottom: none; }
  .cluster.collapsed .cluster-arrow { transform: rotate(-90deg); }
  .cluster-arrow { display: inline-block; color: var(--text-faint);
    transition: transform .15s; font-size: 10px; }
  .cluster-title { font-size: 13px; font-weight: 600; color: var(--text); }
  .cluster-meta { font-family: var(--mono); font-size: 11px; color: var(--text-soft);
    display: flex; gap: 14px; }
  .cluster-meta b { color: var(--gap); font-weight: 500; }
  .cluster-body { overflow-x: auto; }
  .cluster-body table thead th { background: var(--bg-panel); border-bottom: 1px solid var(--border-soft); }
  .gap-row.checked td:first-child { box-shadow: inset 3px 0 0 var(--gap); }
  td.check-cell { width: 32px; }
  td.check-cell input { accent-color: var(--gap); cursor: pointer; }
  .bg-label { font-family: var(--mono); font-size: 12.5px; color: var(--text); }
  .bg-label.brand { color: var(--warn); }
  .bg-label.generic { color: var(--text-faint); }
  .stars { display: inline-block; margin-left: 6px; color: var(--warn);
    font-size: 11px; letter-spacing: 1px; cursor: help; }
  .ratio-bar { display: inline-flex; align-items: center; gap: 8px; width: 100%; min-width: 140px; }
  .ratio-track { flex: 1; height: 6px; background: var(--bg-panel-2);
    border-radius: 3px; overflow: hidden; display: flex; align-items: stretch; }
  .ratio-fill { display: block; }
  .ratio-fill.comp { background: var(--comp); }
  .ratio-fill.our  { background: var(--our); }
  /* Полоска распределения по конкурентам (заменяет aggregate-бар) */
  .dist { position: relative; height: 18px; min-width: 150px; }
  .dist-track { position: absolute; left: 0; right: 0; top: 50%;
    height: 2px; background: var(--bg-panel-2); transform: translateY(-50%); border-radius: 2px; }
  .dist-dot { position: absolute; top: 50%; width: 7px; height: 7px; border-radius: 50%;
    background: var(--comp); transform: translate(-50%, -50%);
    box-shadow: 0 0 0 2px var(--bg-panel); cursor: help; }
  .dist-me { position: absolute; top: 50%; width: 3px; height: 14px; margin-top: -7px;
    background: var(--our); transform: translateX(-50%); border-radius: 1px;
    box-shadow: 0 0 0 1px var(--bg-panel); cursor: help; }
  .skew-badge { margin-left: 6px; color: var(--warn); cursor: help; font-size: 12px; }
  .cov-cell { display: inline-flex; align-items: center; gap: 6px; }
  .cov-dots { display: inline-flex; gap: 2px; }
  .cov-dot { width: 7px; height: 7px; border-radius: 50%;
    background: var(--bg-panel-2); border: 1px solid var(--border); }
  .cov-dot.on { background: var(--comp); border-color: var(--comp); }
  .gap-score-cell { font-family: var(--mono); font-weight: 600; color: var(--gap);
    font-variant-numeric: tabular-nums; }
  .gap-score-bar { display: block; height: 3px; background: var(--gap);
    border-radius: 2px; margin-top: 3px; opacity: 0.7; }
  .heat { display: block; padding: 4px 8px; font-family: var(--mono);
    font-size: 11px; font-variant-numeric: tabular-nums; text-align: right;
    border-radius: 2px; color: var(--text); }
  .heat-0 { background: transparent; color: var(--text-mute); }
  .heat-1 { background: rgba(247,129,102,0.08); }
  .heat-2 { background: rgba(247,129,102,0.18); }
  .heat-3 { background: rgba(247,129,102,0.32); }
  .heat-4 { background: rgba(247,129,102,0.52); }
  .heat-5 { background: rgba(247,129,102,0.72); color: #fff; }
  /* НАША колонка — красная шкала дефицита (инвертирована) */
  .heat-our-0 { background: rgba(63,185,80,0.18); color: var(--our); }     /* нет дефицита — зелёная */
  .heat-our-1 { background: rgba(248,81,73,0.10); }
  .heat-our-2 { background: rgba(248,81,73,0.22); }
  .heat-our-3 { background: rgba(248,81,73,0.40); color: #fff; }
  .heat-our-4 { background: rgba(248,81,73,0.62); color: #fff; font-weight: 500; }
  .heat-our-5 { background: rgba(248,81,73,0.82); color: #fff; font-weight: 600; }
  .heat-delta { display: inline-block; margin-left: 4px; font-size: 10px;
    opacity: 0.8; font-variant-numeric: tabular-nums; }
  /* Legacy our-N (используются в легенде через .legend-sw.heat) */
  .heat.our-0 { background: transparent; color: var(--text-mute); }
  .heat.our-1 { background: rgba(248,81,73,0.10); }
  .heat.our-2 { background: rgba(248,81,73,0.22); }
  .heat.our-3 { background: rgba(248,81,73,0.40); color: #fff; }
  .heat.our-4 { background: rgba(248,81,73,0.62); color: #fff; font-weight: 500; }
  .heat.our-5 { background: rgba(248,81,73,0.82); color: #fff; font-weight: 600; }
  .card-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 12px; }
  .mini-card { background: var(--bg-panel-2); border: 1px solid var(--border);
    border-radius: 5px; overflow: hidden; }
  .mini-head { padding: 10px 12px; border-bottom: 1px solid var(--border);
    display: flex; justify-content: space-between; align-items: center; gap: 8px; }
  .mini-title { font-size: 12.5px; font-weight: 500; font-family: var(--mono); }
  .mini-list { padding: 8px 12px; }
  .mini-item { display: flex; justify-content: space-between; align-items: baseline;
    padding: 4px 0; border-bottom: 1px dashed var(--border-soft); font-size: 12px; }
  .mini-item:last-child { border-bottom: none; }
  .mini-item .bg { font-family: var(--mono); }
  .mini-item .score { font-family: var(--mono); font-size: 10.5px; color: var(--text-faint); }
  .toast { position: fixed; bottom: 24px; left: 50%;
    transform: translateX(-50%) translateY(20px);
    background: var(--bg-panel); border: 1px solid var(--our); color: var(--our);
    padding: 10px 18px; border-radius: 6px; font-size: 12px; font-weight: 500;
    box-shadow: 0 4px 16px rgba(0,0,0,0.4); opacity: 0;
    transition: opacity .2s, transform .2s; z-index: 100; pointer-events: none; }
  .toast.show { opacity: 1; transform: translateX(-50%) translateY(0); }
  footer { border-top: 1px solid var(--border); padding: 18px 0; margin-top: 32px;
    color: var(--text-faint); font-size: 11px; font-family: var(--mono); }
  .footer-row { display: flex; justify-content: space-between; flex-wrap: wrap; gap: 8px; }
  ::-webkit-scrollbar { width: 10px; height: 10px; }
  ::-webkit-scrollbar-track { background: var(--bg-base); }
  ::-webkit-scrollbar-thumb { background: var(--border); border-radius: 5px; }
  ::-webkit-scrollbar-thumb:hover { background: var(--bg-hover); }
  .row { display: flex; gap: 12px; align-items: center; flex-wrap: wrap; }
  .spacer { flex: 1; }
  .selected-count { font-family: var(--mono); font-size: 11px; color: var(--gap);
    padding: 5px 10px; background: var(--gap-soft);
    border: 1px solid rgba(210,168,255,0.3); border-radius: 4px; }
  .legend { display: flex; gap: 16px; flex-wrap: wrap; font-size: 11px; color: var(--text-soft); }
  .legend-item { display: flex; align-items: center; gap: 6px; }
  .legend-sw { width: 12px; height: 8px; border-radius: 2px; }

  /* CONTEXTS row */
  tr.ctx-row > td { padding: 0 !important; background: var(--bg-base); }
  .ctx-wrap { padding: 12px 16px 14px 50px; background: var(--bg-row-alt, #12161c); border-bottom: 1px solid var(--border-soft); }
  .ctx-page { margin-bottom: 10px; }
  .ctx-page:last-child { margin-bottom: 0; }
  .ctx-page-head { font-size: 10px; text-transform: uppercase; letter-spacing: 0.06em; color: var(--text-faint); margin-bottom: 4px; font-family: var(--mono); }
  .ctx-page-head.our { color: var(--our); }
  .ctx-example { font-size: 12px; color: var(--text-soft); line-height: 1.5; margin: 2px 0 6px; padding-left: 10px; border-left: 2px solid var(--border); }
  .ctx-example mark { background: rgba(210,168,255,0.25); color: var(--text); padding: 1px 3px; border-radius: 2px; }
  .ctx-empty { color: var(--text-mute); font-size: 11px; font-style: italic; }
  .ctx-btn {
    background: transparent; border: 1px solid var(--border); color: var(--text-soft);
    padding: 2px 8px; border-radius: 3px; font-size: 11px; cursor: pointer;
    font-family: var(--mono); transition: all .12s;
  }
  .ctx-btn:hover { background: var(--bg-hover); color: var(--text); }
  .ctx-btn.open { background: var(--gap-soft); border-color: var(--gap); color: var(--gap); }


  /* Explainer block */
  .explainer { background: var(--bg-panel); border-bottom: 1px solid var(--border); }
  .explainer-box { padding: 0; }
  .explainer-head {
    padding: 12px 0;
    cursor: pointer;
    display: flex;
    justify-content: space-between;
    align-items: center;
    list-style: none;
    color: var(--text-soft);
    font-size: 12px;
    user-select: none;
  }
  .explainer-head::-webkit-details-marker { display: none; }
  .explainer-head:hover { color: var(--text); }
  .explainer-arrow { transition: transform .15s; font-size: 10px; color: var(--text-faint); }
  details[open] .explainer-arrow { transform: rotate(180deg); }
  .explainer-body { padding: 8px 0 18px; }
  .explainer-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 18px 22px; }
  .explainer-grid h4 { font-size: 12px; color: var(--gap); margin-bottom: 4px; }
  .explainer-grid p { font-size: 12px; color: var(--text-soft); line-height: 1.55; margin-bottom: 4px; }
  .explainer-grid p:last-child { margin-bottom: 0; }
  .explainer-grid p b { color: var(--text); font-weight: 500; }
  .explainer-formula {
    font-family: var(--mono) !important;
    font-size: 11px !important;
    background: var(--bg-base);
    padding: 6px 10px;
    border-radius: 4px;
    border-left: 2px solid var(--accent);
    margin: 4px 0 !important;
  }

</style>
</head>
<body>
<header>
  <div class="wrap">
    <div class="h-top">
      <a href="__XLSX_FILENAME__" download
  style="display:inline-flex;align-items:center;gap:6px;padding:6px 12px;background:rgba(63,185,80,0.15);border:1px solid var(--our);color:var(--our);border-radius:4px;font-size:12px;text-decoration:none;font-family:inherit;">
  📊 Скачать xlsx (полные контексты, все 195 биграмм)
</a>
    </div>
    <h1 id="page-title"></h1>
    <div class="h-sub" id="page-subtitle"></div>
    <div class="h-meta" id="h-meta"></div>
  </div>
</header>

<section class="diag">
  <div class="wrap">
    <div class="diag-grid" id="diag-grid"></div>
  </div>
</section>


<section class="explainer">
  <div class="wrap">
    <details class="explainer-box">
      <summary class="explainer-head">
        <span>📖 Как читать этот дашборд — объяснение терминов и формул</span>
        <span class="explainer-arrow">▾</span>
      </summary>
      <div class="explainer-body">
        <div class="explainer-grid" id="explainer-grid"></div>
      </div>
    </details>
  </div>
</section>

<nav class="tabs">
  <div class="wrap">
    <div class="tabs-inner">
      <button class="tab-btn" data-tab="summary">Сводка <span class="count" id="tab-count-summary"></span></button>
      <button class="tab-btn primary active" data-tab="gap">Точки роста <span class="count" id="tab-count-gap"></span></button>
      <button class="tab-btn" data-tab="heatmap">Карта плотности</button>
    </div>
  </div>
</nav>

<main>
  <div class="wrap">

    <section class="tab-panel" id="panel-summary">
      <div class="stat-grid" style="margin-bottom: 20px;" id="stat-grid"></div>
      <div class="panel">
        <div class="panel-head">
          <div>
            <div class="panel-title">Страницы и объёмы</div>
            <div class="panel-sub">кликните по домену для перехода</div>
          </div>
          <div class="legend"><span class="muted">зелёная подсветка — наша страница</span></div>
        </div>
        <div class="panel-body flush scroll-x">
          <table id="t-summary">
            <thead><tr>
              <th>Страница</th>
              <th class="right">Символов</th>
              <th class="right">Слов</th>
              <th class="right">Предложений</th>
              <th class="right">Уникальных биграмм</th>
              <th class="right">Биграмм с частотой ≥ 2</th>
              <th class="right">Покрытие</th>
              <th>Извлечение</th>
            </tr></thead>
            <tbody id="tb-summary"></tbody>
          </table>
        </div>
      </div>
    </section>

    <section class="tab-panel active" id="panel-gap">
      <div class="panel">
        <div class="panel-head">
          <div>
            <div class="panel-title">Точки роста: где у нас разрыв со всем ТОП</div>
            <div class="panel-sub">плоский топ-30 по разрыву — закрывает 41% всей дельты · можно переключить группировку по темам</div>
          </div>
          <div class="row">
            <span class="selected-count" id="selected-count">Выбрано: 0</span>
            <button class="btn ghost" id="btn-select-top30">Отметить все видимые</button>
            <button class="btn ghost" id="btn-clear">Снять все</button>
            <select id="tz-version" title="Версия ТЗ: полное самостоятельное или блок для встраивания в общее ТЗ"
                    style="background:var(--bg-panel);color:var(--text);border:1px solid var(--border);padding:6px 10px;border-radius:6px;font-family:inherit;font-size:13px;cursor:pointer;">
              <option value="full">📄 Полное ТЗ</option>
              <option value="block">📑 Блок-вставка</option>
            </select>
            <button class="btn" id="btn-copy" title="Скопировать в буфер обмена как markdown">📋 Копировать</button>
            <button class="btn ghost" id="btn-dl-md" title="Скачать как Markdown-файл (.md)">💾 .md</button>
            <button class="btn ghost" id="btn-dl-doc" title="Скачать как Word-документ (.doc)">💾 .doc</button>
          </div>
        </div>
        <div class="panel-head" style="background: var(--bg-panel);">
          <div class="filters">
            <input class="filter-input" id="gap-search" placeholder="Поиск по биграмме…">
            <label class="toggle" id="tg-brands"><input type="checkbox"> Скрыть имена БК</label>
            <label class="toggle" id="tg-generic"><input type="checkbox"> Скрыть betting-generic</label>
            <label class="toggle" id="tg-zero-only"><input type="checkbox"> Только где у нас 0</label>
            <span class="spacer"></span>
            <label class="toggle" id="tg-group"><input type="checkbox"> Группировать по темам</label>
            <label class="toggle" id="tg-all"><input type="checkbox"> Показать все 195</label>
          </div>
        </div>
        <div class="panel-body">
          <div id="clusters-container"></div>
        </div>
      </div>
    </section>

    

    

    <section class="tab-panel" id="panel-heatmap">
      <div class="panel">
        <div class="panel-head" style="flex-direction:column;align-items:flex-start;gap:10px;">
          <div>
            <div class="panel-title">Карта плотности по страницам</div>
            <div class="panel-sub" style="max-width:900px;line-height:1.6;">
              Распределение топ-30 точек роста по всем страницам. В клетке — абсолютная частота биграммы на странице.
              <br><b>У конкурентов</b> (оранжевая шкала): чем темнее, тем сильнее биграмма представлена относительно объёма текста на их странице.
              <br><b style="color:var(--our);">У нашей</b> (красная шкала): красный = у нас дефицит относительно среднего конкурента; зелёный = у нас не хуже или лучше. Рядом с числом — «×N↓» сколько раз меньше, «×N↑» сколько раз больше.
              <br><span style="color:var(--text-faint);">Шкалы нормируются на объём текста страницы (на 1000 слов), поэтому цвет сравним даже если у страниц разная длина.</span>
            </div>
          </div>
          <div class="legend">
            <div class="legend-item"><div class="legend-sw heat heat-1" style="padding:0"></div>конкурент: низкая</div>
            <div class="legend-item"><div class="legend-sw heat heat-3" style="padding:0"></div>средняя</div>
            <div class="legend-item"><div class="legend-sw heat heat-5" style="padding:0"></div>высокая</div>
            <div class="legend-item"><div class="legend-sw heat heat-our-0" style="padding:0"></div>наша: не хуже</div>
            <div class="legend-item"><div class="legend-sw heat heat-our-3" style="padding:0"></div>дефицит</div>
            <div class="legend-item"><div class="legend-sw heat heat-our-5" style="padding:0"></div>сильный</div>
          </div>
        </div>
        <div class="panel-body flush scroll-x">
          <table id="t-heat"><thead id="th-heat"></thead><tbody id="tb-heat"></tbody></table>
        </div>
      </div>
    </section>

  </div>
</main>



<div class="toast" id="toast">✓ Скопировано в буфер обмена</div>
<script>
const PAGES = __PAGES_JSON__;

const POS_WEIGHTS = __POS_WEIGHTS_JSON__;  // не используются — позиции не задаём

const CLUSTERS = __CLUSTERS_JSON__;

const BIGRAMS = __BIGRAMS_JSON__;

const TFIDF = __TFIDF_JSON__;

const PMI = __PMI_JSON__;

const CONTEXTS = __CONTEXTS_JSON__;
const $ = (sel, root=document) => root.querySelector(sel);
const $$ = (sel, root=document) => Array.from(root.querySelectorAll(sel));
const fmtNum = n => n.toLocaleString('ru-RU').replace(/,/g, ' ');
const compIds = PAGES.filter(p => p.type === 'comp').map(p => p.id);
const compPages = PAGES.filter(p => p.type === 'comp');

BIGRAMS.forEach(b => {
  b.cf = compIds.reduce((s, id) => s + (b[id] || 0), 0);
  b.weightedCf = b.cf;  // SERP-веса не задаются: оставляем как cf
  b.cov = compIds.reduce((s, id) => s + ((b[id] || 0) > 0 ? 1 : 0), 0);
  const avgComp = b.cf / compIds.length;
  const ofShare = b.of / (b.of + Math.max(avgComp, 0.5));
  b.gapScore = b.weightedCf * (1 - ofShare);
  let cnt = 0;
  compIds.forEach(id => {
    if ((PMI[id] || []).some(([bg]) => bg === b.bg)) cnt++;
  });
  b.pmiCount = cnt;
  b.pmiStars = cnt >= 4 ? 2 : cnt >= 2 ? 1 : 0;
});

$$('.tab-btn').forEach(btn => {
  btn.addEventListener('click', () => {
    $$('.tab-btn').forEach(b => b.classList.remove('active'));
    $$('.tab-panel').forEach(p => p.classList.remove('active'));
    btn.classList.add('active');
    $('#panel-' + btn.dataset.tab).classList.add('active');
  });
});

function renderSummary() {
  $('#tb-summary').innerHTML = PAGES.map(p => {
    const isOur = p.type === 'our';
    const href = p.full_url || `https://${p.source}`;
    const mColor = p.method === 'custom_selector' ? 'var(--our)'
                 : p.method === 'main_zone_walk' ? 'var(--accent)'
                 : 'var(--text-soft)';
    const dumpLink = p.dump_file
      ? ` · <a href="dump/${encodeURIComponent(p.dump_file)}" target="_blank" style="color:var(--accent);">текст</a>`
      : '';
    const cov = p.coverage;
    const covPct = (cov == null) ? '—' : Math.round(cov * 100) + '%';
    const covColor = (cov == null) ? 'var(--text-mute)'
                   : cov >= 0.80 ? 'var(--our)'
                   : cov >= 0.60 ? 'var(--warn)' : 'var(--danger)';
    return `
    <tr${isOur ? ' style="background:rgba(63,185,80,0.10);"' : ''}>
      <td>
        <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
          ${isOur ? '<span class="tag our"><span class="tag-dot"></span>наша</span>' : ''}
          <a href="${href}" target="_blank" title="${href}" style="color:var(--accent);text-decoration:none;font-family:var(--mono);font-size:12px;word-break:break-all;">${p.source}</a>
        </div>
      </td>
      <td class="right num">${fmtNum(p.chars)}</td>
      <td class="right num">${fmtNum(p.tokens)}</td>
      <td class="right num">${fmtNum(p.sentences)}</td>
      <td class="right num">${fmtNum(p.uniq)}</td>
      <td class="right num muted">${fmtNum(p.n2plus || 0)}</td>
      <td class="right num" style="color:${covColor};" title="извлечено слов / видимо в &lt;main&gt;">${covPct}</td>
      <td class="mono" style="font-size:11px;"><span style="color:${mColor};" title="кодировка: ${p.encoding || '?'}">${p.method || '—'}</span>${dumpLink}</td>
    </tr>
  `;
  }).join('');
}

let gapSort = { key: 'gapScore', dir: 'desc' };
const selectedBigrams = new Set();

function gapVisible() {
  const search = $('#gap-search').value.trim().toLowerCase();
  const hideBrands  = $('#tg-brands input').checked;
  const hideGeneric = $('#tg-generic input').checked;
  const zeroOnly    = $('#tg-zero-only input').checked;
  return BIGRAMS.filter(b => {
    if (search && !b.bg.toLowerCase().includes(search)) return false;
    if (hideBrands  && b.flag === 'brand')   return false;
    if (hideGeneric && b.flag === 'generic') return false;
    if (zeroOnly    && b.of > 0)             return false;
    return true;
  });
}

function sortBigrams(arr) {
  const k = gapSort.key;
  const dir = gapSort.dir === 'asc' ? 1 : -1;
  return arr.slice().sort((a, b) => {
    if (k === 'bg') return a.bg.localeCompare(b.bg, 'ru') * dir;
    return ((a[k] ?? 0) - (b[k] ?? 0)) * dir;
  });
}

function renderGap() {
  const visible = gapVisible();
  const ncomp = compIds.length;
  const maxGapScore = Math.max(...BIGRAMS.map(b => b.gapScore), 1);
  const maxCf = Math.max(...BIGRAMS.map(b => b.cf), 1);

  const isGrouped = document.querySelector('#tg-group input').checked;
  const showAll = document.querySelector('#tg-all input').checked;
  const container = document.getElementById('clusters-container');

  if (!isGrouped) {
    // PLAIN MODE: top-30 по gapScore (или все, если showAll)
    const sorted = sortBigrams(visible);
    const limit = showAll ? sorted.length : 30;
    const shown = sorted.slice(0, limit);
    if (shown.length === 0) {
      container.innerHTML = '<div class="muted" style="padding:24px;text-align:center;">Ничего не найдено по фильтрам</div>';
      return;
    }
    const limitNote = showAll
      ? `Показаны все <b>${sorted.length}</b> биграмм`
      : `Показаны топ-<b>30</b> из <b>${sorted.length}</b> по разрыву`;
    container.innerHTML = `
      <div class="cluster">
        <div class="cluster-head" style="cursor: default;">
          <div style="display:flex;align-items:center;gap:10px;">
            <span class="cluster-title">Точки роста</span>
          </div>
          <div class="cluster-meta">${limitNote}</div>
        </div>
        <div class="cluster-body">
          <table>
            <thead><tr>
              <th class="check-cell"></th>
              <th class="sortable ${gapSort.key==='bg' ? 'sort-'+gapSort.dir : ''}" data-sort="bg">Биграмма</th>
              <th class="right sortable ${gapSort.key==='gapScore' ? 'sort-'+gapSort.dir : ''}" data-sort="gapScore" title="Во сколько раз меньше у нас по сравнению со средним конкурентом, нормированно на 1000 слов">Разрыв</th>
              <th class="right sortable ${gapSort.key==='cf' ? 'sort-'+gapSort.dir : ''}" data-sort="cf" title="Среднее число упоминаний у одного конкурента">У них (сред.)</th>
              <th class="right sortable ${gapSort.key==='of' ? 'sort-'+gapSort.dir : ''}" data-sort="of">У нас</th>
              <th class="center sortable ${gapSort.key==='cov' ? 'sort-'+gapSort.dir : ''}" data-sort="cov">Охват</th>
              <th>Распределение</th>
              <th class="center">Примеры</th>
            </tr></thead>
            <tbody>${shown.map(b => renderGapRow(b, maxGapScore, maxCf, ncomp)).join('')}</tbody>
          </table>
        </div>
      </div>
    `;
    bindGapHandlers();
    return;
  }

  // GROUPED MODE
  const byCluster = {};
  visible.forEach(b => {
    const c = b.cluster || "other";
    (byCluster[c] = byCluster[c] || []).push(b);
  });
  const clusterOrder = CLUSTERS
    .map(c => ({
      ...c,
      bigrams: byCluster[c.id] || [],
      sumGap: (byCluster[c.id] || []).reduce((s, b) => s + b.gapScore, 0),
    }))
    .filter(c => c.bigrams.length > 0)
    .sort((a, b) => b.sumGap - a.sumGap);
  if (clusterOrder.length === 0) {
    container.innerHTML = '<div class="muted" style="padding:24px;text-align:center;">Ничего не найдено по фильтрам</div>';
    return;
  }
  container.innerHTML = clusterOrder.map((c, ci) => {
    const sortedBigrams = sortBigrams(c.bigrams);
    const collapsed = ci > 4;
    return `
      <div class="cluster${collapsed ? ' collapsed' : ''}" data-cluster="${c.id}">
        <div class="cluster-head">
          <div style="display:flex;align-items:center;gap:10px;">
            <span class="cluster-arrow">▼</span>
            <span class="cluster-title">${c.title}</span>
          </div>
          <div class="cluster-meta">
            <span>биграмм: <b>${c.bigrams.length}</b></span>
            <span>∑ разрыв: <b>${c.sumGap.toFixed(0)}</b></span>
          </div>
        </div>
        <div class="cluster-body">
          <table>
            <thead><tr>
              <th class="check-cell"></th>
              <th class="sortable ${gapSort.key==='bg' ? 'sort-'+gapSort.dir : ''}" data-sort="bg">Биграмма</th>
              <th class="right sortable ${gapSort.key==='gapScore' ? 'sort-'+gapSort.dir : ''}" data-sort="gapScore" title="Во сколько раз меньше у нас по сравнению со средним конкурентом, нормированно на 1000 слов">Разрыв</th>
              <th class="right sortable ${gapSort.key==='cf' ? 'sort-'+gapSort.dir : ''}" data-sort="cf" title="Среднее число упоминаний у одного конкурента">У них (сред.)</th>
              <th class="right sortable ${gapSort.key==='of' ? 'sort-'+gapSort.dir : ''}" data-sort="of">У нас</th>
              <th class="center sortable ${gapSort.key==='cov' ? 'sort-'+gapSort.dir : ''}" data-sort="cov">Охват</th>
              <th>Распределение</th>
              <th class="center">Примеры</th>
            </tr></thead>
            <tbody>${sortedBigrams.map(b => renderGapRow(b, maxGapScore, maxCf, ncomp)).join('')}</tbody>
          </table>
        </div>
      </div>
    `;
  }).join('');
  bindGapHandlers();
}

function renderGapRow(b, maxGapScore, maxCf, ncomp) {
  const dots = Array.from({length: ncomp}, (_, i) =>
    `<span class="cov-dot${i < b.cov ? ' on' : ''}"></span>`).join('');
  const flagClass = b.flag === 'brand' ? ' brand' : (b.flag === 'generic' ? ' generic' : '');
  const flagBadge = b.flag === 'brand'
    ? ' <span class="tag" style="background:rgba(210,153,34,0.15);color:var(--warn)">бренд</span>'
    : b.flag === 'generic'
    ? ' <span class="tag" style="background:rgba(110,118,129,0.15);color:var(--text-faint)">generic</span>'
    : '';
  // Разрыв: ×N↓ если у нас меньше, ×N↑ если больше, (нет у нас) если of=0
  let gapCell, gapColor;
  if (b.direction === 'absent') {
    gapCell = '(нет у нас)';
    gapColor = 'var(--danger)';
  } else if (b.direction === 'down') {
    gapCell = `×${b.ratio.toFixed(1)}↓`;
    gapColor = 'var(--gap)';
  } else if (b.direction === 'up') {
    gapCell = `×${b.ratio.toFixed(1)}↑`;
    gapColor = 'var(--our)';
  } else {
    gapCell = '≈';
    gapColor = 'var(--text-mute)';
  }
  const gapTip = b.direction === 'absent'
    ? `у нас 0; средний конкурент ${b.avg_comp_norm.toFixed(1)}/1000 слов`
    : `у нас ${b.of} (${b.our_norm.toFixed(1)}/1000); средний конкурент ${b.avg_comp_norm.toFixed(1)}/1000`;
  // Распределение по конкурентам (нормировано /1k) + детект перекоса
  const compNorms = compPages.map(p => (b[p.id] || 0) / Math.max(p.tokens, 1) * 1000);
  const present = compNorms.filter(v => v > 0).slice().sort((x, y) => x - y);
  const med = present.length
    ? (present.length % 2 ? present[(present.length - 1) / 2]
       : (present[present.length / 2 - 1] + present[present.length / 2]) / 2)
    : 0;
  const medDir = b.our_norm <= 0 ? 'absent'
               : b.our_norm < med ? 'down'
               : b.our_norm > med ? 'up' : 'equal';
  // перекос: заголовок (по среднему) и медиана расходятся в направлении
  const skewed = b.direction !== 'absent' && present.length >= 2 && b.direction !== medDir;
  const vmax = Math.max(...compNorms, b.our_norm, 0.0001);
  const distDots = compPages.map(p => {
    const v = (b[p.id] || 0) / Math.max(p.tokens, 1) * 1000;
    if (v <= 0) return '';
    return `<span class="dist-dot" style="left:${(v / vmax * 100).toFixed(1)}%" title="${p.label}: ${v.toFixed(1)}/1k"></span>`;
  }).join('');
  const distMe = `<span class="dist-me" style="left:${(b.our_norm / vmax * 100).toFixed(1)}%" title="мы: ${b.our_norm.toFixed(1)}/1k"></span>`;
  const checked = selectedBigrams.has(b.bg);
  const hasCtx = !!(CONTEXTS[b.bg] && Object.keys(CONTEXTS[b.bg]).length);
  return `
    <tr class="gap-row${checked ? ' checked' : ''}" data-bg="${b.bg}">
      <td class="check-cell center"><input type="checkbox" class="gap-check" data-bg="${b.bg}" ${checked ? 'checked' : ''}></td>
      <td><span class="bg-label${flagClass}">${b.bg}</span>${flagBadge}</td>
      <td class="right">
        <span class="gap-score-cell" style="color:${gapColor};${b.direction==='absent'?'font-style:italic;':''}" title="${gapTip}">${gapCell}</span>${skewed ? `<span class="skew-badge" title="перекос: среднее конкурентов задрано одним выбросом, по медиане у нас не отставание — смотри распределение">⚖</span>` : ''}
      </td>
      <td class="right mono num muted" title="среднее у одного конкурента (всего ${b.cf} у ${ncomp} конкурентов)">${b.avg_comp_abs}</td>
      <td class="right mono num" style="color:${b.of === 0 ? 'var(--danger)' : b.of < 3 ? 'var(--warn)' : 'var(--our)'}">${b.of}</td>
      <td class="center">
        <span class="cov-cell">
          <span class="cov-dots">${dots}</span>
          <span class="mono faint">${b.cov}/${ncomp}</span>
        </span>
      </td>
      <td>
        <div class="dist"><div class="dist-track"></div>${distDots}${distMe}</div>
      </td>
      <td class="center">${hasCtx ? `<button class="ctx-btn" data-bg="${b.bg}" title="Показать примеры предложений">▾</button>` : '<span class="faint">—</span>'}</td>
    </tr>
  `;
}

function bindGapHandlers() {
  // CONTEXT button toggle
  document.querySelectorAll('.ctx-btn').forEach(btn => {
    btn.addEventListener('click', (e) => {
      e.stopPropagation();
      const bg = btn.dataset.bg;
      const tr = btn.closest('tr');
      const next = tr.nextElementSibling;
      // если уже развёрнут — свернуть
      if (next && next.classList.contains('ctx-row') && next.dataset.bg === bg) {
        next.remove();
        btn.classList.remove('open');
        btn.textContent = '▾';
        return;
      }
      // удалить другие развёрнутые в этой таблице
      tr.parentNode.querySelectorAll('tr.ctx-row').forEach(r => r.remove());
      tr.parentNode.querySelectorAll('.ctx-btn.open').forEach(b => { b.classList.remove('open'); b.textContent = '▾'; });
      // вставить новую строку с контекстами
      const ctxs = CONTEXTS[bg] || {};
      const html = renderContextsBlock(bg, ctxs);
      const colspan = tr.querySelectorAll('td').length;
      const ctxRow = document.createElement('tr');
      ctxRow.className = 'ctx-row';
      ctxRow.dataset.bg = bg;
      ctxRow.innerHTML = `<td colspan="${colspan}">${html}</td>`;
      tr.after(ctxRow);
      btn.classList.add('open');
      btn.textContent = '▴';
    });
  });

  $$('.cluster-head').forEach(head => {
    head.addEventListener('click', () => {
      head.closest('.cluster').classList.toggle('collapsed');
    });
  });
  $$('#clusters-container thead th.sortable').forEach(th => {
    th.addEventListener('click', (e) => {
      e.stopPropagation();
      const key = th.dataset.sort;
      if (gapSort.key === key) gapSort.dir = gapSort.dir === 'asc' ? 'desc' : 'asc';
      else { gapSort.key = key; gapSort.dir = key === 'bg' ? 'asc' : 'desc'; }
      renderGap();
    });
  });
  $$('.gap-check').forEach(cb => {
    cb.addEventListener('change', () => {
      if (cb.checked) selectedBigrams.add(cb.dataset.bg);
      else selectedBigrams.delete(cb.dataset.bg);
      cb.closest('tr').classList.toggle('checked', cb.checked);
      updateSelectedCount();
    });
  });
}


function renderContextsBlock(bgText, ctxs) {
  const [w1, w2] = bgText.split(' ');
  const stem1 = w1.length > 4 ? w1.substring(0, w1.length - 2) : w1;
  const stem2 = w2.length > 4 ? w2.substring(0, w2.length - 2) : w2;
  const re = new RegExp(`(\\p{L}*${stem1}\\p{L}*\\s+\\p{L}*${stem2}\\p{L}*)`, 'iu');
  function hl(text) {
    return text.replace(re, '<mark>$1</mark>');
  }
  // Сначала наша страница, потом конкуренты
  const ourPage = PAGES.find(p => p.type === 'our');
  const order = [ourPage.id, ...PAGES.filter(p => p.type === 'comp').map(p => p.id)];
  const blocks = order.map(pid => {
    const page = PAGES.find(p => p.id === pid);
    const examples = ctxs[pid] || [];
    const isOur = page.type === 'our';
    const head = `<div class="ctx-page-head ${isOur ? 'our' : ''}">${isOur ? '🟢 ' : ''}${page.label} · ${page.source}</div>`;
    if (examples.length === 0) {
      return `<div class="ctx-page">${head}<div class="ctx-empty">не встречается</div></div>`;
    }
    const items = examples.map(ex => `<div class="ctx-example">${hl(ex)}</div>`).join('');
    return `<div class="ctx-page">${head}${items}</div>`;
  });
  return `<div class="ctx-wrap">${blocks.join('')}</div>`;
}

function updateSelectedCount() {
  const n = selectedBigrams.size;
  $('#selected-count').textContent = `Выбрано: ${n}`;
  $('#btn-copy').disabled = n === 0;
  $('#btn-dl-md').disabled = n === 0;
  $('#btn-dl-doc').disabled = n === 0;
}

$('#gap-search').addEventListener('input', renderGap);
['#tg-brands', '#tg-generic', '#tg-zero-only', '#tg-group', '#tg-all'].forEach(sel => {
  const lbl = $(sel);
  const cb = lbl.querySelector('input');
  cb.addEventListener('change', () => {
    lbl.classList.toggle('on', cb.checked);
    renderGap();
  });
});

$('#btn-select-top30').addEventListener('click', () => {
  const isGrouped = document.querySelector('#tg-group input').checked;
  const showAll = document.querySelector('#tg-all input').checked;
  const sorted = sortBigrams(gapVisible());
  const target = (isGrouped || showAll) ? sorted : sorted.slice(0, 30);
  target.forEach(b => selectedBigrams.add(b.bg));
  renderGap();
  updateSelectedCount();
});

$('#btn-clear').addEventListener('click', () => {
  selectedBigrams.clear();
  renderGap();
  updateSelectedCount();
});

// ============================================================
// ТЗ копирайтеру: копирование и скачивание (.md / .doc)
// ============================================================

function collectTZData() {
  const ourUrl = META.our_url_display || '—';
  const ourHref = META.our_full_url || (META.our_url_display ? 'https://' + META.our_url_display : '');
  const competitors = PAGES.filter(p => p.type === 'comp').map((p, i) => ({
    num: i + 1,
    source: p.source,
    href: p.full_url || `https://${p.source}`,
  }));
  const selectedBgs = BIGRAMS
    .filter(b => selectedBigrams.has(b.bg))
    .sort((a, b) => b.gapScore - a.gapScore);
  const gapStr = (b) => {
    if (b.direction === 'absent') return '(нет у нас)';
    if (b.direction === 'down') return `×${b.ratio.toFixed(1)}↓`;
    if (b.direction === 'up')   return `×${b.ratio.toFixed(1)}↑`;
    return '≈';
  };
  return {
    ourUrl, ourHref, competitors, selectedBgs,
    ncomp: compIds.length,
    date: META.date || '',
    topic: META.topic || '',
    gapStr,
  };
}

function tzToMarkdown(d) {
  let md = `# ТЗ копирайтеру: расширение тематического покрытия\n\n`;
  md += `**Страница:** [${d.ourUrl}](${d.ourHref})\n`;
  md += `**Дата анализа:** ${d.date}\n\n`;
  md += `## Что показал анализ\n\n`;
  md += `Сравнили словарь нашей страницы с ${d.competitors.length} страницами конкурентов на ту же тему. `;
  md += `Анализировали биграммы (пары соседних слов) с нормировкой на длину текста. `;
  md += `Выявили ${d.selectedBgs.length} фраз, по которым мы отстаём — у нас они встречаются `;
  md += `в разы реже на 1000 слов, чем в среднем у конкурентов.\n\n`;
  md += `**Конкуренты-эталоны:**\n\n`;
  d.competitors.forEach(c => {
    md += `${c.num}. [${c.source}](${c.href})\n`;
  });
  md += `\n## Список биграмм с разрывом\n\n`;
  md += `«Разрыв» — во сколько раз реже эта биграмма встречается у нас, нормировано на 1000 слов текста.\n\n`;
  md += `| Биграмма | Разрыв | У них (сред.) | У нас | Охват |\n| --- | ---: | ---: | ---: | :---: |\n`;
  d.selectedBgs.forEach(b => {
    md += `| ${b.bg} | ${d.gapStr(b)} | ${b.avg_comp_abs} | ${b.of} | ${b.cov}/${d.ncomp} |\n`;
  });
  md += `\n## Что нужно сделать\n\n`;
  md += `1. **Ознакомиться с подачей контента у конкурентов** — пройти по ссылкам выше, посмотреть как они раскрывают тему: структура блоков, заголовки H2/H3, формат подачи, объём текста.\n\n`;
  md += `2. **Изучить контексты использования биграмм** — к этому ТЗ прилагается xlsx-файл с результатами анализа. На листе «**Контексты**» приведены конкретные предложения из текстов конкурентов для каждой биграммы. Это даёт представление об уместных конструкциях и формулировках.\n\n`;
  md += `3. **Проанализировать наш текст** — открыть [${d.ourUrl}](${d.ourHref}) и оценить, в какие существующие блоки можно естественно добавить недостающие фразы.\n\n`;
  md += `4. **Добавить недостающие биграммы равномерно** — распределить по тексту, не вкручивать все в один абзац. Цель: повысить плотность темы до уровня конкурентов (см. колонки «У них» и «У нас» в таблице).\n\n`;
  md += `5. **Если биграмма не вписывается в текущий текст без его уродования** — это сигнал, что у нас не хватает целого тематического блока. Тогда дописать новый раздел: посмотреть, как этот блок организован у конкурентов, и адаптировать под наш стиль.\n`;
  return md;
}

function tzToHtml(d) {
  const esc = (s) => String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
  const link = (href, text) => `<a href="${esc(href)}">${esc(text)}</a>`;
  const gapCell = (b) => {
    const s = d.gapStr(b);
    if (b.direction === 'absent') return `<td style="color:#c0392b;font-style:italic;text-align:right;">${s}</td>`;
    if (b.direction === 'down')   return `<td style="color:#c0392b;font-weight:bold;text-align:right;font-family:Consolas,'Courier New',monospace;">${s}</td>`;
    if (b.direction === 'up')     return `<td style="color:#27ae60;font-weight:bold;text-align:right;font-family:Consolas,'Courier New',monospace;">${s}</td>`;
    return `<td style="text-align:right;">${s}</td>`;
  };

  let html = `<!DOCTYPE html>
<html xmlns:o="urn:schemas-microsoft-com:office:office"
      xmlns:w="urn:schemas-microsoft-com:office:word"
      xmlns="http://www.w3.org/TR/REC-html40">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Type" content="text/html; charset=utf-8">
<title>ТЗ копирайтеру — ${esc(d.topic)}</title>
<style>
  body { font-family: Calibri, Arial, sans-serif; font-size: 11pt; line-height: 1.5; color: #000; margin: 24pt; }
  h1 { font-size: 18pt; font-weight: bold; margin-top: 0; margin-bottom: 12pt; }
  h2 { font-size: 14pt; font-weight: bold; margin-top: 18pt; margin-bottom: 8pt; color: #2c3e50; border-bottom: 1px solid #bdc3c7; padding-bottom: 4pt; }
  h3 { font-size: 12pt; font-weight: bold; margin-top: 14pt; margin-bottom: 6pt; }
  p { margin: 6pt 0; }
  a { color: #2980b9; text-decoration: underline; }
  table { border-collapse: collapse; width: 100%; margin: 12pt 0; font-size: 10pt; }
  th, td { border: 1px solid #95a5a6; padding: 6pt 8pt; vertical-align: top; }
  th { background-color: #ecf0f1; font-weight: bold; text-align: left; }
  td.center { text-align: center; }
  ol { padding-left: 24pt; }
  ol li { margin: 8pt 0; }
  strong { font-weight: bold; }
  .meta { color: #555; font-size: 10pt; margin: 4pt 0; }
</style>
</head>
<body>
<h1>ТЗ копирайтеру: расширение тематического покрытия</h1>
<p class="meta"><strong>Страница:</strong> ${link(d.ourHref, d.ourUrl)}</p>
<p class="meta"><strong>Дата анализа:</strong> ${esc(d.date)}</p>

<h2>Что показал анализ</h2>
<p>Сравнили словарь нашей страницы с ${d.competitors.length} страницами конкурентов на ту же тему. Анализировали биграммы (пары соседних слов) с нормировкой на длину текста. Выявили <strong>${d.selectedBgs.length} фраз</strong>, по которым мы отстаём — у нас они встречаются в разы реже на 1000 слов, чем в среднем у конкурентов.</p>
<p><strong>Конкуренты-эталоны:</strong></p>
<ol>`;
  d.competitors.forEach(c => {
    html += `<li>${link(c.href, c.source)}</li>`;
  });
  html += `</ol>

<h2>Список биграмм с разрывом</h2>
<p>«Разрыв» — во сколько раз реже эта биграмма встречается у нас, нормировано на 1000 слов текста.</p>
<table>
  <thead>
    <tr>
      <th>Биграмма</th>
      <th style="text-align:right;">Разрыв</th>
      <th style="text-align:right;">У них (сред.)</th>
      <th style="text-align:right;">У нас</th>
      <th style="text-align:center;">Охват</th>
    </tr>
  </thead>
  <tbody>`;
  d.selectedBgs.forEach(b => {
    html += `<tr>
      <td>${esc(b.bg)}</td>
      ${gapCell(b)}
      <td style="text-align:right;font-family:Consolas,'Courier New',monospace;">${b.avg_comp_abs}</td>
      <td style="text-align:right;font-family:Consolas,'Courier New',monospace;">${b.of}</td>
      <td class="center">${b.cov}/${d.ncomp}</td>
    </tr>`;
  });
  html += `</tbody>
</table>

<h2>Что нужно сделать</h2>
<ol>
  <li><strong>Ознакомиться с подачей контента у конкурентов</strong> — пройти по ссылкам выше, посмотреть как они раскрывают тему: структура блоков, заголовки H2/H3, формат подачи, объём текста.</li>
  <li><strong>Изучить контексты использования биграмм</strong> — к этому ТЗ прилагается xlsx-файл с результатами анализа. На листе <strong>«Контексты»</strong> приведены конкретные предложения из текстов конкурентов для каждой биграммы. Это даёт представление об уместных конструкциях и формулировках.</li>
  <li><strong>Проанализировать наш текст</strong> — открыть ${link(d.ourHref, d.ourUrl)} и оценить, в какие существующие блоки можно естественно добавить недостающие фразы.</li>
  <li><strong>Добавить недостающие биграммы равномерно</strong> — распределить по тексту, не вкручивать все в один абзац. Цель: повысить плотность темы до уровня конкурентов (см. колонки «У них» и «У нас» в таблице).</li>
  <li><strong>Если биграмма не вписывается в текущий текст без его уродования</strong> — это сигнал, что у нас не хватает целого тематического блока. Тогда дописать новый раздел: посмотреть, как этот блок организован у конкурентов, и адаптировать под наш стиль.</li>
</ol>
</body>
</html>`;
  return html;
}

function tzFileNameBase() {
  const slug = (META.topic || 'analysis').replace(/[^a-zA-Zа-яА-Я0-9_\-]/g, '_');
  return `TZ_${slug}_${META.date || ''}`;
}

// ============================================================
// v2 ТЗ: блок для встраивания в общее ТЗ по доработке контента
// Особенности:
//  - без сравнения с конкурентами (не фреймит)
//  - словоформы вместо лемм
//  - целевой диапазон "сейчас → нужно" без указания "у них"
//  - примеры "сейчас" / "вариант" с подсветкой биграммы
// ============================================================

function highlightBigram(text, bgTuple, wrap) {
  // bgTuple = ["w1", "w2"] (леммы)
  // wrap = { open, close } — обёртка вокруг найденного фрагмента
  const stem = (w) => w.length > 4 ? w.slice(0, Math.max(4, w.length - 2)) : w;
  const s1 = stem(bgTuple[0]).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const s2 = stem(bgTuple[1]).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const re = new RegExp(`(\\b\\w*${s1}\\w*\\s+\\w*${s2}\\w*\\b)`, 'iu');
  return text.replace(re, `${wrap.open}$1${wrap.close}`);
}

function getBigramTuple(b) {
  // bg хранится как строка "w1 w2", разбиваем
  return b.bg.split(' ');
}

function getExamples(b) {
  // Возвращает { ourExample: string|null, variantExample: string|null }
  const ctxs = CONTEXTS[b.bg] || {};
  const ourPage = PAGES.find(p => p.type === 'our');
  const compPages = PAGES.filter(p => p.type === 'comp');
  const ourExample = ourPage && ctxs[ourPage.id] && ctxs[ourPage.id].length ? ctxs[ourPage.id][0] : null;
  // Для "варианта" — первый найденный пример у любого конкурента (без атрибуции)
  let variantExample = null;
  for (const p of compPages) {
    if (ctxs[p.id] && ctxs[p.id].length) {
      variantExample = ctxs[p.id][0];
      break;
    }
  }
  return { ourExample, variantExample };
}

function tzToMarkdownV2(d) {
  let md = `## Биграммы для усиления тематического покрытия\n\n`;
  md += `При работе над разделами учтите, что на странице недостаточно представлены ключевые фразы по теме. `;
  md += `Добавить их естественно в текст в подходящих **словоформах** (примеры формулировок ниже). `;
  md += `Цифры — текущее количество упоминаний на странице и целевое значение для страницы такого размера в этой нише.\n\n`;
  md += `**Важно:** цифры — ориентир, не план «добить любой ценой». Если фраза не помещается в текст без потери качества — это сигнал переработать раздел или дописать новый H2, а не вкручивать слова насильно.\n\n`;

  md += `### Какие фразы добавить\n\n`;
  md += `| Фраза | Сейчас | Нужно (~) | Добавить |\n| --- | ---: | ---: | ---: |\n`;
  d.selectedBgs.forEach(b => {
    const form = b.natural_form || b.bg;
    const delta = b.delta_abs > 0 ? `+${b.delta_abs}` : '—';
    md += `| ${form} | ${b.of} | ~${b.target_abs} | ${delta} |\n`;
  });
  md += `\n### Примеры формулировок\n\n`;

  d.selectedBgs.forEach(b => {
    const tuple = getBigramTuple(b);
    const ex = getExamples(b);
    const form = b.natural_form || b.bg;
    md += `**${form}**\n`;
    if (ex.ourExample) {
      const hl = highlightBigram(ex.ourExample, tuple, { open: '**', close: '**' });
      md += `- сейчас на странице: *${hl}*\n`;
    } else {
      md += `- сейчас на странице: *(не встречается)*\n`;
    }
    if (ex.variantExample) {
      const hl = highlightBigram(ex.variantExample, tuple, { open: '**', close: '**' });
      md += `- вариант: *${hl}*\n`;
    }
    md += `\n`;
  });
  return md;
}

function tzToHtmlV2(d) {
  const esc = (s) => String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
  const HL_OPEN = '<<<HL>>>';
  const HL_CLOSE = '<<</HL>>>';
  const wrapHl = (s) => esc(s)
    .replace(/&lt;&lt;&lt;HL&gt;&gt;&gt;/g, '<strong style="background-color:#fff4a3;padding:0 2px;">')
    .replace(/&lt;&lt;&lt;\/HL&gt;&gt;&gt;/g, '</strong>');

  let html = `<!DOCTYPE html>
<html xmlns:o="urn:schemas-microsoft-com:office:office"
      xmlns:w="urn:schemas-microsoft-com:office:word"
      xmlns="http://www.w3.org/TR/REC-html40">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Type" content="text/html; charset=utf-8">
<title>Биграммы для усиления тематического покрытия — ${esc(d.topic)}</title>
<style>
  body { font-family: Calibri, Arial, sans-serif; font-size: 11pt; line-height: 1.5; color: #000; margin: 24pt; }
  h2 { font-size: 14pt; font-weight: bold; margin-top: 0; margin-bottom: 12pt; color: #2c3e50; border-bottom: 1px solid #bdc3c7; padding-bottom: 4pt; }
  h3 { font-size: 12pt; font-weight: bold; margin-top: 18pt; margin-bottom: 8pt; color: #34495e; }
  p { margin: 6pt 0; }
  table { border-collapse: collapse; width: 100%; margin: 12pt 0; font-size: 10pt; }
  th, td { border: 1px solid #95a5a6; padding: 6pt 8pt; vertical-align: top; }
  th { background-color: #ecf0f1; font-weight: bold; text-align: left; }
  td.r { text-align: right; font-family: Consolas, 'Courier New', monospace; }
  ul { padding-left: 20pt; margin: 4pt 0 10pt; }
  ul li { margin: 4pt 0; }
  strong { font-weight: bold; }
  .form { font-weight: bold; color: #2c3e50; }
  .note { background-color: #fef9e7; border-left: 4px solid #f4d03f; padding: 8pt 12pt; margin: 8pt 0; font-size: 10pt; }
  .muted { color: #888; font-style: italic; }
</style>
</head>
<body>

<h2>Биграммы для усиления тематического покрытия</h2>

<p>При работе над разделами учтите, что на странице недостаточно представлены ключевые фразы по теме. Добавить их естественно в текст в подходящих <strong>словоформах</strong> (примеры формулировок ниже). Цифры — текущее количество упоминаний на странице и целевое значение для страницы такого размера в этой нише.</p>

<div class="note"><strong>Важно:</strong> цифры — ориентир, не план «добить любой ценой». Если фраза не помещается в текст без потери качества — это сигнал переработать раздел или дописать новый H2, а не вкручивать слова насильно.</div>

<h3>Какие фразы добавить</h3>

<table>
  <thead>
    <tr>
      <th>Фраза</th>
      <th style="text-align:right;">Сейчас</th>
      <th style="text-align:right;">Нужно (~)</th>
      <th style="text-align:right;">Добавить</th>
    </tr>
  </thead>
  <tbody>`;
  d.selectedBgs.forEach(b => {
    const form = b.natural_form || b.bg;
    const delta = b.delta_abs > 0 ? `+${b.delta_abs}` : '—';
    html += `<tr><td>${esc(form)}</td><td class="r">${b.of}</td><td class="r">~${b.target_abs}</td><td class="r">${delta}</td></tr>`;
  });
  html += `</tbody></table>

<h3>Примеры формулировок</h3>
`;
  d.selectedBgs.forEach(b => {
    const tuple = getBigramTuple(b);
    const ex = getExamples(b);
    const form = b.natural_form || b.bg;
    html += `<p class="form">${esc(form)}</p>\n<ul>`;
    if (ex.ourExample) {
      const hl = highlightBigram(ex.ourExample, tuple, { open: HL_OPEN, close: HL_CLOSE });
      html += `<li><em>сейчас на странице:</em> «${wrapHl(hl)}»</li>`;
    } else {
      html += `<li><em>сейчас на странице:</em> <span class="muted">не встречается</span></li>`;
    }
    if (ex.variantExample) {
      const hl = highlightBigram(ex.variantExample, tuple, { open: HL_OPEN, close: HL_CLOSE });
      html += `<li><em>вариант:</em> «${wrapHl(hl)}»</li>`;
    }
    html += `</ul>`;
  });
  html += `

</body>
</html>`;
  return html;
}

// Унифицированный диспатчер: возвращает (md, html) по выбранной версии
function generateTZ(format) {
  const data = collectTZData();
  const version = document.getElementById('tz-version').value;
  if (version === 'block') {
    if (format === 'md') return tzToMarkdownV2(data);
    if (format === 'html') return tzToHtmlV2(data);
  } else {
    if (format === 'md') return tzToMarkdown(data);
    if (format === 'html') return tzToHtml(data);
  }
}

function downloadFile(content, filename, mimeType) {
  const blob = new Blob([content], { type: mimeType });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  setTimeout(() => URL.revokeObjectURL(url), 100);
}

$('#btn-copy').addEventListener('click', async () => {
  if (selectedBigrams.size === 0) return;
  const md = generateTZ('md');
  try {
    await navigator.clipboard.writeText(md);
    const ver = document.getElementById('tz-version').value === 'block' ? 'блок' : 'полное';
    showToast(`✓ Скопировано ${selectedBigrams.size} биграмм (${ver})`);
  } catch (e) {
    showToast('Не удалось скопировать — попробуйте вручную', true);
    console.log(md);
  }
});

$('#btn-dl-md').addEventListener('click', () => {
  if (selectedBigrams.size === 0) return;
  const md = generateTZ('md');
  const suffix = document.getElementById('tz-version').value === 'block' ? '_block' : '';
  downloadFile(md, `${tzFileNameBase()}${suffix}.md`, 'text/markdown;charset=utf-8');
  showToast(`✓ Скачано: ${tzFileNameBase()}${suffix}.md`);
});

$('#btn-dl-doc').addEventListener('click', () => {
  if (selectedBigrams.size === 0) return;
  const html = generateTZ('html');
  const suffix = document.getElementById('tz-version').value === 'block' ? '_block' : '';
  downloadFile(html, `${tzFileNameBase()}${suffix}.doc`, 'application/msword');
  showToast(`✓ Скачано: ${tzFileNameBase()}${suffix}.doc`);
});

function showToast(msg, isErr=false) {
  const t = $('#toast');
  t.textContent = msg;
  t.style.borderColor = isErr ? 'var(--danger)' : 'var(--our)';
  t.style.color = isErr ? 'var(--danger)' : 'var(--our)';
  t.classList.add('show');
  clearTimeout(t._timer);
  t._timer = setTimeout(() => t.classList.remove('show'), 2200);
}

function renderCards(containerSel, dataSet) {
  $(containerSel).innerHTML = PAGES.map(p => {
    const items = dataSet[p.id] || [];
    return `
      <div class="mini-card">
        <div class="mini-head">
          <span class="mini-title">${p.label}</span>
          ${p.type === 'our'
            ? '<span class="tag our"><span class="tag-dot"></span>наша</span>'
            : `<span class="tag comp"><span class="tag-dot"></span>конкурент</span>`}
        </div>
        <div class="mini-list">
          ${items.map(([bg, score]) => `
            <div class="mini-item">
              <span class="bg">${bg}</span>
              <span class="score">${score.toFixed(2)}</span>
            </div>
          `).join('')}
        </div>
      </div>
    `;
  }).join('');
}

function renderHeatmap() {
  // топ-30 по gapScore — это и есть карта провалов
  const top = BIGRAMS.slice().sort((a, b) => b.gapScore - a.gapScore).slice(0, 30);

  const norm = (cnt, p) => 1000 * cnt / Math.max(p.tokens, 1);
  // Макс нормы для шкалы конкурентов
  let maxNorm = 0;
  top.forEach(b => compPages.forEach(p => {
    const v = norm(b[p.id] || 0, p);
    if (v > maxNorm) maxNorm = v;
  }));
  // Макс дефицит для нашей шкалы (avg_comp_per_1000 - our_per_1000)
  const ourPage = PAGES.find(p => p.type === 'our');
  let maxDeficit = 0;
  top.forEach(b => {
    const avgCompNorm = compPages.reduce((s, p) => s + norm(b[p.id]||0, p), 0) / compPages.length;
    const ourNorm = norm(b.of || 0, ourPage);
    const deficit = Math.max(0, avgCompNorm - ourNorm);
    if (deficit > maxDeficit) maxDeficit = deficit;
  });

  const bucket = (v, max) => {
    if (v === 0 || max === 0) return 0;
    const r = v / max;
    if (r < 0.15) return 1;
    if (r < 0.30) return 2;
    if (r < 0.50) return 3;
    if (r < 0.75) return 4;
    return 5;
  };

  document.getElementById('th-heat').innerHTML = '<tr>' +
    '<th>Биграмма</th>' +
    '<th class="right">Разрыв</th>' +
    PAGES.map(p => `<th class="center" title="${p.source}" style="${
      p.type === 'our' ? 'color:var(--our);font-weight:600;' : ''
    }">${p.label.replace(/_/g, ' ')}${
      p.type === 'our' ? ' <span style="font-size:9px;font-weight:400;opacity:0.7;">(наша)</span>' : ''
    }</th>`).join('') +
  '</tr>';

  document.getElementById('tb-heat').innerHTML = top.map(b => {
    const ourNorm = norm(b.of || 0, ourPage);
    const avgCompNorm = compPages.reduce((s, p) => s + norm(b[p.id]||0, p), 0) / compPages.length;
    const deficit = Math.max(0, avgCompNorm - ourNorm);
    // ourBucket: 0 = нет дефицита (наша норма ≥ среднего конкурента), 1-5 — растёт по дефициту
    const ourBucket = ourNorm >= avgCompNorm ? 0 : bucket(deficit, maxDeficit);
    // Дельта: во сколько раз наша норма меньше/больше среднего конкурента
    let deltaLabel = '';
    if (avgCompNorm > 0 && ourNorm < avgCompNorm) {
      const ratio = avgCompNorm / Math.max(ourNorm, 0.0001);
      if (ratio >= 100) {
        deltaLabel = `<span class="heat-delta">×0</span>`;
      } else if (ratio >= 1.5) {
        deltaLabel = `<span class="heat-delta">×${ratio.toFixed(1)}↓</span>`;
      }
    } else if (ourNorm > avgCompNorm && ourNorm > 0) {
      const ratio = ourNorm / Math.max(avgCompNorm, 0.0001);
      if (ratio >= 1.5) {
        deltaLabel = `<span class="heat-delta" style="color:var(--our);">×${ratio.toFixed(1)}↑</span>`;
      }
    }
    return `
      <tr>
        <td class="td-mono">${b.bg}</td>
        <td class="right mono num" style="color:${b.direction==='absent'?'var(--danger)':'var(--gap)'};${b.direction==='absent'?'font-style:italic;':''}">${
          b.direction === 'absent' ? '(нет)' :
          b.direction === 'down' ? `×${b.ratio.toFixed(1)}↓` :
          b.direction === 'up' ? `×${b.ratio.toFixed(1)}↑` : '≈'
        }</td>
        ${PAGES.map(p => {
          if (p.type === 'our') {
            const cls = `heat heat-our-${ourBucket}`;
            const tip = `у нас ${b.of||0} (${ourNorm.toFixed(1)}/1000 слов); средний конкурент ${avgCompNorm.toFixed(1)}/1000`;
            return `<td style="padding:2px 4px"><span class="${cls}" title="${tip}">${(b.of||0)}${deltaLabel}</span></td>`;
          } else {
            const cnt = b[p.id] || 0;
            const v = norm(cnt, p);
            const bk = bucket(v, maxNorm);
            return `<td style="padding:2px 4px"><span class="heat heat-${bk}" title="${v.toFixed(1)}/1000 слов">${cnt}</span></td>`;
          }
        }).join('')}
      </tr>
    `;
  }).join('');
}



// ============================================================
// DATA-DRIVEN HEADER & DIAG (новое в bigram_analysis.py)
// ============================================================
const META = DASHBOARD_DATA.meta || {};
const DIAG = DASHBOARD_DATA.diag || {};
const EXPLAINER = DASHBOARD_DATA.explainer || [];

function renderHeader() {
  // Clickable URL нашей страницы в заголовке
  const ourUrl = META.our_url_display || '';
  const ourHref = META.our_full_url || (ourUrl ? 'https://' + ourUrl : '');
  const linkHtml = ourHref
    ? `<a href="${ourHref}" target="_blank" style="color:var(--em);text-decoration:none;border-bottom:1px dashed var(--em-soft,rgba(210,168,255,0.4));" title="${ourHref}">${ourUrl}</a>`
    : `<span class="em">${ourUrl || '(не определён)'}</span>`;
  document.getElementById('page-title').innerHTML =
    `Тематическое покрытие ${linkHtml}`;
  document.getElementById('page-subtitle').textContent = META.subtitle || '';

  // Динамический title вкладки браузера
  document.title = `Bigram · ${META.topic || ourUrl || 'analysis'}`;

  // H-meta: только параметры расчёта (не дублируем заголовок)
  const meta = document.getElementById('h-meta');
  meta.innerHTML = `
    <span>тема: <b>${META.topic || '—'}</b></span>
    <span>min_freq: <b>${META.min_freq || 2}</b></span>
    <span>top_n: <b>${META.top_n || 300}</b></span>
    <span>сгенерировано: <b>${META.date || ''}</b></span>
  `;
}

function renderDiag() {
  const cells = [
    { label: 'Покрытие словаря', val: DIAG.coverage_pct + '%', color: DIAG.coverage_color, sub: DIAG.coverage_sub },
    { label: 'Объём vs медиана', val: DIAG.density_pct + '%',  color: DIAG.density_color,  sub: DIAG.density_sub  },
    { label: 'Точек роста',      val: DIAG.gap_count,          color: DIAG.gap_color,      sub: DIAG.gap_sub      },
  ];
  const grid = document.getElementById('diag-grid');
  grid.innerHTML = cells.map(c => `
    <div class="diag-cell ${c.color}">
      <div class="diag-label">${c.label}</div>
      <div class="diag-val ${c.color} num">${c.val}</div>
      <div class="diag-sub">${c.sub}</div>
    </div>
  `).join('') + `
    <div class="diag-summary">
      <div class="diag-verdict">${DIAG.verdict || ''}</div>
      <div class="diag-detail">${DIAG.verdict_detail || ''}</div>
    </div>
  `;
}

function renderStatGrid() {
  const stats = [
    { label: 'Страниц',           val: PAGES.length,                      cls: 'accent',    sub: `1 наша + ${PAGES.length - 1} конкурентов` },
    { label: 'Слов всего',        val: PAGES.reduce((s,p)=>s+p.tokens,0), cls: '',          sub: 'после лемматизации' },
    { label: 'Уникальных биграмм', val: DIAG.n_uniq_universe || 0,         cls: '',          sub: 'все биграммы с частотой ≥ 2 хоть у кого-то' },
    { label: 'Точек роста',       val: DIAG.gap_count,                    cls: 'gap-color', sub: 'с разрывом > 1' },
  ];
  document.getElementById('stat-grid').innerHTML = stats.map(s => `
    <div class="stat-cell">
      <div class="stat-label">${s.label}</div>
      <div class="stat-val ${s.cls} num">${s.val.toLocaleString('ru-RU').replace(/,/g,' ')}</div>
      <div class="stat-sub">${s.sub}</div>
    </div>
  `).join('');
}

function renderTabCounts() {
  document.getElementById('tab-count-summary').textContent = PAGES.length;
  document.getElementById('tab-count-gap').textContent = BIGRAMS.length;
}

function renderExplainer() {
  document.getElementById('explainer-grid').innerHTML = EXPLAINER.map(e => `
    <div>
      <h4>${e.title}</h4>
      ${e.paragraphs.map(p => p.startsWith('!') ? `<p class="explainer-formula">${p.slice(1)}</p>` : `<p>${p}</p>`).join('')}
    </div>
  `).join('');
}


// Run all renders
renderHeader();
renderDiag();
renderStatGrid();
renderTabCounts();
renderExplainer();
renderSummary();
renderGap();
renderHeatmap();
updateSelectedCount();
</script>
</body>
</html>
'''

# ============================================================================
# CLI / main
# ============================================================================

SUPPORTED_EXTENSIONS = ('.html', '.htm', '.mhtml', '.mht')

def _find_html_files(directory):
    """Найти HTML/MHTML файлы в папке (case-insensitive)."""
    if not directory.exists():
        return []
    files = []
    for p in directory.iterdir():
        if p.is_file() and p.suffix.lower() in SUPPORTED_EXTENSIONS:
            files.append(p)
    return sorted(files)

def _diagnose_missing(directory, label):
    """Печатает подробности почему файлов не нашлось в директории."""
    print(f"\nERROR: HTML/MHTML файлов не найдено для «{label}»", file=sys.stderr)
    print(f"  искал в: {directory.resolve()}", file=sys.stderr)
    if not directory.parent.exists():
        print(f"  родительская папка не существует: {directory.parent.resolve()}", file=sys.stderr)
        return
    if not directory.exists():
        print(f"  папка не существует — создайте её и положите HTML файлы", file=sys.stderr)
        return
    children = list(directory.iterdir())
    if not children:
        print(f"  папка пустая — положите туда .html или .mhtml файлы", file=sys.stderr)
        return
    print(f"  содержимое папки ({len(children)} элементов):", file=sys.stderr)
    for ch in children[:10]:
        kind = "dir" if ch.is_dir() else f"{ch.suffix or '(без расширения)'}"
        print(f"    [{kind}] {ch.name}", file=sys.stderr)
    print(f"  ожидаемые расширения: {', '.join(SUPPORTED_EXTENSIONS)}", file=sys.stderr)

def collect_files(args):
    """Возвращает (our_files, comp_files) из --input ИЛИ из --our/--competitor."""
    if args.input:
        base = Path(args.input)
        if not base.exists():
            print(f"ERROR: --input папка не существует: {base.resolve()}", file=sys.stderr)
            return [], []
        our_dir = base / "our"
        comp_dir = base / "competitors"
        our_files = _find_html_files(our_dir)
        comp_files = _find_html_files(comp_dir)
        if not our_files:
            _diagnose_missing(our_dir, "наша страница")
        if not comp_files:
            _diagnose_missing(comp_dir, "конкуренты")
        return our_files, comp_files
    our_files = [Path(p) for p in (args.our or [])]
    comp_files = [Path(p) for p in (args.competitor or [])]
    return our_files, comp_files

def compute_diag(top_bigrams, our_pages, comp_pages, universe_size, clusters_data, top_n_eval=30):
    """Расчёт диагностических метрик."""
    n_comp = len(comp_pages)
    # Покрытие словаря (по медиане)
    important = []
    for b in top_bigrams:
        comp_counts = [b.get(p['label'], 0) for p in comp_pages]
        comp_with = [c for c in comp_counts if c > 0]
        if len(comp_with) < max(2, n_comp - 1):
            continue
        if any(c == 1 for c in comp_with):
            continue
        important.append((b, comp_with))

    covered = sum(
        1 for b, comp_with in important
        if b['of'] >= statistics.median(comp_with)
    )
    coverage_pct = round(100 * covered / max(len(important), 1))

    # Объём
    comp_tokens = [p['n_tokens'] for p in comp_pages]
    our_tokens = our_pages[0]['n_tokens'] if our_pages else 0
    median_comp = int(statistics.median(comp_tokens)) if comp_tokens else 1
    density_pct = round(100 * our_tokens / max(median_comp, 1))

    # Точки роста
    gap_count = sum(1 for b in top_bigrams if b['gapScore'] > 1)

    # Top-N gap %
    total_gap = sum(max(0, b['gapScore']) for b in top_bigrams)
    sorted_bgs = sorted(top_bigrams, key=lambda b: -b['gapScore'])
    top_n_gap = sum(max(0, b['gapScore']) for b in sorted_bgs[:top_n_eval])
    top_n_pct = round(100 * top_n_gap / max(total_gap, 1))

    # Top-3 строка для вердикта
    top3 = sorted_bgs[:3]
    top3_str = ', '.join(f'«{b["bg"]}»' for b in top3)

    def color(pct, good, ok):
        return "green" if pct >= good else "yellow" if pct >= ok else "red"

    return {
        "coverage_pct": coverage_pct,
        "coverage_color": color(coverage_pct, 70, 40),
        "coverage_sub": f"{covered} из {len(important)} биграмм общего словаря — на уровне медианы или выше",
        "density_pct": density_pct,
        "density_color": color(density_pct, 85, 60),
        "density_sub": f"{our_tokens:,} слов · медиана конкурентов {median_comp:,}".replace(",", " "),
        "gap_count": gap_count,
        "gap_color": "red" if gap_count > 25 else "yellow" if gap_count > 10 else "green",
        "gap_sub": f"биграмм с разрывом · топ-{top_n_eval} закрывает {top_n_pct}% дельты",
        "verdict": f"Топ-3 пропуска: {top3_str}" if top3 else "—",
        "verdict_detail": (
            f"Топ-{top_n_eval} биграмм по разрыву покрывают <b>{top_n_pct}%</b> всей дельты "
            f"({top_n_gap:.0f} из {total_gap:.0f}). Объём текста — <b>{density_pct}%</b> "
            f"от медианы. Полные контексты и все биграммы — в xlsx-экспорте."
        ),
        "top_n_pct": top_n_pct,
        "n_uniq_universe": universe_size,
    }


def run_analysis(our_files, comp_files, output_dir, topic=None,
                 min_freq=2, top_n=300, dump_text=False,
                 progress_callback=None, verbose=False):
    """Программный API всего пайплайна. Вызывается из main() (CLI) и из Flask.

    progress_callback(stage, pct, detail) — опциональный колбэк прогресса.
      stage ∈ {extract, aggregate, render, done}
    verbose — печатать диагностические строки и per-page лог (как старый CLI).

    Возвращает dict с путями результатов и краткой сводкой.
    """
    def progress(stage, pct, detail=""):
        if progress_callback:
            progress_callback(stage, pct, detail)

    def log(msg):
        if verbose:
            print(msg)

    our_files = [Path(f) for f in our_files]
    comp_files = [Path(f) for f in comp_files]

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    dump_dir = output_dir / "dump" if dump_text else None
    topic = topic or "anonymous"

    # ----- extract + tokenize -----
    total = len(our_files) + len(comp_files)
    our_pages, comp_pages, done = [], [], 0
    for f in our_files:
        progress("extract", int(5 + 45 * done / max(total, 1)), f"наша: {f.name}")
        our_pages.append(analyze_page(f, dump_dir=dump_dir, verbose=verbose))
        done += 1
    for f in comp_files:
        progress("extract", int(5 + 45 * done / max(total, 1)), f"конкурент: {f.name}")
        comp_pages.append(analyze_page(f, dump_dir=dump_dir, verbose=verbose))
        done += 1
    all_pages = our_pages + comp_pages

    # ----- QA: предупреждение о тонком извлечении -----
    thin_pages = [p for p in all_pages
                  if p.get('_coverage') is not None and p['_coverage'] < 0.60]
    if thin_pages:
        log("  ⚠ ТОНКОЕ ИЗВЛЕЧЕНИЕ (<60% зоны <main>) — анализ может строиться на части текста:")
        for p in thin_pages:
            log(f"      {p['_coverage']:.0%}  {p.get('source', p['label'])} "
                f"(метод {p.get('_extract_method')})")

    # ----- aggregate -----
    progress("aggregate", 55, "биграммы")
    top_bigrams, universe_size = compute_aggregates(
        our_pages, comp_pages, min_freq=min_freq, top_n=top_n
    )
    clusters_data, generic_lemmas = cluster_bigrams(top_bigrams)
    log(f"  universe={universe_size}, top={len(top_bigrams)}, clusters={len(clusters_data)}")
    log(f"  generic (выявлены автоматически): {generic_lemmas[:10]}...")

    progress("aggregate", 65, "словоформы")
    for b in top_bigrams:
        b['natural_form'] = find_natural_form(b['_bg_tuple'], all_pages)

    progress("aggregate", 72, "TF-IDF + PMI")
    tfidf_data = compute_tfidf(all_pages)
    pmi_data = compute_pmi(all_pages)
    annotate_pmi_stars(top_bigrams, pmi_data, [p['label'] for p in comp_pages])

    progress("aggregate", 80, "контексты")
    contexts_short = collect_contexts(top_bigrams, all_pages, max_n=5, max_chars=500)
    contexts_full = collect_contexts(top_bigrams, all_pages, max_n=99999, max_chars=1500)

    progress("aggregate", 88, "диагностика")
    diag = compute_diag(top_bigrams, our_pages, comp_pages, universe_size, clusters_data)
    log(f"  coverage={diag['coverage_pct']}% · density={diag['density_pct']}% · gaps={diag['gap_count']}")

    # ----- pages_data / meta / dashboard_data (как в прежнем main) -----
    pages_data = []
    for p in all_pages:
        n2plus = sum(1 for c in p['bigram_counts'].values() if c >= 2)
        pages_data.append({
            "id": p['label'],
            "label": p['label'],
            "type": "our" if p in our_pages else "comp",
            "source": p.get('source', p['label']),
            "full_url": p.get('full_url'),
            "chars": p['n_chars'],
            "tokens": p['n_tokens'],
            "sentences": p['n_sentences'],
            "uniq": len(p['bigram_counts']),
            "n2plus": n2plus,
            # display-метаданные для дебага извлечения (в расчёте не участвуют)
            "method": p.get('_extract_method', ''),
            "coverage": p.get('_coverage'),
            "encoding": p.get('_encoding', ''),
            "dump_file": p.get('_dump_file', ''),
        })

    our_p = our_pages[0]
    meta = {
        "topic": topic,
        "subtitle": f"Сравнение словаря с {len(comp_pages)} страницами-конкурентами на ту же тему",
        "our_url_display": our_p.get('source', our_p['label']),
        "our_full_url": our_p.get('full_url'),
        "competitors_note": f"{len(comp_pages)} конкурентов",
        "min_freq": min_freq,
        "top_n": top_n,
        "date": str(date.today()),
    }

    dashboard_data = {
        "meta": meta,
        "pages": pages_data,
        "bigrams": top_bigrams,
        "clusters": clusters_data,
        "contexts": contexts_short,
        "tfidf": tfidf_data,
        "pmi": pmi_data,
        "diag": diag,
        "explainer": _build_explainer_data(diag, universe_size, len(comp_pages)),
    }

    # ----- outputs -----
    progress("render", 92, "data.json")
    data_path = output_dir / "data.json"
    serializable_bigrams = [{k: v for k, v in b.items() if not k.startswith('_')}
                            for b in top_bigrams]
    serializable_data = {**dashboard_data, "bigrams": serializable_bigrams}
    with open(data_path, 'w', encoding='utf-8') as f:
        json.dump(serializable_data, f, ensure_ascii=False, indent=2)

    progress("render", 95, "analysis.xlsx")
    xlsx_path = output_dir / "analysis.xlsx"
    build_xlsx(our_pages, comp_pages, top_bigrams, clusters_data,
               contexts_full, diag, xlsx_path)

    progress("render", 98, "dashboard.html")
    html_path = output_dir / "dashboard.html"
    build_html_dashboard(dashboard_data, html_path, xlsx_filename=xlsx_path.name)

    progress("done", 100, "готово")
    return {
        "output_dir": str(output_dir),
        "dashboard": str(html_path),
        "xlsx": str(xlsx_path),
        "json": str(data_path),
        "dump": dump_dir is not None,
        "topic": topic,
        "n_our": len(our_pages),
        "n_comp": len(comp_pages),
        "gap_count": diag['gap_count'],
        "coverage_pct": diag['coverage_pct'],
        "density_pct": diag['density_pct'],
        "pages": [
            {"label": p['label'],
             "type": "our" if p in our_pages else "comp",
             "method": p.get('_extract_method', ''),
             "coverage": p.get('_coverage'),
             "chars": p['n_chars'],
             "dump_file": p.get('_dump_file', '')}
            for p in all_pages
        ],
    }


def main():
    ap = argparse.ArgumentParser(
        description="SEO-анализ биграмм: наша страница vs N конкурентов",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    g = ap.add_argument_group("Источники (выберите ОДИН режим)")
    g.add_argument("--input", help="Папка с подпапками our/ и competitors/")
    g.add_argument("--our", action='append', help="Путь к нашему HTML")
    g.add_argument("--competitor", action='append', help="Путь к HTML конкурента (можно несколько раз)")
    ap.add_argument("--output-dir", default="out", help="Каталог результатов (default: out)")
    ap.add_argument("--min-freq", type=int, default=2, help="Мин. частота биграммы для universe (default: 2)")
    ap.add_argument("--top-n", type=int, default=300, help="Сколько биграмм в дашборд (default: 300)")
    ap.add_argument("--dump-text", action='store_true', help="Сохранить извлечённый текст в <output>/dump/")
    ap.add_argument("--topic-name", default=None, help="Имя темы для заголовка (default: имя --input)")
    args = ap.parse_args()

    our_files, comp_files = collect_files(args)
    if not our_files or not comp_files:
        # подробная диагностика уже выведена внутри collect_files
        print("\nПрервано. Структура должна быть:", file=sys.stderr)
        print("  <input>/our/<file>.html   (или .htm/.mhtml/.mht)", file=sys.stderr)
        print("  <input>/competitors/<file>.html", file=sys.stderr)
        return 1

    topic = args.topic_name or (Path(args.input).name if args.input else "anonymous")
    dump_dir = Path(args.output_dir) / "dump" if args.dump_text else None

    print("=" * 70)
    print(f"bigram_analysis: topic={topic}")
    print(f"  our:        {len(our_files)} файл(ов)")
    print(f"  competitors:{len(comp_files)} файл(ов)")
    print(f"  output:     {args.output_dir}")
    if dump_dir:
        print(f"  dump-text:  {dump_dir}")
    print("=" * 70)

    def cli_progress(stage, pct, detail=""):
        print(f"  [{pct:3d}%] {stage}: {detail}")

    res = run_analysis(
        our_files, comp_files, args.output_dir, topic=topic,
        min_freq=args.min_freq, top_n=args.top_n, dump_text=args.dump_text,
        progress_callback=cli_progress, verbose=True,
    )

    print(f"\n  saved: {res['json']}")
    print(f"  saved: {res['xlsx']}")
    print(f"  saved: {res['dashboard']}")
    print("\nDone.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
