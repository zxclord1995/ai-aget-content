"""
Тесты Этапа 5 ТЗ: counters.py (countable-критерии Блока C, 2.1-2.8, 9.1c) на
примерах из мастер-промпта, плюс полный проход block_a.json (на РЕАЛЬНЫХ данных
проекта) -> block_b.json -> block_c.json -> gate C->D.

Запуск: cd "AI agent content" && python3 -m pytest tests/ -v
"""

from __future__ import annotations

import sys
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
from agents.block_c import counters as CT  # noqa: E402
from agents.block_c import pipeline as block_c_pipeline  # noqa: E402
from agents.block_c.lead_writer_agent import StubLeadWriterClient, LeadDraft  # noqa: E402
from agents.block_c.passage_writer_agent import StubPassageWriterClient, PassageDraft  # noqa: E402
from agents.block_c import passage_writer_agent as passage_writer_agent_mod  # noqa: E402
from agents.block_c.competitor_coverage_agent import (  # noqa: E402
    StubCompetitorCoverageClient, CoverageAnalysisResult, CoverageItem,
)
from agents.block_c.passage_auditor_agent import StubPassageAuditorClient, SemanticAuditResult  # noqa: E402
from agents.block_c.editor_agent import StubEditorClient, EditorReport, RedundantThesis  # noqa: E402
from agents.block_d.triplet_generator_agent import (  # noqa: E402
    StubTripletGeneratorClient, TripletDraft, TripletDraftBatch,
)

from schemas import block_a as A  # noqa: E402
from schemas import block_b as B  # noqa: E402
from orchestrator import gates as gates_mod  # noqa: E402
from orchestrator.gates import GateStatus  # noqa: E402

GSC_EXPORT = _ROOT / "https___legalbet.ru_-Performance-on-Search-2026-07-27.xlsx"
SERP_EXPORT = _ROOT / "bbbold.xlsx"
COMPETITOR_PAGE = (
    _ROOT / "Промокод БетБум Июль 2026 — фрибет до 10000 ₽ при регистрации в БК BetBoom.mhtml"
)
REAL_FILES_AVAILABLE = GSC_EXPORT.exists() and SERP_EXPORT.exists() and COMPETITOR_PAGE.exists()


# ---------------------------------------------------------------------------
# counters.py — примеры из мастер-промпта (2.1, 2.2c, 2.2b, 2.8, 9.1c)
# ---------------------------------------------------------------------------


def test_atomic_answer_check_counts_words_number_and_brand():
    text = (
        "Фонбет начисляет фрибет 5000 рублей новым игрокам после первой ставки "
        "на сумму не менее 300 рублей в течение семи дней с даты регистрации."
    )
    check = CT.build_atomic_answer_check(text, brands=["Фонбет"])
    assert check.has_number_or_fact is True
    assert check.has_brand is True
    assert 15 <= check.word_count <= 70


def test_min_required_occurrences_matches_4_1f_table():
    assert CT.min_required_occurrences(15000) == 5
    assert CT.min_required_occurrences(6936) == 3
    assert CT.min_required_occurrences(700) == 2
    assert CT.min_required_occurrences(250) == 1
    assert CT.min_required_occurrences(100) == 0


def test_count_citation_occurrences_is_literal_and_case_insensitive():
    text = "При регистрации нужен промокод. ПРИ РЕГИСТРАЦИИ игрок вводит код в форму. При регистрации по ссылке бонус выше."
    assert CT.count_citation_occurrences(text, "при регистрации") == 3
    assert CT.count_citation_occurrences(text, "регистрации при") == 0  # порядок важен


def test_find_bm25tp_anchor_finds_dense_vertex_with_nearby_axis_word():
    text = "После ввода кода при регистрации на сайте промокод Фонбет активация происходит автоматически."
    anchor = CT.find_bm25tp_anchor(
        text, axis_name="активация", vertex_words=["промокод", "фонбет"], axis_word="активация",
        thematic_catalog={"регистрации", "сайте", "кода"},
    )
    assert anchor is not None
    assert anchor.vertex_words_max_gap == 3
    assert anchor.thematic_words_in_10w >= 3


def test_check_technical_markers_detects_leaked_rule_references():
    bad_text = "Этот раздел построен (Формула F3) и соответствует H2-1: правилу (правило 5) (MANDATORY_H2)."
    check = CT.check_technical_markers(bad_text)
    assert check.is_clean is False
    assert len(check.matched_patterns) >= 2

    clean_text = "Промокод БетБум даёт фрибет 10000 рублей за регистрацию."
    assert CT.check_technical_markers(clean_text).is_clean is True


def test_snippet_sentence_score_is_1_for_perfectly_covered_contiguous_sentence():
    score = CT.compute_snippet_sentence_score("промокод бетбум активируется автоматически", ["промокод", "бетбум"])
    assert score.query_coverage == 1.0
    assert score.score == 1.0


def test_fit_title_length_enforces_60_70_without_keyword_stuffing():
    short = CT.fit_title_length("Промокод БетБум")
    assert 0 < len(short) <= 70
    # Не зацикливается на повторении одного и того же суффикса
    assert short.count("актуально") <= 1

    long_title = "Очень длинный заголовок который совершенно точно превышает лимит в семьдесят символов по факту"
    fitted = CT.fit_title_length(long_title)
    assert len(fitted) <= 70


def test_fit_title_length_does_not_end_on_a_dangling_preposition():
    """
    Регрессия на реальный баг (legalbet_freebet_bez_depozita, 2026-09-26): обрезка
    по границе слова оставила title «...8 из 15 БК разрешают ставку на» — «на»
    формально целое слово, но повисает без объекта, читается как обрыв.
    """
    long_title = "Фрибет без депозита в 2026 году: 8 из 15 БК разрешают ставку на экспресс без ограничений"
    fitted = CT.fit_title_length(long_title)
    assert len(fitted) <= 70
    last_word = fitted.rstrip(".,:;!?—-\"'»").split(" ")[-1].lower()
    assert last_word not in CT._DANGLING_TRAILING_WORDS, f"title обрывается на предлоге/союзе: {fitted!r}"


def test_count_long_dashes_counts_em_dash_occurrences():
    assert CT.count_long_dashes("Промокод — это код. Фрибет — бонус.") == 2
    assert CT.count_long_dashes("Текст без длинного тире вообще.") == 0


def test_count_yo_letter_counts_both_cases():
    assert CT.count_yo_letter("Фрибет ещё не начислен. Ёлка не нужна.") == 2
    assert CT.count_yo_letter("Текст без буквы е с точками совсем.") == 0


def test_fit_meta_description_length_enforces_140_160():
    fitted = CT.fit_meta_description_length("Короткое описание")
    assert len(fitted) <= 160


# ---------------------------------------------------------------------------
# Синтетический полный проход build_block_c_artifact -> gate C->D (без реальных файлов)
# ---------------------------------------------------------------------------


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


def _make_synthetic_block_a() -> "A.BlockAArtifact":
    return A.BlockAArtifact(
        meta=A.ArtifactMeta(page_slug="/bk/betboom/promokod/", block=A.PipelineBlock.A),
        niche_config=_make_niche_config(),
        pivot_decision=A.PivotDecision(
            needs_own_page=True,
            fanout_axes=[A.FanOutAxisEntry(axis_type=A.FanOutAxisType.DEFINITIONAL, reformulation="что такое промокод бетбум")],
        ),
        a1_gsc_axes=A.FlexibleSection(available=True, data={
            "core_vertex_query": "промокод бетбум",
            "axes": [{"axis_name": "промокод бетбум", "impr_pct": 35.0, "axis_keywords": ["промокод", "бетбум"]}],
        }),
        a2_catalog=A.FlexibleSection(available=True, data={
            "clusters": [{"main_words": ["фрибет", "бонус", "регистрация", "рублей"], "frequency_tier": "сотни"}]
        }),
        a3_citation_groups=A.FlexibleSection(available=True, data={
            "top_bigrams": [{"phrase": "промокод бетбум", "impr_sum": 5000}], "top_trigrams": [],
        }),
        a4_paa_map=A.FlexibleSection(available=True, data={
            "questions": [
                {"question": "Как получить промокод бетбум?"},
                {"question": "Работает ли промокод сейчас?"},
                {"question": "Нужен ли депозит?"},
            ]
        }),
        a5_pfs=A.FlexibleSection(available=True, data={"rows": [{"parameter": "Сумма фрибета", "value": "10000 ₽"}]}),
        a6_csm=A.FlexibleSection(available=True, data={"competitors": [{"competitor_name": "Fonbet"}]}),
        a7_vertices=A.FlexibleSection(available=True, data={"vertices": [{"vertex": "промокод бетбум"}]}),
    )


def _make_synthetic_block_b() -> "B.BlockBArtifact":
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
            definitional_count=1, catalog_with_f7_table_count=0, procedural_count=0,
            conditional_count=0, keep_conversion_count=0, niche_differentiator_count=0,
        )),
    )


def test_gate_c_to_d_passes_when_passage_text_matches_axis_and_thematic_words():
    block_a = _make_synthetic_block_a()
    block_b = _make_synthetic_block_b()

    lead_client = StubLeadWriterClient(draft=LeadDraft(
        text="Промокод бетбум в 2026 году даёт фрибет до 10000 рублей за регистрацию.",
        numbers_count=1, brands_count=1,
        title_draft="Промокод бетбум 2026: фрибет 10000 рублей за регистрацию сейчас",
        h1_draft="Промокод бетбум: как получить фрибет",
        meta_description_draft="Актуальный промокод бетбум на август 2026 года — фрибет до 10000 рублей "
        "за регистрацию в БК, проверено редакцией сайта.",
    ))
    passage_client = StubPassageWriterClient(default_draft=PassageDraft(
        text="Промокод бетбум начисляет фрибет 10000 рублей новым игрокам при регистрации. "
        "Это выгоднее предложения Fonbet, где сумма фиксированная 500 рублей.",
        includes_hook=True,
    ))
    auditor_client = StubPassageAuditorClient(
        default_result=SemanticAuditResult(hook_present=True, hook_quality_ok=True, naturalness_ok=True)
    )

    artifact, gate_result = block_c_pipeline.run_block_c(
        page_slug="/bk/betboom/promokod/", block_a=block_a, block_b=block_b,
        lead_writer=lead_client, passage_writer=passage_client, passage_auditor=auditor_client,
    )
    assert gate_result.status == GateStatus.PASSED, gate_result.reason
    assert artifact.passages[0].audit.snippet_sentence_score.score == 1.0
    assert artifact.lead.contains_main_gsc_axis_anchor is True
    assert len(artifact.faq.questions) == 3

    # round-trip через JSON — артефакт валиден сам по себе
    dumped = artifact.model_dump(mode="json")
    from schemas import block_c as C
    reloaded = C.BlockCArtifact.model_validate(dumped)
    assert reloaded.meta.page_slug == "/bk/betboom/promokod/"


