"""
Извлечение основного видимого текста HTML-страницы — портировано из
bigram_analysis/bigram_analysis.py (`smart_extract()` и её помощники), запрос
оператора 2026-09-20.

Зачем: agents/block_a/collector_competitors.py._extract_body_text раньше просто
сносил <script>/<style> и все оставшиеся теги regex'ом — меню, футер, куки-баннеры,
виджеты "похожие статьи" оставались в body_text как есть. Этот body_text идёт
напрямую в LLM (detect_gaps в agents/block_a/pipeline.py — обрезка первых 3000
символов на конкурента; consensus_check_agent.py в Block E) — шум ест токены и
бюджет обрезки, вытесняя реальный контент.

Портирован ТОЛЬКО конвейер извлечения текста: custom CSS-селектор по домену ->
trafilatura -> полный обход зоны <main> при недоборе/листинге, плюс дедуп
шаблонных строк повторяющихся карточек. НЕ портировано (и не нужно здесь):
лемматизация (pymorphy3), биграммы/PMI/TF-IDF, xlsx/dashboard — это остаётся
отдельным инструментом bigram_analysis/, не частью пайплайна.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass

import trafilatura
from bs4 import BeautifulSoup, Comment, NavigableString

# Per-domain селекторы main-content, когда trafilatura не справляется. Тот же
# словарь, что bigram_analysis.py:DEFAULT_SELECTORS — расширять оба места
# синхронно, если для нового домена находится хороший селектор.
DEFAULT_SELECTORS: dict[str, list[str]] = {
    "legalbet.ru": ["main.site-content", "div.seo-text-container", "div.content-body"],
}

_BLOCK_TAGS = {
    "div", "p", "li", "td", "th", "tr", "blockquote", "section", "article",
    "ul", "ol", "dl", "dd", "dt", "figure", "figcaption", "caption", "table",
    "h1", "h2", "h3", "h4", "h5", "h6", "br", "hr",
}

# Порог: если trafilatura забрала < этой доли зоны <main> -> считаем недозабором.
TRAFILATURA_MIN_COVERAGE = 0.55


@dataclass(frozen=True)
class ExtractedContent:
    text: str
    method: str  # "custom_selector" | "trafilatura" | "main_zone_walk"
    domain: str | None
    coverage: float | None  # доля зоны <main>, реально извлечённая (до дедупа)


def _detect_domain(html: str) -> str | None:
    """Домен из canonical/og:url — нужен только чтобы выбрать custom-селектор."""
    soup = BeautifulSoup(html, "lxml")
    for sel in ['link[rel="canonical"]', 'meta[property="og:url"]']:
        tag = soup.select_one(sel)
        if not tag:
            continue
        url = (tag.get("href") or tag.get("content", "") or "").strip()
        if not url:
            continue
        m = re.search(r"(https?)://(?:www\.)?([^/]+)(/.*)?", url)
        if m:
            return m.group(2)
    return None


def _walk_block_lines(node) -> list[str]:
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


def _dedup_template_lines(text: str) -> str:
    """Глобальный дедуп шаблонных строк по маске цифр (\\d+ -> '0'): строки,
    идентичные с точностью до чисел, схлопываются в первую. Снимает per-card
    повторы («Работает! проверено 1545 активаций за неделю» xN, поля карточек
    «Мин. депозит», «Срок отыгрыша» x16), которые консекутив-дедуп не ловит."""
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


def _find_main_zone(soup):
    """Зона основного контента: <main> -> role/id/class-аналоги -> <body>."""
    zone = soup.find("main")
    if not zone:
        zone = soup.select_one('[role="main"], #main, #content, .main-content, .content')
    if not zone:
        zone = soup.find("body") or soup
    return zone


def _extract_main_zone(soup) -> tuple[str, int]:
    """
    Полный обход зоны <main> через block-walk (берёт div/span-контент, который
    trafilatura теряет на div-вёрстках), с исключением nav/header/footer/aside/
    form/script/style/iframe/svg. БЕЗ дедупа — дедуп общий шаг в smart_extract.

    Возвращает (text, zone_words):
      text       — сырой текст зоны (\\n между блоками)
      zone_words — сырой объём зоны get_text (знаменатель покрытия)
    """
    soup_copy = BeautifulSoup(str(soup), "lxml")
    for tag in soup_copy(["script", "style", "noscript", "header", "footer", "nav", "aside", "form", "iframe", "svg"]):
        tag.decompose()
    zone = _find_main_zone(soup_copy)
    zone_words = len(zone.get_text(" ", strip=True).split())
    return "\n".join(_walk_block_lines(zone)), zone_words


def _classify_layout(soup) -> str:
    """
    Листинг vs статья по сигнатуре повторяющихся карточек. На листингах
    trafilatura теряет образовательный шлейф после карточек -> для них
    принудительно берём полный обход зоны.
    """
    zone = _find_main_zone(soup)
    sigs: Counter = Counter()
    for tag in zone.find_all(["a", "article", "div", "li"], recursive=True):
        cls = tag.get("class") or []
        if not cls:
            continue
        if any(re.search(r"filter|btn-|button|^header|^footer|^nav-", c, re.I) for c in cls):
            continue
        sigs[tag.name + "|" + " ".join(sorted(cls))] += 1
    POSITIVE = r"\b(bonus|offer|promo|product|tile|entry|card|cart|listing)\b"
    WEAK = r"\b(item|article)\b"
    NEGATIVE = r"\b(menu|breadcrumb|tab|filter|navigation|header|footer|sidebar|widget|toolbar)\b"
    best_score, best_count = 0, 0
    for sig, count in sigs.most_common(15):
        if count < 5:
            break
        low = sig.lower()
        score = (
            2 * len(re.findall(POSITIVE, low))
            + 1 * len(re.findall(WEAK, low))
            - 3 * len(re.findall(NEGATIVE, low))
        )
        score += 2 if count >= 30 else 1 if count >= 15 else 0
        if score > best_score:
            best_score, best_count = score, count
    return "listing" if (best_score >= 2 and best_count >= 10) else "article"


def _zone_coverage(text: str, zone_words: int) -> float | None:
    """Доля извлечённого от видимого в зоне. None если зону не оценить."""
    if not zone_words:
        return None
    return round(len(text.split()) / zone_words, 3)


def _try_custom_selector(html: str, selectors_map: dict[str, list[str]]) -> tuple[str, str | None]:
    """Пытается извлечь main content через per-domain селектор."""
    domain = _detect_domain(html)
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
        for t in node(["script", "style", "nav", "footer", "aside", "header", "form", "noscript", "iframe", "svg"]):
            t.decompose()
        text = "\n".join(_walk_block_lines(node))
        if len(text) > 1000:
            return text, domain
    return "", domain


def _split_table_like_text(text: str) -> str:
    """Постобработка для trafilatura, которая возвращает текст без HTML-структуры
    — заменяем явные табличные разделители на точки, чтобы предложения не слипались."""
    text = re.sub(r"\s*\|\s*", ". ", text)
    text = re.sub(r"\s*[→•·▶►▸]\s*", ". ", text)
    text = re.sub(r"\n\s*\n", ".\n\n", text)
    text = re.sub(r"([^\s\.\!\?\;\:\,…])\n([А-ЯA-Z])", r"\1.\n\2", text)
    text = re.sub(r"\.{2,}", ".", text)
    return text


def smart_extract(html: str, *, selectors_map: dict[str, list[str]] | None = None) -> ExtractedContent:
    """
    Извлечение основного контента с защитой от тихого недозабора.

    Конвейер:
      1) custom-селектор по домену (если задан и дал >5000 символов)
      2) trafilatura
      3) если layout=листинг ИЛИ trafilatura забрала < TRAFILATURA_MIN_COVERAGE
         от зоны <main> -> берём полный обход зоны (_extract_main_zone)
      4) иначе trafilatura (если >5000 символов)
      5) фоллбэк — всё равно обход зоны (лучше обрезки/пустоты)
    Во ВСЕХ ветках: дедуп шаблонных строк (_dedup_template_lines) + table-split.
    """
    selectors_map = selectors_map or DEFAULT_SELECTORS
    soup = BeautifulSoup(html, "lxml")

    zone_text, zone_words = _extract_main_zone(soup)

    def _finish(raw_text: str, method: str, domain: str | None) -> ExtractedContent:
        cov = _zone_coverage(raw_text, zone_words)
        cleaned = _split_table_like_text(_dedup_template_lines(raw_text))
        return ExtractedContent(text=cleaned, method=method, domain=domain, coverage=cov)

    ctext, domain = _try_custom_selector(html, selectors_map)
    if len(ctext) > 5000:
        return _finish(ctext, "custom_selector", domain)

    t = trafilatura.extract(html, include_comments=False, include_tables=True, favor_recall=True, deduplicate=True) or ""
    traf_words = len(t.split())

    layout = _classify_layout(soup)
    thin = zone_words > 200 and traf_words / max(zone_words, 1) < TRAFILATURA_MIN_COVERAGE
    if zone_words > 0 and (layout == "listing" or thin):
        return _finish(zone_text, "main_zone_walk", domain)

    if len(t) > 5000:
        return _finish(t, "trafilatura", domain)

    if zone_words > 0:
        return _finish(zone_text, "main_zone_walk", domain)
    return _finish(t, "trafilatura", domain)


def extract_main_text(html: str, *, selectors_map: dict[str, list[str]] | None = None) -> str:
    """Удобный вход для вызывающего кода пайплайна, которому не нужны method/
    coverage — только очищенный текст (замена naive-regex _extract_body_text)."""
    return smart_extract(html, selectors_map=selectors_map).text
