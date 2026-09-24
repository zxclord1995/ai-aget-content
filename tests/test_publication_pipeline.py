"""
Тесты Этапа 8 ТЗ: cms_publish_client.py, significant_update.py (правило 4.4),
publication_journal.py, human_review/queue.py, publish_pipeline.py (сборка всего
воедино: PASSED -> публикация, BLOCKED_HUMAN_REVIEW -> очередь ревью, FAILED -> ничего).

Запуск: cd "AI agent content" && python3 -m pytest tests/ -v
"""

from __future__ import annotations

import sys
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from integrations.cms_publish_client import CmsPageContent, InMemoryCmsPublishClient  # noqa: E402
from integrations.docx_export import build_block_c_docx, save_block_c_docx  # noqa: E402
from integrations.publication_journal import InMemoryPublicationJournal, PublicationRecord  # noqa: E402
from integrations.significant_update import (  # noqa: E402
    classify_update_significance, is_revision_due, REVISION_THRESHOLD_DAYS,
)
from integrations.publish_pipeline import run_publication, PublicationOutcome  # noqa: E402
from human_review.queue import InMemoryHumanReviewQueue, ReviewStatus  # noqa: E402

from schemas import block_c as C  # noqa: E402
from schemas import block_e as E  # noqa: E402
from orchestrator.gates import GateResult  # noqa: E402
from schemas.common import GateStatus, PageType  # noqa: E402


# ---------------------------------------------------------------------------
# cms_publish_client.py
# ---------------------------------------------------------------------------


def test_in_memory_cms_publish_client_marks_first_call_as_new_page():
    client = InMemoryCmsPublishClient()
    content = CmsPageContent(page_slug="/bk/betboom/promokod/", title="x", meta_description="x", h1="x", html_body="<p>x</p>")
    result = client.publish(content)
    assert result.is_update is False
    assert client.get_page_dates("/bk/betboom/promokod/") is not None


def test_in_memory_cms_publish_client_marks_second_call_as_update():
    client = InMemoryCmsPublishClient()
    content = CmsPageContent(page_slug="/bk/betboom/promokod/", title="x", meta_description="x", h1="x", html_body="<p>x</p>")
    client.publish(content)
    result = client.publish(content)
    assert result.is_update is True


def test_cms_publish_client_get_page_dates_none_when_unknown_page():
    client = InMemoryCmsPublishClient()
    assert client.get_page_dates("/never/published/") is None


# ---------------------------------------------------------------------------
# significant_update.py — правило 4.4
# ---------------------------------------------------------------------------


def test_is_revision_due_true_after_90_days():
    assert is_revision_due(date(2026, 1, 1), date(2026, 4, 2)) is True  # 91 дней
    assert is_revision_due(date(2026, 1, 1), date(2026, 3, 1)) is False


def test_revision_threshold_matches_rule_4_4():
    assert REVISION_THRESHOLD_DAYS == 90


def _make_block_c(*, title: str, passages_text: dict[str, str]) -> "C.BlockCArtifact":
    passages = [
        C.Passage(
            h2_ref=heading, text=text,
            audit=C.PassageAuditCriteria(
                atomic_answer=C.AtomicAnswerCheck(text="x", word_count=10, has_number_or_fact=True, has_brand=True),
                hook=C.HookCheck(is_required=False, present=False), bm25tp_anchor=C.Bm25TpAnchorCheck(gsc_axis_ref="x"),
                snippet_sentence_score=C.SnippetSentenceScoreCheck(query_coverage=1.0, phrase_bonus=1.0),
                antipattern=C.AntipatternCheck(),
            ),
        )
        for heading, text in passages_text.items()
    ]
    return C.BlockCArtifact(
        meta=C.ArtifactMeta(page_slug="/bk/betboom/promokod/", block=C.PipelineBlock.C),
        title=title, meta_description="Актуальный промокод бетбум за регистрацию, проверено редакцией.",
        h1="Промокод бетбум", lead=C.LeadPassage(text="Промокод бетбум даёт фрибет за регистрацию.", contains_main_gsc_axis_anchor=True),
        passages=passages,
        faq=C.FaqBlock(questions=[
            C.FaqQuestion(question="Как получить промокод бетбум?", answer="Нужно зарегистрироваться."),
            C.FaqQuestion(question="Работает ли промокод сейчас?", answer="Да, действует."),
            C.FaqQuestion(question="Нужен ли депозит?", answer="Нет."),
        ]),
        technical_markers=C.TechnicalMarkersCheck(is_clean=True), page_level_antipattern=C.AntipatternCheck(),
    )


