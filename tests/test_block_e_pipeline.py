"""
Тесты Этапа 7 ТЗ: код-валидаторы Блока E (citation_groups, bert_fields,
title_goldmine, freshness_dates, vertex_audit, canonical_predicate_report,
gap_checklist, attribute_coverage E.8/3.12) + полный проход
block_a+block_b+block_c+block_d -> block_e.json -> gate E->publish, включая
happy-path (PASSED) и Human Gate (BLOCKED_HUMAN_REVIEW, факт высокого риска 9.6b).

Запуск: cd "AI agent content" && python3 -m pytest tests/ -v
"""

from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from agents.block_a import classifier_agent as CA  # noqa: E402
from agents.block_a import pipeline as block_a_pipeline  # noqa: E402
from agents.block_b import skeleton_builder_agent as SBA  # noqa: E402
from agents.block_b import outline_builder_agent as OBA  # noqa: E402
from agents.block_b import pipeline as block_b_pipeline  # noqa: E402
from agents.block_c.lead_writer_agent import StubLeadWriterClient, LeadDraft  # noqa: E402
from agents.block_c.passage_writer_agent import StubPassageWriterClient, PassageDraft  # noqa: E402
from agents.block_c.passage_auditor_agent import StubPassageAuditorClient, SemanticAuditResult  # noqa: E402
from agents.block_c import counters as block_c_counters_mod  # noqa: E402
from agents.block_c import pipeline as block_c_pipeline  # noqa: E402
from agents.block_d.triplet_generator_agent import StubTripletGeneratorClient, TripletDraft, TripletDraftBatch  # noqa: E402
from agents.block_d import pipeline as block_d_pipeline  # noqa: E402
from agents.block_e import bert_fields as BF  # noqa: E402
from agents.block_e import citation_groups as CG  # noqa: E402
from agents.block_e import freshness_dates as FD  # noqa: E402
from agents.block_e import gap_checklist as GC  # noqa: E402
from agents.block_e import title_goldmine as TG  # noqa: E402
from agents.block_e import vertex_audit as VA  # noqa: E402
from agents.block_e import attribute_coverage as AC  # noqa: E402
from agents.block_e import canonical_predicate_report as CPR  # noqa: E402
from agents.block_e import aggregator as block_e_aggregator  # noqa: E402
from agents.block_e import pipeline as block_e_pipeline  # noqa: E402
from agents.block_e.consensus_check_agent import (  # noqa: E402
    StubConsensusCheckClient, ConsensusCheckBatch, ConsensusFactDraft,
)

from schemas import block_a as A  # noqa: E402
from schemas import fact_library as FL  # noqa: E402
from schemas import block_b as B  # noqa: E402
from schemas import block_c as C  # noqa: E402
from schemas import block_d as D  # noqa: E402
from schemas import block_e as E  # noqa: E402
from orchestrator.gates import GateStatus  # noqa: E402
from schemas.common import PassageFormat  # noqa: E402

GSC_EXPORT = _ROOT / "https___legalbet.ru_-Performance-on-Search-2026-07-27.xlsx"
SERP_EXPORT = _ROOT / "bbbold.xlsx"
COMPETITOR_PAGE = (
    _ROOT / "Промокод БетБум Июль 2026 — фрибет до 10000 ₽ при регистрации в БК BetBoom.mhtml"
)
REAL_FILES_AVAILABLE = GSC_EXPORT.exists() and SERP_EXPORT.exists() and COMPETITOR_PAGE.exists()


# ---------------------------------------------------------------------------
# citation_groups.py — 4.1f
# ---------------------------------------------------------------------------


def test_build_citation_groups_audit_counts_literal_occurrences():
    text = "Промокод бетбум действует. Промокод бетбум даёт фрибет. Промокод бетбум — популярный запрос."
    audit = CG.build_citation_groups_audit(text, [{"phrase": "промокод бетбум", "impr_sum": 700}])
    assert audit.rows[0].found_count == 3
    assert audit.rows[0].min_required == 2  # 500-1000 impr -> >=2 (таблица 4.1f)
    assert audit.all_closed is True


def test_build_citation_groups_audit_flags_unsatisfied():
    audit = CG.build_citation_groups_audit("ничего похожего тут нет", [{"phrase": "промокод бетбум", "impr_sum": 5000}])
    assert audit.all_closed is False
    assert audit.unsatisfied[0].phrase == "промокод бетбум"


# ---------------------------------------------------------------------------
# bert_fields.py — 4.1b/4.1c/4.1d
# ---------------------------------------------------------------------------


def test_build_bert_fields_check_all_fields_ok():
    check = BF.build_bert_fields_check(
        title="Промокод бетбум 2026", h1="Промокод бетбум", content_headings=["Что такое промокод бетбум"],
        lead_text="Промокод бетбум даёт фрибет за регистрацию.", first_passage_text="Промокод бетбум активирует бонус.",
        meta_description="Промокод бетбум — фрибет за регистрацию.", query_words=["промокод", "бетбум"],
    )
    assert check.all_4_fields_ok is True


def test_build_bert_fields_check_flags_missing_word_in_meta():
    check = BF.build_bert_fields_check(
        title="Промокод бетбум 2026", h1="Промокод бетбум", content_headings=["Что такое промокод бетбум"],
        lead_text="Промокод бетбум даёт фрибет.", first_passage_text="Промокод бетбум активирует бонус.",
        meta_description="Актуальные предложения для новых игроков.", query_words=["промокод", "бетбум"],
    )
    assert check.all_4_fields_ok is False