def test_naturalness_ok_true_explanatory_2_15_mention_does_not_block_gate_c_to_d():
    """
    Регрессия на реальный баг (legalbet_vse_promokodi, 2026-09-21): auditor иногда пишет
    в naturalness_issues ПОЯСНЕНИЕ вида "императив допустим по 2.15, нарушения нет" —
    naturalness_ok при этом True. Раньше это поле персистилось в артефакт безусловно, и
    gate_c_to_d.правило 2.15 (ищет подстроку "2.15") ложно блокировало раздел, где по
    факту всё в порядке — привело к ложной эскалации на реальном прогоне.
    """
    block_a = _make_synthetic_block_a()
    block_b = _make_synthetic_block_b()

    lead_client = StubLeadWriterClient(draft=LeadDraft(
        text="Промокод бетбум в 2026 году даёт фрибет до 10000 рублей за регистрацию.",
        numbers_count=1, brands_count=1,
        title_draft="Промокод бетбум 2026: фрибет 10000 рублей за регистрацию сейчас",
        h1_draft="Промокод бетбум: как получить фрибет",
        meta_description_draft="Актуальный промокод бетбум на август 2026 года — фрибет до 10000 рублей "
        "за регистрацию в БК, проверено редакцией сайта.",
    ))
    passage_client = StubPassageWriterClient(default_draft=PassageDraft(
        text="Промокод бетбум начисляет фрибет 10000 рублей новым игрокам при регистрации. "
        "Это выгоднее предложения Fonbet, где сумма фиксированная 500 рублей.",
        includes_hook=True,
    ))
    auditor_client = StubPassageAuditorClient(
        default_result=SemanticAuditResult(
            hook_present=True, hook_quality_ok=True, naturalness_ok=True,
            naturalness_issues=["Нумерованный список — пошаговая инструкция, императив допустим по 2.15, нарушения нет"],
        )
    )

    artifact, gate_result = block_c_pipeline.run_block_c(
        page_slug="/bk/betboom/promokod/", block_a=block_a, block_b=block_b,
        lead_writer=lead_client, passage_writer=passage_client, passage_auditor=auditor_client,
    )
    assert artifact.passages[0].audit.naturalness_issues == []
    assert gate_result.status == GateStatus.PASSED, gate_result.reason


def test_gate_c_to_d_fails_and_scopes_retry_on_real_2_15_violation():
    """Тот же сценарий, но naturalness_ok=False — теперь это реальное нарушение и гейт
    обязан заблокировать переход с точечным retry_scope (NATURALNESS_RETRY_TAG)."""
    block_a = _make_synthetic_block_a()
    block_b = _make_synthetic_block_b()

    lead_client = StubLeadWriterClient(draft=LeadDraft(
        text="Промокод бетбум в 2026 году даёт фрибет до 10000 рублей за регистрацию.",
        numbers_count=1, brands_count=1,
        title_draft="Промокод бетбум 2026: фрибет 10000 рублей за регистрацию сейчас",
        h1_draft="Промокод бетбум: как получить фрибет",
        meta_description_draft="Актуальный промокод бетбум на август 2026 года — фрибет до 10000 рублей "
        "за регистрацию в БК, проверено редакцией сайта.",
    ))
    passage_client = StubPassageWriterClient(default_draft=PassageDraft(
        text="Промокод бетбум начисляет фрибет 10000 рублей новым игрокам при регистрации. "
        "Считайте это лучшим предложением месяца.",
        includes_hook=True,
    ))
    auditor_client = StubPassageAuditorClient(
        default_result=SemanticAuditResult(
            hook_present=True, hook_quality_ok=True, naturalness_ok=False,
            naturalness_issues=["Императив 'считайте' вне двух допустимых случаев (2.15)"],
        )
    )

    artifact, gate_result = block_c_pipeline.run_block_c(
        page_slug="/bk/betboom/promokod/", block_a=block_a, block_b=block_b,
        lead_writer=lead_client, passage_writer=passage_client, passage_auditor=auditor_client,
    )
    assert artifact.passages[0].audit.naturalness_issues != []
    assert gate_result.status == GateStatus.FAILED
    assert gate_result.retry_step == 9
    from schemas.common import NATURALNESS_RETRY_TAG
    assert gate_result.retry_scope is not None
    assert any(NATURALNESS_RETRY_TAG in entry for entry in gate_result.retry_scope)


def test_passage_writer_receives_enriched_context_and_format_is_persisted():
    """Пункты 1-7: passage_context доезжает до писателя, формат пишется в C.Passage."""
    block_a = _make_synthetic_block_a()
    # обогащаем синтетический block_a: конкурент с телом + A.12 + вопросы
    block_a.a6_csm = A.FlexibleSection(available=True, data={"competitors": [{
        "competitor_name": "Metaratings",
        "body_text": "Как получить промокод БетБум Введите код в поле «У меня есть промокод» при "
                     "регистрации, пройдите идентификацию и внесите депозит. Далее раздел про вывод.",
        "headings": [{"heading_text": "Как получить промокод БетБум", "level": 2,
                      "heading_class": "SEMANTIC", "mapped_axis": "промокод бетбум"}],
    }]})
    block_a.a12_attribute_map = A.FlexibleSection(available=True, data={"rows": [
        {"attribute_class": 4, "value": "15 000 ₽", "source": "official_pfs | PFS"},
    ]})
    block_a.a13_question_map = A.FlexibleSection(available=True, data={"questions": [
        {"question_normalized": "Как получить промокод бетбум?", "impr_gsc": 300},
    ]})

    block_b = _make_synthetic_block_b()
    block_b.skeleton.append(B.SkeletonRow(
        number=2, heading="Как получить промокод бетбум", role=B.SkeletonSectionRole.CONTENT,
        gsc_axis_ref="промокод бетбум", formula=B.PassageFormula.F3, impr_pct=20.0,
    ))

    lead_client = StubLeadWriterClient(draft=LeadDraft(
        text="Промокод бетбум даёт фрибет до 10000 рублей за регистрацию.",
        numbers_count=1, brands_count=1,
        title_draft="Промокод бетбум 2026: фрибет 10000 рублей за регистрацию сейчас",
        h1_draft="Промокод бетбум: как получить фрибет",
        meta_description_draft="Актуальный промокод бетбум — фрибет до 10000 рублей за регистрацию в БК, "
        "проверено редакцией сайта проекта.",
    ))
    passage_client = StubPassageWriterClient(default_draft=PassageDraft(
        text="Промокод бетбум начисляет фрибет 10000 рублей новым игрокам при регистрации. "
        "Условия проще, чем кажется.",
        includes_hook=True,
    ))
    auditor_client = StubPassageAuditorClient(
        default_result=SemanticAuditResult(hook_present=True, hook_quality_ok=True, naturalness_ok=True)
    )

    artifact, _ = block_c_pipeline.run_block_c(
        page_slug="/bk/betboom/promokod/", block_a=block_a, block_b=block_b,
        lead_writer=lead_client, passage_writer=passage_client, passage_auditor=auditor_client,
    )

    kw_def = passage_client.kwargs_by_heading["Что такое промокод бетбум"]
    kw_proc = passage_client.kwargs_by_heading["Как получить промокод бетбум"]

    # 2. формат: эвристика по заголовку
    assert kw_def["passage_format"] == "short_definition"
    assert kw_proc["passage_format"] == "procedure"
    # 3. структурированные атрибуты — throttled (2026-09-29): каждая attribute-
    # строка A.12 уходит только ПЕРВОМУ пассажу, которому досталась, не всем
    # разом (реальный кейс — см. pipeline.py::_attribute_rows_for docstring),
    # поэтому здесь она у kw_def (первый content-раздел по порядку skeleton),
    # а kw_proc её уже не получает.
    assert any("15 000 ₽" in ln for ln in kw_def["attribute_lines"])
    assert not any("15 000 ₽" in ln for ln in kw_proc["attribute_lines"])
    # 4. обязательные вопросы
    assert any("как получить промокод" in q.lower() for q in kw_proc["must_answer_questions"])
    # 5. позиция читателя / уже пройденное
    assert kw_proc["reader_position"] in ("mid", "late")
    assert "Что такое промокод бетбум" in kw_proc["already_covered_headings"]
    # 6. диапазон длины
    assert kw_proc["len_band"] and kw_proc["len_band"][0] < kw_proc["len_band"][1]
    # 7. соседние разделы — через sibling_briefs (do_not_say с 2026-09-29 их больше
    # не дублирует, см. passage_context.build_passage_context)
    assert any(h == "Что такое промокод бетбум" for h, _ in kw_proc["sibling_briefs"])

    # формат персистится в артефакте
    fmts = {p.h2_ref: p.passage_format for p in artifact.passages}
    assert fmts["Как получить промокод бетбум"] is not None
    assert fmts["Как получить промокод бетбум"].value == "procedure"

    from schemas import block_c as C
    C.BlockCArtifact.model_validate(artifact.model_dump(mode="json"))


def test_citation_phrases_are_distributed_round_robin_to_passage_writer():
    """
    2026-09-17: INJECT_CITATION_TARGETS_INTO_PASSAGE_WRITER — гейт E->publish (4.1f)
    проверял citation groups ПОСТФАКТУМ, писатель о списке не знал (реальный кейс:
    25 из 30 фраз не набирали нужных вхождений даже при чистом списке). Теперь
    список раздаётся по content-H2 round-robin ДО генерации — здесь проверяем
    саму раздачу и что она реально доезжает до passage_writer.
    """
    block_a = _make_synthetic_block_a()
    block_a.a3_citation_groups = A.FlexibleSection(available=True, data={
        "top_bigrams": [{"phrase": "промокод бетбум"}, {"phrase": "фрибет бетбум"}],
        "top_trigrams": [{"phrase": "как получить промокод"}],
    })
    block_b = _make_synthetic_block_b()
    block_b.skeleton.append(B.SkeletonRow(
        number=2, heading="Как получить промокод бетбум", role=B.SkeletonSectionRole.CONTENT,
        gsc_axis_ref="промокод бетбум", formula=B.PassageFormula.F3, impr_pct=20.0,
    ))

    lead_client = StubLeadWriterClient(draft=LeadDraft(
        text="Промокод бетбум даёт фрибет до 10000 рублей за регистрацию.",
        numbers_count=1, brands_count=1,
        title_draft="Промокод бетбум 2026: фрибет 10000 рублей за регистрацию сейчас",
        h1_draft="Промокод бетбум: как получить фрибет",
        meta_description_draft="Актуальный промокод бетбум — фрибет до 10000 рублей за регистрацию в БК, "
        "проверено редакцией сайта проекта.",
    ))
    passage_client = StubPassageWriterClient(default_draft=PassageDraft(
        text="Промокод бетбум начисляет фрибет 10000 рублей новым игрокам.", includes_hook=True,
    ))
    auditor_client = StubPassageAuditorClient(
        default_result=SemanticAuditResult(hook_present=True, hook_quality_ok=True, naturalness_ok=True)
    )

    block_c_pipeline.run_block_c(
        page_slug="/bk/betboom/promokod/", block_a=block_a, block_b=block_b,
        lead_writer=lead_client, passage_writer=passage_client, passage_auditor=auditor_client,
    )

    # round-robin по 2 content-H2 в порядке скелета: 0-я и 2-я фраза -> 1-й H2, 1-я -> 2-й H2
    kw_def = passage_client.kwargs_by_heading["Что такое промокод бетбум"]
    kw_proc = passage_client.kwargs_by_heading["Как получить промокод бетбум"]
    assert kw_def["citation_phrases"] == ["промокод бетбум", "как получить промокод"]
    assert kw_proc["citation_phrases"] == ["фрибет бетбум"]