# ---------------------------------------------------------------------------
# docx_export.py — "готовый текст в ворд формате"
# ---------------------------------------------------------------------------


def test_build_block_c_docx_contains_title_h1_and_passage_headings():
    block_c = _make_block_c(title="Промокод бетбум 2026", passages_text={
        "Что такое промокод бетбум": "Промокод бетбум активирует фрибет 10000 рублей.",
    })
    doc = build_block_c_docx(block_c)
    all_text = "\n".join(p.text for p in doc.paragraphs)
    # title (SEO-тег) в документ не идёт — плоский формат для чтения/вычитки
    # печатает только h1 (2026-09-22, см. докстринг docx_export.py)
    assert "Промокод бетбум" in all_text  # h1
    assert "Что такое промокод бетбум" in all_text
    assert "Промокод бетбум активирует фрибет 10000 рублей." in all_text
    assert "Как получить промокод бетбум?" in all_text  # FAQ-вопрос
    assert len(doc.tables) == 0  # без C.tables и без служебной мета-таблицы


def test_build_block_c_docx_renders_table_content_when_rows_present():
    """
    Правка от 2026-08-06: TableBlock.rows с реальными ячейками должен рендериться
    как настоящая docx-таблица (не заглушка '[Таблица: comparison, 3×2]').
    """
    block_c = _make_block_c(title="Промокод бетбум 2026", passages_text={
        "Сравнение БК": "Промокод бетбум выгоднее по сумме фрибета.",
    })
    block_c = block_c.model_copy(update={
        "tables": [
            C.TableBlock(
                table_type=C.TableType.COMPARISON,
                heading="Сравнение фрибетов",
                row_count=2, col_count=2,
                rows=[
                    C.TableRow(cells=[C.TableCell(text="БК", is_header=True), C.TableCell(text="Фрибет", is_header=True)]),
                    C.TableRow(cells=[C.TableCell(text="БетБум"), C.TableCell(text="10000 ₽")]),
                ],
            )
        ]
    })
    doc = build_block_c_docx(block_c)
    # без служебной мета-таблицы — только реальная таблица с содержимым
    assert len(doc.tables) == 1
    content_table = doc.tables[0]
    assert content_table.cell(0, 0).text == "БК"
    assert content_table.cell(1, 1).text == "10000 ₽"


def test_build_block_c_docx_falls_back_to_placeholder_when_table_has_no_rows():
    block_c = _make_block_c(title="Промокод бетбум 2026", passages_text={"H2-1": "Текст пассажа."})
    block_c = block_c.model_copy(update={
        "tables": [C.TableBlock(table_type=C.TableType.DECISION, row_count=3, col_count=3, rows=[])]
    })
    doc = build_block_c_docx(block_c)
    all_text = "\n".join(p.text for p in doc.paragraphs)
    assert "[Таблица: decision, 3×3]" in all_text
    assert len(doc.tables) == 0  # содержимого нет — заглушка-абзац, не docx-таблица


def test_save_block_c_docx_writes_real_docx_file(tmp_path):
    block_c = _make_block_c(title="Промокод бетбум 2026", passages_text={"H2-1": "Текст пассажа."})
    path = save_block_c_docx(block_c, tmp_path / "sub" / "BlockC.docx")
    assert path.exists()
    assert path.stat().st_size > 0

    from docx import Document
    reloaded = Document(str(path))
    assert any("Промокод бетбум" in p.text for p in reloaded.paragraphs)  # h1


def test_docx_export_converts_leftover_markdown_and_pipe_tables():
    """Модель иногда возвращает в text остаточный markdown — он не должен печататься сырьём."""
    block_c = _make_block_c(title="T", passages_text={
        "H2 один": "Абзац с **жирным** и *курсивом*.\n\n## Подзаголовок\n\n- пункт раз\n- пункт два\n\n"
        "> цитата\n\n| БК | Фрибет |\n|---|---|\n| БетБум | 10000 |\n| Fonbet | 500 |",
    })
    doc = build_block_c_docx(block_c)
    joined = "\n".join(p.text for p in doc.paragraphs)
    for raw in ("**", "##", "| БК |", "|---|"):
        assert raw not in joined, f"сырой markdown утёк в docx: {raw!r}"
    assert "жирным" in joined and "Подзаголовок" in joined
    # без служебной мета-таблицы — только pipe-таблица, отрендеренная как настоящая docx-таблица
    assert len(doc.tables) == 1
    assert [c.text for c in doc.tables[0].rows[0].cells] == ["БК", "Фрибет"]