def test_build_sentence_based_check_finds_sentence_with_all_query_words():
    check = BF.build_sentence_based_check(
        "Здесь ничего нет. Промокод бетбум активируется автоматически при регистрации.", ["промокод", "бетбум"]
    )
    assert check.has_single_sentence_with_all_query_words is True


# ---------------------------------------------------------------------------
# title_goldmine.py — 4.1e
# ---------------------------------------------------------------------------


def test_build_title_formula_check_brand_in_first_third_and_length():
    check = TG.build_title_formula_check("Промокод бетбум 2026: фрибет 10000 рублей за регистрацию сейчас", "бетбум")
    assert check.brand_in_first_third is True
    assert check.length_ok is True


def test_build_title_formula_check_flags_short_title():
    check = TG.build_title_formula_check("Промокод", "бетбум")
    assert check.length_ok is False


def test_build_title_formula_check_capital_ratio_low_for_normal_title():
    check = TG.build_title_formula_check("Промокод бетбум 2026: фрибет 10000 рублей за регистрацию сейчас", "бетбум")
    assert check.capital_letters_ratio < 0.1


# ---------------------------------------------------------------------------
# freshness_dates.py — F-LEAK-1/2/3
# ---------------------------------------------------------------------------


def test_find_semantic_date_extracts_month_year():
    ref = FD.find_semantic_date("Актуально на май 2026 года по данным официального сайта.")
    assert ref is not None
    assert ref.value.year == 2026 and ref.value.month == 5


def test_find_semantic_date_none_when_absent():
    assert FD.find_semantic_date("Здесь нет никакой даты вообще.") is None


def test_find_content_attributions_extracts_source_references():
    attrs = FD.find_content_attributions("Информация приведена по данным ФНС и согласно правилам акции.")
    assert len(attrs) == 2


# ---------------------------------------------------------------------------
# vertex_audit.py — 5.1g
# ---------------------------------------------------------------------------


def test_vertex_audit_ok_primary_exact_when_in_title_h1_lead():
    audit = VA.build_vertex_audit(
        vertices=[{"vertex": "промокод бетбум", "impr_sum": 5000}], total_core_impr=5000,
        primary_text="Промокод бетбум 2026", alt_text="",
    )
    assert audit.rows[0].status.value == "OK_PRIMARY_EXACT"
    assert audit.blocks_publication is False


def test_vertex_audit_missing_blocks_when_over_5_pct_impr():
    audit = VA.build_vertex_audit(
        vertices=[{"vertex": "пропавшая вершина", "impr_sum": 600}, {"vertex": "остальное", "impr_sum": 9400}],
        total_core_impr=10000, primary_text="остальное", alt_text="остальное",
    )
    assert audit.missing_impr_pct == 6.0
    assert audit.blocks_publication is True


# ---------------------------------------------------------------------------
# canonical_predicate_report.py — 9.9 (E.4)
# ---------------------------------------------------------------------------


def test_canonical_predicate_report_counts_covered_groups():
    report = CPR.build_canonical_predicate_report(
        vertices_by_impr=[{"vertex": "промокод бетбум", "impr_sum": 5000}],
        predicate_map_entries=[{"vertex": "промокод бетбум", "top_predicate_groups": [
            {"group": "INPUT_PROCESS", "weight": 5}, {"group": "GIVE_VALUE", "weight": 3},
        ]}],
        triplets=[
            {"subject": "Промокод бетбум", "heading_path": "H2", "predicate": "активирует"},
            {"subject": "Промокод бетбум", "heading_path": "H2", "predicate": "начисляется"},
        ],
    )
    row = report.rows[0]
    assert row.canonical_groups_covered == 2
    assert row.satisfies_norm is True


def test_canonical_predicate_report_top7_blocking_failure_when_undercovered():
    report = CPR.build_canonical_predicate_report(
        vertices_by_impr=[{"vertex": "промокод бетбум", "impr_sum": 5000}],
        predicate_map_entries=[{"vertex": "промокод бетбум", "top_predicate_groups": [
            {"group": "INPUT_PROCESS", "weight": 5}, {"group": "GIVE_VALUE", "weight": 3},
        ]}],
        triplets=[{"subject": "Промокод бетбум", "heading_path": "H2", "predicate": "активирует"}],
    )
    assert len(report.top7_blocking_failures) == 1


# ---------------------------------------------------------------------------
# gap_checklist.py — E.6 (1.5)
# ---------------------------------------------------------------------------


def test_gap_checklist_blocks_when_status_pending():
    items = GC.build_gap_checklist(
        gap_map={"h2_proposals": [{"heading": "Как получить промокод", "status": "PENDING"}]},
        skeleton_headings=["Как получить промокод"], faq_questions=[],
    )
    assert items[0].passed is False
    assert items[0].item_type == E.ChecklistItemType.BLOCKING


def test_gap_checklist_warns_and_marks_closed_when_accepted_and_in_skeleton():
    items = GC.build_gap_checklist(
        gap_map={"h2_proposals": [{"heading": "Как получить промокод", "status": "ACCEPTED"}]},
        skeleton_headings=["Как получить промокод"], faq_questions=[],
    )
    assert items[0].passed is True
    assert items[0].item_type == E.ChecklistItemType.WARNING