def test_citation_phrases_injection_disabled_by_flag(monkeypatch):
    """Откатной флаг: INJECT_CITATION_TARGETS_INTO_PASSAGE_WRITER=False -> writer их вообще не видит."""
    monkeypatch.setattr(block_c_pipeline, "INJECT_CITATION_TARGETS_INTO_PASSAGE_WRITER", False)

    block_a = _make_synthetic_block_a()  # a3_citation_groups уже непустой по умолчанию
    block_b = _make_synthetic_block_b()

    lead_client = StubLeadWriterClient(draft=LeadDraft(
        text="Промокод бетбум даёт фрибет до 10000 рублей за регистрацию.",
        numbers_count=1, brands_count=1,
        title_draft="Промокод бетбум 2026: фрибет 10000 рублей за регистрацию сейчас",
        h1_draft="Промокод бетбум: как получить фрибет",
        meta_description_draft="Актуальный промокод бетбум — фрибет до 10000 рублей за регистрацию в БК, "
        "проверено редакцией сайта проекта.",
    ))
    passage_client = StubPassageWriterClient(default_draft=PassageDraft(
        text="Промокод бетбум начисляет фрибет 10000 рублей новым игрокам.", includes_hook=True,
    ))
    auditor_client = StubPassageAuditorClient(
        default_result=SemanticAuditResult(hook_present=True, hook_quality_ok=True, naturalness_ok=True)
    )

    block_c_pipeline.run_block_c(
        page_slug="/bk/betboom/promokod/", block_a=block_a, block_b=block_b,
        lead_writer=lead_client, passage_writer=passage_client, passage_auditor=auditor_client,
    )

    assert passage_client.kwargs_by_heading["Что такое промокод бетбум"]["citation_phrases"] is None


def test_faq_outline_shorter_than_3_is_topped_up_not_crashed():
    """
    2026-09-17: реальный прогон уронил process необработанным ValidationError —
    outline_builder легитимно схлопнул ~20 near-duplicate FAQ-кандидатов в 2
    вопроса (курированный план имеет право быть короче исходных кандидатов, см.
    докстринг FaqOutlineRow), но FaqBlock требует min_length=3 — конструктор
    падал ДО гейта, ни одной попытки retry. Теперь недостача добирается тем же
    fallback-источником, что используется при полном отсутствии faq_outline.
    """
    block_a = _make_synthetic_block_a()
    block_b = _make_synthetic_block_b()
    block_b.faq_outline = [
        B.FaqOutlineRow(question="Где делать ставки на спорт?", content_brief="Общий ответ про выбор БК."),
        B.FaqOutlineRow(question="Как выбрать букмекера?", content_brief="Критерии выбора."),
    ]

    lead_client = StubLeadWriterClient(draft=LeadDraft(
        text="Промокод бетбум даёт фрибет до 10000 рублей за регистрацию.",
        numbers_count=1, brands_count=1,
        title_draft="Промокод бетбум 2026: фрибет 10000 рублей за регистрацию сейчас",
        h1_draft="Промокод бетбум: как получить фрибет",
        meta_description_draft="Актуальный промокод бетбум — фрибет до 10000 рублей за регистрацию в БК, "
        "проверено редакцией сайта проекта.",
    ))
    passage_client = StubPassageWriterClient(default_draft=PassageDraft(
        text="Промокод бетбум начисляет фрибет 10000 рублей новым игрокам.", includes_hook=True,
    ))
    auditor_client = StubPassageAuditorClient(
        default_result=SemanticAuditResult(hook_present=True, hook_quality_ok=True, naturalness_ok=True)
    )

    artifact, _ = block_c_pipeline.run_block_c(
        page_slug="/bk/betboom/promokod/", block_a=block_a, block_b=block_b,
        lead_writer=lead_client, passage_writer=passage_client, passage_auditor=auditor_client,
    )

    assert len(artifact.faq.questions) >= 3
    questions = {q.question for q in artifact.faq.questions}
    assert "Где делать ставки на спорт?" in questions
    assert "Как выбрать букмекера?" in questions


def test_coverage_analyst_brief_reaches_writer_and_sets_format():
    """competitor_coverage_agent (1 вызов/страницу) -> бриф и формат доезжают до писателя."""
    block_a = _make_synthetic_block_a()
    block_a.a6_csm = A.FlexibleSection(available=True, data={"competitors": [{
        "competitor_name": "Metaratings",
        "body_text": "Как получить промокод БетБум. Введите код при регистрации, пройдите ЦУПИС, внесите депозит.",
        "headings": [{"heading_text": "Как получить промокод БетБум", "level": 2,
                      "heading_class": "SEMANTIC", "mapped_axis": "промокод бетбум"}],
    }]})

    block_b = _make_synthetic_block_b()  # 1 content-H2: "Что такое промокод бетбум" (эвристика -> short_definition)

    coverage = StubCompetitorCoverageClient(result=CoverageAnalysisResult(items=[
        CoverageItem(
            heading="Что такое промокод бетбум", competitors_covering=3,
            leads_with="код + сумма фрибета в первом предложении", format="procedure",
            concrete_facts=["поле «У меня есть промокод»", "идентификация ЦУПИС"],
            gaps_they_miss=["срок жизни кода"], tone="прямой, 2-е лицо", approx_word_count=90,
        ),
    ]))

    lead_client = StubLeadWriterClient(draft=LeadDraft(
        text="Промокод бетбум даёт фрибет до 10000 рублей за регистрацию.",
        numbers_count=1, brands_count=1,
        title_draft="Промокод бетбум 2026: фрибет 10000 рублей за регистрацию сейчас",
        h1_draft="Промокод бетбум: как получить фрибет",
        meta_description_draft="Актуальный промокод бетбум — фрибет до 10000 рублей за регистрацию в БК, "
        "проверено редакцией сайта проекта.",
    ))
    passage_client = StubPassageWriterClient(default_draft=PassageDraft(
        text="Промокод бетбум начисляет фрибет 10000 рублей новым игрокам. Условия ниже.",
        includes_hook=False,
    ))
    auditor_client = StubPassageAuditorClient(
        default_result=SemanticAuditResult(hook_present=False, naturalness_ok=True)
    )

    artifact, _ = block_c_pipeline.run_block_c(
        page_slug="/bk/betboom/promokod/", block_a=block_a, block_b=block_b,
        lead_writer=lead_client, passage_writer=passage_client, passage_auditor=auditor_client,
        coverage_analyst=coverage,
    )

    assert coverage.calls == ["analyze_coverage"]
    kw = passage_client.kwargs_by_heading["Что такое промокод бетбум"]
    # формат — из брифа (procedure), а не из эвристики по заголовку (short_definition)
    assert kw["passage_format"] == "procedure"
    # бриф-текст ушёл писателю, строкового среза при этом нет
    assert kw["coverage_brief_text"] and "покрывают 3" in kw["coverage_brief_text"]
    assert "ЦУПИС" in kw["coverage_brief_text"]
    assert not kw.get("competitor_excerpts")
    # формат из брифа персистится в артефакте
    assert artifact.passages[0].passage_format.value == "procedure"


def test_coverage_analyst_absent_falls_back_to_heuristic_format():
    """Без coverage_analyst — нет ни брифа, ни (с 2026-09-29) сырого среза
    конкурентов в промпте писателя, формат решает эвристика по заголовку."""
    block_a = _make_synthetic_block_a()
    block_a.a6_csm = A.FlexibleSection(available=True, data={"competitors": [{
        "competitor_name": "Metaratings",
        "body_text": "Что такое промокод бетбум. Это комбинация букв и цифр для бонуса при регистрации.",
        "headings": [{"heading_text": "Что такое промокод бетбум", "level": 2,
                      "heading_class": "SEMANTIC", "mapped_axis": "промокод бетбум"}],
    }]})
    block_b = _make_synthetic_block_b()

    lead_client = StubLeadWriterClient(draft=LeadDraft(
        text="Промокод бетбум даёт фрибет до 10000 рублей за регистрацию.",
        numbers_count=1, brands_count=1,
        title_draft="Промокод бетбум 2026: фрибет 10000 рублей за регистрацию сейчас",
        h1_draft="Промокод бетбум: как получить фрибет",
        meta_description_draft="Актуальный промокод бетбум — фрибет до 10000 рублей за регистрацию в БК, "
        "проверено редакцией сайта проекта.",
    ))
    passage_client = StubPassageWriterClient(default_draft=PassageDraft(text="Промокод бетбум это код. Точка.", includes_hook=False))
    auditor_client = StubPassageAuditorClient(default_result=SemanticAuditResult(hook_present=False, naturalness_ok=True))

    block_c_pipeline.run_block_c(
        page_slug="/bk/betboom/promokod/", block_a=block_a, block_b=block_b,
        lead_writer=lead_client, passage_writer=passage_client, passage_auditor=auditor_client,
    )
    kw = passage_client.kwargs_by_heading["Что такое промокод бетбум"]
    assert kw["passage_format"] == "short_definition"  # эвристика
    assert not kw.get("coverage_brief_text")


def test_passage_draft_tables_are_converted_to_table_blocks_with_real_content():
    """
    Правка от 2026-08-06: PassageDraft.tables (markdown-подобные строки, которые
    LLM возвращает вместе с текстом) должны попадать в BlockCArtifact.tables с
    реальным содержимым ячеек — не только row_count/col_count-заглушкой, как было
    у таблиц из спецификаций Block B.
    """
    block_a = _make_synthetic_block_a()
    block_b = _make_synthetic_block_b()

    lead_client = StubLeadWriterClient(draft=LeadDraft(
        text="Промокод бетбум в 2026 году даёт фрибет до 10000 рублей за регистрацию.",
        numbers_count=1, brands_count=1,
        title_draft="Промокод бетбум 2026: фрибет 10000 рублей за регистрацию сейчас",
        h1_draft="Промокод бетбум: как получить фрибет",
        meta_description_draft="Актуальный промокод бетбум на август 2026 года — фрибет до 10000 рублей "
        "за регистрацию в БК, проверено редакцией сайта.",
    ))
    from agents.block_c.passage_writer_agent import PassageDraftTableRow

    passage_client = StubPassageWriterClient(default_draft=PassageDraft(
        text="Промокод бетбум начисляет фрибет 10000 рублей новым игрокам при регистрации. "
        "Это выгоднее предложения Fonbet, где сумма фиксированная 500 рублей.",
        includes_hook=True,
        has_lists=False,
        tables=[
            PassageDraftTableRow(cells=["БК", "Сумма фрибета"]),
            PassageDraftTableRow(cells=["БетБум", "10000 ₽"]),
            PassageDraftTableRow(cells=["Fonbet", "500 ₽"]),
        ],
    ))
    auditor_client = StubPassageAuditorClient(
        default_result=SemanticAuditResult(hook_present=True, hook_quality_ok=True, naturalness_ok=True)
    )

    artifact, gate_result = block_c_pipeline.run_block_c(
        page_slug="/bk/betboom/promokod/", block_a=block_a, block_b=block_b,
        lead_writer=lead_client, passage_writer=passage_client, passage_auditor=auditor_client,
    )
    assert gate_result.status == GateStatus.PASSED, gate_result.reason
    assert len(artifact.tables) == 1
    table = artifact.tables[0]
    assert table.row_count == 3
    assert table.col_count == 2
    assert len(table.rows) == 3
    assert table.rows[0].cells[0].text == "БК"
    assert table.rows[0].cells[0].is_header is True
    assert table.rows[1].cells[1].text == "10000 ₽"
    assert table.rows[1].cells[0].is_header is False

    # round-trip через JSON — таблица с содержимым остаётся валидной
    dumped = artifact.model_dump(mode="json")
    from schemas import block_c as C
    reloaded = C.BlockCArtifact.model_validate(dumped)
    assert reloaded.tables[0].rows[2].cells[1].text == "500 ₽"