def test_docx_export_puts_structural_sections_before_baseline():
    block_c = _make_block_c(title="T", passages_text={"Обзор": "Текст обзора."})
    block_c = block_c.model_copy(update={"baseline_sections": [
        C.BaselineSectionContent(section_type="Источники", text="Список источников.", word_count=2),
        C.BaselineSectionContent(section_type="Сравнение БК и условий", text="Сравнительный текст.", word_count=2),
    ]})
    doc = build_block_c_docx(block_c)
    order = [p.text for p in doc.paragraphs]
    assert order.index("Сравнение БК и условий") < order.index("Источники")


def test_classify_update_significance_flags_title_change():
    old = _make_block_c(title="Промокод бетбум 2026", passages_text={"H2-1": "Текст без изменений совсем."})
    new = _make_block_c(title="Промокод бетбум в апреле 2026 — до 15000 рублей", passages_text={"H2-1": "Текст без изменений совсем."})
    result = classify_update_significance(old, new)
    assert result.is_significant is True
    assert any("Title" in r for r in result.reasons)


def test_classify_update_significance_flags_new_h2_block():
    old = _make_block_c(title="Промокод бетбум", passages_text={"H2-1": "Базовый текст."})
    new = _make_block_c(title="Промокод бетбум", passages_text={"H2-1": "Базовый текст.", "H2-новый апрель 2026": "Новый раздел с апдейтом."})
    result = classify_update_significance(old, new)
    assert result.is_significant is True
    assert any("H2-блоки" in r for r in result.reasons)


def test_classify_update_significance_not_significant_for_cosmetic_rewrite():
    """4.4: 'Косметическое переписывание абзаца без изменения фактов' — НЕ significant."""
    old = _make_block_c(title="Промокод бетбум", passages_text={"H2-1": "Промокод бетбум даёт фрибет 10000 рублей за регистрацию новым игрокам сегодня прямо сейчас."})
    new = _make_block_c(title="Промокод бетбум", passages_text={"H2-1": "Промокод бетбум даёт фрибет 10000 рублей за регистрацию новым игрокам сегодня прямо сейчас."})
    result = classify_update_significance(old, new)
    assert result.is_significant is False
    assert result.text_change_pct == 0.0
    assert result.numeric_change_pct == 0.0


# ---------------------------------------------------------------------------
# publication_journal.py
# ---------------------------------------------------------------------------


def test_publication_journal_history_and_last_significant_update():
    journal = InMemoryPublicationJournal()
    journal.record(PublicationRecord(
        page_slug="/x/", revision=1, is_significant_update=True,
        published_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
    ))
    journal.record(PublicationRecord(
        page_slug="/x/", revision=2, is_significant_update=False,
        published_at=datetime(2026, 2, 1, tzinfo=timezone.utc),
    ))
    assert len(journal.history("/x/")) == 2
    assert journal.last_significant_update("/x/") == date(2026, 1, 1)


def test_publication_journal_last_significant_update_none_when_never_significant():
    journal = InMemoryPublicationJournal()
    journal.record(PublicationRecord(page_slug="/x/", revision=1, is_significant_update=False))
    assert journal.last_significant_update("/x/") is None


# ---------------------------------------------------------------------------
# human_review/queue.py
# ---------------------------------------------------------------------------


def test_human_review_queue_enqueue_and_resolve():
    queue = InMemoryHumanReviewQueue()
    from human_review.queue import ReviewItem

    item = queue.enqueue(ReviewItem(page_slug="/x/", revision=1, fact="Коэффициент 1.50", action_required="Верифицировать"))
    assert len(queue.pending()) == 1

    resolved = queue.resolve(item.id, reviewer="Иванов И.И.", approved=True)
    assert resolved.status == ReviewStatus.VERIFIED
    assert resolved.reviewer == "Иванов И.И."
    assert len(queue.pending()) == 0


def test_human_review_queue_resolve_unknown_id_raises():
    queue = InMemoryHumanReviewQueue()
    with pytest.raises(KeyError):
        queue.resolve(999, reviewer="x", approved=True)


# ---------------------------------------------------------------------------
# publish_pipeline.py — три исхода
# ---------------------------------------------------------------------------


