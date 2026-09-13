"""
Заглушки агентов (ТЗ Этап 2: "State machine с заглушками агентов, возвращают фикстуры").

Каждый stub — это BlockRunner: вызывается строго с JSON-артефактом предыдущего блока
(или NicheConfig для Блока A) и ничем больше — без общего контекста, как того требует
ТЗ 2.3/2.4. Здесь НЕТ реальной генерации/LLM/коллекторов — только фикстуры, чтобы
можно было прогнать весь FSM end-to-end (Этап 3+ заменит эти функции реальными агентами
из /agents/block_*/, сохранив тот же интерфейс BlockRunner).

Фикстуры по умолчанию сделаны так, чтобы проходить все 5 гейтов "с первого раза" —
это happy path. Для тестов retry-логики есть FlakyStub — обёртка, которая возвращает
заведомо проваливающий гейт вариант N раз, потом переключается на проходящий.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Callable, Generic, TypeVar

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from schemas import block_a as A
from schemas import block_b as B
from schemas import block_c as C
from schemas import block_d as D
from schemas import block_e as E
from schemas.common import PipelineBlock

# ---------------------------------------------------------------------------
# Block A stub — вход: NicheConfig, page_slug. Возвращает гейт-проходящий A.1.
# ---------------------------------------------------------------------------


def stub_agent_a(page_slug: str, niche_config: "A.NicheConfig", revision: int = 1) -> "A.BlockAArtifact":
    axes_data = {
        "core_vertex_query": niche_config.target.target_query,
        "gsc_period_days": 28,
        "total_impr": 1000,
        "axes": [
            {
                "axis_name": "core",
                "axis_keywords": [niche_config.target.target_query],
                "impr_sum": 1000,
                "impr_pct": 100.0,
                "morph_groups": [niche_config.target.target_query],
            }
        ],
    }
    return A.BlockAArtifact(
        meta=A.ArtifactMeta(page_slug=page_slug, block=PipelineBlock.A, revision=revision),
        niche_config=niche_config,
        pivot_decision=A.PivotDecision(
            needs_own_page=True,
            fanout_axes=[
                A.FanOutAxisEntry(
                    axis_type=A.FanOutAxisType.DEFINITIONAL,
                    reformulation=f"что такое {niche_config.entity_frame.main_entity}",
                )
            ],
        ),
        a1_gsc_axes=A.FlexibleSection(available=True, source="stub", data=axes_data),
    )


# ---------------------------------------------------------------------------
# Block B stub — вход: BlockAArtifact. Возвращает Skeleton, проходящий V1-V4 + тест 1.5.
# ---------------------------------------------------------------------------


def stub_agent_b(page_slug: str, block_a: "A.BlockAArtifact", revision: int = 1) -> "B.BlockBArtifact":
    return B.BlockBArtifact(
        meta=B.ArtifactMeta(page_slug=page_slug, block=PipelineBlock.B, revision=revision),
        skeleton=[
            B.SkeletonRow(number=1, heading="Что такое [сущность]", axis_class=B.AxisClass1_4h.MANDATORY_H2),
            B.SkeletonRow(number=2, heading="Каталог инстансов", axis_class=B.AxisClass1_4h.MANDATORY_H2),
            B.SkeletonRow(number=3, heading="Как активировать", axis_class=B.AxisClass1_4h.MANDATORY_H2),
            B.SkeletonRow(number=4, heading="Отыгрыш и вывод", axis_class=B.AxisClass1_4h.KEEP_CONVERSION),
        ],
        validation=B.SkeletonMatrixValidation(
            v1_results=[
                B.V1RowResult(heading="Что такое [сущность]", axis_class=B.AxisClass1_4h.MANDATORY_H2, is_valid=True),
                B.V1RowResult(heading="Каталог инстансов", axis_class=B.AxisClass1_4h.MANDATORY_H2, is_valid=True),
                B.V1RowResult(heading="Как активировать", axis_class=B.AxisClass1_4h.MANDATORY_H2, is_valid=True),
                B.V1RowResult(heading="Отыгрыш и вывод", axis_class=B.AxisClass1_4h.KEEP_CONVERSION, is_valid=True),
            ],
            v2_axis_coverage=[B.V2AxisCoverage(axis_name="core", impr_pct=100.0, covered_by="Что такое [сущность]")],
            v3_keep_conversion_coverage=[B.V3KeepConversionCoverage(axis_name="отыгрыш", covered_by="Отыгрыш и вывод")],
            v4_structural_balance=B.V4StructuralBalance(
                definitional_count=1, catalog_with_f7_table_count=1, procedural_count=1,
                conditional_count=0, keep_conversion_count=1, niche_differentiator_count=0,
            ),
        ),
    )


# ---------------------------------------------------------------------------
# Block C stub — вход: BlockBArtifact. Возвращает пассажи со Snippet Score >= 0.9.
# ---------------------------------------------------------------------------


def stub_agent_c(page_slug: str, block_b: "B.BlockBArtifact", revision: int = 1) -> "C.BlockCArtifact":
    passages = [
        C.Passage(
            h2_ref=row.heading,
            text=f"{row.heading} — атомарный ответ с фактом и числом.",
            audit=C.PassageAuditCriteria(
                atomic_answer=C.AtomicAnswerCheck(
                    text=f"{row.heading} — факт с числом 1.", word_count=20,
                    has_number_or_fact=True, has_brand=True,
                ),
                hook=C.HookCheck(is_required=False, present=False),
                bm25tp_anchor=C.Bm25TpAnchorCheck(gsc_axis_ref="core", thematic_words_in_10w=3),
                snippet_sentence_score=C.SnippetSentenceScoreCheck(query_coverage=1.0, phrase_bonus=1.0),
                antipattern=C.AntipatternCheck(),
            ),
        )
        for row in block_b.skeleton
    ]
    return C.BlockCArtifact(
        meta=C.ArtifactMeta(page_slug=page_slug, block=PipelineBlock.C, revision=revision),
        title="Заголовок страницы для проверки длины 60-70 символов ровно тут",
        meta_description="Мета-описание страницы длиной примерно сто пятьдесят символов для проверки норм 4.1b без правок " * 1,
        h1="H1 страницы",
        lead=C.LeadPassage(text="Лид страницы с фактом.", contains_main_gsc_axis_anchor=True),
        passages=passages,
        faq=C.FaqBlock(
            questions=[
                C.FaqQuestion(question="Вопрос 1?", answer="Ответ 1."),
                C.FaqQuestion(question="Вопрос 2?", answer="Ответ 2."),
                C.FaqQuestion(question="Вопрос 3?", answer="Ответ 3."),
            ]
        ),
        technical_markers=C.TechnicalMarkersCheck(is_clean=True),
        page_level_antipattern=C.AntipatternCheck(),
    )


# ---------------------------------------------------------------------------
# Block D stub — вход: BlockCArtifact. Возвращает триплеты, проходящие D->E.
# ---------------------------------------------------------------------------


def stub_agent_d(page_slug: str, block_c: "C.BlockCArtifact", revision: int = 1) -> "D.BlockDArtifact":
    triplets = [
        D.TripletRow(
            index=i + 1, subject=p.h2_ref, canonical_entity=p.h2_ref,
            predicate="является", object="сущность с фактом",
            triplet_type=D.TripletType.DEFINITION, ps=6, entity_confidence=7, mention_confidence=7,
            status=D.TripletStatus.SUPPORTING, sentiment_polarity=D.SentimentPolarity.NEUTRAL,
            ud_pattern="nsubj + cop + root", mention_channels=[D.MentionChannel.CONTENT],
            heading_path=p.h2_ref, best_realization_form=p.text,
            verified_source=D.VerifiedSource.SERP_3_PLUS,
        )
        for i, p in enumerate(block_c.passages)
    ]
    return D.BlockDArtifact(
        meta=D.ArtifactMeta(page_slug=page_slug, block=PipelineBlock.D, revision=revision),
        triplets=triplets,
        page_roles=D.PageRoles(entity_ref="главная сущность", is_publisher=True, is_reference_page=True),
    )


# ---------------------------------------------------------------------------
# Block E stub — вход: BlockDArtifact. Возвращает чек-лист, проходящий E->publish.
# ---------------------------------------------------------------------------


def stub_agent_e(page_slug: str, block_d: "D.BlockDArtifact", revision: int = 1) -> "E.BlockEArtifact":
    return E.BlockEArtifact(
        meta=E.ArtifactMeta(page_slug=page_slug, block=PipelineBlock.E, revision=revision),
        four_in_one_yandex_check=E.FourInOneYandexCheck(
            citation_groups=E.CitationGroupsAudit(rows=[]),
            bert_fields=E.BertFieldsCheck(
                fields=[
                    E.BertFieldCheck(
                        field=f, text_excerpt="текст с ключом",
                        query_words_expected=["ключ"], query_words_found=["ключ"],
                    )
                    for f in E.BertField
                ]
            ),
            sentence_based=E.SentenceBasedCheck(has_single_sentence_with_all_query_words=True),
            title_formula=E.TitleFormulaCheck(
                title="Заголовок страницы 60-70 символов для формулы Title Яндекс",
                length_chars=60, brand_in_first_third=True, capital_letters_ratio=0.05,
            ),
        ),
        consensus_check=E.ConsensusCheck(rows=[]),
        freshness=E.FreshnessDates(
            byline_date=E.DateRef(raw_text="сегодня"),
            semantic_date=E.DateRef(raw_text="сегодня"),
            last_significant_update=E.DateRef(raw_text="сегодня"),
            content_date=E.DateRef(raw_text="сегодня"),
        ),
        vertex_audit=E.VertexAudit(total_core_impr=1000, rows=[]),
        canonical_predicate_report=E.CanonicalPredicateReport(rows=[]),
        score_audit=E.ScoreBasedAudit(
            layers=[E.LayerScore(layer=E.ScoreLayer.L5_PIPELINE, score_pct=85.0)]
        ),
        structural_baseline_checklist=E.StructuralBaselineChecklist(),
        final_checklist=[],
    )


# ---------------------------------------------------------------------------
# FlakyStub — для тестов retry-логики: N провальных попыток, затем успешная
# ---------------------------------------------------------------------------

TArtifact = TypeVar("TArtifact")


class FlakyStub(Generic[TArtifact]):
    """
    Оборачивает пару (bad_factory, good_factory) и переключается на good_factory
    после `fail_times` вызовов. Использовать вместо stub_agent_* точечно в тестах,
    когда нужно детерминированно проверить RETRY/ESCALATE ветки state_machine.py.
    """

    def __init__(
        self,
        bad_factory: Callable[..., TArtifact],
        good_factory: Callable[..., TArtifact],
        fail_times: int,
    ) -> None:
        self._bad = bad_factory
        self._good = good_factory
        self._fail_times = fail_times
        self.calls = 0

    def __call__(self, *args, **kwargs) -> TArtifact:
        self.calls += 1
        factory = self._bad if self.calls <= self._fail_times else self._good
        return factory(*args, **kwargs)
