"""
Тесты доработки "нормы по типу страницы" (niche/pillar/hub): pivot-пороги fan-out
осей (Шаг 2, 1.2), норма объёма выгрузки GSC (9.6e/v8.2 п.2.3), норма числа H2
(v8.2 п.3.1), норма объёма текста (v8.2 п.6.4), TOC для Pillar 10+ H2 (9.14 tocScore).

Запуск: cd "AI agent content" && python3 -m pytest tests/ -v
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from agents.block_a import pivot_decision as PD  # noqa: E402
from agents.block_c import pipeline as block_c_pipeline  # noqa: E402
from integrations.docx_export import build_block_c_docx  # noqa: E402
from integrations.publish_pipeline import _assemble_html_body  # noqa: E402

from schemas import block_a as A  # noqa: E402
from schemas import block_b as B  # noqa: E402
from schemas import block_c as C  # noqa: E402
from orchestrator.gates import gate_a_to_b, gate_b_to_c  # noqa: E402


# ---------------------------------------------------------------------------
# pivot_decision.py — Шаг 2 (1.2)
# ---------------------------------------------------------------------------


def test_count_fanout_axes_counts_only_h2_worthy_classes():
    axes = [
        {"axis_name": "a", "class_1_4h": "MANDATORY_H2"},
        {"axis_name": "b", "class_1_4h": "GLOBAL_TOPIC"},  # не считается
        {"axis_name": "c", "class_1_4h": "NICHE_DIFFERENTIATOR"},
        {"axis_name": "d", "class_1_4h": "KEEP_CONVERSION"},
    ]
    assert PD.count_fanout_axes(axes) == 3


def test_decide_pivot_below_6_does_not_need_own_page():
    needs_own_page, warnings = PD.decide_pivot(4)
    assert needs_own_page is False
    assert any("< 6" in w for w in warnings)


def test_decide_pivot_between_6_and_12_needs_own_page_no_warning():
    needs_own_page, warnings = PD.decide_pivot(8)
    assert needs_own_page is True
    assert warnings == []


def test_decide_pivot_above_12_warns_to_split():
    needs_own_page, warnings = PD.decide_pivot(15)
    assert needs_own_page is True
    assert any("> 12" in w for w in warnings)


# ---------------------------------------------------------------------------
# gate_a_to_b — норма объёма выгрузки GSC по page_type (v8.2 п.2.3)
# ---------------------------------------------------------------------------


def _make_niche_config(page_type: "A.PageType") -> "A.NicheConfig":
    return A.NicheConfig(
        entity_frame=A.EntityFrameConfig(main_entity="x", entity_type="продукт", trigger="t", context="c"),
        niche=A.NicheMeta(vertical="беттинг", is_ymyl=True, page_type=page_type),
        target=A.TargetConfig(target_query="x", url_slug="/x/"),
        inputs_available=A.InputsAvailable(gsc_export=True, serp_highlights=False, competitors_list=False, wordstat_export=False),
    )


def _make_block_a_with_query_count(query_count: int, page_type: "A.PageType") -> "A.BlockAArtifact":
    return A.BlockAArtifact(
        meta=A.ArtifactMeta(page_slug="/x/", block=A.PipelineBlock.A, page_type=page_type),
        niche_config=_make_niche_config(page_type),
        pivot_decision=A.PivotDecision(
            needs_own_page=True,
            fanout_axes=[A.FanOutAxisEntry(axis_type=A.FanOutAxisType.DEFINITIONAL, reformulation="x")],
        ),
        a1_gsc_axes=A.FlexibleSection(available=True, data={
            "core_vertex_query": "x", "total_impr": 1000, "query_count": query_count,
            "axes": [{"axis_name": "x", "impr_pct": 5.0, "morph_groups": ["x"]}],
        }),
    )


def test_gate_a_to_b_warns_when_gsc_volume_below_norm_for_niche():
    block_a = _make_block_a_with_query_count(50, A.PageType.NICHE)  # норма niche >= 150
    result = gate_a_to_b(block_a)
    assert any("Объём выгрузки GSC" in w for w in result.warnings)


def test_gate_a_to_b_no_warning_when_gsc_volume_meets_norm_for_niche():
    block_a = _make_block_a_with_query_count(200, A.PageType.NICHE)
    result = gate_a_to_b(block_a)
    assert not any("Объём выгрузки GSC" in w for w in result.warnings)


def test_gate_a_to_b_warns_when_gsc_volume_below_norm_for_pillar():
    block_a = _make_block_a_with_query_count(300, A.PageType.PILLAR)  # норма pillar >= 500
    result = gate_a_to_b(block_a)
    assert any("Объём выгрузки GSC" in w for w in result.warnings)


# ---------------------------------------------------------------------------
# gate_b_to_c — норма числа H2 по page_type (v8.2 п.3.1)
# ---------------------------------------------------------------------------


def _content_row(n: int, heading: str) -> "B.SkeletonRow":
    return B.SkeletonRow(number=n, heading=heading, role=B.SkeletonSectionRole.CONTENT)


def _valid_v4() -> "B.V4StructuralBalance":
    return B.V4StructuralBalance(
        definitional_count=1, catalog_with_f7_table_count=1, procedural_count=1,
        conditional_count=0, keep_conversion_count=1, niche_differentiator_count=0,
    )


def test_gate_b_to_c_warns_when_h2_count_below_niche_norm():
    skeleton = [_content_row(i, f"H2-{i}") for i in range(1, 4)]  # 3 H2, норма niche 5-8
    block_b = B.BlockBArtifact(
        meta=B.ArtifactMeta(page_slug="/x/", block=B.PipelineBlock.B, page_type=A.PageType.NICHE),
        skeleton=skeleton, validation=B.SkeletonMatrixValidation(v4_structural_balance=_valid_v4()),
    )
    result = gate_b_to_c(block_b)
    assert any("Число content-H2" in w for w in result.warnings)


def test_gate_b_to_c_no_warning_when_h2_count_in_niche_norm():
    skeleton = [_content_row(i, f"H2-{i}") for i in range(1, 7)]  # 6 H2, в норме niche 5-8
    block_b = B.BlockBArtifact(
        meta=B.ArtifactMeta(page_slug="/x/", block=B.PipelineBlock.B, page_type=A.PageType.NICHE),
        skeleton=skeleton, validation=B.SkeletonMatrixValidation(v4_structural_balance=_valid_v4()),
    )
    result = gate_b_to_c(block_b)
    assert not any("Число content-H2" in w for w in result.warnings)


# ---------------------------------------------------------------------------
# TOC (9.14 tocScore) — Pillar 10+ H2
# ---------------------------------------------------------------------------


def _make_block_b_with_n_content_rows(n: int, page_type: "A.PageType") -> "B.BlockBArtifact":
    skeleton = [_content_row(i, f"Раздел {i}") for i in range(1, n + 1)]
    return B.BlockBArtifact(
        meta=B.ArtifactMeta(page_slug="/x/", block=B.PipelineBlock.B, page_type=page_type),
        skeleton=skeleton, validation=B.SkeletonMatrixValidation(v4_structural_balance=_valid_v4()),
    )


def _passage_draft_stub():
    from agents.block_c.passage_writer_agent import StubPassageWriterClient, PassageDraft
    return StubPassageWriterClient(default_draft=PassageDraft(
        text="Промокод бетбум активирует фрибет 10000 рублей при регистрации сегодня.", includes_hook=True,
    ))


def _lead_stub():
    from agents.block_c.lead_writer_agent import StubLeadWriterClient, LeadDraft
    return StubLeadWriterClient(draft=LeadDraft(
        text="x" * 20, numbers_count=1, brands_count=1,
        title_draft="Промокод бетбум 2026: фрибет 10000 рублей за регистрацию сейчас",
        h1_draft="Промокод бетбум", meta_description_draft="x" * 145,
    ))


def _auditor_stub():
    from agents.block_c.passage_auditor_agent import StubPassageAuditorClient, SemanticAuditResult
    return StubPassageAuditorClient(default_result=SemanticAuditResult(hook_present=True, hook_quality_ok=True, naturalness_ok=True))


def _make_block_a_for_toc(page_type: "A.PageType") -> "A.BlockAArtifact":
    return A.BlockAArtifact(
        meta=A.ArtifactMeta(page_slug="/x/", block=A.PipelineBlock.A, page_type=page_type),
        niche_config=_make_niche_config(page_type),
        pivot_decision=A.PivotDecision(
            needs_own_page=True,
            fanout_axes=[A.FanOutAxisEntry(axis_type=A.FanOutAxisType.DEFINITIONAL, reformulation="x")],
        ),
    )


def test_toc_built_for_pillar_with_10_plus_h2():
    block_a = _make_block_a_for_toc(A.PageType.PILLAR)
    block_b = _make_block_b_with_n_content_rows(11, A.PageType.PILLAR)
    artifact, _ = block_c_pipeline.build_block_c_artifact(
        page_slug="/x/", block_a=block_a, block_b=block_b,
        lead_writer=_lead_stub(), passage_writer=_passage_draft_stub(), passage_auditor=_auditor_stub(),
    )
    assert len(artifact.toc) == 11
    assert artifact.toc[0].heading == "Раздел 1"
    assert artifact.toc[0].anchor_id  # непустой slug


def test_toc_empty_for_niche_regardless_of_h2_count():
    block_a = _make_block_a_for_toc(A.PageType.NICHE)
    block_b = _make_block_b_with_n_content_rows(11, A.PageType.NICHE)
    artifact, _ = block_c_pipeline.build_block_c_artifact(
        page_slug="/x/", block_a=block_a, block_b=block_b,
        lead_writer=_lead_stub(), passage_writer=_passage_draft_stub(), passage_auditor=_auditor_stub(),
    )
    assert artifact.toc == []


def test_toc_empty_for_pillar_under_10_h2():
    block_a = _make_block_a_for_toc(A.PageType.PILLAR)
    block_b = _make_block_b_with_n_content_rows(5, A.PageType.PILLAR)
    artifact, _ = block_c_pipeline.build_block_c_artifact(
        page_slug="/x/", block_a=block_a, block_b=block_b,
        lead_writer=_lead_stub(), passage_writer=_passage_draft_stub(), passage_auditor=_auditor_stub(),
    )
    assert artifact.toc == []


def test_docx_export_skips_toc_section_in_flat_format():
    toc_artifact = C.BlockCArtifact(
        meta=C.ArtifactMeta(page_slug="/x/", block=C.PipelineBlock.C),
        title="x" * 60, meta_description="x" * 145, h1="H1",
        lead=C.LeadPassage(text="lead", contains_main_gsc_axis_anchor=False),
        passages=[C.Passage(
            h2_ref="Раздел 1", text="текст",
            audit=C.PassageAuditCriteria(
                atomic_answer=C.AtomicAnswerCheck(text="x", word_count=10, has_number_or_fact=True, has_brand=True),
                hook=C.HookCheck(is_required=False, present=False), bm25tp_anchor=C.Bm25TpAnchorCheck(gsc_axis_ref="x"),
                snippet_sentence_score=C.SnippetSentenceScoreCheck(query_coverage=1.0, phrase_bonus=1.0),
                antipattern=C.AntipatternCheck(),
            ),
        )],
        faq=C.FaqBlock(questions=[
            C.FaqQuestion(question="Q1?", answer="A1"), C.FaqQuestion(question="Q2?", answer="A2"),
            C.FaqQuestion(question="Q3?", answer="A3"),
        ]),
        technical_markers=C.TechnicalMarkersCheck(is_clean=True), page_level_antipattern=C.AntipatternCheck(),
        toc=[C.TocEntry(heading="Раздел 1", anchor_id="razdel-1")],
    )
    doc = build_block_c_docx(toc_artifact)
    all_text = "\n".join(p.text for p in doc.paragraphs)
    # Плоский формат (2026-09-22) не печатает отдельное "Оглавление" — toc
    # остаётся служебным полем артефакта; сам раздел всё равно виден как H2.
    assert "Оглавление" not in all_text
    assert "Раздел 1" in all_text


def test_html_assembly_renders_nav_with_anchor_links_when_toc_present():
    artifact = C.BlockCArtifact(
        meta=C.ArtifactMeta(page_slug="/x/", block=C.PipelineBlock.C),
        title="x" * 60, meta_description="x" * 145, h1="H1",
        lead=C.LeadPassage(text="lead", contains_main_gsc_axis_anchor=False),
        passages=[C.Passage(
            h2_ref="Раздел 1", text="текст",
            audit=C.PassageAuditCriteria(
                atomic_answer=C.AtomicAnswerCheck(text="x", word_count=10, has_number_or_fact=True, has_brand=True),
                hook=C.HookCheck(is_required=False, present=False), bm25tp_anchor=C.Bm25TpAnchorCheck(gsc_axis_ref="x"),
                snippet_sentence_score=C.SnippetSentenceScoreCheck(query_coverage=1.0, phrase_bonus=1.0),
                antipattern=C.AntipatternCheck(),
            ),
        )],
        faq=C.FaqBlock(questions=[
            C.FaqQuestion(question="Q1?", answer="A1"), C.FaqQuestion(question="Q2?", answer="A2"),
            C.FaqQuestion(question="Q3?", answer="A3"),
        ]),
        technical_markers=C.TechnicalMarkersCheck(is_clean=True), page_level_antipattern=C.AntipatternCheck(),
        toc=[C.TocEntry(heading="Раздел 1", anchor_id="razdel-1")],
    )
    html = _assemble_html_body(artifact)
    assert '<nav>' in html
    assert '<a href="#razdel-1">Раздел 1</a>' in html
    assert '<h2 id="razdel-1">Раздел 1</h2>' in html


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