def test_faq_uses_question_map_when_paa_map_unavailable():
    """
    Правило 1.4j: если A.4 PAA-карта недоступна (частый случай — нет отдельного
    PAA-инструмента), FAQ не должен молча падать в 3 generic-заглушки ("Что такое
    X?", "Как получить X?"...), пока в A.13 Question Map реально есть вопросы из
    спроса ниши (GSC/заголовки конкурентов).
    """
    block_a = _make_synthetic_block_a()
    block_a = block_a.model_copy(update={
        "a4_paa_map": A.FlexibleSection(available=False),
        "a13_question_map": A.FlexibleSection(available=True, data={
            "questions": [
                {"question_id": "Q1", "question_normalized": "Как активировать промокод бетбум?", "source": "GSC", "impr_gsc": 90, "answer_intent": "process_step_modal"},
                {"question_id": "Q2", "question_normalized": "Сколько дают за промокод бетбум?", "source": "GSC", "impr_gsc": 40, "answer_intent": "numerical_fact"},
                {"question_id": "Q3", "question_normalized": "Почему промокод бетбум не сработал?", "source": "Competitor H2", "impr_gsc": 0, "answer_intent": "cause_explanation"},
            ]
        }),
    })
    block_b = _make_synthetic_block_b()

    lead_client = StubLeadWriterClient(draft=LeadDraft(
        text="Промокод бетбум в 2026 году даёт фрибет до 10000 рублей за регистрацию.",
        numbers_count=1, brands_count=1,
        title_draft="Промокод бетбум 2026: фрибет 10000 рублей за регистрацию сейчас",
        h1_draft="Промокод бетбум: как получить фрибет",
        meta_description_draft="Актуальный промокод бетбум на август 2026 года — фрибет до 10000 рублей "
        "за регистрацию в БК, проверено редакцией сайта.",
    ))
    passage_client = StubPassageWriterClient(default_draft=PassageDraft(
        text="Промокод бетбум начисляет фрибет 10000 рублей новым игрокам при регистрации.",
        includes_hook=True,
    ))
    auditor_client = StubPassageAuditorClient(
        default_result=SemanticAuditResult(hook_present=True, hook_quality_ok=True, naturalness_ok=True)
    )

    artifact, gate_result = block_c_pipeline.run_block_c(
        page_slug="/bk/betboom/promokod/", block_a=block_a, block_b=block_b,
        lead_writer=lead_client, passage_writer=passage_client, passage_auditor=auditor_client,
    )
    faq_questions = [q.question for q in artifact.faq.questions]
    assert faq_questions == [
        "Как активировать промокод бетбум?", "Сколько дают за промокод бетбум?", "Почему промокод бетбум не сработал?",
    ]
    assert "Что такое промокод бетбум?" not in faq_questions  # generic-заглушка не должна перекрыть реальные вопросы


def test_gate_c_to_d_rejects_passage_text_that_does_not_match_target_query(monkeypatch):
    """
    Тот же Skeleton, но passage_writer вернул текст на латинице ('BetBoom'), не
    совпадающий с кириллическим target_query ('промокод бетбум') — Snippet Score
    не может набрать coverage, и гейт обязан это поймать, а не пропустить вхолостую.

    ENFORCE_SNIPPET_SENTENCE_SCORE=False по умолчанию с 2026-09-16 (оператор
    отключил блокировку по этой метрике — см. gates.py) — тест здесь временно
    включает её обратно, чтобы проверить, что сам детектор всё ещё считает
    правильно, а не что гейт по умолчанию блокирует.
    """
    monkeypatch.setattr(gates_mod, "ENFORCE_SNIPPET_SENTENCE_SCORE", True)
    block_a = _make_synthetic_block_a()
    block_b = _make_synthetic_block_b()

    lead_client = StubLeadWriterClient(draft=LeadDraft(
        text="BetBoom promo code 2026 gives a freebet.",
        numbers_count=0, brands_count=1,
        title_draft="BetBoom Promo 2026", h1_draft="BetBoom Promo Code",
        meta_description_draft="BetBoom promo code description in English, unrelated to target query.",
    ))
    passage_client = StubPassageWriterClient(default_draft=PassageDraft(
        text="BetBoom offers a welcome bonus for new players who register today via the official site.",
        includes_hook=False,
    ))
    auditor_client = StubPassageAuditorClient(
        default_result=SemanticAuditResult(hook_present=False, hook_quality_ok=False, naturalness_ok=True)
    )

    artifact, gate_result = block_c_pipeline.run_block_c(
        page_slug="/bk/betboom/promokod/", block_a=block_a, block_b=block_b,
        lead_writer=lead_client, passage_writer=passage_client, passage_auditor=auditor_client,
    )
    assert gate_result.status == GateStatus.FAILED
    assert "Snippet Sentence Score" in gate_result.reason


def test_editor_findings_are_appended_to_gate_warnings():
    block_a = _make_synthetic_block_a()
    block_b = _make_synthetic_block_b()

    lead_client = StubLeadWriterClient(draft=LeadDraft(
        text="Промокод бетбум в 2026 году даёт фрибет до 10000 рублей за регистрацию.",
        numbers_count=1, brands_count=1,
        title_draft="Промокод бетбум 2026: фрибет 10000 рублей за регистрацию сейчас",
        h1_draft="Промокод бетбум: как получить фрибет",
        meta_description_draft="Актуальный промокод бетбум на август 2026 года — фрибет до 10000 рублей "
        "за регистрацию в БК, проверено редакцией сайта.",
    ))
    passage_client = StubPassageWriterClient(default_draft=PassageDraft(
        text="Промокод бетбум начисляет фрибет 10000 рублей новым игрокам при регистрации. "
        "Это выгоднее фиксированной ставки конкурента.",
        includes_hook=True,
    ))
    auditor_client = StubPassageAuditorClient(
        default_result=SemanticAuditResult(hook_present=True, hook_quality_ok=True, naturalness_ok=True)
    )
    editor_client = StubEditorClient(report=EditorReport(
        severity="major",
        structural_issues=["Раздел FAQ идёт раньше основных H2"],
        redundant_theses=[RedundantThesis(thesis="сумма фрибета 10000 рублей", sections=["H2-1", "FAQ"])],
        glitches=["Оборванное предложение в первом пассаже"],
        overall_assessment="Требует правки структуры.",
    ))

    _, gate_result = block_c_pipeline.run_block_c(
        page_slug="/bk/betboom/promokod/", block_a=block_a, block_b=block_b,
        lead_writer=lead_client, passage_writer=passage_client, passage_auditor=auditor_client,
        editor=editor_client,
    )
    assert editor_client.calls, "editor.review_article должен быть вызван"
    joined = "\n".join(gate_result.warnings)
    assert "editor[major]" in joined
    assert "editor/structure: Раздел FAQ идёт раньше основных H2" in joined
    assert "editor/redundancy:" in joined and "сумма фрибета 10000 рублей" in joined
    assert "editor/glitch: Оборванное предложение в первом пассаже" in joined

    # Качели ENFORCE_EDITOR_MAJOR_BLOCKS: warning (2026-09-17) -> blocking
    # (после реального прогона) -> смягчено (2026-09-20, откат на Шаг 8 сжигал
    # лимиты) -> снова blocking (2026-09-21, оператор убрал все смягчения разом,
    # раз строгим уже стало правило 2.15 — см. orchestrator/gates.py). Текущее
    # состояние: severity="major" блокирует C->D, retry_step=8 (откат на Block C,
    # Шаг 8 — тот же lead/title/H1 формула, где обычно и лежит корень структурных
    # проблем). Индивидуальные структурные находки редактора по-прежнему видны в
    # gate_result.warnings (см. проверки выше) независимо от статуса гейта.
    assert gate_result.status == GateStatus.FAILED
    assert gate_result.retry_step == 8
    assert "editor[major]" in "\n".join(gate_result.warnings)


def test_editor_article_text_includes_generated_table_content():
    """
    Регрессия на реальный баг (legalbet_freebet_bez_depozita, 2026-09-26): article_text,
    собираемый для editor_agent, включал только прозу пассажей/baseline-секций, а
    `tables` (реальное содержимое, сгенерированное passage_writer) — никогда. Редактор
    системно принимал заполненные таблицы за "физически отсутствующие" и блокировал
    гейт ложноположительно. Проверяем, что содержимое ячеек реально попадает в
    article_text, который видит editor.review_article().
    """
    block_a = _make_synthetic_block_a()
    block_b = _make_synthetic_block_b()
    heading = "Что такое промокод бетбум"

    lead_client = StubLeadWriterClient(draft=LeadDraft(
        text="Промокод бетбум в 2026 году даёт фрибет до 10000 рублей за регистрацию.",
        numbers_count=1, brands_count=1,
        title_draft="Промокод бетбум 2026: фрибет 10000 рублей за регистрацию сейчас",
        h1_draft="Промокод бетбум: как получить фрибет",
        meta_description_draft="Актуальный промокод бетбум на август 2026 года — фрибет до 10000 рублей "
        "за регистрацию в БК, проверено редакцией сайта.",
    ))
    table_draft = PassageDraft(
        text="Промокод бетбум начисляет фрибет 10000 рублей новым игрокам при регистрации.",
        includes_hook=True,
        tables=[
            passage_writer_agent_mod.PassageDraftTableRow(cells=["Букмекер", "Сумма фрибета"]),
            passage_writer_agent_mod.PassageDraftTableRow(cells=["BetBoom", "10000 рублей"]),
            passage_writer_agent_mod.PassageDraftTableRow(cells=["Fonbet", "500 рублей"]),
        ],
    )
    passage_client = StubPassageWriterClient(
        default_draft=PassageDraft(text="Ответ по умолчанию для FAQ и прочих вызовов.", includes_hook=False),
        draft_by_heading={heading: table_draft},
    )
    auditor_client = StubPassageAuditorClient(
        default_result=SemanticAuditResult(hook_present=True, hook_quality_ok=True, naturalness_ok=True)
    )
    editor_client = StubEditorClient()

    block_c_pipeline.run_block_c(
        page_slug="/bk/betboom/promokod/", block_a=block_a, block_b=block_b,
        lead_writer=lead_client, passage_writer=passage_client, passage_auditor=auditor_client,
        editor=editor_client,
    )
    assert editor_client.calls, "editor.review_article должен быть вызван"
    article_text = editor_client.calls[0]
    assert "10000 рублей" in article_text and "Fonbet" in article_text and "500 рублей" in article_text, (
        "содержимое таблицы должно попасть в article_text, иначе редактор судит вслепую"
    )


