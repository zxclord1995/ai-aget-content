"""
publish_pipeline.py — Этап 8: связывает результат Блока E (gate E->publish) с
CMS-публикацией, journal/versioning и Human Gate очередью. Прямое продолжение
agents/block_e/pipeline.py: вход — тот же (block_e, gate_result), что возвращает
run_block_e(), плюс block_c (для сборки HTML) и, опционально, ПРЕДЫДУЩАЯ ревизия
block_c (для significant_update.py — без неё первая публикация всегда significant).

Три исхода, буквально по ТЗ разделу 7 и правилу 5.1c:
  PASSED                 -> публикация в CMS + запись в publication_journal
  BLOCKED_HUMAN_REVIEW    -> факты в human_review_queue, публикации НЕТ
  FAILED                  -> ничего не делает (retry — забота retry_policy.py,
                              не этого модуля; страница не готова к публикации)
"""

from __future__ import annotations

import html
import re
import sys
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import schema_org_export as schema_org_export_mod
import significant_update as significant_update_mod
from cms_publish_client import CmsPageContent, CmsPublishClient
from publication_journal import PublicationJournal, PublicationRecord

from human_review.queue import HumanReviewQueue, ReviewItem

from schemas import block_c as C
from schemas import block_e as E
from schemas.common import GateStatus, PageType

from orchestrator.gates import GateResult


class PublicationOutcome(str, Enum):
    PUBLISHED = "published"
    QUEUED_FOR_REVIEW = "queued_for_review"
    NOT_READY = "not_ready"


_BULLET_LINE_RE = re.compile(r"^\s*[-*]\s+(.*)$")
_NUMBERED_LINE_RE = re.compile(r"^\s*\d+[.)]\s+(.*)$")
_BOLD_RE = re.compile(r"\*\*(.+?)\*\*")
_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")


def _inline_markdown_to_html(text: str) -> str:
    escaped = html.escape(text)
    # Ссылки раньше **bold** (тот же порядок, что в docx_export.py._strip_markdown) —
    # иначе **[текст](url)** ломается: bold-regex режет по первому "**" внутри скобок.
    escaped = _LINK_RE.sub(lambda m: f'<a href="{html.escape(m.group(2), quote=True)}">{m.group(1)}</a>', escaped)
    return _BOLD_RE.sub(lambda m: f"<strong>{m.group(1)}</strong>", escaped)


def _markdown_text_to_html(text: str) -> str:
    """
    Абзацы + списки ('- пункт'/'* пункт'/'1. пункт') из текста пассажа в HTML.
    Раньше весь text заворачивался в один <p> целиком — списки, которые
    passage_writer_agent теперь просит модель возвращать (правило 2.4), тонули
    в сплошном абзаце без разметки <ul>/<ol>.
    """
    html_parts: list[str] = []
    list_buffer: list[str] = []
    list_tag: str | None = None

    def _flush_list() -> None:
        nonlocal list_buffer, list_tag
        if list_buffer and list_tag:
            items = "\n".join(f"<li>{item}</li>" for item in list_buffer)
            html_parts.append(f"<{list_tag}>\n{items}\n</{list_tag}>")
        list_buffer = []
        list_tag = None

    for line in text.splitlines():
        if not line.strip():
            continue
        bullet_match = _BULLET_LINE_RE.match(line)
        numbered_match = _NUMBERED_LINE_RE.match(line)
        if bullet_match:
            if list_tag != "ul":
                _flush_list()
                list_tag = "ul"
            list_buffer.append(_inline_markdown_to_html(bullet_match.group(1)))
        elif numbered_match:
            if list_tag != "ol":
                _flush_list()
                list_tag = "ol"
            list_buffer.append(_inline_markdown_to_html(numbered_match.group(1)))
        else:
            _flush_list()
            html_parts.append(f"<p>{_inline_markdown_to_html(line)}</p>")
    _flush_list()
    return "\n".join(html_parts)


