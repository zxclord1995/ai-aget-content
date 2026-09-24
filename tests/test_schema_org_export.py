"""
Тесты integrations/schema_org_export.py — JSON-LD экспорт (план "Внедрение
приёмов из legalbet-skill", пункт 1.7). Чистая сериализация, без LLM — фикстуры
минимальные, но реальные Pydantic-объекты (не duck-typing), чтобы поймать
рассинхрон со схемой, если она изменится.
"""

from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from integrations import schema_org_export as SOE  # noqa: E402
from schemas import block_c as C  # noqa: E402
from schemas import block_e as E  # noqa: E402
from schemas.common import PageType, PipelineBlock  # noqa: E402


def _make_block_c(tables: "list[C.TableBlock] | None" = None) -> "C.BlockCArtifact":
    return C.BlockCArtifact(
        meta=C.ArtifactMeta(page_slug="/bk/betboom/promokod/", block=PipelineBlock.C),
        title="Промокод бетбум 2026: фрибет 10000 рублей за регистрацию",
        meta_description="Актуальный промокод бетбум — фрибет 10000 рублей за регистрацию, проверено редакцией.",
        h1="Промокод бетбум: как получить фрибет 10000 рублей",
        lead=C.LeadPassage(
            text="Промокод бетбум даёт фрибет 10000 рублей.",
            contains_main_gsc_axis_anchor=True, numbers_count=1, brands_count=1,
        ),
        passages=[
            C.Passage(
                h2_ref="Что такое промокод бетбум", text="x",
                audit=C.PassageAuditCriteria(
                    atomic_answer=C.AtomicAnswerCheck(text="x", word_count=10, has_number_or_fact=True, has_brand=True),
                    hook=C.HookCheck(is_required=False, present=False),
                    bm25tp_anchor=C.Bm25TpAnchorCheck(gsc_axis_ref="x", anchor_sentence="x"),
                    snippet_sentence_score=C.SnippetSentenceScoreCheck(query_coverage=1.0, phrase_bonus=1.0),
                    antipattern=C.AntipatternCheck(),
                ),
            )
        ],
        faq=C.FaqBlock(questions=[
            C.FaqQuestion(question="Как получить промокод?", answer="Нужно зарегистрироваться на сайте."),
            C.FaqQuestion(question="Работает ли промокод сейчас?", answer="Да, промокод действует."),
            C.FaqQuestion(question="Нужен ли депозит?", answer="Нет, депозит не нужен."),
        ]),
        tables=tables or [],
        technical_markers=C.TechnicalMarkersCheck(is_clean=True),
        page_level_antipattern=C.AntipatternCheck(),
    )


def _make_freshness() -> "E.FreshnessDates":
    return E.FreshnessDates(
        byline_date=E.DateRef(value=date(2026, 9, 1)),
        semantic_date=E.DateRef(raw_text="на сентябрь 2026"),
        last_significant_update=E.DateRef(value=date(2026, 9, 20)),
        content_date=E.DateRef(value=date(2026, 9, 1)),
    )


def test_article_and_faq_nodes_always_present():
    result = SOE.build_json_ld(
        block_c=_make_block_c(), freshness=_make_freshness(),
        page_type=PageType.NICHE, page_slug="/bk/betboom/promokod/",
    )
    assert result["@context"] == "https://schema.org"
    types = [node["@type"] for node in result["@graph"]]
    assert "Article" in types
    assert "FAQPage" in types
    assert "ItemList" not in types  # NICHE, не PILLAR/HUB


def test_article_node_carries_dates_and_headline():
    result = SOE.build_json_ld(
        block_c=_make_block_c(), freshness=_make_freshness(),
        page_type=PageType.NICHE, page_slug="/x/",
    )
    article = next(n for n in result["@graph"] if n["@type"] == "Article")
    assert article["headline"] == "Промокод бетбум: как получить фрибет 10000 рублей"
    assert article["datePublished"] == "2026-09-01"
    assert article["dateModified"] == "2026-09-20"


def test_faq_page_lists_all_questions_with_answers():
    result = SOE.build_json_ld(
        block_c=_make_block_c(), freshness=_make_freshness(),
        page_type=PageType.NICHE, page_slug="/x/",
    )
    faq = next(n for n in result["@graph"] if n["@type"] == "FAQPage")
    assert len(faq["mainEntity"]) == 3
    assert faq["mainEntity"][0]["name"] == "Как получить промокод?"
    assert faq["mainEntity"][0]["acceptedAnswer"]["text"] == "Нужно зарегистрироваться на сайте."


def test_item_list_present_only_for_pillar_hub_with_comparison_table():
    table = C.TableBlock(
        table_type=C.TableType.COMPARISON, heading="Сравнение", row_count=2, col_count=2,
        rows=[
            C.TableRow(cells=[C.TableCell(text="Fonbet"), C.TableCell(text="10000 ₽")]),
            C.TableRow(cells=[C.TableCell(text="Winline"), C.TableCell(text="5000 ₽")]),
        ],
    )
    result = SOE.build_json_ld(
        block_c=_make_block_c(tables=[table]), freshness=_make_freshness(),
        page_type=PageType.PILLAR, page_slug="/x/",
    )
    item_list = next(n for n in result["@graph"] if n["@type"] == "ItemList")
    assert len(item_list["itemListElement"]) == 2
    assert item_list["itemListElement"][0]["name"] == "Fonbet"
    assert item_list["itemListElement"][0]["position"] == 1


def test_item_list_absent_for_niche_page_type_even_with_comparison_table():
    table = C.TableBlock(
        table_type=C.TableType.COMPARISON, heading="x", row_count=1, col_count=2,
        rows=[C.TableRow(cells=[C.TableCell(text="Fonbet"), C.TableCell(text="10000 ₽")])],
    )
    result = SOE.build_json_ld(
        block_c=_make_block_c(tables=[table]), freshness=_make_freshness(),
        page_type=PageType.NICHE, page_slug="/x/",
    )
    assert "ItemList" not in [n["@type"] for n in result["@graph"]]


def test_page_url_built_from_site_domain_when_given():
    result = SOE.build_json_ld(
        block_c=_make_block_c(), freshness=_make_freshness(),
        page_type=PageType.NICHE, page_slug="/bk/betboom/promokod/", site_domain="legalbet.ru",
    )
    article = next(n for n in result["@graph"] if n["@type"] == "Article")
    assert article["mainEntityOfPage"] == "https://legalbet.ru/bk/betboom/promokod/"


def test_page_url_absent_when_site_domain_not_given():
    result = SOE.build_json_ld(
        block_c=_make_block_c(), freshness=_make_freshness(),
        page_type=PageType.NICHE, page_slug="/x/",
    )
    article = next(n for n in result["@graph"] if n["@type"] == "Article")
    assert "mainEntityOfPage" not in article


if __name__ == "__main__":
    import pytest

    raise SystemExit(pytest.main([__file__, "-v"]))
