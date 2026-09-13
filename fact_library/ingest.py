"""
ingest.py — .html / .mhtml / .docx / .txt конкурента -> CleanDoc (чистый видимый
текст статьи). Полностью код, без LLM.

Расширяет agents/block_a/collector_competitors.py (тот даёт H1-H4 + сырой body_text
со всем меню/футером) двумя вещами, нужными фактовой библиотеке:
  1. .docx поддержка (в input/ пользователя реально лежат .docx конкурентов).
  2. срез chrome: <script/style/nav/header/footer/aside/form>, повторяющиеся
     блоки навигации (одинаковые строки, встречающиеся 3+ раза) -> выкидываются.
     Экстрактор всё равно фильтрует факты по about_entity, но чистый текст
     экономит токены и не создаёт ложный «консенсус» на повторах меню.

doc_hash — sha1 очищенного текста: стабильный идентификатор документа для
Fact.source_docs (один и тот же сохранённый файл в разных прогонах = один hash).
"""

from __future__ import annotations

import email
import hashlib
import re
import sys
from collections import Counter
from pathlib import Path
from urllib.parse import urlparse

from bs4 import BeautifulSoup

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from schemas import fact_library as FL

_CHROME_TAGS = ("script", "style", "nav", "header", "footer", "aside", "form", "noscript", "svg")
_WS_RE = re.compile(r"[ \t ]+")
_MULTINEWLINE_RE = re.compile(r"\n{3,}")


def _domain_from_url(url: str | None) -> str | None:
    if not url:
        return None
    netloc = urlparse(url).netloc.lower()
    return netloc[4:] if netloc.startswith("www.") else netloc or None


def _load_mhtml(path: Path) -> tuple[str | None, str]:
    with path.open("rb") as f:
        msg = email.message_from_binary_file(f)
    if not msg.is_multipart():
        payload = msg.get_payload(decode=True) or b""
        return None, payload.decode(msg.get_content_charset() or "utf-8", errors="ignore")
    for part in msg.walk():
        if part.get_content_type() == "text/html":
            payload = part.get_payload(decode=True) or b""
            charset = part.get_content_charset() or "utf-8"
            return part.get("Content-Location"), payload.decode(charset, errors="ignore")
    raise ValueError(f"В {path} нет части text/html")


def _html_to_text(html: str) -> tuple[str | None, str]:
    soup = BeautifulSoup(html, "html.parser")
    title = soup.title.get_text(strip=True) if soup.title else None
    for tag in soup(list(_CHROME_TAGS)):
        tag.decompose()
    main = soup.find("article") or soup.find("main") or soup.body or soup
    text = main.get_text(separator="\n")
    return title, text


def _docx_to_text(path: Path) -> tuple[str | None, str]:
    import docx  # локальный импорт: нужен только для .docx-веток

    document = docx.Document(str(path))
    paras = [p.text for p in document.paragraphs]
    for table in document.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells if c.text.strip()]
            if cells:
                paras.append(" | ".join(cells))
    title = next((p for p in paras if p.strip()), None)
    return title, "\n".join(paras)


def _strip_repeated_lines(text: str, *, min_repeats: int = 3, max_len: int = 80) -> str:
    """Короткие строки, повторяющиеся 3+ раза (пункты меню, хлебные крошки) — вон."""
    lines = [ln.strip() for ln in text.split("\n")]
    counts = Counter(ln for ln in lines if ln and len(ln) <= max_len)
    repeated = {ln for ln, n in counts.items() if n >= min_repeats}
    kept: list[str] = []
    for ln in lines:
        if ln in repeated:
            continue
        kept.append(ln)
    return "\n".join(kept)


def _normalize_ws(text: str) -> str:
    text = _WS_RE.sub(" ", text)
    text = "\n".join(ln.strip() for ln in text.split("\n"))
    text = _MULTINEWLINE_RE.sub("\n\n", text)
    return text.strip()


def clean_document(path: str | Path) -> "FL.CleanDoc":
    path = Path(path)
    suffix = path.suffix.lower()
    url: str | None = None

    if suffix in (".mhtml", ".mht"):
        url, html = _load_mhtml(path)
        title, raw_text = _html_to_text(html)
    elif suffix in (".html", ".htm"):
        title, raw_text = _html_to_text(path.read_text(encoding="utf-8", errors="ignore"))
    elif suffix == ".docx":
        title, raw_text = _docx_to_text(path)
    elif suffix in (".txt", ".md"):
        raw_text = path.read_text(encoding="utf-8", errors="ignore")
        title = next((ln.strip() for ln in raw_text.split("\n") if ln.strip()), None)
    else:
        raise ValueError(f"Неподдерживаемый формат: {path.name} ({suffix})")

    text = _normalize_ws(_strip_repeated_lines(raw_text))
    doc_hash = hashlib.sha1(text.encode("utf-8")).hexdigest()
    return FL.CleanDoc(
        doc_hash=doc_hash,
        source_file=path.name,
        domain=_domain_from_url(url),
        url=url,
        title=title,
        text=text,
    )


def clean_documents(paths: list[str | Path]) -> list["FL.CleanDoc"]:
    return [clean_document(p) for p in paths]