def test_editor_minor_severity_does_not_block_gate():
    """severity='minor'/'ok' — информационно (warnings), гейт не блокирует, в отличие от 'major'."""
    block_a = _make_synthetic_block_a()
    block_b = _make_synthetic_block_b()

    lead_client = StubLeadWriterClient(draft=LeadDraft(
        text="Промокод бетбум в 2026 году даёт фрибет до 10000 рублей за регистрацию.",
        numbers_count=1, brands_count=1,
        title_draft="Промокод бетбум 2026: фрибет 10000 рублей за регистрацию сейчас",
        h1_draft="Промокод бетбум: как получить фрибет",
        meta_description_draft="Актуальный промокод бетбум на август 2026 года — фрибет до 10000 рублей "
        "за регистрацию в БК, проверено редакцией сайта.",
    ))
    passage_client = StubPassageWriterClient(default_draft=PassageDraft(
        text="Промокод бетбум начисляет фрибет 10000 рублей новым игрокам при регистрации.",
        includes_hook=True,
    ))
    auditor_client = StubPassageAuditorClient(
        default_result=SemanticAuditResult(hook_present=True, hook_quality_ok=True, naturalness_ok=True)
    )
    editor_client = StubEditorClient(report=EditorReport(
        severity="minor", structural_issues=["Незначительная шероховатость перехода"],
        overall_assessment="В целом нормально.",
    ))

    artifact, gate_result = block_c_pipeline.run_block_c(
        page_slug="/bk/betboom/promokod/", block_a=block_a, block_b=block_b,
        lead_writer=lead_client, passage_writer=passage_client, passage_auditor=auditor_client,
        editor=editor_client,
    )
    assert gate_result.status == GateStatus.PASSED, gate_result.reason
    assert artifact.editor_review is not None
    assert artifact.editor_review.severity == "minor"


def test_editor_is_optional_and_skipped_when_not_passed():
    block_a = _make_synthetic_block_a()
    block_b = _make_synthetic_block_b()
    lead_client = StubLeadWriterClient(draft=LeadDraft(
        text="Промокод бетбум в 2026 году даёт фрибет до 10000 рублей за регистрацию.",
        numbers_count=1, brands_count=1,
        title_draft="Промокод бетбум 2026: фрибет 10000 рублей за регистрацию сейчас",
        h1_draft="Промокод бетбум: как получить фрибет",
        meta_description_draft="Актуальный промокод бетбум на август 2026 года — фрибет до 10000 рублей "
        "за регистрацию в БК, проверено редакцией сайта.",
    ))
    passage_client = StubPassageWriterClient(default_draft=PassageDraft(
        text="Промокод бетбум начисляет фрибет 10000 рублей новым игрокам при регистрации.",
        includes_hook=True,
    ))
    auditor_client = StubPassageAuditorClient(
        default_result=SemanticAuditResult(hook_present=True, hook_quality_ok=True, naturalness_ok=True)
    )
    artifact, gate_result = block_c_pipeline.run_block_c(
        page_slug="/bk/betboom/promokod/", block_a=block_a, block_b=block_b,
        lead_writer=lead_client, passage_writer=passage_client, passage_auditor=auditor_client,
    )
    assert not any(w.startswith("editor") for w in gate_result.warnings)
    assert artifact.editor_review is None
    assert gate_result.status == GateStatus.PASSED


# ---------------------------------------------------------------------------
# Полный пайплайн block_a.json -> block_b.json -> block_c.json -> gate C->D
# на РЕАЛЬНЫХ данных проекта
# ---------------------------------------------------------------------------

pytestmark_real = pytest.mark.skipif(
    not REAL_FILES_AVAILABLE, reason="Реальные файлы проекта отсутствуют в этом окружении"
)


