"""
Юнит-тесты agents/block_c/passage_context.py — обогащённый вход писателя пассажа
(пункты 1-7). Без реальных файлов проекта: проверяют эвристики, не качество LLM.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parent.parent
for p in (_ROOT, _ROOT / "agents" / "block_c"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import passage_context as PC  # noqa: E402

from schemas import block_a as A  # noqa: E402
from schemas.common import PassageFormat, PassageFormula  # noqa: E402


# --- 2. Выбор формата --------------------------------------------------------


@pytest.mark.parametrize(
    "heading, formula, is_faq, expected",
    [
        ("Как получить промокод БетБум", None, False, PassageFormat.PROCEDURE),
        ("Куда вводить промокод при регистрации", None, False, PassageFormat.PROCEDURE),
        ("Где взять рабочий промокод: официальные источники", None, False, PassageFormat.OPTIONS_LIST),
        ("Промокод для новых и старых игроков: отличия", None, False, PassageFormat.COMPARISON_TABLE),
        ("Когда не стоит брать промокод", None, False, PassageFormat.SCENARIO),
        ("Что такое промокод БетБум", None, False, PassageFormat.SHORT_DEFINITION),
        ("Бонусная политика оператора", None, False, PassageFormat.NARRATIVE),
        ("Бонусная политика оператора", PassageFormula.F7, False, PassageFormat.COMPARISON_TABLE),
        ("Любой заголовок", None, True, PassageFormat.SHORT_DEFINITION),
    ],
)
def test_decide_passage_format(heading, formula, is_faq, expected):
    assert PC.decide_passage_format(heading=heading, formula=formula, is_faq=is_faq) == expected


# --- 1. Фрагменты конкурентов ---------------------------------------------------


def _block_a_with_competitors() -> "A.BlockAArtifact":
    nc = A.NicheConfig(
        entity_frame=A.EntityFrameConfig(
            main_entity="промокод бетбум", entity_type="продукт", trigger="t", context="c"
        ),
        niche=A.NicheMeta(vertical="беттинг", is_ymyl=True),
        target=A.TargetConfig(target_query="промокод бетбум", url_slug="/x/"),
        inputs_available=A.InputsAvailable(gsc_export=True, serp_highlights=True, competitors_list=True, wordstat_export=False),
    )
    return A.BlockAArtifact(
        meta=A.ArtifactMeta(page_slug="/x/", block=A.PipelineBlock.A),
        niche_config=nc,
        pivot_decision=A.PivotDecision(
            needs_own_page=True,
            fanout_axes=[A.FanOutAxisEntry(axis_type=A.FanOutAxisType.DEFINITIONAL, reformulation="что такое промокод")],
        ),
        a6_csm=A.FlexibleSection(available=True, data={"competitors": [
            {
                "competitor_name": "Metaratings",
                "body_text": "Вводная часть. Как взять промокод в BETBOOM Найти промокод можно на сайте "
                             "букмекера в разделе «Акции и бонусы», а также в приложении и соцсетях. Дальше идёт "
                             "другой раздел про вывод средств.",
                "headings": [
                    {"heading_text": "Как взять промокод в BETBOOM", "level": 2, "heading_class": "SEMANTIC",
                     "mapped_axis": "где взять промокод"},
                ],
            },
            {
                "competitor_name": "СТАВКА ТВ",
                "body_text": "Промокод STV1000 даёт бездепозитный фрибет 1000 ₽ новым игрокам за регистрацию "
                             "и идентификацию. Ставка на события с коэффициентом от 1.30.",
                "headings": [],
            },
        ]}),
        a13_question_map=A.FlexibleSection(available=True, data={"questions": [
            {"question_normalized": "Где взять промокод БетБум?", "impr_gsc": 400},
            {"question_normalized": "Как вывести деньги?", "impr_gsc": 50},
        ]}),
        a12_attribute_map=A.FlexibleSection(available=True, data={"rows": [
            {"attribute_class": 4, "value": "15 000 ₽", "source": "official_pfs | PFS: сумма"},
            {"attribute_class": 5, "value": "7 дней", "source": "competitor_consensus | a.ru, b.ru"},
        ]}),
    )


def test_competitor_excerpts_prefers_axis_mapped_heading():
    block_a = _block_a_with_competitors()
    ex = PC.build_competitor_excerpts(block_a, gsc_axis_ref="где взять промокод", heading="Где взять промокод")
    assert ex, "ожидался хотя бы один фрагмент"
    assert ex[0][0] == "Metaratings"
    assert "разделе «Акции и бонусы»" in ex[0][1]
    # не должен утащить весь body — окно ограничено
    assert len(ex[0][1]) <= 750


def test_competitor_excerpts_fallback_to_body_start_when_no_axis_match():
    block_a = _block_a_with_competitors()
    ex = PC.build_competitor_excerpts(block_a, gsc_axis_ref="несуществующая ось", heading="Неизвестный заголовок")
    assert ex  # fallback — начало body_text первых конкурентов
    assert any("STV1000" in text or "Акции и бонусы" in text for _, text in ex)


# --- 3. Атрибуты A.12 --------------------------------------------------------


def test_format_attribute_rows_uses_class_names():
    lines = PC.format_attribute_rows([
        {"attribute_class": 4, "value": "15 000 ₽", "source": "official_pfs | PFS: сумма"},
        {"attribute_class": 99, "value": "мусор"},  # невалидный класс — не падаем
    ])
    assert any("15 000 ₽" in ln and "источник" in ln for ln in lines)
    assert len(lines) == 2


# --- 4. Обязательные вопросы -----------------------------------------------------


def test_must_answer_questions_matches_by_overlap_and_ranks_by_impr():
    block_a = _block_a_with_competitors()
    qs = PC.build_must_answer_questions(block_a, heading="Где взять промокод БетБум", axis_keywords=["взять", "промокод"])
    assert qs and qs[0].lower().startswith("где взять промокод")
    assert all(q.endswith("?") for q in qs)
    assert "Как вывести деньги?" not in qs  # нет пересечения по словам


# --- 6. Диапазон длины ------------------------------------------------------------


def test_target_len_band_scales_with_impr_and_role():
    assert PC.target_len_band(role="content", impr_pct=30.0, is_top3=True) == PC._LEN_BAND_MAJOR
    assert PC.target_len_band(role="content", impr_pct=5.0, is_top3=False) == PC._LEN_BAND_MID
    assert PC.target_len_band(role="content", impr_pct=1.0, is_top3=False) == PC._LEN_BAND_MINOR
    assert PC.target_len_band(role="baseline", impr_pct=None, is_top3=False) == PC._LEN_BAND_MINOR


def test_format_len_cap_shrinks_high_impr_short_definition():
    # 2026-09-30, по прямому запросу оператора: реальный прогон дал
    # short_definition (максимум 3 предложения по _FORMAT_INSTRUCTION) с
    # ориентиром 110-180 слов, посчитанным только по impr/top-3 — 35-60 слов на
    # предложение, прямое противоречие 2.11. Высокий impr не должен раздувать
    # текст с жёстким структурным потолком.
    major = PC.target_len_band(role="content", impr_pct=30.0, is_top3=True)
    assert major == PC._LEN_BAND_MAJOR
    assert PC._apply_format_len_cap(major, PassageFormat.SHORT_DEFINITION) == PC._LEN_BAND_MINOR
    assert PC._apply_format_len_cap(major, PassageFormat.COMPARISON_TABLE) == PC._LEN_BAND_MINOR
    assert PC._apply_format_len_cap(major, PassageFormat.PROCEDURE) == PC._LEN_BAND_MID
    # narrative — без потолка, impr-диапазон применяется как есть
    assert PC._apply_format_len_cap(major, PassageFormat.NARRATIVE) == PC._LEN_BAND_MAJOR
    # низкий impr уже даёт band меньше потолка формата — потолок не должен его раздувать
    minor = PC.target_len_band(role="content", impr_pct=1.0, is_top3=False)
    assert PC._apply_format_len_cap(minor, PassageFormat.PROCEDURE) == minor


# --- Сборка целиком -------------------------------------------------------------


def test_coverage_brief_overrides_heuristic_format():
    block_a = _block_a_with_competitors()
    # эвристика по заголовку дала бы SHORT_DEFINITION ("что такое"), но бриф говорит procedure
    ctx = PC.build_passage_context(
        block_a=block_a, heading="Что такое промокод БетБум",
        axis_keywords=[], formula=None, role="content", impr_pct=10.0, is_top3=False,
        position_index=0, total_sections=3, prior_headings=[],
        attribute_rows=None, competitor_codes=[],
        coverage_brief_text="покрывают 3 конкурента; доминирующий формат: procedure.",
        coverage_format="procedure",
    )
    assert ctx.passage_format == PassageFormat.PROCEDURE
    assert ctx.format_source == "coverage_llm"
    assert ctx.coverage_brief_text.startswith("покрывают 3")


def test_no_coverage_brief_keeps_heuristic_format():
    block_a = _block_a_with_competitors()
    ctx = PC.build_passage_context(
        block_a=block_a, heading="Что такое промокод БетБум",
        axis_keywords=[], formula=None, role="content", impr_pct=10.0, is_top3=False,
        position_index=0, total_sections=3, prior_headings=[],
        attribute_rows=None, competitor_codes=[],
    )
    assert ctx.passage_format == PassageFormat.SHORT_DEFINITION
    assert ctx.format_source == "heuristic"
    assert ctx.coverage_brief_text == ""


def test_table_headings_overrides_coverage_format_and_heuristic():
    """
    2026-09-26: block_b.table_headings (решение outline_builder разом по всему
    Skeleton, с бюджетом таблиц на страницу) — высший приоритет из всех
    источников формата, даже выше coverage_format.
    """
    block_a = _block_a_with_competitors()
    ctx = PC.build_passage_context(
        block_a=block_a, heading="Что такое промокод БетБум",
        axis_keywords=[], formula=None, role="content", impr_pct=10.0, is_top3=False,
        position_index=0, total_sections=3, prior_headings=[],
        attribute_rows=None, competitor_codes=[],
        coverage_format="procedure",  # без table_headings выиграл бы этот формат
        table_headings=["Что такое промокод БетБум"],
    )
    assert ctx.passage_format == PassageFormat.COMPARISON_TABLE
    assert ctx.format_source == "outline_llm"


def test_table_headings_no_match_falls_back_to_heuristic():
    block_a = _block_a_with_competitors()
    ctx = PC.build_passage_context(
        block_a=block_a, heading="Что такое промокод БетБум",
        axis_keywords=[], formula=None, role="content", impr_pct=10.0, is_top3=False,
        position_index=0, total_sections=3, prior_headings=[],
        attribute_rows=None, competitor_codes=[],
        table_headings=["Другой заголовок, не этот"],
    )
    assert ctx.passage_format == PassageFormat.SHORT_DEFINITION
    assert ctx.format_source == "heuristic"


def test_invalid_coverage_format_falls_back_to_heuristic():
    block_a = _block_a_with_competitors()
    ctx = PC.build_passage_context(
        block_a=block_a, heading="Как получить промокод", axis_keywords=[],
        formula=None, role="content", impr_pct=1.0, is_top3=False, position_index=0,
        total_sections=3, prior_headings=[], attribute_rows=None,
        competitor_codes=[], coverage_brief_text="что-то", coverage_format="мусор",
    )
    assert ctx.passage_format == PassageFormat.PROCEDURE  # эвристика по "как получить"
    assert ctx.format_source == "heuristic"


def test_build_passage_context_full():
    block_a = _block_a_with_competitors()
    ctx = PC.build_passage_context(
        block_a=block_a,
        heading="Как получить промокод БетБум",
        axis_keywords=["взять", "промокод"],
        formula=None,
        role="content",
        impr_pct=20.0,
        is_top3=True,
        position_index=3,
        total_sections=4,
        prior_headings=["Что такое промокод", "Актуальные коды", "Как ввести код"],
        attribute_rows=[{"attribute_class": 4, "value": "15 000 ₽", "source": "PFS"}],
        competitor_codes=["META10", "RBMAX"],
    )
    assert ctx.passage_format == PassageFormat.PROCEDURE
    assert ctx.reader_position == "late"
    # PROCEDURE — формат со структурным потолком (нумерованные шаги, не проза),
    # 2026-09-30: len_band по impr/top-3 дал бы MAJOR (110-180), но формат
    # клипует его до MID — импортанс темы должен давать больше шагов, не более
    # длинные предложения на шаг (см. _apply_format_len_cap).
    assert ctx.len_band == PC._LEN_BAND_MID
    # sibling-заголовки больше НЕ подмешиваются в do_not_say (2026-09-29) — это
    # дублировало _sibling_block в passage_writer_agent.py; do_not_say теперь
    # только про чужие коды/бренды и мёртвые сущности.
    assert ctx.do_not_say == ["META10", "RBMAX"]
    assert ctx.already_covered_headings == ["Что такое промокод", "Актуальные коды", "Как ввести код"]
    assert any("15 000 ₽" in ln for ln in ctx.attribute_lines)


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
