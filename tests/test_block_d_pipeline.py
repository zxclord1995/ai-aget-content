"""
Тесты Этапа 6 ТЗ: predicate_validator.py (словарь 3.6), hallucination_audit.py
(Verified_Source против PFS, 3.11), mention_channels.py (3.5) — плюс полный проход
block_a.json -> block_b.json -> block_c.json -> block_d.json -> gate D->E, включая
на РЕАЛЬНЫХ данных проекта.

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
from agents.block_a import collector_competitors as CC  # noqa: E402
from agents.block_a import pipeline as block_a_pipeline  # noqa: E402
from agents.block_b import skeleton_builder_agent as SBA  # noqa: E402
from agents.block_b import outline_builder_agent as OBA  # noqa: E402
from agents.block_b import pipeline as block_b_pipeline  # noqa: E402
from agents.block_c.lead_writer_agent import StubLeadWriterClient, LeadDraft  # noqa: E402
from agents.block_c.passage_writer_agent import StubPassageWriterClient, PassageDraft  # noqa: E402
from agents.block_c.passage_auditor_agent import StubPassageAuditorClient, SemanticAuditResult  # noqa: E402
from agents.block_c import pipeline as block_c_pipeline  # noqa: E402
from agents.block_d import hallucination_audit as HA  # noqa: E402
from agents.block_d import mention_channels as MC  # noqa: E402
from agents.block_d import predicate_validator as PV  # noqa: E402
from agents.block_d import pipeline as block_d_pipeline  # noqa: E402
from agents.block_d.triplet_generator_agent import (  # noqa: E402
    StubTripletGeneratorClient, TripletDraft, TripletDraftBatch,
)

from schemas import block_a as A  # noqa: E402
from schemas import block_b as B  # noqa: E402
from schemas import block_c as C  # noqa: E402
from schemas import block_d as D  # noqa: E402
from orchestrator.gates import GateStatus  # noqa: E402

GSC_EXPORT = _ROOT / "https___legalbet.ru_-Performance-on-Search-2026-07-27.xlsx"
SERP_EXPORT = _ROOT / "bbbold.xlsx"
COMPETITOR_PAGE = (
    _ROOT / "Промокод БетБум Июль 2026 — фрибет до 10000 ₽ при регистрации в БК BetBoom.mhtml"
)
REAL_FILES_AVAILABLE = GSC_EXPORT.exists() and SERP_EXPORT.exists() and COMPETITOR_PAGE.exists()


# ---------------------------------------------------------------------------
# predicate_validator.py — словарь 3.6
# ---------------------------------------------------------------------------


def test_validate_predicate_accepts_dictionary_word():
    normalized, valid = PV.validate_predicate("активирует")
    assert normalized == "активирует"
    assert valid is True


def test_validate_predicate_normalizes_spaces_before_checking():
    normalized, valid = PV.validate_predicate("не доступен для")
    assert normalized == "не_доступен_для"
    assert valid is True


def test_validate_predicate_rejects_out_of_dictionary_word():
    normalized, valid = PV.validate_predicate("похож_на")
    assert valid is False


def test_validate_predicate_geo_overlay_gated_by_flag():
    normalized, valid_without_geo = PV.validate_predicate("обслуживает", allow_geo_overlay=False)
    assert valid_without_geo is False
    _, valid_with_geo = PV.validate_predicate("обслуживает", allow_geo_overlay=True)
    assert valid_with_geo is True


# ---------------------------------------------------------------------------
# hallucination_audit.py — Verified_Source против PFS (3.11)
# ---------------------------------------------------------------------------


def test_needs_hallucination_check_true_for_numeric_object():
    assert HA.needs_hallucination_check(D.TripletType.PROPERTY, "промокод", "10000 рублей") is True


def test_needs_hallucination_check_true_for_named_definition():
    assert HA.needs_hallucination_check(D.TripletType.DEFINITION, "программа лояльности Афина", "программа") is True


def test_needs_hallucination_check_false_for_generic_mechanics():
    assert HA.needs_hallucination_check(D.TripletType.MECHANICS, "промокод", "активацию бонуса") is False


def test_compute_verified_source_osl_when_pfs_matches():
    pfs_rows = [{"parameter": "Сумма фрибета", "value": "10000 рублей"}]
    vs = HA.compute_verified_source(
        subject="Промокод", object_="фрибет 10000 рублей", triplet_type=D.TripletType.PROPERTY, pfs_rows=pfs_rows
    )
    assert vs.value == "OSL"


def test_compute_verified_source_osl_when_triplet_extracts_fragment_of_longer_pfs_sentence():
    """
    2026-09-17, реальный прогон: PFS-строка иногда сама — составное предложение
    ("Фрибет действителен 7 суток, коэффициент ставки до 3.00"), а triplet_generator
    по правилу 3.11 обязан вычленить только заявленное число/условие (object="до
    3.00"), не пересказывать всё предложение. matches_pfs проверял только "value
    ⊂ триплет" — длинная PFS-строка никогда не поместится в короткий object,
    буквально взятый из неё фрагмент уходил в UNVERIFIED. Теперь проверяется и
    обратное направление ("триплет ⊂ value", от 4 символов).
    """
    pfs_rows = [{"parameter": "Условия бонуса", "value": "Фрибет действителен 7 суток, коэффициент ставки до 3.00"}]
    vs = HA.compute_verified_source(
        subject="лимит коэффициента бонусного пари", object_="до 3.00",
        triplet_type=D.TripletType.PROPERTY, pfs_rows=pfs_rows,
    )
    assert vs.value == "OSL"


def test_compute_verified_source_osl_via_provenance_span_when_object_case_differs_from_pfs():
    """
    2026-09-21, реальный прогон betboom_promokod_v7: triplet_generator строит
    Subject/Object как грамматически цельный S-P-O ("Кэшаут" + "имеет" + ВИНИТЕЛЬНЫЙ
    падеж "комиссию БК 10-40%"), даже когда исходный пассаж уже дословно совпадает
    с PFS в ИМЕНИТЕЛЬНОМ падеже ("комиссия БК 10-40%"). matches_pfs(subject, object_)
    не находит совпадения из-за падежного окончания — но provenance_text_span
    (дословный кусок исходного текста, не переформулированный под S-P-O) совпадает
    буквально, и должен спасти верный факт от UNVERIFIED.
    """
    pfs_rows = [{"parameter": "Что такое кэшаут (выкуп ставки)",
                 "value": "продажа пари до окончания события; комиссия БК 10-40%"}]
    vs = HA.compute_verified_source(
        subject="Кэшаут", object_="комиссию БК 10-40%", triplet_type=D.TripletType.PROPERTY, pfs_rows=pfs_rows,
        provenance_text_span="Кэшаут — это продажа пари до окончания события; комиссия БК 10-40%.",
    )
    assert vs.value == "OSL"


def test_compute_verified_source_unverified_when_provenance_span_also_does_not_match():
    """Provenance_text_span — дополнительный проход, не дыра: если и он не совпадает
    с PFS буквально, факт остаётся UNVERIFIED, как раньше."""
    pfs_rows = [{"parameter": "Что такое кэшаут (выкуп ставки)", "value": "комиссия БК 10-40%"}]
    vs = HA.compute_verified_source(
        subject="Кэшаут", object_="комиссию 50%", triplet_type=D.TripletType.PROPERTY, pfs_rows=pfs_rows,
        provenance_text_span="За кэшаут удерживается совершенно другая комиссия.",
    )
    assert vs.value == "UNVERIFIED"


def test_compute_verified_source_unverified_when_no_pfs_match():
    """
    Реальный сценарий галлюцинации из мастер-промпта (3.11): программа лояльности
    «Афина» не существует у Фонбет и отсутствует в PFS — должна остаться UNVERIFIED,
    а не быть тихо принятой.
    """
    pfs_rows = [{"parameter": "Программа лояльности", "value": "VIP-кэшбэк"}]
    vs = HA.compute_verified_source(
        subject="программа лояльности Афина", object_="бонусная программа",
        triplet_type=D.TripletType.DEFINITION, pfs_rows=pfs_rows,
    )
    assert vs.value == "UNVERIFIED"


def test_compute_verified_source_own_for_non_checkable_claim():
    vs = HA.compute_verified_source(
        subject="промокод", object_="активацию бонуса", triplet_type=D.TripletType.MECHANICS, pfs_rows=[]
    )
    assert vs.value == "OWN"


def test_count_competitor_mentions_counts_literal_case_insensitive_matches():
    bodies = ["Фрибет 10000 рублей за регистрацию.", "У нас ФРИБЕТ 10000 РУБЛЕЙ.", "Ничего похожего тут нет."]
    assert HA.count_competitor_mentions("фрибет 10000 рублей", bodies) == 2


def test_compute_verified_source_serp_3_plus_when_found_in_3_competitor_bodies():
    """Нет в PFS, но факт буквально встречается в body_text 3 конкурентов — SERP-3+, не UNVERIFIED."""
    bodies = [
        "Фрибет 5000 рублей доступен новым игрокам.",
        "У нас фрибет 5000 рублей за регистрацию.",
        "Фрибет 5000 рублей — акция месяца.",
    ]
    vs = HA.compute_verified_source(
        subject="Промокод", object_="фрибет 5000 рублей", triplet_type=D.TripletType.PROPERTY,
        pfs_rows=[], competitor_body_texts=bodies,
    )
    assert vs.value == "SERP-3+"


def test_compute_verified_source_serp_1_2_when_found_in_1_or_2_competitor_bodies():
    bodies = ["Фрибет 5000 рублей доступен новым игрокам.", "Ничего похожего тут нет."]
    vs = HA.compute_verified_source(
        subject="Промокод", object_="фрибет 5000 рублей", triplet_type=D.TripletType.PROPERTY,
        pfs_rows=[], competitor_body_texts=bodies,
    )
    assert vs.value == "SERP-1-2"


def test_compute_verified_source_unverified_when_absent_from_pfs_and_competitors():
    vs = HA.compute_verified_source(
        subject="Промокод", object_="фрибет 999999 рублей", triplet_type=D.TripletType.PROPERTY,
        pfs_rows=[], competitor_body_texts=["Ничего похожего тут нет."],
    )
    assert vs.value == "UNVERIFIED"


# ---------------------------------------------------------------------------
# find_text_claims / compute_verified_source_for_text / find_inconsistent_counts
# (2026-09-21, "есть странные расхождения в тексте, не только триплеты") —
# правило 3.11 применённое к сырому тексту пассажа целиком, не только к 2-4
# фактам, которые triplet_generator сам решил оформить как триплет.
# ---------------------------------------------------------------------------


def test_find_text_claims_extracts_money_amounts():
    text = "Фрибет до 10 000 ₽ и бонус 500 000 000 ₽ гарантии."
    claims = HA.find_text_claims(text)
    assert "10 000 ₽" in claims
    assert "500 000 000 ₽" in claims


def test_find_text_claims_extracts_risk_noun_counts():
    text = "На странице собраны промокоды 17 букмекеров России."
    claims = HA.find_text_claims(text)
    assert any("17" in c and "букмекеров" in c for c in claims)


def test_find_text_claims_ignores_bare_years():
    """Реальный прогон legalbet_vse_promokodi (2026-09-21): 'На июль 2026 года промокод
    бетбум существует...' ложно матчился как 'число + риск-слово' до фикса — год не
    должен считаться количеством сущностей."""
    text = "На июль 2026 года промокод бетбум существует в нескольких вариантах."
    claims = HA.find_text_claims(text)
    assert not any("2026" in c for c in claims)


def test_find_text_claims_ignores_counts_without_risk_noun():
    text = "Из 5 шагов регистрации только 2 требуют подтверждения."
    assert HA.find_text_claims(text) == []


def test_compute_verified_source_for_text_osl_when_pfs_matches():
    vs = HA.compute_verified_source_for_text(
        "500 000 000 ₽", pfs_rows=[{"parameter": "Банковская гарантия", "value": "500 000 000 ₽"}],
    )
    assert vs.value == "OSL"


def test_compute_verified_source_for_text_unverified_when_nowhere():
    vs = HA.compute_verified_source_for_text(
        "17 букмекеров", pfs_rows=[], competitor_body_texts=["Ничего похожего тут нет."],
    )
    assert vs.value == "UNVERIFIED"


def test_find_inconsistent_counts_flags_conflicting_numbers_for_same_noun():
    text = (
        "На странице собраны промокоды 17 букмекеров России. "
        "Ниже перечислены промокоды 11 букмекеров с лицензией."
    )
    warnings = HA.find_inconsistent_counts(text)
    assert len(warnings) == 1
    assert "17" in warnings[0] and "11" in warnings[0]


def test_find_inconsistent_counts_silent_when_same_number_repeated():
    text = "Собраны промокоды 17 букмекеров. Ниже перечислены эти же 17 букмекеров."
    assert HA.find_inconsistent_counts(text) == []


# ---------------------------------------------------------------------------
# 1.2 (П21 attribute_hint): find_inconsistent_counts(homonym_table=...) должна
# развести омонимичные атрибуты (срок/депозит/коэффициент/купон), не путать их
# с расхождением у одной и той же сущности.
# ---------------------------------------------------------------------------

_SROK_HOMONYM_TABLE = {
    "срок": [
        "окно сбора серии (с момента регистрации)",
        "срок жизни одного фрибета",
        "срок действия акции по коду",
        "срок турнирного бустера",
    ],
}


def test_find_inconsistent_counts_without_homonym_table_flags_different_attributes_as_conflict():
    """Без таблицы — старое консервативное поведение: любые разные числа при
    одном noun_phrase считаются противоречием, даже если по смыслу это два
    разных атрибута (ровно то, что attribute_hint должен чинить)."""
    text = (
        "Окно сбора серии длится 7 срока с момента регистрации по акции. "
        "Отдельно, срок действия акции по коду длится 14 срока, за который нужно успеть отыграть бонус."
    )
    warnings = HA.find_inconsistent_counts(text)
    assert len(warnings) == 1
    assert "7" in warnings[0] and "14" in warnings[0]


def test_find_inconsistent_counts_with_homonym_table_separates_different_attributes():
    """С таблицей — тот же текст НЕ считается противоречием: 7 и 14 относятся
    к разным атрибутам ("окно сбора серии" vs "срок действия акции по коду"),
    каждое вхождение однозначно распознано по формулировке рядом."""
    text = (
        "Окно сбора серии длится 7 срока с момента регистрации по акции. "
        "Отдельно, срок действия акции по коду длится 14 срока, за который нужно успеть отыграть бонус."
    )
    assert HA.find_inconsistent_counts(text, homonym_table=_SROK_HOMONYM_TABLE) == []


def test_find_inconsistent_counts_with_homonym_table_still_flags_same_attribute_conflict():
    """Но настоящее противоречие (оба вхождения — один и тот же атрибут по
    формулировке рядом) таблица не должна прятать."""
    text = (
        "Окно сбора серии длится 7 срока с момента регистрации. "
        "Также окно сбора серии — это 14 срока с момента регистрации, начинается сразу же."
    )
    warnings = HA.find_inconsistent_counts(text, homonym_table=_SROK_HOMONYM_TABLE)
    assert len(warnings) == 1
    assert "7" in warnings[0] and "14" in warnings[0]


# ---------------------------------------------------------------------------
# normalize_claim_text / matches_pfs — множители и единицы словом (2026-09-20).
# Реальный формат из контента ("17 БК + гарантия 500 млн ₽", см. комментарий
# в agents/block_c/pipeline.py) иначе ложно уходил в UNVERIFIED только из-за
# формата записи числа, не из-за галлюцинации.
# ---------------------------------------------------------------------------


def test_normalize_claim_text_expands_million_multiplier():
    assert HA.normalize_claim_text("500 млн ₽") == "500000000 ₽"
    assert HA.normalize_claim_text("500 миллионов рублей") == "500000000 ₽"


def test_normalize_claim_text_expands_billion_and_thousand_multipliers():
    assert HA.normalize_claim_text("2.5 миллиарда рублей") == "2500000000 ₽"
    assert HA.normalize_claim_text("15 тыс. рублей") == "15000 ₽"


def test_normalize_claim_text_canonicalizes_units_without_multiplier():
    assert HA.normalize_claim_text("10000 рублей") == "10000 ₽"
    assert HA.normalize_claim_text("5 процентов") == "5 %"


def test_compute_verified_source_osl_when_pfs_uses_bare_number_and_claim_uses_word_multiplier():
    """PFS хранит "500000000 ₽" (слитно, без множителя), а сгенерированный
    триплет — естественную русскую запись "500 млн рублей": до фикса это были
    разные строки для substring-сверки -> ложный UNVERIFIED."""
    pfs_rows = [{"parameter": "Гарантия выплат", "value": "500000000 ₽"}]
    vs = HA.compute_verified_source(
        subject="БК", object_="гарантия выплат 500 млн рублей",
        triplet_type=D.TripletType.PROPERTY, pfs_rows=pfs_rows,
    )
    assert vs.value == "OSL"


def test_compute_verified_source_still_unverified_when_multiplier_value_actually_differs():
    """Нормализация не должна размывать реальную галлюцинацию — другое число
    остаётся другим числом и после разворачивания множителя."""
    pfs_rows = [{"parameter": "Гарантия выплат", "value": "500000000 ₽"}]
    vs = HA.compute_verified_source(
        subject="БК", object_="гарантия выплат 900 млн рублей",
        triplet_type=D.TripletType.PROPERTY, pfs_rows=pfs_rows,
    )
    assert vs.value == "UNVERIFIED"


# ---------------------------------------------------------------------------
# mention_channels.py — 3.5
# ---------------------------------------------------------------------------


def test_compute_mention_channels_finds_title_content_meta():
    channels = MC.compute_mention_channels(
        subject="Промокод бетбум", object_="фрибет 10000 рублей",
        title="Промокод бетбум 2026", meta_description="Промокод бетбум — фрибет 10000 рублей",
        content_texts=["Промокод бетбум активирует фрибет 10000 рублей при регистрации."],
    )
    assert D.MentionChannel.TITLE in channels
    assert D.MentionChannel.CONTENT in channels
    assert D.MentionChannel.META_CONTENT_TAG in channels


def test_compute_mention_channels_empty_when_not_found_anywhere():
    channels = MC.compute_mention_channels(
        subject="Совсем другая сущность", object_="ничего общего",
        title="Промокод бетбум 2026", meta_description="Промокод бетбум", content_texts=["Промокод бетбум."],
    )
    assert channels == []


# ---------------------------------------------------------------------------
# Синтетический полный проход build_block_d_artifact -> gate D->E
# ---------------------------------------------------------------------------


def _make_block_a(pfs_rows: list[dict] | None = None) -> "A.BlockAArtifact":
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
        a5_pfs=A.FlexibleSection(available=True, data={"rows": pfs_rows or []}),
    )


def _make_block_c() -> "C.BlockCArtifact":
    return C.BlockCArtifact(
        meta=C.ArtifactMeta(page_slug="/bk/betboom/promokod/", block=C.PipelineBlock.C),
        title="Промокод бетбум 2026: фрибет 10000 рублей",
        meta_description="Актуальный промокод бетбум на август 2026 года — фрибет 10000 рублей за регистрацию.",
        h1="Промокод бетбум",
        lead=C.LeadPassage(
            text="Промокод бетбум даёт фрибет 10000 рублей за регистрацию.",
            contains_main_gsc_axis_anchor=True, numbers_count=1, brands_count=1,
        ),
        passages=[
            C.Passage(
                h2_ref="Что такое промокод бетбум",
                text="Промокод бетбум — это код для активации фрибета 10000 рублей.",
                audit=C.PassageAuditCriteria(
                    atomic_answer=C.AtomicAnswerCheck(text="x", word_count=10, has_number_or_fact=True, has_brand=True),
                    hook=C.HookCheck(is_required=False, present=False), bm25tp_anchor=C.Bm25TpAnchorCheck(gsc_axis_ref="x"),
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


def test_gate_d_to_e_passes_when_facts_verified_and_entity_in_body():
    block_a = _make_block_a(pfs_rows=[{"parameter": "Сумма фрибета", "value": "10000 рублей"}])
    block_c = _make_block_c()
    gen_client = StubTripletGeneratorClient(default_batch=TripletDraftBatch(triplets=[
        TripletDraft(
            subject="Промокод бетбум", canonical_entity="промокод бетбум", predicate="активирует",
            object="фрибет 10000 рублей", triplet_type="MECHANICS", ps=9, entity_confidence=8, mention_confidence=8,
            sentiment_polarity="positive", ud_pattern="nsubj + root + obj",
            best_realization_form="Промокод бетбум активирует фрибет", provenance_text_span="x",
        ),
        TripletDraft(
            subject="Промокод бетбум", canonical_entity="промокод бетбум", predicate="является",
            object="кодом активации", triplet_type="DEFINITION", ps=5, entity_confidence=7, mention_confidence=7,
            sentiment_polarity="neutral", ud_pattern="nsubj + cop + root",
            best_realization_form="Промокод бетбум является кодом", provenance_text_span="x",
        ),
    ]))

    artifact, gate_result = block_d_pipeline.run_block_d(
        page_slug="/bk/betboom/promokod/", block_a=block_a, block_c=block_c, triplet_generator=gen_client,
    )
    assert gate_result.status == GateStatus.PASSED, gate_result.reason
    assert artifact.page_roles.is_implicit is False
    assert artifact.unverified_triplets == []
    assert artifact.high_ps_triplets_missing_channels == []

    dumped = artifact.model_dump(mode="json")
    reloaded = D.BlockDArtifact.model_validate(dumped)
    assert reloaded.meta.page_slug == "/bk/betboom/promokod/"


def test_gate_d_to_e_rejects_unverified_hallucinated_fact():
    """
    Тот же сценарий из мастер-промпта (3.11): триплет утверждает несуществующий
    факт («программа лояльности Афина»), которого нет в PFS — гейт обязан
    заблокировать переход в Блок E, а не пропустить его молча.
    """
    block_a = _make_block_a(pfs_rows=[{"parameter": "Программа лояльности", "value": "VIP-кэшбэк"}])
    block_c = _make_block_c()
    gen_client = StubTripletGeneratorClient(default_batch=TripletDraftBatch(triplets=[
        TripletDraft(
            subject="программа лояльности Афина", canonical_entity="Афина", predicate="предоставляет",
            object="дополнительный кэшбек", triplet_type="DEFINITION", ps=7, entity_confidence=6, mention_confidence=6,
            sentiment_polarity="positive", ud_pattern="nsubj + root + obj",
            best_realization_form="программа Афина предоставляет кэшбек", provenance_text_span="x",
        ),
        TripletDraft(
            subject="Промокод бетбум", canonical_entity="промокод бетбум", predicate="активирует",
            object="фрибет", triplet_type="MECHANICS", ps=5, entity_confidence=7, mention_confidence=7,
            sentiment_polarity="positive", ud_pattern="nsubj + root + obj",
            best_realization_form="Промокод бетбум активирует фрибет", provenance_text_span="x",
        ),
    ]))

    artifact, gate_result = block_d_pipeline.run_block_d(
        page_slug="/bk/betboom/promokod/", block_a=block_a, block_c=block_c, triplet_generator=gen_client,
    )
    assert gate_result.status == GateStatus.FAILED
    assert "Verified_Source" in gate_result.reason
    assert len(artifact.unverified_triplets) == 1
    assert artifact.unverified_triplets[0].subject == "программа лояльности Афина"


def test_gate_d_to_e_rejects_implicit_entity_absent_from_body():
    """Главная сущность страницы не встречается в собранном теле контента — isImplicit=true, блок."""
    block_a = _make_block_a(pfs_rows=[])
    block_c = _make_block_c().model_copy(deep=True, update={
        "lead": C.LeadPassage(text="На рынке беттинга много интересных предложений.", contains_main_gsc_axis_anchor=False),
        "passages": [
            C.Passage(
                h2_ref="Общая информация", text="Компании предлагают разные бонусы новым клиентам.",
                audit=C.PassageAuditCriteria(
                    atomic_answer=C.AtomicAnswerCheck(text="x", word_count=10, has_number_or_fact=False, has_brand=False),
                    hook=C.HookCheck(is_required=False, present=False), bm25tp_anchor=C.Bm25TpAnchorCheck(gsc_axis_ref="x"),
                    snippet_sentence_score=C.SnippetSentenceScoreCheck(query_coverage=0.0, phrase_bonus=0.0),
                    antipattern=C.AntipatternCheck(),
                ),
            )
        ],
    })
    gen_client = StubTripletGeneratorClient(default_batch=TripletDraftBatch(triplets=[
        TripletDraft(
            subject="Беттинг", canonical_entity="беттинг", predicate="включает", object="разные бонусы",
            triplet_type="CLASSIFICATION", ps=4, entity_confidence=5, mention_confidence=5,
            sentiment_polarity="neutral", ud_pattern="nsubj + root + obj",
            best_realization_form="Беттинг включает бонусы", provenance_text_span="x",
        ),
        TripletDraft(
            subject="Компании", canonical_entity="компании", predicate="предоставляет", object="бонусы клиентам",
            triplet_type="PROPERTY", ps=4, entity_confidence=5, mention_confidence=5,
            sentiment_polarity="neutral", ud_pattern="nsubj + root + obj",
            best_realization_form="Компании предоставляют бонусы", provenance_text_span="x",
        ),
    ]))

    artifact, gate_result = block_d_pipeline.run_block_d(
        page_slug="/bk/betboom/promokod/", block_a=block_a, block_c=block_c, triplet_generator=gen_client,
    )
    assert artifact.page_roles.is_implicit is True
    assert gate_result.status == GateStatus.FAILED
    assert "isImplicit" in gate_result.reason


# ---------------------------------------------------------------------------
# Полный пайплайн block_a -> block_b -> block_c -> block_d -> gate D->E,
# на РЕАЛЬНЫХ данных проекта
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
def test_collector_competitors_extracts_nonempty_body_text_from_real_mhtml():
    """
    Этап 6 доработка: collector_competitors.py теперь читает не только H1-H4, но и
    полный видимый текст страницы — это то, что делает SERP-3+/SERP-1-2 вычислимыми
    в hallucination_audit.py. Проверяем на реальном сохранённом файле конкурента.
    """
    page = CC.load_competitor_page(COMPETITOR_PAGE)
    assert len(page.body_text) > 500
    assert "<" not in page.body_text  # теги вычищены


@pytestmark_real
def test_full_pipeline_real_data_block_a_to_block_d_gate_passes():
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
    assert len(block_d.triplets) == 10  # 5 content-H2 x 2 триплета

    dumped = block_d.model_dump(mode="json")
    reloaded = D.BlockDArtifact.model_validate(dumped)
    assert reloaded.meta.page_slug == "/bk/betboom/promokod/"


def _passage_audit() -> "C.PassageAuditCriteria":
    return C.PassageAuditCriteria(
        atomic_answer=C.AtomicAnswerCheck(text="x", word_count=10, has_number_or_fact=True, has_brand=True),
        hook=C.HookCheck(is_required=False, present=False), bm25tp_anchor=C.Bm25TpAnchorCheck(gsc_axis_ref="x"),
        snippet_sentence_score=C.SnippetSentenceScoreCheck(query_coverage=1.0, phrase_bonus=1.0),
        antipattern=C.AntipatternCheck(),
    )


def test_build_block_d_artifact_partial_retry_reuses_unaffected_passages():
    """
    2026-09-17: previous_artifact/retry_scope (по прямому запросу оператора —
    "Block D жрёт лимиты, ретрай — это ПОЛНАЯ пересборка блока, косяк, надо
    править"). Гейт D->E теперь называет конкретные heading_path в
    GateResult.retry_scope (см. orchestrator/gates.py) — build_block_d_artifact
    должен звать triplet_generator ТОЛЬКО за них, переиспользуя триплеты
    остальных пассажей из previous_artifact как есть, без нового LLM-вызова.
    """
    block_a = _make_block_a(pfs_rows=[{"parameter": "Фрибет", "value": "10000 рублей"}])
    block_c = C.BlockCArtifact(
        meta=C.ArtifactMeta(page_slug="/x/", block=C.PipelineBlock.C),
        title="t", meta_description="m", h1="h1",
        lead=C.LeadPassage(
            text="Промокод бетбум даёт фрибет 10000 рублей.",
            contains_main_gsc_axis_anchor=True, numbers_count=1, brands_count=1,
        ),
        passages=[
            C.Passage(h2_ref="H2 A", text="Раздел A про промокод бетбум.", audit=_passage_audit()),
            C.Passage(h2_ref="H2 B", text="Раздел B про фрибет 10000 рублей.", audit=_passage_audit()),
        ],
        faq=C.FaqBlock(questions=[
            C.FaqQuestion(question="Вопрос 1?", answer="Ответ 1."),
            C.FaqQuestion(question="Вопрос 2?", answer="Ответ 2."),
            C.FaqQuestion(question="Вопрос 3?", answer="Ответ 3."),
        ]),
        technical_markers=C.TechnicalMarkersCheck(is_clean=True), page_level_antipattern=C.AntipatternCheck(),
    )

    def _batch(label: str) -> "TripletDraftBatch":
        return TripletDraftBatch(triplets=[
            TripletDraft(
                subject=f"{label}-subject", canonical_entity=label, predicate="имеет", object=f"{label}-object",
                triplet_type="PROPERTY", ps=5, entity_confidence=5, mention_confidence=5,
                sentiment_polarity="neutral", ud_pattern="nsubj + obj",
                best_realization_form=f"{label}-subject имеет {label}-object", provenance_text_span="",
            ),
            TripletDraft(
                subject=f"{label}-subject", canonical_entity=label, predicate="является", object=f"{label}-object-2",
                triplet_type="PROPERTY", ps=4, entity_confidence=4, mention_confidence=4,
                sentiment_polarity="neutral", ud_pattern="nsubj + cop + root",
                best_realization_form=f"{label}-subject является {label}-object-2", provenance_text_span="",
            ),
        ])

    gen_client = StubTripletGeneratorClient(batch_by_heading={"H2 A": _batch("a"), "H2 B": _batch("b")})

    first_artifact, _ = block_d_pipeline.build_block_d_artifact(
        page_slug="/x/", block_a=block_a, block_c=block_c, triplet_generator=gen_client, revision=1,
    )
    assert sorted(gen_client.calls) == ["H2 A", "H2 B"]
    gen_client.calls.clear()

    second_artifact, _ = block_d_pipeline.build_block_d_artifact(
        page_slug="/x/", block_a=block_a, block_c=block_c, triplet_generator=gen_client, revision=2,
        previous_artifact=first_artifact, retry_scope=["H2 A"],
    )

    assert gen_client.calls == ["H2 A"], "H2 B не должен уходить на новый LLM-вызов при точечном ретрае"

    b_triplets = [t for t in second_artifact.triplets if t.heading_path == "H2 B"]
    assert len(b_triplets) == 2
    assert {t.subject for t in b_triplets} == {"b-subject"}  # переиспользованы из previous_artifact как есть

    a_triplets = [t for t in second_artifact.triplets if t.heading_path == "H2 A"]
    assert len(a_triplets) == 2
    assert {t.subject for t in a_triplets} == {"a-subject"}  # реально перегенерированы

    indices = sorted(t.index for t in second_artifact.triplets)
    assert indices == list(range(1, len(indices) + 1)), "индексы без дублей/пропусков после переиндексации"


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
