"""
ingest.py — .html / .mhtml / .docx / .pdf / .txt / .md источника -> CleanDoc
(чистый видимый текст документа). Полностью код, без LLM.

Расширяет agents/block_a/collector_competitors.py (тот даёт H1-H4 + сырой body_text
со всем меню/футером) тремя вещами, нужными фактовой библиотеке:
  1. .docx поддержка (в input/ пользователя реально лежат .docx конкурентов).
  2. .pdf поддержка (PyMuPDF/fitz) — официальные PDF-документы (правила БК,
     законы) как отдельный класс источника, не только веб-страницы конкурентов.
  3. срез chrome: <script/style/nav/header/footer/aside/form>, повторяющиеся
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
    # Раньше брали первый попавшийся <article> или <main> — на страницах, где
    # каждый пользовательский отзыв обёрнут в свой <article> (типично для
    # обзорных сайтов вроде legalbet.ru), soup.find("article") хватал первый
    # отзыв (сотни символов) вместо настоящей статьи в <main> (десятки тысяч
    # символов), и до extractor_agent почти ничего не доезжало. Теперь берём
    # кандидата с максимумом текста среди всех <article>/<main> — работает и
    # для сайтов, где контент реально лежит в одиночном <article> без <main>.
    candidates = soup.find_all(["article", "main"]) or [soup.body or soup]
    main = max(candidates, key=lambda t: len(t.get_text(strip=True)))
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


def _pdf_to_text(path: Path) -> tuple[str | None, str]:
    import fitz  # PyMuPDF, локальный импорт: нужен только для .pdf-ветки

    doc = fitz.open(str(path))
    try:
        pages = [page.get_text() for page in doc]
    finally:
        doc.close()
    text = "\n".join(pages)
    title = next((ln.strip() for ln in text.split("\n") if ln.strip()), None)
    return title, text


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
    elif suffix == ".pdf":
        title, raw_text = _pdf_to_text(path)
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


def split_clean_doc(doc: "FL.CleanDoc", *, max_chars: int = 40_000) -> list["FL.CleanDoc"]:
    """
    Для крупных документов (законы, многостраничные PDF-регламенты) режет текст
    на куски по max_chars на границах абзацев — экстрактор видит куски как
    независимые документы (контракт «1 вызов на документ» не нарушается, просто
    документов становится больше). Каждый кусок получает свой doc_hash и
    source_file с суффиксом "#N/M" — в Fact.source_docs видно, из какого куска
    взята цитата. Документ короче max_chars возвращается как есть, списком из 1.
    """
    if len(doc.text) <= max_chars:
        return [doc]

    paras = doc.text.split("\n\n")
    chunks: list[str] = []
    cur: list[str] = []
    cur_len = 0
    for p in paras:
        if cur and cur_len + len(p) + 2 > max_chars:
            chunks.append("\n\n".join(cur))
            cur, cur_len = [], 0
        cur.append(p)
        cur_len += len(p) + 2
    if cur:
        chunks.append("\n\n".join(cur))

    out: list[FL.CleanDoc] = []
    for i, text in enumerate(chunks, start=1):
        out.append(
            doc.model_copy(
                update={
                    "doc_hash": hashlib.sha1(text.encode("utf-8")).hexdigest(),
                    "text": text,
                    "source_file": f"{doc.source_file}#{i}/{len(chunks)}",
                }
            )
        )
    return out


def clean_documents_chunked(paths: list[str | Path], *, max_chars: int = 40_000) -> list["FL.CleanDoc"]:
    """clean_documents + split_clean_doc для каждого файла — плоский список кусков."""
    out: list[FL.CleanDoc] = []
    for p in paths:
        out.extend(split_clean_doc(clean_document(p), max_chars=max_chars))
    return out