def test_gap_checklist_warns_and_marks_unclosed_when_accepted_but_missing_from_skeleton():
    items = GC.build_gap_checklist(
        gap_map={"h2_proposals": [{"heading": "Не покрытый вопрос", "status": "ACCEPTED"}]},
        skeleton_headings=["Другой H2"], faq_questions=["Другой FAQ"],
    )
    assert items[0].passed is False
    assert items[0].item_type == E.ChecklistItemType.WARNING


def test_gap_checklist_rejected_never_blocks():
    items = GC.build_gap_checklist(
        gap_map={"h2_proposals": [{"heading": "Не покрытый вопрос", "status": "REJECTED"}]},
        skeleton_headings=[], faq_questions=[],
    )
    assert items[0].passed is True
    assert items[0].item_type == E.ChecklistItemType.WARNING


# ---------------------------------------------------------------------------
# attribute_coverage.py — E.8 (3.12)
# ---------------------------------------------------------------------------


def test_attribute_coverage_covered_when_value_found_in_text():
    check = AC.build_attribute_coverage(
        is_ymyl=True,
        attribute_rows=[{"attribute_class": 4, "value": "10000 рублей"}],
        located_texts={"H2: Сумма": "Промокод даёт 10000 рублей за регистрацию."},
    )
    assert check.rows[0].status.value == "COVERED"


def test_attribute_coverage_blocks_ymyl_when_under_9_of_11():
    check = AC.build_attribute_coverage(
        is_ymyl=True, attribute_rows=[{"attribute_class": 1, "value": "x"}], located_texts={"H2": "x"},
    )
    assert check.blocks_publication is True


def test_attribute_coverage_not_blocking_when_a12_unavailable():
    check = AC.build_attribute_coverage(is_ymyl=True, attribute_rows=[], located_texts={})
    assert check.blocks_publication is False


# ---------------------------------------------------------------------------
# Синтетический полный проход build_block_e_artifact -> gate E->publish
# ---------------------------------------------------------------------------


def _make_block_a(*, attribute_rows: list[dict], predicate_groups: list[dict]) -> "A.BlockAArtifact":
    nc = A.NicheConfig(
        entity_frame=A.EntityFrameConfig(
            main_entity="промокод бетбум", entity_type="продукт",
            trigger="поиск промокода перед регистрацией", context="YMYL-ниша беттинга",
        ),
        niche=A.NicheMeta(vertical="беттинг", is_ymyl=True, product_pivot=A.ProductPivot.PROMOKOD),
        target=A.TargetConfig(target_query="промокод бетбум", url_slug="/bk/betboom/promokod/"),
        inputs_available=A.InputsAvailable(
            gsc_export=True, serp_highlights=True, competitors_list=True, wordstat_export=False
        ),
    )
    return A.BlockAArtifact(
        meta=A.ArtifactMeta(page_slug="/bk/betboom/promokod/", block=A.PipelineBlock.A),
        niche_config=nc,
        pivot_decision=A.PivotDecision(
            needs_own_page=True,
            fanout_axes=[A.FanOutAxisEntry(axis_type=A.FanOutAxisType.DEFINITIONAL, reformulation="что такое промокод бетбум")],
        ),
        a3_citation_groups=A.FlexibleSection(available=True, data={
            "top_bigrams": [{"phrase": "промокод бетбум", "impr_sum": 5000}], "top_trigrams": [],
        }),
        a5_pfs=A.FlexibleSection(available=True, data={"rows": [{"parameter": "Сумма фрибета", "value": "10000 рублей"}]}),
        a6_csm=A.FlexibleSection(available=True, data={"competitors": [
            {"competitor_name": "Fonbet", "body_text": "Фонбет даёт фрибет 10000 рублей за регистрацию для новых игроков."}
        ]}),
        a7_vertices=A.FlexibleSection(available=True, data={"vertices": [{"vertex": "промокод бетбум", "impr_sum": 5000}]}),
        a9_predicate_map=A.FlexibleSection(available=True, data={
            "entries": [{"vertex": "промокод бетбум", "top_predicate_groups": predicate_groups}]
        }),
        a11_gap_map=A.FlexibleSection(available=True, data={"h2_proposals": [], "fact_proposal": None}),
        a12_attribute_map=A.FlexibleSection(available=True, data={"rows": attribute_rows}),
    )


def _make_block_b() -> "B.BlockBArtifact":
    skeleton = [
        B.SkeletonRow(
            number=1, heading="Что такое промокод бетбум", role=B.SkeletonSectionRole.CONTENT,
            gsc_axis_ref="промокод бетбум", formula=B.PassageFormula.F2, impr_pct=35.0,
        ),
    ]
    return B.BlockBArtifact(
        meta=B.ArtifactMeta(page_slug="/bk/betboom/promokod/", block=B.PipelineBlock.B),
        skeleton=skeleton,
        validation=B.SkeletonMatrixValidation(v4_structural_balance=B.V4StructuralBalance(
            definitional_count=1, catalog_with_f7_table_count=1, procedural_count=1,
            conditional_count=0, keep_conversion_count=1, niche_differentiator_count=0,
        )),
        baseline_sections=[
            B.BaselineSectionEntry(section_type=B.BaselineSectionType.FAQ, heading="FAQ", is_present=True),
            B.BaselineSectionEntry(section_type=B.BaselineSectionType.METHODOLOGY, heading="Методология", is_present=True),
            B.BaselineSectionEntry(section_type=B.BaselineSectionType.RESPONSIBLE_GAMING, heading="Отв. игра", is_present=True),
            B.BaselineSectionEntry(section_type=B.BaselineSectionType.SOURCES, heading="Источники", is_present=True, required=False),
        ],
    )


