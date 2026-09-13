"""
Коллектор структуры конкурентов (правило 1.4f, CSR). Чистый код — извлечение
H1-H4 из уже сохранённых страниц; классификация SEMANTIC/STRUCTURAL и маппинг на
оси — семантическая задача, остаётся за classifier_agent.py (LLM), не здесь.

Правило 1.4f предполагает web_fetch топ-URL. В этой среде нет сетевого доступа,
и у пользователя уже есть реально сохранённые страницы конкурентов (.html и .mhtml,
экспортированные из браузера) — collector читает ИХ, а не делает живой fetch. Это
не fallback по правилу 1.4g (snippet-based reconstruction) — полнотекстовые
сохранённые страницы дают полную структуру, structural_completeness=full.

body_text (добавлено на Этапе 6, при доработке Block D): полный видимый текст
страницы (без script/style/тегов), а не только заголовки. Нужен для Verified_Source
SERP-3+/SERP-1-2 (правило 3.11, hallucination_audit.py в Блоке D) — эти уровни
требуют буквального поиска факта в теле страниц конкурентов, не только в их H1-H4.
"""

from __future__ import annotations

import email
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

_HEADING_RE = re.compile(r"<(h[1-4])[^>]*>(.*?)</\1>", re.IGNORECASE | re.DOTALL)
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_SCRIPT_STYLE_RE = re.compile(r"<(script|style)[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)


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
    """Видимый текст страницы: без script/style, без тегов, схлопнутые пробелы."""
    no_script_style = _SCRIPT_STYLE_RE.sub(" ", html)
    text = _TAG_RE.sub(" ", no_script_style)
    return _WS_RE.sub(" ", text).strip()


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