def _make_block_e(publication_status: "E.PublicationStatus" = E.PublicationStatus.DRAFT) -> "E.BlockEArtifact":
    return E.BlockEArtifact(
        meta=E.ArtifactMeta(page_slug="/bk/betboom/promokod/", block=E.PipelineBlock.E),
        four_in_one_yandex_check=E.FourInOneYandexCheck(
            citation_groups=E.CitationGroupsAudit(rows=[]),
            bert_fields=E.BertFieldsCheck(fields=[
                E.BertFieldCheck(field=f, text_excerpt="x", query_words_expected=["x"], query_words_found=["x"])
                for f in E.BertField
            ]),
            sentence_based=E.SentenceBasedCheck(has_single_sentence_with_all_query_words=True),
            title_formula=E.TitleFormulaCheck(title="x" * 65, length_chars=65, brand_in_first_third=True, capital_letters_ratio=0.05),
        ),
        consensus_check=E.ConsensusCheck(rows=[
            E.ConsensusCheckRow(
                fact="Коэффициент отыгрыша 1.50", occurrences_in_top10=0, verdict=E.ConsensusVerdict.OUTSIDE_CONSENSUS,
                risk_level=E.ConsensusRiskLevel.HIGH, action="Верифицировать перед публикацией", verified=False,
            )
        ]),
        freshness=E.FreshnessDates(
            byline_date=E.DateRef(value=date(2026, 8, 5)), semantic_date=E.DateRef(),
            last_significant_update=E.DateRef(value=date(2026, 8, 5)), content_date=E.DateRef(value=date(2026, 8, 5)),
        ),
        vertex_audit=E.VertexAudit(total_core_impr=0, rows=[]),
        canonical_predicate_report=E.CanonicalPredicateReport(rows=[]),
        score_audit=E.ScoreBasedAudit(layers=[]),
        structural_baseline_checklist=E.StructuralBaselineChecklist(),
        publication_status=publication_status,
    )


def test_run_publication_renders_lists_and_tables_in_html_body():
    """
    Правка от 2026-08-06: _assemble_html_body раньше заворачивала весь текст
    пассажа в один <p> и вообще не читала block_c.tables — markdown-списки и
    сгенерированные LLM таблицы (2.4) не попадали в реальный публикуемый HTML.
    """
    block_c = _make_block_c(title="Промокод бетбум 2026", passages_text={
        "Сравнение БК": "Промокод бетбум выгоднее по сумме.\n- Пункт первый\n- Пункт второй",
    })
    block_c = block_c.model_copy(update={
        "tables": [
            C.TableBlock(
                table_type=C.TableType.COMPARISON,
                heading="Сравнение БК",
                row_count=2, col_count=2,
                rows=[
                    C.TableRow(cells=[C.TableCell(text="БК", is_header=True), C.TableCell(text="Фрибет", is_header=True)]),
                    C.TableRow(cells=[C.TableCell(text="БетБум"), C.TableCell(text="10000 ₽")]),
                ],
            )
        ]
    })
    block_e = _make_block_e()
    gate_result = GateResult(gate_name="E->publish", status=GateStatus.PASSED, reason="ok")
    cms_client = InMemoryCmsPublishClient()

    run_publication(
        page_slug="/bk/betboom/promokod/", revision=1, block_c=block_c, block_e=block_e, gate_result=gate_result,
        cms_client=cms_client, publication_journal=InMemoryPublicationJournal(),
        human_review_queue=InMemoryHumanReviewQueue(),
    )
    html_body = cms_client.pages["/bk/betboom/promokod/"].html_body
    assert "<ul>" in html_body
    assert "<li>Пункт первый</li>" in html_body
    assert "<table" in html_body
    assert "<th>БК</th>" in html_body
    assert "<td>10000 ₽</td>" in html_body


def test_run_publication_publishes_on_passed_gate():
    block_c = _make_block_c(title="Промокод бетбум 2026", passages_text={"H2-1": "Текст пассажа."})
    block_e = _make_block_e()
    gate_result = GateResult(gate_name="E->publish", status=GateStatus.PASSED, reason="ok")

    cms_client = InMemoryCmsPublishClient()
    publication_journal = InMemoryPublicationJournal()
    review_queue = InMemoryHumanReviewQueue()

    updated_e, outcome = run_publication(
        page_slug="/bk/betboom/promokod/", revision=1, block_c=block_c, block_e=block_e, gate_result=gate_result,
        cms_client=cms_client, publication_journal=publication_journal, human_review_queue=review_queue,
    )
    assert outcome == PublicationOutcome.PUBLISHED
    assert updated_e.publication_status == E.PublicationStatus.PUBLISHED
    assert cms_client.publish_calls == ["/bk/betboom/promokod/"]
    assert len(publication_journal.history("/bk/betboom/promokod/")) == 1
    assert publication_journal.history("/bk/betboom/promokod/")[0].is_significant_update is True  # первая публикация
    assert review_queue.pending() == []