def _make_block_c(passage_text: str) -> "C.BlockCArtifact":
    return C.BlockCArtifact(
        meta=C.ArtifactMeta(page_slug="/bk/betboom/promokod/", block=C.PipelineBlock.C),
        title="Промокод бетбум 2026: фрибет 10000 рублей за регистрацию",
        meta_description="Актуальный промокод бетбум на август 2026 года — фрибет 10000 рублей за регистрацию в БК, проверено.",
        h1="Промокод бетбум: как получить фрибет 10000 рублей",
        lead=C.LeadPassage(
            text="Промокод бетбум даёт фрибет 10000 рублей за регистрацию новым игрокам.",
            contains_main_gsc_axis_anchor=True, numbers_count=1, brands_count=1,
        ),
        passages=[
            C.Passage(
                h2_ref="Что такое промокод бетбум", text=passage_text,
                audit=C.PassageAuditCriteria(
                    atomic_answer=C.AtomicAnswerCheck(text="x", word_count=20, has_number_or_fact=True, has_brand=True),
                    hook=C.HookCheck(is_required=False, present=True, hook_text="x"),
                    bm25tp_anchor=C.Bm25TpAnchorCheck(gsc_axis_ref="промокод бетбум", anchor_sentence="x", thematic_words_in_10w=3),
                    snippet_sentence_score=C.SnippetSentenceScoreCheck(query_coverage=1.0, phrase_bonus=1.0),
                    antipattern=C.AntipatternCheck(),
                ),
            ),
        ],
        faq=C.FaqBlock(questions=[
            C.FaqQuestion(question="Как получить промокод бетбум?", answer="Нужно зарегистрироваться на сайте BetBoom."),
            C.FaqQuestion(question="Работает ли промокод сейчас?", answer="Да, промокод действует."),
            C.FaqQuestion(question="Нужен ли депозит?", answer="Нет, депозит не нужен."),
        ]),
        technical_markers=C.TechnicalMarkersCheck(is_clean=True), page_level_antipattern=C.AntipatternCheck(),
    )


def _make_block_d() -> "D.BlockDArtifact":
    return D.BlockDArtifact(
        meta=D.ArtifactMeta(page_slug="/bk/betboom/promokod/", block=D.PipelineBlock.D),
        triplets=[
            D.TripletRow(
                index=1, subject="Промокод бетбум", canonical_entity="промокод бетбум", predicate="активирует",
                object="фрибет 10000 рублей", triplet_type=D.TripletType.MECHANICS, ps=9,
                entity_confidence=8, mention_confidence=8, status=D.TripletStatus.ASSERTION,
                sentiment_polarity=D.SentimentPolarity.POSITIVE, ud_pattern="nsubj+root+obj",
                mention_channels=[D.MentionChannel.TITLE, D.MentionChannel.CONTENT, D.MentionChannel.META_CONTENT_TAG],
                heading_path="Что такое промокод бетбум", best_realization_form="x", provenance_text_span="x",
                verified_source=D.VerifiedSource.OSL,
            ),
            D.TripletRow(
                index=2, subject="Промокод бетбум", canonical_entity="промокод бетбум", predicate="начисляется",
                object="автоматически", triplet_type=D.TripletType.MECHANICS, ps=6,
                entity_confidence=7, mention_confidence=7, status=D.TripletStatus.SUPPORTING,
                sentiment_polarity=D.SentimentPolarity.NEUTRAL, ud_pattern="nsubj+root",
                heading_path="Что такое промокод бетбум", best_realization_form="x", provenance_text_span="x",
                verified_source=D.VerifiedSource.OWN,
            ),
        ],
        page_roles=D.PageRoles(entity_ref="промокод бетбум", is_reference_page=True, is_implicit=False),
    )


_FULL_ATTRIBUTE_ROWS = [{"attribute_class": 1, "value": "активирует фрибет"}, {"attribute_class": 4, "value": "10000 рублей"}] + [
    {"attribute_class": c, "value": f"значение{c} промокод бетбум упомянуто в тексте"} for c in range(5, 12)
]
_FULL_PASSAGE_TEXT = (
    "Промокод бетбум активирует фрибет 10000 рублей при регистрации на сайте. "
    "Это выгоднее предложения Fonbet. значение5 промокод бетбум упомянуто в тексте "
    "значение6 промокод бетбум упомянуто в тексте значение7 промокод бетбум упомянуто в тексте "
    "значение8 промокод бетбум упомянуто в тексте значение9 промокод бетбум упомянуто в тексте "
    "значение10 промокод бетбум упомянуто в тексте значение11 промокод бетбум упомянуто в тексте"
)
_FULL_PREDICATE_GROUPS = [{"group": "INPUT_PROCESS", "weight": 5}, {"group": "GIVE_VALUE", "weight": 3}]