def _table_block_to_html(table: "C.TableBlock", *, print_heading: bool = True) -> str:
    """Без rows рендерить нечего — таблица известна только по спецификации Block B (row_count/col_count).

    print_heading=False — когда таблица уже стоит сразу под своим <h2> (её
    table.heading конструируется В pipeline.py РОВНО как heading родительского
    H2/baseline-раздела, см. draft_tables_to_table_blocks вызовы) — иначе
    заголовок дублируется дважды подряд (<h2>X</h2>...<h3>X</h3>), тот же
    баг, что раньше был в integrations/docx_export.py (см. print_heading там)."""
    if not table.rows:
        return ""
    parts = []
    if table.heading and print_heading:
        parts.append(f"<h3>{html.escape(table.heading)}</h3>")
    parts.append(f'<table class="table-{table.table_type.value}">')
    for row in table.rows:
        cell_tag = "th" if all(c.is_header for c in row.cells) else "td"
        cells_html = "\n".join(f"<{cell_tag}>{html.escape(c.text)}</{cell_tag}>" for c in row.cells)
        parts.append(f"<tr>\n{cells_html}\n</tr>")
    parts.append("</table>")
    return "\n".join(parts)


def _assemble_html_body(block_c: "C.BlockCArtifact") -> str:
    """
    Минимальная детерминированная сборка HTML из уже готовых текстовых полей
    block_c.json — не рендер-шаблон конкретной CMS (тот определяется на стороне
    интеграции/темы сайта), а буквальная конкатенация текста в семантическом
    порядке, которую реальный шаблон публикации обернёт в вёрстку.

    TOC (правило 9.14, tocScore): если block_c.toc непуст (Pillar 10+ H2, см.
    agents/block_c/pipeline.py._build_toc), рендерится реальный <nav> с рабочими
    #anchor-ссылками, и каждый соответствующий <h2> получает id=anchor_id — это
    и есть техническое требование правила ("<nav> блок... <a href='#h2-id'>
    ссылки... id атрибуты содержат main-ключ"), не просто текстовый список.
    """
    anchor_by_heading = {entry.heading: entry.anchor_id for entry in block_c.toc}
    # Таблицы, сгенерированные passage_writer_agent на конкретный H2 (heading ==
    # тот самый row.heading, см. draft_tables_to_table_blocks в pipeline.py),
    # вставляются сразу под этим H2/baseline-разделом, а не отдельным
    # безадресным блоком в конце. Структурные роли (Сравнение/Плюсы-минусы/
    # Диагностика отказов и т.п.) живут в block_c.baseline_sections, не в
    # block_c.passages (см. agents/block_c/pipeline.py) — раньше их таблицы
    # не матчились сюда вовсе и всегда уходили в unmatched_tables, печатаясь
    # оторванно от своего текста ПОСЛЕ FAQ (тот же баг, что раньше был в
    # integrations/docx_export.py, см. структурные правки там).
    passage_headings = {p.h2_ref for p in block_c.passages}
    structural_headings = {s.section_type for s in block_c.baseline_sections}
    known_headings = passage_headings | structural_headings
    tables_by_heading: dict[str, list["C.TableBlock"]] = {}
    unmatched_tables: list["C.TableBlock"] = []
    for table in block_c.tables:
        if table.heading and table.heading in known_headings:
            tables_by_heading.setdefault(table.heading, []).append(table)
        else:
            unmatched_tables.append(table)

    parts = []
    if anchor_by_heading:
        nav_links = "\n".join(f'<li><a href="#{aid}">{h}</a></li>' for h, aid in anchor_by_heading.items())
        parts.append(f"<nav>\n<ul>\n{nav_links}\n</ul>\n</nav>")

    parts.append(f"<p>{_inline_markdown_to_html(block_c.lead.text)}</p>")
    for p in block_c.passages:
        anchor = anchor_by_heading.get(p.h2_ref)
        h2_tag = f'<h2 id="{anchor}">{p.h2_ref}</h2>' if anchor else f"<h2>{p.h2_ref}</h2>"
        parts.append(f"{h2_tag}\n{_markdown_text_to_html(p.text)}")
        for table in tables_by_heading.get(p.h2_ref, []):
            table_html = _table_block_to_html(table, print_heading=False)
            if table_html:
                parts.append(table_html)
    for section in block_c.baseline_sections:
        parts.append(f"<h2>{section.section_type}</h2>\n{_markdown_text_to_html(section.text)}")
        for table in tables_by_heading.get(section.section_type, []):
            table_html = _table_block_to_html(table, print_heading=False)
            if table_html:
                parts.append(table_html)
    for table in unmatched_tables:
        table_html = _table_block_to_html(table)
        if table_html:
            parts.append(table_html)
    if block_c.faq.questions:
        faq_html = "\n".join(
            f"<h3>{html.escape(q.question)}</h3>\n{_markdown_text_to_html(q.answer)}" for q in block_c.faq.questions
        )
        parts.append(f"<h2>FAQ</h2>\n{faq_html}")
    return "\n".join(parts)


