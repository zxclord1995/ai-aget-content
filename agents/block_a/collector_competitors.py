"""
Коллектор структуры конкурентов (правило 1.4f, CSR). Чистый код — извлечение
H1-H4 из уже сохранённых страниц; классификация SEMANTIC/STRUCTURAL и маппинг на
оси — семантическая задача, остаётся за classifier_agent.py (LLM), не здесь.

Правило 1.4f предполагает web_fetch топ-URL. load_competitor_page()/
load_competitor_pages() читают уже сохранённые страницы (.html/.mhtml,
экспортированные из браузера) — это исторический путь, не удалён: у пользователя
часто уже есть вручную отобранные страницы, и они остаются основным источником.

fetch_competitor_page() (добавлено 2026-09-16, запрос оператора "должен фетчить
конкурентов, а не только сохранённые файлы"): живой HTTP-фетч по URL — тот же
самый разбор HTML (_extract_headings_from_html/_extract_body_text), тот же
CompetitorPage на выходе, downstream-коду (classify_headings в pipeline.py,
hallucination_audit в Block D) безразлично, откуда страница взялась. Раньше
докстринг здесь утверждал "в этой среде нет сетевого доступа" — то была реальная
черта конкретной прежней среды выполнения, не архитектурное ограничение; сеть
для HTTP-запросов (requests) в этой среде работает (см. integrations/serp_client.py,
agents/openrouter_client.py — оба реально ходят в сеть).

body_text (добавлено на Этапе 6, при доработке Block D): полный видимый текст
страницы (без script/style/тегов), а не только заголовки. Нужен для Verified_Source
SERP-3+/SERP-1-2 (правило 3.11, hallucination_audit.py в Блоке D) — эти уровни
требуют буквального поиска факта в теле страниц конкурентов, не только в их H1-H4.
"""

from __future__ import annotations

import email
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
import content_extractor as content_extractor_mod  # noqa: E402

_HEADING_RE = re.compile(r"<(h[1-4])[^>]*>(.*?)</\1>", re.IGNORECASE | re.DOTALL)
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


@dataclass(frozen=True)
class CompetitorHeading:
    level: int  # 1-4
    text: str


def _clean_heading_text(raw_html: str) -> str:
    text = _TAG_RE.sub(" ", raw_html)
    text = _WS_RE.sub(" ", text).strip()
    return text


def _extract_headings_from_html(html: str) -> list[CompetitorHeading]:
    headings = []
    for tag, inner in _HEADING_RE.findall(html):
        level = int(tag[1])
        text = _clean_heading_text(inner)
        if text:
            headings.append(CompetitorHeading(level=level, text=text))
    return headings


def _extract_body_text(html: str) -> str:
    """
    Основной видимый текст страницы — content_extractor.extract_main_text()
    (портировано из bigram_analysis/bigram_analysis.py:smart_extract(),
    2026-09-20): custom-селектор по домену -> trafilatura -> полный обход зоны
    <main> при недоборе/листинге, всегда без nav/header/footer/script/style и с
    дедупом шаблонных карточных строк. Раньше здесь был голый regex-стрип всех
    тегов (_TAG_RE.sub) — меню/футер/куки-баннеры оставались в body_text как
    есть и ели токены/бюджет обрезки там, где этот текст идёт в LLM (detect_gaps
    в pipeline.py, consensus_check_agent.py в Block E).
    """
    return content_extractor_mod.extract_main_text(html)


def _load_mhtml(path: Path) -> tuple[str | None, str]:
    """Возвращает (url, html) из первой text/html части MIME-архива .mhtml."""
    with path.open("rb") as f:
        msg = email.message_from_binary_file(f)
    if not msg.is_multipart():
        payload = msg.get_payload(decode=True) or b""
        charset = msg.get_content_charset() or "utf-8"
        return None, payload.decode(charset, errors="ignore")

    for part in msg.walk():
        if part.get_content_type() == "text/html":
            url = part.get("Content-Location")
            payload = part.get_payload(decode=True) or b""
            charset = part.get_content_charset() or "utf-8"
            return url, payload.decode(charset, errors="ignore")
    raise ValueError(f"В {path} не найдена часть text/html")


@dataclass(frozen=True)
class CompetitorPage:
    source_path: str
    url: str | None
    domain: str | None
    headings: list[CompetitorHeading]
    body_text: str = ""


def load_competitor_page(path: str | Path) -> CompetitorPage:
    """Читает локально сохранённую страницу конкурента (.html или .mhtml)."""
    path = Path(path)
    suffix = path.suffix.lower()

    if suffix in (".mhtml", ".mht"):
        url, html = _load_mhtml(path)
    else:
        html = path.read_text(encoding="utf-8", errors="ignore")
        url = None

    headings = _extract_headings_from_html(html)
    body_text = _extract_body_text(html)
    domain = urlparse(url).netloc if url else None
    return CompetitorPage(source_path=str(path), url=url, domain=domain, headings=headings, body_text=body_text)


def load_competitor_pages(paths: list[str | Path]) -> list[CompetitorPage]:
    return [load_competitor_page(p) for p in paths]


_DEFAULT_HEADERS = {
    # Обычный браузерный UA — часть сайтов отдаёт урезанную/заглушечную страницу
    # незнакомым/пустым User-Agent (боты, curl без заголовков).
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8",
}


def fetch_competitor_page(url: str, *, timeout_s: float = 15.0) -> CompetitorPage | None:
    """
    Живой HTTP-фетч страницы конкурента по URL — тот же разбор и тот же
    CompetitorPage, что load_competitor_page() даёт для сохранённого файла
    (см. докстринг модуля). Возвращает None, а не бросает исключение — один
    недоступный конкурент (5xx/таймаут/редирект в бесконечность) не должен
    ронять весь сбор Block A ради 1-2 дополнительных страниц; вызывающая
    сторона (live_serp_collector.py) решает, что делать с пропуском.
    """
    try:
        response = requests.get(url, headers=_DEFAULT_HEADERS, timeout=timeout_s, allow_redirects=True)
        response.raise_for_status()
    except requests.RequestException:
        return None

    html = response.text
    headings = _extract_headings_from_html(html)
    body_text = _extract_body_text(html)
    domain = urlparse(response.url).netloc
    return CompetitorPage(source_path=url, url=response.url, domain=domain, headings=headings, body_text=body_text)