def test_gate_e_to_publish_passes_with_full_coverage():
    block_a = _make_block_a(attribute_rows=_FULL_ATTRIBUTE_ROWS, predicate_groups=_FULL_PREDICATE_GROUPS)
    block_b = _make_block_b()
    block_c = _make_block_c(_FULL_PASSAGE_TEXT)
    block_d = _make_block_d()

    consensus_client = StubConsensusCheckClient(batch=ConsensusCheckBatch(facts=[
        ConsensusFactDraft(
            fact="Сумма фрибета: 10000 рублей", occurrences_in_top10=5, verdict="full_consensus",
            action="Оставить", reasoning="Совпадает с конкурентами",
        )
    ]))

    artifact, gate_result = block_e_pipeline.run_block_e(
        page_slug="/bk/betboom/promokod/", block_a=block_a, block_b=block_b, block_c=block_c, block_d=block_d,
        consensus_client=consensus_client,
    )
    assert gate_result.status == GateStatus.PASSED, gate_result.reason
    assert artifact.publication_status == E.PublicationStatus.READY

    dumped = artifact.model_dump(mode="json")
    reloaded = E.BlockEArtifact.model_validate(dumped)
    assert reloaded.meta.page_slug == "/bk/betboom/promokod/"


def test_gate_e_to_publish_blocks_for_human_review_on_high_risk_fact():
    """9.6b: факт высокого риска вне консенсуса -> BLOCKED_HUMAN_REVIEW, не FAILED/retry."""
    block_a = _make_block_a(attribute_rows=_FULL_ATTRIBUTE_ROWS, predicate_groups=_FULL_PREDICATE_GROUPS)
    block_b = _make_block_b()
    block_c = _make_block_c(_FULL_PASSAGE_TEXT)
    block_d = _make_block_d()

    consensus_client = StubConsensusCheckClient(batch=ConsensusCheckBatch(facts=[
        ConsensusFactDraft(
            fact="Коэффициент отыгрыша 1.50", occurrences_in_top10=0, verdict="outside_consensus",
            risk_level="высокий", action="Верифицировать перед публикацией", reasoning="Расходится с конкурентами, YMYL",
        )
    ]))

    artifact, gate_result = block_e_pipeline.run_block_e(
        page_slug="/bk/betboom/promokod/", block_a=block_a, block_b=block_b, block_c=block_c, block_d=block_d,
        consensus_client=consensus_client,
    )
    assert gate_result.status == GateStatus.BLOCKED_HUMAN_REVIEW
    assert artifact.publication_status == E.PublicationStatus.READY_BLOCKED
    assert artifact.human_gate.status == E.HumanGateStatus.PENDING_VERIFICATION
    assert "Коэффициент отыгрыша 1.50" in artifact.human_gate.blocking_fact_refs


def test_long_dash_threshold_is_configurable_per_niche_config():
    """
    1.6 (SPEC-перестройка legalbet-text 4.8): порог тире — специфика сайта/ниши,
    не глобальная константа. Один и тот же текст должен проходить проверку при
    дефолтном пороге (10) и не проходить при узком, заданном в niche_config.
    """
    text_with_3_dashes = _FULL_PASSAGE_TEXT + " Это — важно — очень — сильно."
    assert block_c_counters_mod.count_long_dashes(text_with_3_dashes) == 3

    block_b = _make_block_b()
    block_d = _make_block_d()
    consensus_client = StubConsensusCheckClient(batch=ConsensusCheckBatch(facts=[
        ConsensusFactDraft(
            fact="Сумма фрибета: 10000 рублей", occurrences_in_top10=5, verdict="full_consensus",
            action="Оставить", reasoning="Совпадает с конкурентами",
        )
    ]))

    block_a_default = _make_block_a(attribute_rows=_FULL_ATTRIBUTE_ROWS, predicate_groups=_FULL_PREDICATE_GROUPS)
    artifact_default, _ = block_e_pipeline.run_block_e(
        page_slug="/bk/betboom/promokod/", block_a=block_a_default, block_b=block_b,
        block_c=_make_block_c(text_with_3_dashes), block_d=block_d, consensus_client=consensus_client,
    )
    item_default = next(i for i in artifact_default.final_checklist if i.item_id == "SPEC-4.8-long-dash-norm")
    assert item_default.passed is True  # 3 <= дефолт 10

    block_a_strict = _make_block_a(attribute_rows=_FULL_ATTRIBUTE_ROWS, predicate_groups=_FULL_PREDICATE_GROUPS)
    block_a_strict.niche_config.niche.long_dash_max = 2
    artifact_strict, _ = block_e_pipeline.run_block_e(
        page_slug="/bk/betboom/promokod/", block_a=block_a_strict, block_b=block_b,
        block_c=_make_block_c(text_with_3_dashes), block_d=block_d, consensus_client=consensus_client,
    )
    item_strict = next(i for i in artifact_strict.final_checklist if i.item_id == "SPEC-4.8-long-dash-norm")
    assert item_strict.passed is False  # 3 > узкий порог проекта 2