def test_run_publication_builds_schema_org_json_ld_on_publish():
    """
    1.7 (SPEC-перестройка legalbet-text, Layer 8): schema_org_export.build_json_ld
    существовал только как отдельно тестируемый модуль, ни разу не вызывался из
    реального пути публикации — CmsPageContent долетал без @graph вообще.
    """
    block_c = _make_block_c(title="Промокод бетбум 2026", passages_text={"H2-1": "Текст пассажа."})
    block_e = _make_block_e()
    gate_result = GateResult(gate_name="E->publish", status=GateStatus.PASSED, reason="ok")
    cms_client = InMemoryCmsPublishClient()

    run_publication(
        page_slug="/bk/betboom/promokod/", revision=1, block_c=block_c, block_e=block_e, gate_result=gate_result,
        cms_client=cms_client, publication_journal=InMemoryPublicationJournal(),
        human_review_queue=InMemoryHumanReviewQueue(),
        page_type=PageType.HUB, site_domain="legalbet.ru",
    )

    json_ld = cms_client.pages["/bk/betboom/promokod/"].schema_org_json_ld
    assert json_ld is not None
    assert json_ld["@context"] == "https://schema.org"
    types = {node["@type"] for node in json_ld["@graph"]}
    assert "Article" in types
    assert "FAQPage" in types


def test_run_publication_queues_review_on_human_review_gate():
    block_c = _make_block_c(title="Промокод бетбум 2026", passages_text={"H2-1": "Текст пассажа."})
    block_e = _make_block_e()
    gate_result = GateResult(
        gate_name="E->publish", status=GateStatus.BLOCKED_HUMAN_REVIEW,
        reason="9.6b: факт высокого риска",
    )

    cms_client = InMemoryCmsPublishClient()
    publication_journal = InMemoryPublicationJournal()
    review_queue = InMemoryHumanReviewQueue()

    updated_e, outcome = run_publication(
        page_slug="/bk/betboom/promokod/", revision=1, block_c=block_c, block_e=block_e, gate_result=gate_result,
        cms_client=cms_client, publication_journal=publication_journal, human_review_queue=review_queue,
    )
    assert outcome == PublicationOutcome.QUEUED_FOR_REVIEW
    assert cms_client.publish_calls == []
    assert len(publication_journal.history("/bk/betboom/promokod/")) == 0
    pending = review_queue.pending()
    assert len(pending) == 1
    assert pending[0].fact == "Коэффициент отыгрыша 1.50"


def test_run_publication_does_nothing_on_failed_gate():
    block_c = _make_block_c(title="Промокод бетбум 2026", passages_text={"H2-1": "Текст пассажа."})
    block_e = _make_block_e()
    gate_result = GateResult(gate_name="E->publish", status=GateStatus.FAILED, retry_step=8, reason="4.1f: не закрыты цитатные группы")

    cms_client = InMemoryCmsPublishClient()
    publication_journal = InMemoryPublicationJournal()
    review_queue = InMemoryHumanReviewQueue()

    updated_e, outcome = run_publication(
        page_slug="/bk/betboom/promokod/", revision=1, block_c=block_c, block_e=block_e, gate_result=gate_result,
        cms_client=cms_client, publication_journal=publication_journal, human_review_queue=review_queue,
    )
    assert outcome == PublicationOutcome.NOT_READY
    assert cms_client.publish_calls == []
    assert len(publication_journal.history("/bk/betboom/promokod/")) == 0
    assert review_queue.pending() == []


def test_run_publication_second_revision_uses_significance_classifier():
    old_c = _make_block_c(title="Промокод бетбум", passages_text={"H2-1": "Базовый текст без изменений."})
    new_c = _make_block_c(title="Промокод бетбум в апреле 2026 — до 15000 рублей", passages_text={"H2-1": "Базовый текст без изменений."})
    block_e = _make_block_e()
    gate_result = GateResult(gate_name="E->publish", status=GateStatus.PASSED, reason="ok")

    cms_client = InMemoryCmsPublishClient()
    publication_journal = InMemoryPublicationJournal()
    review_queue = InMemoryHumanReviewQueue()

    run_publication(
        page_slug="/x/", revision=2, block_c=new_c, block_e=block_e, gate_result=gate_result,
        cms_client=cms_client, publication_journal=publication_journal, human_review_queue=review_queue,
        previous_block_c=old_c,
    )
    record = publication_journal.history("/x/")[0]
    assert record.is_significant_update is True
    assert "Title" in record.change_summary


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