def run_publication(
    *,
    page_slug: str,
    revision: int,
    block_c: "C.BlockCArtifact",
    block_e: "E.BlockEArtifact",
    gate_result: "GateResult",
    cms_client: "CmsPublishClient",
    publication_journal: "PublicationJournal",
    human_review_queue: "HumanReviewQueue",
    previous_block_c: "C.BlockCArtifact | None" = None,
    page_type: "PageType" = PageType.NICHE,
    site_domain: str | None = None,
) -> tuple["E.BlockEArtifact", PublicationOutcome]:
    if gate_result.status == GateStatus.PASSED:
        significance = (
            significant_update_mod.classify_update_significance(previous_block_c, block_c)
            if previous_block_c is not None
            else significant_update_mod.SignificanceResult(is_significant=True, reasons=["Первая публикация"])
        )

        # 1.7 (SPEC-перестройка legalbet-text, Layer 8): JSON-LD раньше существовал
        # только как модуль с собственным тестом, никогда не вызывался из реального
        # пути публикации — CmsPageContent.schema_org_date_published/_modified уже
        # были, а сам @graph никто не собирал. page_type по умолчанию NICHE (не
        # ломает старые вызовы/тесты без явного page_type — ItemList просто не
        # добавляется, Article+FAQPage строятся всегда независимо от page_type).
        json_ld = schema_org_export_mod.build_json_ld(
            block_c=block_c, freshness=block_e.freshness, page_type=page_type,
            page_slug=page_slug, site_domain=site_domain,
        )

        content = CmsPageContent(
            page_slug=page_slug, title=block_c.title, meta_description=block_c.meta_description,
            h1=block_c.h1, html_body=_assemble_html_body(block_c),
            schema_org_date_published=block_e.freshness.content_date.value,
            schema_org_date_modified=block_e.freshness.content_date.value,
            schema_org_json_ld=json_ld,
        )
        publish_result = cms_client.publish(content)

        publication_journal.record(
            PublicationRecord(
                page_slug=page_slug, revision=revision, cms_page_id=publish_result.cms_page_id,
                url=publish_result.url, is_significant_update=significance.is_significant,
                change_summary="; ".join(significance.reasons), published_at=publish_result.published_at,
            )
        )

        updated_e = block_e.model_copy(update={"publication_status": E.PublicationStatus.PUBLISHED})
        return updated_e, PublicationOutcome.PUBLISHED

    if gate_result.status == GateStatus.BLOCKED_HUMAN_REVIEW:
        for row in block_e.blocking_consensus_facts:
            human_review_queue.enqueue(
                ReviewItem(page_slug=page_slug, revision=revision, fact=row.fact, action_required=row.action)
            )
        return block_e, PublicationOutcome.QUEUED_FOR_REVIEW

    return block_e, PublicationOutcome.NOT_READY