def test_opposition_count_checklist_item_reflects_realized_oppositions(monkeypatch):
    """
    Ф16 (2.3 плана внедрения legalbet-skill): гейт E должен видеть, сколько
    кандидатов на опровержение (find_opposition_candidates, тот же источник,
    что _opposition_candidates_from_block_a в block_c/pipeline.py уже
    использует для хинтов писателю ДО генерации) реально попали в готовый
    текст как явный contrast, а не просто были предложены и проигнорированы.
    """
    block_a = _make_block_a(attribute_rows=_FULL_ATTRIBUTE_ROWS, predicate_groups=_FULL_PREDICATE_GROUPS)
    # _make_block_a уже даёт a6_csm с конкурентом: "Фонбет даёт фрибет 10000
    # рублей за регистрацию для новых игроков." — канон ниже (5000) с ним разойдётся.
    block_b = _make_block_b()
    passage_text = (
        _FULL_PASSAGE_TEXT
        + " Другие обзоры пишут про фрибет 10000 рублей, но фактически фрибет составляет 5000 рублей."
    )
    block_c = _make_block_c(passage_text)
    block_d = _make_block_d()

    fact = FL.Fact(
        id="fonbet/BONUS/freebet", vertical="беттинг", entity="Fonbet", category="BONUS",
        predicate="freebet_amount", predicate_label="фрибет", value="5000",
        statement_ru="фрибет: 5000", verification="OSL", consensus_count=3,
        status=FL.FactStatus.ACTIVE, locked=True, first_seen=date(2026, 9, 1), last_seen=date(2026, 9, 1),
    )
    monkeypatch.setattr(
        block_e_aggregator.block_a_pipeline_mod, "_resolve_fact_library_entity",
        lambda vertical, niche_config: "Fonbet",
    )
    monkeypatch.setattr(
        block_e_aggregator.fl_store_mod, "load_facts",
        lambda vertical, entity: [fact] if entity == "Fonbet" else [],
    )

    consensus_client = StubConsensusCheckClient(batch=ConsensusCheckBatch(facts=[
        ConsensusFactDraft(
            fact="Сумма фрибета: 10000 рублей", occurrences_in_top10=5, verdict="full_consensus",
            action="Оставить", reasoning="Совпадает с конкурентами",
        )
    ]))
    artifact, _ = block_e_pipeline.run_block_e(
        page_slug="/bk/betboom/promokod/", block_a=block_a, block_b=block_b, block_c=block_c, block_d=block_d,
        consensus_client=consensus_client,
    )

    item = next(i for i in artifact.final_checklist if i.item_id == "Ф16-opposition-count")
    assert item.passed is False  # 1 реализованное опровержение < минимума 2
    assert "1" in item.notes


def test_accept_p_checklist_item_flags_passage_with_no_gain_over_lead():
    """
    Ф12 Accept(p) (табличная строка #13, без своей фазы в плане внедрения
    legalbet-skill): пассаж, который только пересказывает уже сказанное в
    LEAD (ни новой сущности, ни нового числа), должен попасть в notes как
    "без прироста".
    """
    block_a = _make_block_a(attribute_rows=_FULL_ATTRIBUTE_ROWS, predicate_groups=_FULL_PREDICATE_GROUPS)
    block_b = _make_block_b()
    # _make_block_c даёт фиксированный LEAD "Промокод бетбум даёт фрибет 10000
    # рублей за регистрацию новым игрокам." (без заглавных букв кроме начала
    # предложения) — пассаж ниже пересказывает то же самое число, без единой
    # новой именованной сущности не в начале предложения.
    no_gain_text = "Промокод бетбум активирует фрибет 10000 рублей при регистрации — то же самое, что уже сказано выше."
    block_c = _make_block_c(no_gain_text)
    block_d = _make_block_d()

    consensus_client = StubConsensusCheckClient(batch=ConsensusCheckBatch(facts=[
        ConsensusFactDraft(
            fact="Сумма фрибета: 10000 рублей", occurrences_in_top10=5, verdict="full_consensus",
            action="Оставить", reasoning="Совпадает с конкурентами",
        )
    ]))
    artifact, _ = block_e_pipeline.run_block_e(
        page_slug="/bk/betboom/promokod/", block_a=block_a, block_b=block_b, block_c=block_c, block_d=block_d,
        consensus_client=consensus_client,
    )

    item = next(i for i in artifact.final_checklist if i.item_id == "Ф12-accept-p")
    assert item.passed is False
    assert "Что такое промокод бетбум" in item.notes


def test_headings_missing_promised_table_flags_structural_role_without_table():
    """
    2026-09-26, по прямому замечанию оператора: формат comparison_table
    (роль 5.1f PRODUCT_COMPARISON/PROS_CONS, или эвристика по заголовку/
    формуле для content-пассажей) раньше нигде не сверялся с тем, реально ли
    появился TableBlock — так "Таблица сценариев выбора" молча осталась без
    таблицы на реальном прогоне. block_b.skeleton здесь даёт раздел с ролью
    PRODUCT_COMPARISON, block_c.tables — пуст.
    """
    block_b = _make_block_b()
    block_b.skeleton = block_b.skeleton + [
        B.SkeletonRow(number=2, heading="Сравнение промокода с другими", role=B.SkeletonSectionRole.PRODUCT_COMPARISON),
    ]
    block_c = _make_block_c("Промокод бетбум даёт фрибет.")

    missing = block_e_aggregator._headings_missing_promised_table(block_b, block_c)
    assert missing == ["Сравнение промокода с другими"]


def test_headings_missing_promised_table_passes_when_table_present():
    block_b = _make_block_b()
    block_b.skeleton = block_b.skeleton + [
        B.SkeletonRow(number=2, heading="Сравнение промокода с другими", role=B.SkeletonSectionRole.PRODUCT_COMPARISON),
    ]
    block_c = _make_block_c("Промокод бетбум даёт фрибет.")
    block_c = block_c.model_copy(update={"tables": [
        C.TableBlock(
            table_type=C.TableType.COMPARISON, heading="Сравнение промокода с другими",
            row_count=1, col_count=2,
            rows=[C.TableRow(cells=[C.TableCell(text="x", is_header=True), C.TableCell(text="y", is_header=True)])],
        ),
    ]})

    assert block_e_aggregator._headings_missing_promised_table(block_b, block_c) == []