@pytestmark_real
def test_full_pipeline_real_data_block_a_to_block_c_gate_passes():
    """
    Тот же реальный block_a + Skeleton, что доказанно проходит гейт B->C в
    test_block_b_pipeline.py::test_gate_b_to_c_passes_on_real_data_with_correct_structure
    (нужны ОБЕ оси — 'на сегодня' и 'отыгрыш и вывод' — иначе V3 KEEP_CONVERSION
    не покрыт и гейт B->C падает ещё до Блока C).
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
        text="Промокод BetBoom betboom в 2026 году открывает фрибет 10000 рублей за регистрацию.",
        numbers_count=1, brands_count=1,
        title_draft="Промокод BetBoom betboom 2026: фрибет 10000 рублей сегодня",
        h1_draft="Промокод BetBoom betboom: как получить фрибет",
        meta_description_draft="Актуальный промокод betboom BetBoom на август 2026 года — фрибет до 10000 "
        "рублей за регистрацию в БК, проверено редакцией сайта заранее.",
    ))

    # Каждому content-H2 нужен текст, буквально содержащий слова ЕГО оси (axis_keywords) —
    # иначе Snippet Sentence Score не наберёт coverage и гейт справедливо не пропустит.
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
    assert len(block_c.passages) == 5
    assert block_c.technical_markers.is_clean is True

    dumped = block_c.model_dump(mode="json")
    from schemas import block_c as C
    reloaded = C.BlockCArtifact.model_validate(dumped)
    assert reloaded.meta.page_slug == "/bk/betboom/promokod/"


def test_retry_scope_reuses_untouched_passages_and_revises_only_scoped_one():
    """
    2026-09-21: gate_e_to_publish (4.1f) откатывает на Block C с retry_scope
    вида "heading :: phrase" (CITATION_RETRY_SCOPE_SEP) вместо полной пересборки —
    пассаж вне scope переиспользуется из previous_artifact без единого LLM-вызова,
    пассаж в scope идёт на revise_passage (правка), не write_passage (с нуля).
    """
    from schemas.common import CITATION_RETRY_SCOPE_SEP

    block_a = _make_synthetic_block_a()
    block_b = _make_synthetic_block_b()
    block_b.skeleton.append(B.SkeletonRow(
        number=2, heading="Как получить промокод бетбум", role=B.SkeletonSectionRole.CONTENT,
        gsc_axis_ref="промокод бетбум", formula=B.PassageFormula.F3, impr_pct=20.0,
    ))

    lead_client = StubLeadWriterClient(draft=LeadDraft(
        text="Промокод бетбум даёт фрибет до 10000 рублей за регистрацию.",
        numbers_count=1, brands_count=1,
        title_draft="Промокод бетбум 2026: фрибет 10000 рублей за регистрацию сейчас",
        h1_draft="Промокод бетбум: как получить фрибет",
        meta_description_draft="Актуальный промокод бетбум — фрибет до 10000 рублей за регистрацию в БК, "
        "проверено редакцией сайта проекта.",
    ))
    auditor_client = StubPassageAuditorClient(
        default_result=SemanticAuditResult(hook_present=True, hook_quality_ok=True, naturalness_ok=True)
    )

    heading_unchanged = "Что такое промокод бетбум"
    heading_scoped = "Как получить промокод бетбум"

    first_pass_client = StubPassageWriterClient(
        default_draft=PassageDraft(text="Промокод бетбум betboom BetBoom — ответ на вопрос FAQ.", includes_hook=False),
        draft_by_heading={
            heading_unchanged: PassageDraft(text="Промокод бетбум — код для активации бонуса.", includes_hook=True),
            heading_scoped: PassageDraft(text="Введите код в поле промокода при регистрации.", includes_hook=True),
        },
    )
    previous_artifact, _ = block_c_pipeline.build_block_c_artifact(
        page_slug="/bk/betboom/promokod/", block_a=block_a, block_b=block_b,
        lead_writer=lead_client, passage_writer=first_pass_client, passage_auditor=auditor_client,
    )

    retry_scope = [f"{heading_scoped}{CITATION_RETRY_SCOPE_SEP}букмекерская контора"]
    second_pass_client = StubPassageWriterClient(
        default_draft=PassageDraft(text="Промокод бетбум betboom BetBoom — ответ на вопрос FAQ.", includes_hook=False),
        draft_by_heading={
            heading_scoped: PassageDraft(
                text="Введите код в поле промокода при регистрации в букмекерская контора.", includes_hook=True,
            ),
        },
    )
    revised_artifact, _ = block_c_pipeline.build_block_c_artifact(
        page_slug="/bk/betboom/promokod/", block_a=block_a, block_b=block_b,
        lead_writer=lead_client, passage_writer=second_pass_client, passage_auditor=auditor_client,
        previous_artifact=previous_artifact, retry_scope=retry_scope,
    )

    # Content-пассаж вне scope: ни write_passage, ни revise_passage не звались —
    # текст переехал из previous_artifact буквально как есть (FAQ пока вне этой
    # оптимизации — write_passage на вопросы FAQ продолжает звать себя как раньше).
    assert heading_unchanged not in second_pass_client.calls
    assert heading_scoped not in second_pass_client.calls
    assert second_pass_client.revise_calls == [heading_scoped]

    texts_by_heading = {p.h2_ref: p.text for p in revised_artifact.passages}
    assert texts_by_heading[heading_unchanged] == "Промокод бетбум — код для активации бонуса."
    assert texts_by_heading[heading_scoped] == "Введите код в поле промокода при регистрации в букмекерская контора."

    from schemas import block_c as C
    C.BlockCArtifact.model_validate(revised_artifact.model_dump(mode="json"))


def test_passage_writer_receives_opposition_hints_from_fact_library(monkeypatch):
    """2.3 (план внедрения legalbet-skill): расхождение конкурент/канон
    fact_library доезжает до write_passage(opposition_hints=...)."""
    from datetime import date
    from schemas import fact_library as FL

    fact = FL.Fact(
        id="_generic/APP_BONUS/min_deposit", vertical="betting", entity=None,
        category="APP_BONUS", predicate="min_deposit", predicate_label="минимальный депозит",
        value="100", statement_ru="минимальный депозит: 100", verification="OSL",
        consensus_count=1, status=FL.FactStatus.ACTIVE, locked=True,
        first_seen=date(2026, 9, 1), last_seen=date(2026, 9, 1),
    )
    monkeypatch.setattr(block_c_pipeline.fl_store_mod, "load_facts", lambda vertical, entity: [fact] if entity is None else [])
    monkeypatch.setattr(block_c_pipeline.block_a_pipeline_mod, "_resolve_fact_library_entity", lambda vertical, niche_config: None)

    block_a = _make_synthetic_block_a()
    block_a.a6_csm = A.FlexibleSection(available=True, data={"competitors": [{
        "competitor_name": "Metaratings",
        "body_text": "Минимальный депозит в БК составляет 500 рублей для новых игроков.",
    }]})
    block_b = _make_synthetic_block_b()

    lead_client = StubLeadWriterClient(draft=LeadDraft(
        text="Промокод бетбум даёт фрибет до 10000 рублей за регистрацию.",
        numbers_count=1, brands_count=1,
        title_draft="Промокод бетбум 2026: фрибет 10000 рублей за регистрацию сейчас",
        h1_draft="Промокод бетбум: как получить фрибет",
        meta_description_draft="Актуальный промокод бетбум — фрибет до 10000 рублей за регистрацию в БК, "
        "проверено редакцией сайта проекта.",
    ))
    passage_client = StubPassageWriterClient(default_draft=PassageDraft(
        text="Промокод бетбум начисляет фрибет 10000 рублей новым игрокам при регистрации.",
        includes_hook=True,
    ))
    auditor_client = StubPassageAuditorClient(
        default_result=SemanticAuditResult(hook_present=True, hook_quality_ok=True, naturalness_ok=True)
    )

    block_c_pipeline.run_block_c(
        page_slug="/bk/betboom/promokod/", block_a=block_a, block_b=block_b,
        lead_writer=lead_client, passage_writer=passage_client, passage_auditor=auditor_client,
    )

    kw = passage_client.kwargs_by_heading["Что такое промокод бетбум"]
    assert kw["opposition_hints"]
    assert "минимальный депозит" in kw["opposition_hints"][0]
    assert "100" in kw["opposition_hints"][0] and "500" in kw["opposition_hints"][0]


def test_passage_writer_receives_homonym_hints_for_betting_vertical():
    """2.4 (план внедрения legalbet-skill): library/betting/homonyms.yaml
    доезжает до write_passage(homonym_hints=...) для ниши 'беттинг'."""
    block_a = _make_synthetic_block_a()  # niche.vertical="беттинг" -> слаг "betting"
    block_b = _make_synthetic_block_b()

    lead_client = StubLeadWriterClient(draft=LeadDraft(
        text="Промокод бетбум даёт фрибет до 10000 рублей за регистрацию.",
        numbers_count=1, brands_count=1,
        title_draft="Промокод бетбум 2026: фрибет 10000 рублей за регистрацию сейчас",
        h1_draft="Промокод бетбум: как получить фрибет",
        meta_description_draft="Актуальный промокод бетбум — фрибет до 10000 рублей за регистрацию в БК, "
        "проверено редакцией сайта проекта.",
    ))
    passage_client = StubPassageWriterClient(default_draft=PassageDraft(
        text="Промокод бетбум начисляет фрибет 10000 рублей новым игрокам при регистрации.",
        includes_hook=True,
    ))
    auditor_client = StubPassageAuditorClient(
        default_result=SemanticAuditResult(hook_present=True, hook_quality_ok=True, naturalness_ok=True)
    )

    block_c_pipeline.run_block_c(
        page_slug="/bk/betboom/promokod/", block_a=block_a, block_b=block_b,
        lead_writer=lead_client, passage_writer=passage_client, passage_auditor=auditor_client,
    )

    kw = passage_client.kwargs_by_heading["Что такое промокод бетбум"]
    assert kw["homonym_hints"]
    assert "депозит" in kw["homonym_hints"]


def test_passage_writer_receives_brand_spelling_for_betting_vertical():
    """
    2026-09-26 (реальный прогон legalbet_freebet_bez_depozita): редактор нашёл
    разнобой Fonbet/Фонбет, Leon/Леон в одной статье — каждый пассаж пишется в
    изоляции и сам выбирает алфавит. library/betting/brand_names.yaml теперь
    должен доезжать до write_passage(brand_spelling=...), как и homonym_hints.
    """
    block_a = _make_synthetic_block_a()  # niche.vertical="беттинг" -> слаг "betting"
    block_b = _make_synthetic_block_b()

    lead_client = StubLeadWriterClient(draft=LeadDraft(
        text="Промокод бетбум даёт фрибет до 10000 рублей за регистрацию.",
        numbers_count=1, brands_count=1,
        title_draft="Промокод бетбум 2026: фрибет 10000 рублей за регистрацию сейчас",
        h1_draft="Промокод бетбум: как получить фрибет",
        meta_description_draft="Актуальный промокод бетбум — фрибет до 10000 рублей за регистрацию в БК, "
        "проверено редакцией сайта проекта.",
    ))
    passage_client = StubPassageWriterClient(default_draft=PassageDraft(
        text="Промокод бетбум начисляет фрибет 10000 рублей новым игрокам при регистрации.",
        includes_hook=True,
    ))
    auditor_client = StubPassageAuditorClient(
        default_result=SemanticAuditResult(hook_present=True, hook_quality_ok=True, naturalness_ok=True)
    )

    block_c_pipeline.run_block_c(
        page_slug="/bk/betboom/promokod/", block_a=block_a, block_b=block_b,
        lead_writer=lead_client, passage_writer=passage_client, passage_auditor=auditor_client,
    )

    kw = passage_client.kwargs_by_heading["Что такое промокод бетбум"]
    assert kw["brand_spelling"]
    assert kw["brand_spelling"].get("fonbet") == "Fonbet"


def test_build_passage_user_content_renders_brand_spelling_block():
    content = passage_writer_agent_mod.build_passage_user_content(
        heading="Что такое фрибет", formula=None, gsc_axis_name=None, gsc_axis_keywords=[],
        vertex_hints=[], key_facts=[], is_top3_by_impr=False,
        brand_spelling={"fonbet": "Fonbet", "leon": "Leon"},
    )
    assert "Fonbet" in content and "Leon" in content
    assert "ТОЧНО в этом написании" in content


def test_planned_triplet_hints_from_block_a_does_not_fake_pair_predicate_and_object():
    """
    1.9: _planned_triplet_hints_from_block_a должна отдавать предикаты и объекты
    РАЗДЕЛЬНО (частотные списки из predicate_extractor.py не выровнены попарно,
    zip() по индексу выдал бы случайное совпадение за факт) — регрессионный тест
    на конкретную формулировку, не только на непустой результат.
    """
    block_a = _make_synthetic_block_a()
    block_a.a9_predicate_map = A.FlexibleSection(available=True, data={"entries": [
        {
            "vertex": "промокод бетбум",
            "top_predicates": [{"predicate": "начисляет", "count": 9}, {"predicate": "активирует", "count": 4}],
            "top_objects": ["фрибет", "бонус"],
        },
        {"vertex": "вершина без данных", "top_predicates": [], "top_objects": []},
    ]})

    hints = block_c_pipeline._planned_triplet_hints_from_block_a(block_a)

    assert len(hints) == 1  # пустая вершина отфильтрована
    assert hints[0].startswith("промокод бетбум — ")
    assert "начисляет" in hints[0] and "активирует" in hints[0]
    assert "фрибет" in hints[0] and "бонус" in hints[0]
    # никакого "начисляет — фрибет"-стиля зип-пары — предикаты и объекты в разных сегментах строки
    assert "начисляет — фрибет" not in hints[0]


def test_planned_triplet_hints_from_block_a_empty_when_section_unavailable():
    block_a = _make_synthetic_block_a()  # a9_predicate_map не задана -> available=False по умолчанию
    assert block_c_pipeline._planned_triplet_hints_from_block_a(block_a) == []


def test_key_facts_from_block_a_default_limit_covers_more_than_old_20():
    """
    2026-09-25: лимит был 20 — на hub-страницах (много брендов в a5_pfs) это
    обрезало пул почти целиком общими юридическими фактами, специфика по
    конкретным букмекерам не доезжала до писателя вообще (реальная находка —
    повтор одних и тех же ~15 тезисов по 3-7 разделам). Регрессионный тест на
    то, что дефолт реально подняли, не просто задокументировали намерение.
    """
    block_a = _make_synthetic_block_a()
    block_a.a5_pfs = A.FlexibleSection(available=True, data={
        "rows": [{"parameter": f"Параметр {i}", "value": f"значение{i}"} for i in range(50)]
    })
    facts = block_c_pipeline._key_facts_from_block_a(block_a)
    assert len(facts) == 50  # все 50 вошли, не обрезано на 20


def test_key_facts_from_block_a_marks_niche_generic_scope():
    """
    2026-09-28, реальный прогон legalbet_promokod_baltbet: PfsRow.scope=niche_generic
    (общий факт ниши, не про конкретный бренд) должен явно помечаться в тексте
    key_facts — иначе writer не отличит его от entity-факта и честно припишет
    бренду страницы то, что не подтверждено именно для него.
    """
    block_a = _make_synthetic_block_a()
    block_a.a5_pfs = A.FlexibleSection(available=True, data={
        "rows": [
            {"parameter": "Мин. депозит", "value": "10 ₽", "scope": "entity"},
            {"parameter": "Окно для первого депозита", "value": "7-30 дней", "scope": "niche_generic"},
        ]
    })
    facts = block_c_pipeline._key_facts_from_block_a(block_a)
    assert "Мин. депозит: 10 ₽" in facts
    assert "[общее по нише, не подтверждено для бренда] Окно для первого депозита: 7-30 дней" in facts


# ---------------------------------------------------------------------------
# 2026-09-25: реальные баги, найденные на прогоне legalbet_freebet_bez_depozita
# (аудит пайплайна) — порядок 5.1f/5.1h vs baseline и обход анти-повтора для
# структурных/baseline-секций.
# ---------------------------------------------------------------------------


def _make_block_b_with_structural_and_baseline() -> "B.BlockBArtifact":
    skeleton = [
        B.SkeletonRow(
            number=1, heading="Что такое промокод бетбум", role=B.SkeletonSectionRole.CONTENT,
            gsc_axis_ref="промокод бетбум", formula=B.PassageFormula.F2, impr_pct=35.0,
        ),
        B.SkeletonRow(number=2, heading="Сравнение промокода бетбум с другими", role=B.SkeletonSectionRole.PRODUCT_COMPARISON),
    ]
    return B.BlockBArtifact(
        meta=B.ArtifactMeta(page_slug="/bk/betboom/promokod/", block=B.PipelineBlock.B),
        skeleton=skeleton,
        validation=B.SkeletonMatrixValidation(v4_structural_balance=B.V4StructuralBalance(
            definitional_count=1, catalog_with_f7_table_count=0, procedural_count=0,
            conditional_count=0, keep_conversion_count=0, niche_differentiator_count=0,
        )),
        baseline_sections=[
            B.BaselineSectionEntry(
                section_type=B.BaselineSectionType.METHODOLOGY, heading="Методология проверки", is_present=True,
            ),
        ],
    )


def test_structural_sections_come_before_non_faq_baseline_in_output_order():
    """
    rules/block_b_rules.md:99-100: content-H2 -> 5.1f -> 5.1h -> FAQ ->
    Методология -> Отв.игра -> Источники. Найденный баг: код строил
    baseline_sections в обратном порядке (Методология раньше Сравнения) —
    на реальной странице сравнение/плюсы-минусы оказывались ПОСЛЕ
    дисклеймера/источников. _assemble_html_body рендерит block_c.baseline_
    sections буквально в этом list-порядке, так что порядок здесь и есть
    порядок на опубликованной странице.
    """
    block_a = _make_synthetic_block_a()
    block_b = _make_block_b_with_structural_and_baseline()

    lead_client = StubLeadWriterClient(draft=LeadDraft(
        text="Промокод бетбум даёт фрибет до 10000 рублей за регистрацию.",
        numbers_count=1, brands_count=1,
        title_draft="Промокод бетбум 2026: фрибет 10000 рублей за регистрацию сейчас",
        h1_draft="Промокод бетбум: как получить фрибет",
        meta_description_draft="Актуальный промокод бетбум — фрибет до 10000 рублей за регистрацию в БК, "
        "проверено редакцией сайта проекта.",
    ))
    passage_client = StubPassageWriterClient(default_draft=PassageDraft(
        text="Промокод бетбум начисляет фрибет 10000 рублей новым игрокам при регистрации.",
        includes_hook=True,
    ))
    auditor_client = StubPassageAuditorClient(
        default_result=SemanticAuditResult(hook_present=True, hook_quality_ok=True, naturalness_ok=True)
    )

    artifact = block_c_pipeline.run_block_c(
        page_slug="/bk/betboom/promokod/", block_a=block_a, block_b=block_b,
        lead_writer=lead_client, passage_writer=passage_client, passage_auditor=auditor_client,
    )[0]

    section_types = [b.section_type for b in artifact.baseline_sections]
    assert section_types.index("Сравнение промокода бетбум с другими") < section_types.index("Методология проверки")


def test_structural_and_baseline_sections_use_deduped_facts_not_full_pool():
    """
    Найденный баг: _write_sectionless передавал key_facts=key_facts (весь
    непрофильтрованный пул) в обход _facts_for/_pick_unassigned (least-used-
    first + подтверждение консенсусом конкурентов), которым пользуются
    content-H2/FAQ — структурные/baseline-секции могли независимо "открыть"
    те же самые заметные факты без дедупликации с остальным текстом.
    """
    block_a = _make_synthetic_block_a()
    block_a.a5_pfs = A.FlexibleSection(available=True, data={
        "rows": [{"parameter": f"Параметр{i}", "value": f"значение{i}"} for i in range(10)]
    })
    # Все 10 фактов подтверждены >=2 конкурентами -> все проходят фильтр
    # _confirmed_by_competitors и реально доступны _pick_unassigned как кандидаты.
    body = " ".join(f"параметр{i}: значение{i}" for i in range(10))
    block_a.a6_csm = A.FlexibleSection(available=True, data={"competitors": [
        {"competitor_name": "Fonbet", "body_text": body},
        {"competitor_name": "Winline", "body_text": body},
    ]})
    block_b = _make_block_b_with_structural_and_baseline()

    lead_client = StubLeadWriterClient(draft=LeadDraft(
        text="Промокод бетбум даёт фрибет до 10000 рублей за регистрацию.",
        numbers_count=1, brands_count=1,
        title_draft="Промокод бетбум 2026: фрибет 10000 рублей за регистрацию сейчас",
        h1_draft="Промокод бетбум: как получить фрибет",
        meta_description_draft="Актуальный промокод бетбум — фрибет до 10000 рублей за регистрацию в БК, "
        "проверено редакцией сайта проекта.",
    ))
    passage_client = StubPassageWriterClient(default_draft=PassageDraft(
        text="Промокод бетбум начисляет фрибет 10000 рублей новым игрокам при регистрации.",
        includes_hook=True,
    ))
    auditor_client = StubPassageAuditorClient(
        default_result=SemanticAuditResult(hook_present=True, hook_quality_ok=True, naturalness_ok=True)
    )

    block_c_pipeline.run_block_c(
        page_slug="/bk/betboom/promokod/", block_a=block_a, block_b=block_b,
        lead_writer=lead_client, passage_writer=passage_client, passage_auditor=auditor_client,
    )

    kw = passage_client.kwargs_by_heading["Методология проверки"]
    assert len(kw["key_facts"]) <= 3  # _facts_for(None) -> _pick_unassigned(3), не все 10


def test_discontinued_entities_from_block_a_detects_status_markers():
    """
    2026-09-27 (реальный прогон legalbet_freebet_bez_depozita, повторяется с
    начала сессии): Tennisi числится "прекратившей приём ставок" в одной строке
    a5_pfs, но без явного механизма это не мешает другим разделам включить её
    как живой вариант в свою таблицу — прямая фактическая нестыковка.
    """
    block_a = _make_synthetic_block_a()
    block_a.a5_pfs = A.FlexibleSection(available=True, data={"rows": [
        {"parameter": "Tennisi — Статус работы", "value": "прекратила приём ставок с 01.09.2026"},
        {"parameter": "Fonbet — Год основания", "value": "1994"},
        {"parameter": "Балтбет — Статус работы", "value": "лицензия отозвана регулятором"},
    ]})
    result = block_c_pipeline._discontinued_entities_from_block_a(block_a)
    assert set(result.keys()) == {"Tennisi", "Балтбет"}
    assert result["Tennisi"] == "Tennisi — Статус работы: прекратила приём ставок с 01.09.2026"


def test_discontinued_entity_excluded_from_do_not_say_only_where_not_owned():
    """Раздел, которому факт о прекращении назначен явно (must_use_facts), должен
    иметь право его упомянуть — do_not_say должен исключать его именно там, а не
    везде без разбора."""
    block_a = _make_synthetic_block_a()
    block_a.a5_pfs = A.FlexibleSection(available=True, data={"rows": [
        {"parameter": "Tennisi — Статус работы", "value": "прекратила приём ставок с 01.09.2026"},
    ]})
    block_b = _make_synthetic_block_b()
    block_b.skeleton[0].must_use_facts = ["Tennisi — Статус работы: прекратила приём ставок с 01.09.2026"]

    lead_client = StubLeadWriterClient(draft=LeadDraft(
        text="Промокод бетбум даёт фрибет до 10000 рублей за регистрацию.",
        numbers_count=1, brands_count=1,
        title_draft="Промокод бетбум 2026: фрибет 10000 рублей за регистрацию сейчас",
        h1_draft="Промокод бетбум: как получить фрибет",
        meta_description_draft="Актуальный промокод бетбум — фрибет до 10000 рублей за регистрацию в БК, "
        "проверено редакцией сайта проекта.",
    ))
    passage_client = StubPassageWriterClient(default_draft=PassageDraft(
        text="Промокод бетбум начисляет фрибет 10000 рублей новым игрокам при регистрации.",
        includes_hook=True,
    ))
    auditor_client = StubPassageAuditorClient(
        default_result=SemanticAuditResult(hook_present=True, hook_quality_ok=True, naturalness_ok=True)
    )

    block_c_pipeline.run_block_c(
        page_slug="/bk/betboom/promokod/", block_a=block_a, block_b=block_b,
        lead_writer=lead_client, passage_writer=passage_client, passage_auditor=auditor_client,
    )
    kw = passage_client.kwargs_by_heading["Что такое промокод бетбум"]
    assert "Tennisi" not in kw["do_not_say"], "владелец факта не должен получать запрет на упоминание бренда"


def test_other_discontinued_entity_facts_dropped_from_must_use_facts():
    """
    2026-09-27 (реальный прогон legalbet_freebet_bez_depozita): outline_builder не
    знает про "прекратил работу" и спокойно назначил ДРУГОЙ факт про Tennisi
    (минимальный депозит) заголовку — do_not_say просил не упоминать Tennisi, но
    key_facts прямо требовал его включить: конфликт, на практике выигрывал
    key_facts. Такой факт должен быть выброшен из must_use_facts ДО конфликта.
    """
    block_a = _make_synthetic_block_a()
    block_a.a5_pfs = A.FlexibleSection(available=True, data={"rows": [
        {"parameter": "Tennisi — Статус работы", "value": "прекратила приём ставок с 01.09.2026"},
    ]})
    block_b = _make_synthetic_block_b()
    block_b.skeleton[0].must_use_facts = ["Tennisi — Минимальный депозит: 10-300 ₽"]

    lead_client = StubLeadWriterClient(draft=LeadDraft(
        text="Промокод бетбум даёт фрибет до 10000 рублей за регистрацию.",
        numbers_count=1, brands_count=1,
        title_draft="Промокод бетбум 2026: фрибет 10000 рублей за регистрацию сейчас",
        h1_draft="Промокод бетбум: как получить фрибет",
        meta_description_draft="Актуальный промокод бетбум — фрибет до 10000 рублей за регистрацию в БК, "
        "проверено редакцией сайта проекта.",
    ))
    passage_client = StubPassageWriterClient(default_draft=PassageDraft(
        text="Промокод бетбум начисляет фрибет 10000 рублей новым игрокам при регистрации.",
        includes_hook=True,
    ))
    auditor_client = StubPassageAuditorClient(
        default_result=SemanticAuditResult(hook_present=True, hook_quality_ok=True, naturalness_ok=True)
    )

    block_c_pipeline.run_block_c(
        page_slug="/bk/betboom/promokod/", block_a=block_a, block_b=block_b,
        lead_writer=lead_client, passage_writer=passage_client, passage_auditor=auditor_client,
    )
    kw = passage_client.kwargs_by_heading["Что такое промокод бетбум"]
    assert not any("Tennisi" in f for f in kw["key_facts"]), (
        "неотносящийся к статусу факт про прекратившую работу сущность не должен попасть в key_facts"
    )
    assert "Tennisi" in kw["do_not_say"]


def test_osl_facts_from_block_a_matches_source_url_not_confidence():
    """
    2026-09-25: OSL-исключение из консенсус-фильтра должно определяться по
    source_url на official_source_domain ЭТОГО прогона, не по внутреннему
    PfsRow.confidence fact_library (на реальных данных даже цитата закона
    получала confidence=0.9, а source_url на legalbet.ru был у большинства строк).
    """
    block_a = _make_synthetic_block_a()
    block_a.a5_pfs = A.FlexibleSection(available=True, data={"rows": [
        {"parameter": "Гарантия", "value": "500 000 000 ₽", "source_url": "https://legalbet.ru/zakony/", "confidence": 0.9},
        {"parameter": "Кэшаут", "value": "да", "source_url": "https://metaratings.ru/x/", "confidence": 1.0},
    ]})

    osl = block_c_pipeline._osl_facts_from_block_a(block_a, "legalbet.ru")
    assert osl == {"Гарантия: 500 000 000 ₽"}  # source_url на legalbet.ru, не confidence


def test_osl_facts_from_block_a_empty_without_official_source_domain():
    block_a = _make_synthetic_block_a()
    block_a.a5_pfs = A.FlexibleSection(available=True, data={"rows": [
        {"parameter": "Гарантия", "value": "500 000 000 ₽", "source_url": "https://legalbet.ru/zakony/"},
    ]})
    assert block_c_pipeline._osl_facts_from_block_a(block_a, None) == set()


def test_osl_facts_bypass_competitor_consensus_requirement():
    """
    Факт с source_url на official_source_domain должен попадать в filler-пул
    БЕЗ подтверждения конкурентами (в отличие от обычных SERP-3+/SERP-1-2 фактов,
    которым по-прежнему нужно >=2 конкурента — regression-покрытие уже есть в
    test_structural_and_baseline_sections_use_deduped_facts_not_full_pool).
    """
    block_a = _make_synthetic_block_a()
    block_a.a5_pfs = A.FlexibleSection(available=True, data={"rows": [
        {"parameter": "Гарантия", "value": "500 000 000 ₽", "source_url": "https://legalbet.ru/zakony/"},
    ]})
    block_a.a6_csm = A.FlexibleSection(available=True, data={"competitors": []})  # ни одного конкурента
    block_b = _make_block_b_with_structural_and_baseline()

    lead_client = StubLeadWriterClient(draft=LeadDraft(
        text="Промокод бетбум даёт фрибет до 10000 рублей за регистрацию.",
        numbers_count=1, brands_count=1,
        title_draft="Промокод бетбум 2026: фрибет 10000 рублей за регистрацию сейчас",
        h1_draft="Промокод бетбум: как получить фрибет",
        meta_description_draft="Актуальный промокод бетбум — фрибет до 10000 рублей за регистрацию в БК, "
        "проверено редакцией сайта проекта.",
    ))
    passage_client = StubPassageWriterClient(default_draft=PassageDraft(
        text="Промокод бетбум начисляет фрибет 10000 рублей новым игрокам при регистрации.",
        includes_hook=True,
    ))
    auditor_client = StubPassageAuditorClient(
        default_result=SemanticAuditResult(hook_present=True, hook_quality_ok=True, naturalness_ok=True)
    )

    block_c_pipeline.build_block_c_artifact(
        page_slug="/bk/betboom/promokod/", block_a=block_a, block_b=block_b,
        lead_writer=lead_client, passage_writer=passage_client, passage_auditor=auditor_client,
        official_source_domain="legalbet.ru",
    )

    kw = passage_client.kwargs_by_heading["Методология проверки"]
    assert kw["key_facts"] == ["Гарантия: 500 000 000 ₽"]  # прошёл без единого конкурента


def test_passage_writer_receives_triplet_hints_from_predicate_map():
    """
    1.9: писатель получает триплет-кандидаты ДО генерации, не только Block D
    извлекает их ПОСЛЕ — a9_predicate_map доезжает до write_passage(triplet_hints=...).
    """
    block_a = _make_synthetic_block_a()
    block_a.a9_predicate_map = A.FlexibleSection(available=True, data={"entries": [
        {
            "vertex": "промокод бетбум",
            "top_predicates": [{"predicate": "начисляет", "count": 9}],
            "top_objects": ["фрибет"],
        },
    ]})
    block_b = _make_synthetic_block_b()

    lead_client = StubLeadWriterClient(draft=LeadDraft(
        text="Промокод бетбум даёт фрибет до 10000 рублей за регистрацию.",
        numbers_count=1, brands_count=1,
        title_draft="Промокод бетбум 2026: фрибет 10000 рублей за регистрацию сейчас",
        h1_draft="Промокод бетбум: как получить фрибет",
        meta_description_draft="Актуальный промокод бетбум — фрибет до 10000 рублей за регистрацию в БК, "
        "проверено редакцией сайта проекта.",
    ))
    passage_client = StubPassageWriterClient(default_draft=PassageDraft(
        text="Промокод бетбум начисляет фрибет 10000 рублей новым игрокам при регистрации.",
        includes_hook=True,
    ))
    auditor_client = StubPassageAuditorClient(
        default_result=SemanticAuditResult(hook_present=True, hook_quality_ok=True, naturalness_ok=True)
    )

    block_c_pipeline.run_block_c(
        page_slug="/bk/betboom/promokod/", block_a=block_a, block_b=block_b,
        lead_writer=lead_client, passage_writer=passage_client, passage_auditor=auditor_client,
    )

    kw = passage_client.kwargs_by_heading["Что такое промокод бетбум"]
    assert kw["triplet_hints"] and "промокод бетбум" in kw["triplet_hints"][0]
    assert "начисляет" in kw["triplet_hints"][0]


def test_plan_real_triplets_by_heading_calls_generator_on_competitor_excerpt():
    """
    2026-09-25, по прямому запросу оператора (легалбетовский протокол формирует
    триплеты ДО текста той же методологией, что использует финальное извлечение):
    _plan_real_triplets_by_heading должна найти фрагмент конкурента по оси H2
    (passage_context.build_competitor_excerpts) и прогнать его через
    triplet_generator — тот же клиент/схему, что Block D.
    """
    block_a = _make_synthetic_block_a()
    block_a.a6_csm = A.FlexibleSection(available=True, data={"competitors": [{
        "competitor_name": "Metaratings",
        "body_text": "Промокод бетбум начисляет фрибет 10000 рублей новым игрокам при регистрации.",
        "headings": [{"heading_text": "Промокод бетбум", "level": 2,
                      "heading_class": "SEMANTIC", "mapped_axis": "промокод бетбум"}],
    }]})
    block_b = _make_synthetic_block_b()
    content_rows = [r for r in block_b.skeleton if r.role == B.SkeletonSectionRole.CONTENT]

    triplet_client = StubTripletGeneratorClient(
        default_batch=TripletDraftBatch(triplets=[
            TripletDraft(
                subject="промокод бетбум", canonical_entity="промокод бетбум",
                predicate="начисляет", object="фрибет 10000 рублей",
                triplet_type="MECHANICS", ps=8, entity_confidence=8, mention_confidence=8,
                sentiment_polarity="neutral", ud_pattern="nsubj + obj",
                best_realization_form="промокод бетбум начисляет фрибет 10000 рублей",
                provenance_text_span="Промокод бетбум начисляет фрибет 10000 рублей",
            ),
            TripletDraft(
                subject="промокод бетбум", canonical_entity="промокод бетбум",
                predicate="требует", object="регистрацию",
                triplet_type="CONSTRAINT", ps=6, entity_confidence=7, mention_confidence=7,
                sentiment_polarity="neutral", ud_pattern="nsubj + obj",
                best_realization_form="промокод бетбум требует регистрацию",
                provenance_text_span="новым игрокам при регистрации",
            ),
        ])
    )

    hints_by_heading = block_c_pipeline._plan_real_triplets_by_heading(
        block_a=block_a, content_rows=content_rows, main_entity="промокод бетбум",
        triplet_generator=triplet_client,
    )

    assert triplet_client.calls == ["Что такое промокод бетбум"]  # реально вызван, не пропущен
    assert hints_by_heading["Что такое промокод бетбум"] == [
        "промокод бетбум — начисляет — фрибет 10000 рублей",
        "промокод бетбум — требует — регистрацию",
    ]


def test_plan_real_triplets_by_heading_empty_without_generator_or_excerpts():
    block_a = _make_synthetic_block_a()  # a6_csm недоступен -> нет фрагментов конкурентов
    block_b = _make_synthetic_block_b()
    content_rows = [r for r in block_b.skeleton if r.role == B.SkeletonSectionRole.CONTENT]

    assert block_c_pipeline._plan_real_triplets_by_heading(
        block_a=block_a, content_rows=content_rows, main_entity="x", triplet_generator=None,
    ) == {}

    triplet_client = StubTripletGeneratorClient()
    assert block_c_pipeline._plan_real_triplets_by_heading(
        block_a=block_a, content_rows=content_rows, main_entity="x", triplet_generator=triplet_client,
    ) == {}
    assert triplet_client.calls == []  # нет фрагментов -> клиент вообще не дёрнут


def test_passage_writer_receives_real_triplets_over_predicate_map_hints():
    """
    Реальные сформированные триплеты (новый шаг) должны перекрывать старые
    раздельные предикат/объект-списки (1.9) для того же заголовка, когда оба
    источника доступны — писатель получает лучший материал, не оба вперемешку.
    """
    block_a = _make_synthetic_block_a()
    block_a.a9_predicate_map = A.FlexibleSection(available=True, data={"entries": [
        {
            "vertex": "промокод бетбум",
            "top_predicates": [{"predicate": "активирует", "count": 4}],
            "top_objects": ["бонус"],
        },
    ]})
    block_a.a6_csm = A.FlexibleSection(available=True, data={"competitors": [{
        "competitor_name": "Metaratings",
        "body_text": "Промокод бетбум начисляет фрибет 10000 рублей новым игрокам при регистрации.",
        "headings": [{"heading_text": "Промокод бетбум", "level": 2,
                      "heading_class": "SEMANTIC", "mapped_axis": "промокод бетбум"}],
    }]})
    block_b = _make_synthetic_block_b()

    lead_client = StubLeadWriterClient(draft=LeadDraft(
        text="Промокод бетбум даёт фрибет до 10000 рублей за регистрацию.",
        numbers_count=1, brands_count=1,
        title_draft="Промокод бетбум 2026: фрибет 10000 рублей за регистрацию сейчас",
        h1_draft="Промокод бетбум: как получить фрибет",
        meta_description_draft="Актуальный промокод бетбум — фрибет до 10000 рублей за регистрацию в БК, "
        "проверено редакцией сайта проекта.",
    ))
    passage_client = StubPassageWriterClient(default_draft=PassageDraft(
        text="Промокод бетбум начисляет фрибет 10000 рублей новым игрокам при регистрации.",
        includes_hook=True,
    ))
    auditor_client = StubPassageAuditorClient(
        default_result=SemanticAuditResult(hook_present=True, hook_quality_ok=True, naturalness_ok=True)
    )
    triplet_client = StubTripletGeneratorClient(
        default_batch=TripletDraftBatch(triplets=[
            TripletDraft(
                subject="промокод бетбум", canonical_entity="промокод бетбум",
                predicate="начисляет", object="фрибет 10000 рублей",
                triplet_type="MECHANICS", ps=8, entity_confidence=8, mention_confidence=8,
                sentiment_polarity="neutral", ud_pattern="nsubj + obj",
                best_realization_form="промокод бетбум начисляет фрибет 10000 рублей",
                provenance_text_span="Промокод бетбум начисляет фрибет 10000 рублей",
            ),
            TripletDraft(
                subject="промокод бетбум", canonical_entity="промокод бетбум",
                predicate="требует", object="регистрацию",
                triplet_type="CONSTRAINT", ps=6, entity_confidence=7, mention_confidence=7,
                sentiment_polarity="neutral", ud_pattern="nsubj + obj",
                best_realization_form="промокод бетбум требует регистрацию",
                provenance_text_span="новым игрокам при регистрации",
            ),
        ])
    )

    block_c_pipeline.run_block_c(
        page_slug="/bk/betboom/promokod/", block_a=block_a, block_b=block_b,
        lead_writer=lead_client, passage_writer=passage_client, passage_auditor=auditor_client,
        triplet_generator=triplet_client,
    )

    kw = passage_client.kwargs_by_heading["Что такое промокод бетбум"]
    assert kw["triplet_hints"] == [
        "промокод бетбум — начисляет — фрибет 10000 рублей",
        "промокод бетбум — требует — регистрацию",
    ]
    assert "активирует" not in kw["triplet_hints"][0]  # старые предикат/объект-хинты (1.9) перекрыты


def test_triplet_hints_prompt_distinguishes_real_triplets_from_word_list_hints():
    """
    2026-09-25: до этой правки промпт для ЛЮБОГО triplet_hints говорил "не готовые
    факты, число бери только из Проверенных фактов" — верно для старого формата
    1.9 (Вершина — частые связи...), но после _plan_real_triplets_by_heading
    (тот же день) в списке появляются НАСТОЯЩИЕ триплеты "Субъект — предикат —
    Объект" с реальным числом, и старая формулировка заставляла писателя не
    доверять им. Промпт должен явно различать оба формата.
    """
    content = passage_writer_agent_mod.build_passage_user_content(
        heading="H2", formula=None, gsc_axis_name=None, gsc_axis_keywords=[],
        vertex_hints=[], key_facts=[], is_top3_by_impr=False,
        triplet_hints=["Бет-М — начисляет — фрибет 10000 рублей"],
    )
    assert "Субъект — предикат — Объект" in content  # объясняет формат настоящих триплетов
    assert "можно использовать как есть, включая число" in content
    assert "Бет-М — начисляет — фрибет 10000 рублей" in content


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
