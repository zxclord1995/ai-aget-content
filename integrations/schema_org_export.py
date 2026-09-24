"""
schema_org_export.py — JSON-LD (schema.org) экспорт готовой страницы (SPEC-
перестройка legalbet-text, Layer 8 файла 03-muvera-retrieval-rulebook.md:
`Article`, `FAQPage` — Google выделяет размеченный QA-блок как самостоятельный
chunk с отдельным embedding на каждую QA-пару, удваивая retrieval-поверхность).

Чистая сериализация уже посчитанных полей block_c/block_e — никакого LLM и
никаких новых чисел: `Offer` (price/priceCurrency/validThrough) из SPEC
намеренно НЕ реализован здесь — TableCell это текст, не структурированное
число+валюта+дата, а угадывать регэкспом означало бы придумывать структуру,
за отсутствие которой этот же пайплайн штрафует LLM-агентов (см. anti-
hallucination абзац в agents/block_c/passage_writer_agent.py). Когда/если
таблицы получат структурные price/currency поля — Offer добавляется тем же
способом, без изменения остального модуля.

integrations/cms_publish_client.py уже несёт поля schema_org_date_published/
schema_org_date_modified на CmsPageContent, но нигде не собирает реальный
JSON-LD объект — этот модуль впервые закрывает разрыв.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from schemas import block_c as C
from schemas import block_e as E
from schemas.common import PageType


def _date_str(date_ref: "E.DateRef | None") -> str | None:
    if date_ref is None or date_ref.value is None:
        return None
    return date_ref.value.isoformat()


def _page_url(page_slug: str, site_domain: str | None) -> str | None:
    if not site_domain:
        return None
    domain = site_domain.rstrip("/")
    if not domain.startswith("http"):
        domain = f"https://{domain}"
    return domain + page_slug


def _article_node(block_c: "C.BlockCArtifact", freshness: "E.FreshnessDates", page_url: str | None) -> dict:
    node: dict = {
        "@type": "Article",
        "headline": block_c.h1,
        "description": block_c.meta_description,
    }
    if page_url:
        node["mainEntityOfPage"] = page_url
    date_published = _date_str(freshness.byline_date) or _date_str(freshness.content_date)
    date_modified = _date_str(freshness.last_significant_update)
    if date_published:
        node["datePublished"] = date_published
    if date_modified:
        node["dateModified"] = date_modified
    return node


def _faq_page_node(faq: "C.FaqBlock") -> dict:
    return {
        "@type": "FAQPage",
        "mainEntity": [
            {
                "@type": "Question",
                "name": q.question,
                "acceptedAnswer": {"@type": "Answer", "text": q.answer},
            }
            for q in faq.questions
        ],
    }


def _item_list_node(tables: list, page_type: "PageType") -> dict | None:
    """
    ItemList для листингов/рейтингов (правило: страница типа PILLAR/HUB с хотя бы
    одной MARKET/COMPARISON-таблицей) — каждая строка таблицы становится
    ListItem с name из первой ячейки. Одна таблица, первая подходящая — не все
    сразу, чтобы не задвоить один и тот же рейтинг несколькими ItemList.
    """
    if page_type not in (PageType.PILLAR, PageType.HUB):
        return None
    target = next(
        (t for t in tables if t.table_type in (C.TableType.MARKET, C.TableType.COMPARISON) and t.rows), None
    )
    if target is None:
        return None
    return {
        "@type": "ItemList",
        "itemListElement": [
            {
                "@type": "ListItem",
                "position": i + 1,
                "name": row.cells[0].text,
            }
            for i, row in enumerate(target.rows)
            if row.cells
        ],
    }


def build_json_ld(
    *,
    block_c: "C.BlockCArtifact",
    freshness: "E.FreshnessDates",
    page_type: "PageType",
    page_slug: str,
    site_domain: str | None = None,
) -> dict:
    """Собирает `{"@context": "https://schema.org", "@graph": [...]}` для страницы.

    Всегда включает Article + FAQPage (FaqBlock.questions min_length=3 в схеме —
    FAQ есть всегда). ItemList — только для PILLAR/HUB с рейтинговой таблицей."""
    page_url = _page_url(page_slug, site_domain)
    graph = [_article_node(block_c, freshness, page_url), _faq_page_node(block_c.faq)]
    item_list = _item_list_node(block_c.tables, page_type)
    if item_list:
        graph.append(item_list)
    return {"@context": "https://schema.org", "@graph": graph}