def test_headings_missing_promised_table_flags_content_passage_by_format_heuristic():
    """Content-пассаж с passage_format=COMPARISON_TABLE (не структурная роль,
    эвристика decide_passage_format по заголовку/формуле) тоже должен считаться."""
    block_b = _make_block_b()
    block_c = _make_block_c("Промокод бетбум даёт фрибет.")
    block_c = block_c.model_copy(update={
        "passages": [p.model_copy(update={"passage_format": PassageFormat.COMPARISON_TABLE}) for p in block_c.passages],
    })

    missing = block_e_aggregator._headings_missing_promised_table(block_b, block_c)
    assert missing == ["Что такое промокод бетбум"]


# ---------------------------------------------------------------------------
# Полный пайплайн block_a -> block_b -> block_c -> block_d -> block_e ->
# gate E->publish, на РЕАЛЬНЫХ данных проекта
# ---------------------------------------------------------------------------

pytestmark_real = pytest.mark.skipif(
    not REAL_FILES_AVAILABLE, reason="Реальные файлы проекта отсутствуют в этом окружении"
)


def _make_niche_config() -> "A.NicheConfig":
    return A.NicheConfig(
        entity_frame=A.EntityFrameConfig(
            main_entity="промокод бетбум", entity_type="продукт",
            trigger="поиск промокода перед регистрацией", context="YMYL-ниша беттинга",
        ),
        niche=A.NicheMeta(vertical="беттинг", is_ymyl=True, product_pivot=A.ProductPivot.PROMOKOD),
        target=A.TargetConfig(target_query="промокод бетбум", url_slug="/bk/betboom/promokod/"),
        inputs_available=A.InputsAvailable(
            gsc_export=True, serp_highlights=True, competitors_list=True, wordstat_export=False
        ),
    )


@pytestmark_real
def test_full_pipeline_real_data_block_a_to_block_e():
    """
    Полный проход A->B->C->D->E на реальных данных BetBoom. a3/a5/a12 не собраны
    Block A пайплайном (Этап 3 честно оставил их available=False) — поэтому
    citation_groups/consensus_check/attribute_coverage здесь тривиально не
    блокируют (нечего аудировать), а vertex_audit/canonical_predicate_report
    считаются по реальным A.7/A.9. Не про "гейт всегда проходит" — про то, что
    отсутствие необязательного источника не должно ложно блокировать публикацию.
    """
    axes_stub = CA.StubClassifierClient(
        axes_result=CA.AxisGroupingBatch(
            axes=[
                CA.AxisGroupingResult(axis_name="на сегодня", axis_keywords=["сегодня"], matched_queries=[
                    "промокод betboom на сегодня", "промокод бетбум на сегодня", "промокод бет бум на сегодня",
                ]),
                CA.AxisGroupingResult(axis_name="отыгрыш и вывод", axis_keywords=["отыгрыш", "вывод"], matched_queries=[]),
            ]
        ),
        headings_result=CA.HeadingClassificationBatch(
            classifications=[
                CA.HeadingClassification(
                    heading_text="Отыгрыш и вывод промокода", heading_class="SEMANTIC", mapped_axis="отыгрыш и вывод"
                )
            ]
        ),
    )
    block_a, gate_a = block_a_pipeline.run_block_a(
        page_slug="/bk/betboom/promokod/", niche_config=_make_niche_config(),
        gsc_export_path=GSC_EXPORT, serp_export_path=SERP_EXPORT,
        competitor_page_paths=[COMPETITOR_PAGE], classifier=axes_stub,
    )
    assert gate_a.status == GateStatus.PASSED, gate_a.reason

    skeleton_stub = SBA.StubSkeletonBuilderClient(
        result=SBA.SkeletonBuildResult(
            rows=[
                SBA.SkeletonContentRow(heading="Что такое промокод BetBoom", fanout_axis_type="definitional", formula="F2"),
                SBA.SkeletonContentRow(heading="Действующие промокоды BetBoom", fanout_axis_type="quantitative", formula="F7"),
                SBA.SkeletonContentRow(heading="Как активировать промокод BetBoom", fanout_axis_type="procedural", formula="F1"),
                SBA.SkeletonContentRow(
                    heading="Промокод BetBoom на сегодня", gsc_axis_ref="на сегодня",
                    fanout_axis_type="restrictive", formula="F6",
                ),
                SBA.SkeletonContentRow(
                    heading="Отыгрыш и вывод промокода BetBoom", gsc_axis_ref="отыгрыш и вывод",
                    fanout_axis_type="next_step", formula="F5",
                ),
            ]
        )
    )
    block_b, gate_b = block_b_pipeline.run_block_b(
        page_slug="/bk/betboom/promokod/", block_a=block_a, skeleton_builder=skeleton_stub,
        outline_builder=OBA.StubOutlineBuilderClient(),
    )
    assert gate_b.status == GateStatus.PASSED, gate_b.reason

    lead_client = StubLeadWriterClient(draft=LeadDraft(
        text="Промокод бетбум betboom BetBoom в 2026 году открывает фрибет 10000 рублей за регистрацию.",
        numbers_count=1, brands_count=1,
        title_draft="Промокод бетбум betboom 2026: фрибет 10000 рублей сегодня",
        h1_draft="Промокод бетбум betboom: как получить фрибет",
        meta_description_draft="Актуальный промокод бетбум betboom на август 2026 года — фрибет до 10000 "
        "рублей за регистрацию в БК, проверено редакцией сайта заранее.",
    ))
    _TEXT_BY_HEADING: dict[str, str] = {
        "Что такое промокод BetBoom": "Промокод бетбум betboom BetBoom — это код для активации фрибета "
        "10000 рублей при регистрации.",
        "Действующие промокоды BetBoom": "Промокод бетбум betboom BetBoom сейчас даёт фрибет 10000 рублей.",
        "Как активировать промокод BetBoom": "Промокод бетбум betboom BetBoom активируется автоматически "
        "после регистрации на сайте.",
        "Промокод BetBoom на сегодня": "Промокод бетбум betboom BetBoom на сегодня даёт фрибет 10000 рублей.",
        "Отыгрыш и вывод промокода BetBoom": "Отыгрыш и вывод фрибета по промокоду бетбум занимает "
        "несколько дней после регистрации.",
    }

    def _draft_for(heading: str) -> "PassageDraft":
        text = _TEXT_BY_HEADING.get(
            heading, "Промокод бетбум betboom BetBoom начисляет фрибет 10000 рублей новым игрокам."
        )
        return PassageDraft(text=text, includes_hook=True)

    passage_client = StubPassageWriterClient(
        default_draft=_draft_for("FAQ/baseline"),
        draft_by_heading={
            row.heading: _draft_for(row.heading) for row in block_b.skeleton if row.role == B.SkeletonSectionRole.CONTENT
        },
    )
    auditor_client = StubPassageAuditorClient(
        default_result=SemanticAuditResult(hook_present=True, hook_quality_ok=True, naturalness_ok=True)
    )
    block_c, gate_c = block_c_pipeline.run_block_c(
        page_slug="/bk/betboom/promokod/", block_a=block_a, block_b=block_b,
        lead_writer=lead_client, passage_writer=passage_client, passage_auditor=auditor_client,
    )
    assert gate_c.status == GateStatus.PASSED, gate_c.reason

    def _triplets_for(heading: str) -> "TripletDraftBatch":
        return TripletDraftBatch(triplets=[
            TripletDraft(
                subject="Промокод бетбум", canonical_entity="промокод бетбум", predicate="активирует",
                object="фрибет 10000 рублей", triplet_type="MECHANICS", ps=9, entity_confidence=8, mention_confidence=8,
                sentiment_polarity="positive", ud_pattern="nsubj + root + obj",
                best_realization_form="Промокод бетбум активирует фрибет", provenance_text_span=heading,
            ),
            TripletDraft(
                subject="Промокод бетбум", canonical_entity="промокод бетбум", predicate="требует",
                object="регистрации на сайте", triplet_type="CONSTRAINT", ps=5, entity_confidence=6, mention_confidence=6,
                sentiment_polarity="neutral", ud_pattern="nsubj + root + obj",
                best_realization_form="Промокод бетбум требует регистрации", provenance_text_span=heading,
            ),
        ])

    triplet_gen = StubTripletGeneratorClient(
        default_batch=_triplets_for("default"),
        batch_by_heading={row.heading: _triplets_for(row.heading) for row in block_b.skeleton if row.role == B.SkeletonSectionRole.CONTENT},
    )
    block_a_with_pfs = block_a.model_copy(deep=True, update={
        "a5_pfs": A.FlexibleSection(available=True, data={"rows": [{"parameter": "Сумма фрибета", "value": "10000 рублей"}]}),
    })
    block_d, gate_d = block_d_pipeline.run_block_d(
        page_slug="/bk/betboom/promokod/", block_a=block_a_with_pfs, block_c=block_c, triplet_generator=triplet_gen,
    )
    assert gate_d.status == GateStatus.PASSED, gate_d.reason

    consensus_client = StubConsensusCheckClient()  # a5_pfs недоступна в block_a (без PFS) -> no facts -> no calls
    block_e, gate_e = block_e_pipeline.run_block_e(
        page_slug="/bk/betboom/promokod/", block_a=block_a, block_b=block_b, block_c=block_c, block_d=block_d,
        consensus_client=consensus_client,
    )
    # Реальные A.7/A.9 существуют -> vertex_audit и canonical_predicate_report реально считаются
    assert len(block_e.vertex_audit.rows) > 10
    assert len(block_e.canonical_predicate_report.rows) > 0
    # a3_citation_groups теперь реально считается (citation_group_builder.py, 2.2c) —
    # цитатные группы из block_e не пустой список-заглушка, а реальная постгенеративная
    # сверка топ-биграмм/триграмм с финальным текстом (найдено 0 совпадений ожидаемо:
    # StubPassageWriterClient генерирует фиктивный текст, не оптимизированный под них).
    assert len(block_e.four_in_one_yandex_check.citation_groups.rows) > 0
    # a5/a12 по-прежнему недоступны в этом проходе Block A -> не должны ложно блокировать
    assert block_e.attribute_coverage.blocks_publication is False

    dumped = block_e.model_dump(mode="json")
    reloaded = E.BlockEArtifact.model_validate(dumped)
    assert reloaded.meta.page_slug == "/bk/betboom/promokod/"
    print(f"gate_e status={gate_e.status}, reason={gate_e.reason}")


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
