"""
Тесты Этапа 4 ТЗ: skeleton_validator (V1-V4), baseline_builder (5.1d/5.1f/5.1h),
skeleton_builder_agent (LLM, stub) — включая полный проход block_a.json (на
РЕАЛЬНЫХ данных проекта) -> block_b.json -> gate B->C.

Ключевые тесты намеренно показывают, что гейт РЕАЛЬНО отклоняет правдоподобно
выглядящий, но нарушающий правило 1.4h/5.1e Skeleton — это сильнее, чем просто
happy-path: доказывает, что V1-V4 не проходят вхолостую.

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
from agents.block_a import semantic_gap_agent as SGA  # noqa: E402
from agents.block_b import baseline_builder as BB  # noqa: E402
from agents.block_b import outline_builder_agent as OBA  # noqa: E402
from agents.block_b import skeleton_builder_agent as SBA  # noqa: E402
from agents.block_b import skeleton_validator as SV  # noqa: E402
from agents.block_b import pipeline as block_b_pipeline  # noqa: E402

from schemas import block_a as A  # noqa: E402
from schemas import block_b as B  # noqa: E402
from orchestrator.gates import GateStatus  # noqa: E402

GSC_EXPORT = _ROOT / "https___legalbet.ru_-Performance-on-Search-2026-07-27.xlsx"
SERP_EXPORT = _ROOT / "bbbold.xlsx"
COMPETITOR_PAGE = (
    _ROOT / "Промокод БетБум Июль 2026 — фрибет до 10000 ₽ при регистрации в БК BetBoom.mhtml"
)
REAL_FILES_AVAILABLE = GSC_EXPORT.exists() and SERP_EXPORT.exists() and COMPETITOR_PAGE.exists()


def make_niche_config() -> "A.NicheConfig":
    return A.NicheConfig(
        entity_frame=A.EntityFrameConfig(
            main_entity="промокод BetBoom", entity_type="продукт",
            trigger="поиск промокода перед регистрацией", context="YMYL-ниша беттинга",
        ),
        niche=A.NicheMeta(
            vertical="беттинг", is_ymyl=True, product_pivot=A.ProductPivot.PROMOKOD,
        ),
        target=A.TargetConfig(target_query="промокод бетбум", url_slug="/bk/betboom/promokod/"),
        inputs_available=A.InputsAvailable(
            gsc_export=True, serp_highlights=True, competitors_list=True, wordstat_export=False
        ),
    )


# ---------------------------------------------------------------------------
# skeleton_validator.py — синтетические юниты на каждую проверку отдельно
# ---------------------------------------------------------------------------


def _row(**kwargs) -> "B.SkeletonRow":
    defaults = dict(number=1, heading="H2", role=B.SkeletonSectionRole.CONTENT)
    defaults.update(kwargs)
    return B.SkeletonRow(**defaults)


# ---------------------------------------------------------------------------
# _to_skeleton_row — key_theses/constraints (2026-09-30, по прямому запросу
# оператора: content_brief один не давал писателю Block C ни конкретных
# обязательных утверждений, ни явных границ с соседними H2)
# ---------------------------------------------------------------------------


def test_to_skeleton_row_carries_key_theses_and_constraints_from_brief():
    content_row = SBA.SkeletonContentRow(
        heading="Что такое промокод БетБум", fanout_axis_type="definitional", formula="F3",
    )
    brief = OBA.OutlineRowBrief(
        heading="Что такое промокод БетБум",
        content_brief="Базовое определение.",
        key_theses=["код не создаёт бонус сам по себе", "форматов бонусов шесть"],
        constraints=["не суммы фрибета — это в другом H2"],
        must_use_facts=["Число форматов бонусов: 6"],
    )
    row = block_b_pipeline._to_skeleton_row(
        content_row, number=1, axes_by_name={},
        brief_by_heading={brief.heading: brief}, valid_intent_ids=frozenset(),
    )
    assert row.key_theses == ["код не создаёт бонус сам по себе", "форматов бонусов шесть"]
    assert row.constraints == ["не суммы фрибета — это в другом H2"]


def test_to_skeleton_row_defaults_key_theses_and_constraints_to_empty_without_brief():
    content_row = SBA.SkeletonContentRow(
        heading="Заголовок без брифа", fanout_axis_type="definitional", formula="F3",
    )
    row = block_b_pipeline._to_skeleton_row(
        content_row, number=1, axes_by_name={}, brief_by_heading={}, valid_intent_ids=frozenset(),
    )
    assert row.key_theses == [] and row.constraints == []


def test_validate_v1_flags_invalid_axis_class_for_h2():
    skeleton = [
        _row(number=1, heading="Растворить в LEAD, а не H2", axis_class=B.AxisClass1_4h.GLOBAL_TOPIC),
        _row(number=2, heading="Корректный обязательный H2", axis_class=B.AxisClass1_4h.MANDATORY_H2),
    ]
    results = SV.validate_v1(skeleton)
    by_heading = {r.heading: r.is_valid for r in results}
    assert by_heading["Растворить в LEAD, а не H2"] is False
    assert by_heading["Корректный обязательный H2"] is True


def test_validate_v2_finds_uncovered_axis_with_impr_over_threshold():
    axes = [
        {"axis_name": "покрытая", "impr_pct": 5.0},
        {"axis_name": "непокрытая", "impr_pct": 4.0},
        {"axis_name": "слишком слабая для V2", "impr_pct": 1.0},  # < 2%, V2 её не требует
    ]
    skeleton = [_row(heading="H2 про покрытую", gsc_axis_ref="покрытая")]
    results = SV.validate_v2(axes, skeleton)
    covered = {r.axis_name: r.covered_by for r in results}
    assert covered["покрытая"] == "H2 про покрытую"
    assert covered["непокрытая"] is None
    assert "слишком слабая для V2" not in covered


def test_validate_v2_exempts_global_topic_axis_even_when_uncovered():
    """
    Регрессия (legalbet_vse_promokodi, 2026-09-21): ось класса GLOBAL_TOPIC (impr>=5%,
    низкое покрытие конкурентами) по правилу 1.4h обязана "раствориться в H1/LEAD",
    а V1_VALID_H2_CLASSES прямо запрещает ей быть отдельным H2/H3 — если V2 всё
    равно требовал для неё skeleton-точку входа, любой Skeleton гарантированно падал
    либо на V1 (сделали H2 — нельзя), либо на V2 (не сделали — не покрыта). GLOBAL_TOPIC
    должна быть исключена из V2 целиком, не просто "не найдена, но не блокирует".
    """
    axes = [
        {"axis_name": "ставки на спорт", "impr_pct": 8.05, "class_1_4h": "GLOBAL_TOPIC"},
        {"axis_name": "фрибет", "impr_pct": 22.71, "class_1_4h": "MANDATORY_H2"},
    ]
    skeleton = [_row(heading="H2 про фрибет", gsc_axis_ref="фрибет")]
    results = SV.validate_v2(axes, skeleton)
    covered_axis_names = {r.axis_name for r in results}
    assert "ставки на спорт" not in covered_axis_names
    assert covered_axis_names == {"фрибет"}


def test_validate_v4_counts_structural_categories_correctly():
    skeleton = [
        _row(number=1, fanout_axis_type=B.FanOutAxisType.DEFINITIONAL),
        _row(number=2, formula=B.PassageFormula.F7),
        _row(number=3, fanout_axis_type=B.FanOutAxisType.PROCEDURAL),
        _row(number=4, axis_class=B.AxisClass1_4h.KEEP_CONVERSION),
        _row(number=5, role=B.SkeletonSectionRole.BASELINE, axis_class=B.AxisClass1_4h.KEEP_CONVERSION),  # не CONTENT — не считается
    ]
    balance = SV.validate_v4(skeleton)
    assert balance.definitional_count == 1
    assert balance.catalog_with_f7_table_count == 1
    assert balance.procedural_count == 1
    assert balance.keep_conversion_count == 1  # baseline-строка исключена


def test_validate_v4_keep_conversion_ignores_h3_rows():
    """
    2026-09-17: реальный прогон (страница "букмекерские конторы") нашёл, что
    V3 ("каждая KEEP_CONVERSION ось обязана иметь H2 ИЛИ H3") и V4 ("не больше
    1-2 KEEP_CONVERSION") были математически несовместимы при 3+ таких осях —
    validate_v4 считал H3-строки наравне с H2, хотя H3 — это и есть
    предохранительный клапан V3 для избытка. 4 ретрая подряд не могли решить
    нерешаемое, StateMachine ушёл в ESCALATE. keep_conversion_count теперь
    считает только H2-строки.
    """
    skeleton = [
        _row(number=1, heading="H2 keep-conversion", axis_class=B.AxisClass1_4h.KEEP_CONVERSION, level=B.HeadingLevel.H2),
        _row(number=2, heading="H3 keep-conversion (избыток)", axis_class=B.AxisClass1_4h.KEEP_CONVERSION, level=B.HeadingLevel.H3),
        _row(number=3, heading="Ещё один H3 keep-conversion", axis_class=B.AxisClass1_4h.KEEP_CONVERSION, level=B.HeadingLevel.H3),
    ]
    balance = SV.validate_v4(skeleton)
    assert balance.keep_conversion_count == 1  # только H2-строка


# ---------------------------------------------------------------------------
# baseline_builder.py
# ---------------------------------------------------------------------------


def test_baseline_builder_skips_responsible_gaming_for_non_gambling_vertical():
    nc = make_niche_config().model_copy(deep=True)
    nc.niche.vertical = "медицина"
    rows = BB.build_baseline_rows(nc, start_number=1)
    headings = [r.heading for r in rows]
    assert "Ответственная игра" not in headings
    assert "Часто задаваемые вопросы" in headings
    assert "Источники" in headings


def test_assemble_full_skeleton_order_matches_rule_5_1f():
    nc = make_niche_config()
    content = [_row(number=1, heading="Content H2")]
    full = BB.assemble_full_skeleton(content, nc)
    roles_in_order = [r.role for r in full]
    assert roles_in_order == [
        B.SkeletonSectionRole.CONTENT,
        B.SkeletonSectionRole.PRODUCT_COMPARISON,
        B.SkeletonSectionRole.PROS_CONS,
        B.SkeletonSectionRole.SUPPORT_CONTACTS,
        B.SkeletonSectionRole.FAILURE_DIAGNOSIS,
        B.SkeletonSectionRole.DECISION_WHEN_NOT,
        B.SkeletonSectionRole.BASELINE,
        B.SkeletonSectionRole.BASELINE,
        B.SkeletonSectionRole.BASELINE,
        B.SkeletonSectionRole.BASELINE,
    ]
    # Сквозная нумерация без дыр и дублей
    assert [r.number for r in full] == list(range(1, len(full) + 1))


# ---------------------------------------------------------------------------
# Полный пайплайн block_a.json -> block_b.json -> gate B->C на РЕАЛЬНЫХ данных
# ---------------------------------------------------------------------------

pytestmark_real = pytest.mark.skipif(
    not REAL_FILES_AVAILABLE, reason="Реальные файлы проекта отсутствуют в этом окружении"
)


def _build_real_block_a(axes_stub: "CA.StubClassifierClient") -> "A.BlockAArtifact":
    artifact, _ = block_a_pipeline.run_block_a(
        page_slug="/bk/betboom/promokod/", niche_config=make_niche_config(),
        gsc_export_path=GSC_EXPORT, serp_export_path=SERP_EXPORT,
        competitor_page_paths=[COMPETITOR_PAGE], classifier=axes_stub,
    )
    return artifact


@pytestmark_real
def test_gate_b_to_c_rejects_global_topic_axis_promoted_to_h2_on_real_data():
    """
    Реальная ось 'для старых игроков' (9.87% impr, 0 конкурентов её выделяют в H2)
    классифицируется 1.4h как GLOBAL_TOPIC — должна раствориться в H1/LEAD, а НЕ
    стать отдельным H2. Если skeleton_builder всё равно делает из неё H2 (что
    правдоподобно выглядящая, но неверная генерация) — V1 обязан это поймать.
    """
    old_queries = [
        "betboom промокод для старых пользователей", "промокод бетбум для старых пользователей",
        "промокод бет бум для старых пользователей", "бетбум промокод для старых пользователей",
        "промокоды бетбум для старых пользователей",
    ]
    axes_stub = CA.StubClassifierClient(
        axes_result=CA.AxisGroupingBatch(
            axes=[CA.AxisGroupingResult(axis_name="для старых игроков", axis_keywords=["старых"], matched_queries=old_queries)]
        )
    )
    block_a = _build_real_block_a(axes_stub)
    assert block_a.a1_gsc_axes.data["axes"][0]["class_1_4h"] == "GLOBAL_TOPIC"

    skeleton_stub = SBA.StubSkeletonBuilderClient(
        result=SBA.SkeletonBuildResult(
            rows=[
                SBA.SkeletonContentRow(
                    heading="Промокод BetBoom для старых игроков", gsc_axis_ref="для старых игроков",
                    fanout_axis_type="conditional", formula="F5",
                )
            ]
        )
    )
    artifact_b, gate_b = block_b_pipeline.run_block_b(
        page_slug="/bk/betboom/promokod/", block_a=block_a, skeleton_builder=skeleton_stub,
        outline_builder=OBA.StubOutlineBuilderClient(),
    )
    assert gate_b.status == GateStatus.FAILED
    assert "V1" in gate_b.reason


@pytestmark_real
def test_gate_b_to_c_warns_on_missing_keep_conversion_h2_on_real_data():
    """
    V4: без хотя бы одного KEEP_CONVERSION H2 (retention-контент) — раньше гейт не
    проходил (FAILED). Смягчено оператором 2026-09-20 (ENFORCE_V4_STRUCTURAL_BALANCE=False,
    см. orchestrator/gates.py) — V2-V4 душили гейт B->C формальными количественными
    нормами на стыке, регулярно уходя в бесконечный ретрай без реального шанса
    исправиться за 1-2 попытки. Теперь это warning, не блокировка.
    """
    today_queries = [
        "промокод betboom на сегодня", "промокод бетбум на сегодня", "промокод бет бум на сегодня",
    ]
    axes_stub = CA.StubClassifierClient(
        axes_result=CA.AxisGroupingBatch(
            axes=[CA.AxisGroupingResult(axis_name="на сегодня", axis_keywords=["сегодня"], matched_queries=today_queries)]
        )
    )
    block_a = _build_real_block_a(axes_stub)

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
            ]
        )
    )
    artifact_b, gate_b = block_b_pipeline.run_block_b(
        page_slug="/bk/betboom/promokod/", block_a=block_a, skeleton_builder=skeleton_stub,
        outline_builder=OBA.StubOutlineBuilderClient(),
    )
    assert gate_b.status == GateStatus.PASSED
    assert "KEEP_CONVERSION" in "\n".join(gate_b.warnings)


@pytestmark_real
def test_gate_b_to_c_passes_on_real_data_with_correct_structure():
    """
    Тот же реальный block_a, но Skeleton построен правильно: NICHE_DIFFERENTIATOR
    ось получает H2, плюс есть definitional/catalog(F7)/procedural/KEEP_CONVERSION —
    полный набор V4. Доказывает, что гейт не хронически красный — принимает
    корректный вход.
    """
    today_queries = [
        "промокод betboom на сегодня", "промокод бетбум на сегодня", "промокод бет бум на сегодня",
    ]
    axes_stub = CA.StubClassifierClient(
        axes_result=CA.AxisGroupingBatch(
            axes=[
                CA.AxisGroupingResult(axis_name="на сегодня", axis_keywords=["сегодня"], matched_queries=today_queries),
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
    block_a = _build_real_block_a(axes_stub)
    axes_by_name = {a["axis_name"]: a for a in block_a.a1_gsc_axes.data["axes"]}
    assert axes_by_name["на сегодня"]["class_1_4h"] == "NICHE_DIFFERENTIATOR"
    assert axes_by_name["отыгрыш и вывод"]["class_1_4h"] == "KEEP_CONVERSION"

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
    artifact_b, gate_b = block_b_pipeline.run_block_b(
        page_slug="/bk/betboom/promokod/", block_a=block_a, skeleton_builder=skeleton_stub,
        outline_builder=OBA.StubOutlineBuilderClient(),
    )
    assert gate_b.status == GateStatus.PASSED, gate_b.reason
    # Полный Skeleton включает content + 5.1f + 5.1j + 5.1h + 5.1d, без дублей заголовков
    assert artifact_b.exact_duplicate_headings == []
    assert len(artifact_b.skeleton) == 5 + 3 + 1 + 1 + 4  # content + 5.1f + 5.1j + 5.1h + baseline(YMYL+гэмблинг)

    # round-trip через JSON — артефакт валиден сам по себе
    dumped = artifact_b.model_dump(mode="json")
    reloaded = B.BlockBArtifact.model_validate(dumped)
    assert reloaded.meta.page_slug == "/bk/betboom/promokod/"


# ---------------------------------------------------------------------------
# target_h2_count / reserved_headings — правка после legalbet-hub прогона:
# 1) skeleton отбрасывал часть accepted_gap_h2 и не добирал до нормы H2 по
#    page_type (промпт не знал ни целевого диапазона, ни того, что список
#    обязателен ДОПОЛНИТЕЛЬНО, не вместо старых H2);
# 2) reserved-список 5.1f/5.1h был захардкожен безусловно — на странице с
#    product_pivot=NONE (эти секции code не добавляет вовсе) он ложно "съедал"
#    одобренный accepted_gap_h2 с похожим заголовком, а модель принимала это
#    за дубликат зарезервированного места.
# ---------------------------------------------------------------------------


def test_build_skeleton_user_content_renders_target_count_and_reserved_list():
    content = SBA.build_skeleton_user_content(
        axes=[], vertex_hints=[], accepted_gap_h2=[], target_query="q",
        target_h2_count=(12, 16), reserved_headings=["Преимущества и недостатки"],
    )
    assert "12-16" in content
    assert "ДОПОЛНИТЕЛЬНО" in content
    assert "Преимущества и недостатки" in content
    assert "FAQ" in content  # always-reserved остаётся всегда


def test_build_skeleton_user_content_omits_count_line_when_not_given():
    content = SBA.build_skeleton_user_content(
        axes=[], vertex_hints=[], accepted_gap_h2=[], target_query="q",
    )
    assert "диапазоне" not in content
    # always-reserved есть, product-pivot список — нет
    assert "FAQ" in content
    assert "Преимущества и недостатки" not in content


def test_build_skeleton_user_content_excludes_global_topic_from_h2_requirement():
    """Регрессия (legalbet_vse_promokodi, 2026-09-21): GLOBAL_TOPIC-ось не должна
    попадать в 'ОБЯЗАННЫЕ получить точку входа (H2 ИЛИ H3)' — иначе промпт прямо
    противоречит V1 (см. skeleton_validator.validate_v2 докстринг)."""
    content = SBA.build_skeleton_user_content(
        axes=[
            {"axis_name": "ставки на спорт", "impr_pct": 8.05, "class_1_4h": "GLOBAL_TOPIC"},
            {"axis_name": "фрибет", "impr_pct": 22.71, "class_1_4h": "MANDATORY_H2"},
        ],
        vertex_hints=[], accepted_gap_h2=[], target_query="q",
    )
    gate_required_idx = content.find("ОБЯЗАННЫЕ получить точку входа")
    assert gate_required_idx == -1 or "ставки на спорт" not in content[gate_required_idx:gate_required_idx + 500]
    assert "ставки на спорт" in content  # упомянута — но в блоке "НЕ строй под них отдельный H2/H3"
    assert "НЕ строй под них отдельный H2/H3" in content


def test_build_skeleton_user_content_renders_raw_competitor_headings_and_hard_rule():
    """
    2026-09-20: раньше skeleton_builder вообще не видел a6_csm — модель добирала H2
    из общих знаний о нише вместо реальной структуры топ-5 конкурентов. Проверяем,
    что сырые заголовки конкурентов реально попадают в user-content дословно (не
    урезаются и не перефразируются), и что жёсткое правило заземления присутствует.
    """
    competitor_headings = [
        {
            "competitor_name": "Конкурент А",
            "main_url": "https://a.example/",
            "headings": [
                {"heading_text": "Как получить промокод BetBoom", "level": 2,
                 "heading_class": "SEMANTIC", "mapped_axis": "как получить"},
                {"heading_text": "Методология проверки", "level": 2,
                 "heading_class": "STRUCTURAL", "mapped_axis": None},
            ],
        },
    ]
    content = SBA.build_skeleton_user_content(
        axes=[], vertex_hints=[], accepted_gap_h2=[], target_query="промокод бетбум",
        competitor_headings=competitor_headings,
    )
    assert "Конкурент А" in content
    assert "Как получить промокод BetBoom" in content
    assert "STRUCTURAL — не содержательная тема, не заимствовать" in content
    assert "ЗАПРЕЩЕНО добавлять H2 только потому, что тема 'звучит уместно для ниши'" in content


def test_build_skeleton_user_content_no_competitor_block_when_not_given():
    content = SBA.build_skeleton_user_content(
        axes=[], vertex_hints=[], accepted_gap_h2=[], target_query="q",
    )
    assert "СЫРАЯ СТРУКТУРА ТОП-5 КОНКУРЕНТОВ" not in content


def _minimal_block_a(*, page_type: "A.PageType", product_pivot: "A.ProductPivot") -> "A.BlockAArtifact":
    return A.BlockAArtifact(
        meta=A.ArtifactMeta(page_slug="/x/", block=A.PipelineBlock.A),
        niche_config=A.NicheConfig(
            entity_frame=A.EntityFrameConfig(
                main_entity="x", entity_type="категория", trigger="t", context="c",
            ),
            niche=A.NicheMeta(vertical="беттинг", is_ymyl=True, product_pivot=product_pivot, page_type=page_type),
            target=A.TargetConfig(target_query="q", url_slug="/x/"),
            inputs_available=A.InputsAvailable(
                gsc_export=False, serp_highlights=False, competitors_list=False, wordstat_export=False
            ),
        ),
        pivot_decision=A.PivotDecision(
            needs_own_page=True,
            fanout_axes=[A.FanOutAxisEntry(axis_type=A.FanOutAxisType.DEFINITIONAL, reformulation="что такое x")],
        ),
    )


def test_pipeline_passes_hub_target_count_and_no_reserved_when_pivot_none():
    block_a = _minimal_block_a(page_type=A.PageType.HUB, product_pivot=A.ProductPivot.NONE)
    skeleton_stub = SBA.StubSkeletonBuilderClient(result=SBA.SkeletonBuildResult(rows=[]))

    block_b_pipeline.build_block_b_artifact(
        page_slug="/x/", block_a=block_a, skeleton_builder=skeleton_stub,
        outline_builder=OBA.StubOutlineBuilderClient(),
    )

    assert skeleton_stub.last_kwargs["target_h2_count"] == (12, 16)  # H2_COUNT_NORMS_BY_PAGE_TYPE["hub"]
    assert skeleton_stub.last_kwargs["reserved_headings"] == []  # product_pivot=NONE -> код их не добавит


def test_pipeline_passes_raw_a6_csm_competitor_headings_filtered_to_h2_h3():
    """
    2026-09-20: agents/block_b/pipeline.py раньше не читал block_a.a6_csm вообще —
    skeleton_builder получал только производные секции (a1/a7/a11/a17), реальная
    структура топ-5 конкурентов терялась целиком до промпта. Проверяем, что
    _competitor_headings_from_block_a реально извлекает все SEMANTIC/STRUCTURAL
    заголовки уровня H2/H3 без урезания (до 5 конкурентов, лимит самой схемы A.6),
    отбрасывая H1/H4.
    """
    block_a = _minimal_block_a(page_type=A.PageType.NICHE, product_pivot=A.ProductPivot.NONE)
    block_a = block_a.model_copy(update={
        "a6_csm": A.FlexibleSection(
            available=True, source="test", schema_hint="BlockA6Csm",
            data={
                "competitors": [
                    {
                        "competitor_name": "Конкурент 1",
                        "main_url": "https://c1.example/",
                        "semantic_count": 2, "structural_count": 1,
                        "headings": [
                            {"heading_text": "Заголовок страницы H1", "level": 1,
                             "heading_class": "SEMANTIC", "mapped_axis": None},
                            {"heading_text": "Как получить промокод", "level": 2,
                             "heading_class": "SEMANTIC", "mapped_axis": "как получить"},
                            {"heading_text": "Подпункт условий", "level": 3,
                             "heading_class": "SEMANTIC", "mapped_axis": None},
                            {"heading_text": "Глубокий подпункт", "level": 4,
                             "heading_class": "SEMANTIC", "mapped_axis": None},
                            {"heading_text": "FAQ", "level": 2,
                             "heading_class": "STRUCTURAL", "mapped_axis": None},
                        ],
                    },
                    {
                        "competitor_name": "Конкурент 2",
                        "main_url": "https://c2.example/",
                        "semantic_count": 1, "structural_count": 0,
                        "headings": [
                            {"heading_text": "Сравнение бонусов", "level": 2,
                             "heading_class": "SEMANTIC", "mapped_axis": None},
                        ],
                    },
                ],
            },
        )
    })
    skeleton_stub = SBA.StubSkeletonBuilderClient(result=SBA.SkeletonBuildResult(rows=[]))

    block_b_pipeline.build_block_b_artifact(
        page_slug="/x/", block_a=block_a, skeleton_builder=skeleton_stub,
        outline_builder=OBA.StubOutlineBuilderClient(),
    )

    passed = skeleton_stub.last_kwargs["competitor_headings"]
    assert len(passed) == 2  # оба конкурента без урезания
    c1_headings = [h["heading_text"] for h in passed[0]["headings"]]
    assert "Как получить промокод" in c1_headings
    assert "Подпункт условий" in c1_headings
    assert "FAQ" in c1_headings  # STRUCTURAL тоже передаётся, но с меткой — не выбрасывается
    assert "Заголовок страницы H1" not in c1_headings  # H1 не сопоставим со Skeleton
    assert "Глубокий подпункт" not in c1_headings  # H4 отфильтрован
    assert passed[1]["competitor_name"] == "Конкурент 2"


def test_pipeline_passes_product_pivot_reserved_headings_when_pivot_set():
    block_a = _minimal_block_a(page_type=A.PageType.NICHE, product_pivot=A.ProductPivot.PROMOKOD)
    skeleton_stub = SBA.StubSkeletonBuilderClient(result=SBA.SkeletonBuildResult(rows=[]))

    block_b_pipeline.build_block_b_artifact(
        page_slug="/x/", block_a=block_a, skeleton_builder=skeleton_stub,
        outline_builder=OBA.StubOutlineBuilderClient(),
    )

    assert skeleton_stub.last_kwargs["target_h2_count"] == (5, 8)  # H2_COUNT_NORMS_BY_PAGE_TYPE["niche"]
    assert set(skeleton_stub.last_kwargs["reserved_headings"]) == set(SBA.PRODUCT_PIVOT_RESERVED_HEADINGS)


def test_intent_sourced_gsc_axis_ref_not_nulled_as_invented_axis():
    """
    2026-09-17, сразу после подключения intent_library/coverage_matrix к
    production_agents.py: H2-строки из A.17 Page Intent Set пишут в
    gsc_axis_ref буквально intent_id ("rating_methodology"), не имя реальной
    GSC-оси (см. skeleton_builder_agent.py — так и задумано, "видно
    происхождение H2 в дальнейшем аудите"). Более ранняя защита от придуманных
    осей (_to_skeleton_row, см. её докстринг) не различала эти два случая и
    тихо обнуляла intent_id как будто это несуществующая ось — вся A.17-цепочка
    ломалась бы этим на первом же реальном прогоне.
    """
    block_a = _minimal_block_a(page_type=A.PageType.HUB, product_pivot=A.ProductPivot.NONE)
    block_a = block_a.model_copy(update={
        "a17_intent_coverage": A.FlexibleSection(available=True, data={"matrix": [
            {"intent_id": "rating_methodology", "decision": "OPTIONAL", "default_formula": "F3", "description": "d"},
        ]}),
    })
    skeleton_stub = SBA.StubSkeletonBuilderClient(result=SBA.SkeletonBuildResult(rows=[
        SBA.SkeletonContentRow(
            heading="Как мы формируем рейтинг", gsc_axis_ref="rating_methodology",
            fanout_axis_type="quantitative", formula="F3",
        ),
    ]))

    artifact = block_b_pipeline.build_block_b_artifact(
        page_slug="/x/", block_a=block_a, skeleton_builder=skeleton_stub,
        outline_builder=OBA.StubOutlineBuilderClient(),
    )

    row = next(r for r in artifact.skeleton if r.heading == "Как мы формируем рейтинг")
    assert row.gsc_axis_ref == "rating_methodology"  # НЕ обнулено


def test_content_h2_reordered_into_canonical_reading_flow():
    """
    2026-09-17, прямой отзыв оператора на реальном черновике ("структура текста
    кал"): порядок content-H2 раньше был буквально порядком ответа LLM, ничем не
    перепроверялся. Здесь skeleton_builder намеренно возвращает "рваный" порядок
    (процедурный первым, определение последним) — build_block_b_artifact обязан
    переставить их в канонический читательский поток (definitional -> trust ->
    quantitative/comparative -> restrictive/conditional -> procedural -> next_step)
    и перенумеровать (row.number должен отражать финальный порядок).
    """
    block_a = _minimal_block_a(page_type=A.PageType.HUB, product_pivot=A.ProductPivot.NONE)
    skeleton_stub = SBA.StubSkeletonBuilderClient(result=SBA.SkeletonBuildResult(rows=[
        SBA.SkeletonContentRow(heading="Как начать", fanout_axis_type="procedural", formula="F3"),
        SBA.SkeletonContentRow(heading="Что дальше", fanout_axis_type="next_step", formula="F3"),
        SBA.SkeletonContentRow(heading="Что такое X", fanout_axis_type="definitional", formula="F2"),
        SBA.SkeletonContentRow(heading="Рейтинг X", fanout_axis_type="quantitative", formula="F7"),
        SBA.SkeletonContentRow(heading="Легальность X", fanout_axis_type="trust", formula="F5"),
    ]))

    artifact = block_b_pipeline.build_block_b_artifact(
        page_slug="/x/", block_a=block_a, skeleton_builder=skeleton_stub,
        outline_builder=OBA.StubOutlineBuilderClient(),
    )

    content_headings = [r.heading for r in artifact.skeleton if r.role == B.SkeletonSectionRole.CONTENT]
    assert content_headings == ["Что такое X", "Легальность X", "Рейтинг X", "Как начать", "Что дальше"]

    numbers = [r.number for r in artifact.skeleton if r.role == B.SkeletonSectionRole.CONTENT]
    assert numbers == [1, 2, 3, 4, 5]  # перенумеровано по финальному порядку, не по исходному


# ---------------------------------------------------------------------------
# GAP-дифференциаторы (semantic_gap_agent, вызывается между skeleton_builder и
# outline_builder) — 2026-09-22, по прямому запросу оператора
# ---------------------------------------------------------------------------


def test_gap_differentiators_are_filtered_capped_and_marked():
    """
    semantic_gap_client опционален (None по умолчанию — старое поведение без него,
    уже покрыто остальными тестами файла, ни один не передаёт этот параметр).
    Когда передан: is_gap=false и пункты без gap_reasoning отбрасываются, пункт,
    пересекающийся по словам с уже существующим заголовком Skeleton ("Как
    активировать промокод" vs "Как активировать промокод в приложении"), тоже
    отбрасывается — а не только то, что нашёл сам semantic_gap_agent через
    is_gap (тот сравнивал с конкурентами, не с нашим итоговым Skeleton). Из
    оставшихся кандидатов берётся автоматически топ-3 (без ручного апрува —
    прямой выбор оператора), с меткой объёма для outline_builder.
    """
    block_a = _minimal_block_a(page_type=A.PageType.NICHE, product_pivot=A.ProductPivot.NONE)
    block_a = block_a.model_copy(update={
        "a6_csm": A.FlexibleSection(
            available=True, source="test", schema_hint="BlockA6Csm",
            data={"competitors": [{
                "competitor_name": "Конкурент 1", "main_url": "https://c1.example/",
                "semantic_count": 1, "structural_count": 0,
                "headings": [{"heading_text": "Промокоды", "level": 1, "heading_class": "SEMANTIC", "mapped_axis": None}],
                "body_text": "Текст страницы конкурента про промокоды.",
            }]},
        ),
    })

    skeleton_stub = SBA.StubSkeletonBuilderClient(result=SBA.SkeletonBuildResult(rows=[
        SBA.SkeletonContentRow(
            heading="Как активировать промокод в приложении", fanout_axis_type="procedural", formula="F1",
        ),
    ]))

    gap_result = SGA.SemanticGapAnalysisResult(
        rationale="test",
        structure=[
            SGA.StructureItem(level=2, title="Не пробел, есть у нас", is_gap=False, gap_reasoning=None),
            SGA.StructureItem(
                level=3, title="Как активировать промокод", is_gap=True,
                gap_reasoning="почти дословно уже есть в Skeleton — должен быть отфильтрован",
            ),
            SGA.StructureItem(level=3, title="Дифференциатор 1", is_gap=True, gap_reasoning="причина 1"),
            SGA.StructureItem(level=3, title="Дифференциатор 2", is_gap=True, gap_reasoning="причина 2"),
            SGA.StructureItem(level=3, title="Дифференциатор 3", is_gap=True, gap_reasoning="причина 3"),
            SGA.StructureItem(level=3, title="Дифференциатор 4 (лишний)", is_gap=True, gap_reasoning="причина 4"),
        ],
    )
    gap_stub = SGA.StubSemanticGapClient(result=gap_result)
    outline_stub = OBA.StubOutlineBuilderClient()

    block_b_pipeline.build_block_b_artifact(
        page_slug="/x/", block_a=block_a, skeleton_builder=skeleton_stub,
        outline_builder=outline_stub, semantic_gap_client=gap_stub,
    )

    faq_candidates = outline_stub.last_kwargs["faq_candidate_questions"]
    differentiators = [c for c in faq_candidates if c.startswith("[ДИФФЕРЕНЦИАТОР")]

    assert len(differentiators) == 3  # топ-3, не 4 — лишний обрезан
    assert not any("Как активировать промокод" in c and "Дифференциатор" not in c for c in differentiators)
    assert "Не пробел, есть у нас" not in "\n".join(differentiators)  # is_gap=false не попал
    for c in differentiators:
        assert "300-500 символов" in c
    assert any("Дифференциатор 1" in c for c in differentiators)
    assert any("Дифференциатор 2" in c for c in differentiators)
    assert any("Дифференциатор 3" in c for c in differentiators)
    assert not any("Дифференциатор 4" in c for c in differentiators)


def test_subintent_coverage_computed_from_semantic_gap_inventory():
    """Ф3 SIC (2.2, план внедрения legalbet-skill): subintent_inventory из того
    же вызова semantic_gap_client.analyze() сверяется кодом с финальным
    Skeleton+FAQ, не остаётся отброшенным вместе с остальным result."""
    block_a = _minimal_block_a(page_type=A.PageType.NICHE, product_pivot=A.ProductPivot.NONE)
    block_a = block_a.model_copy(update={
        "a6_csm": A.FlexibleSection(
            available=True, source="test", schema_hint="BlockA6Csm",
            data={"competitors": [{
                "competitor_name": "Конкурент 1", "main_url": "https://c1.example/",
                "semantic_count": 1, "structural_count": 0,
                "headings": [{"heading_text": "Промокоды", "level": 1, "heading_class": "SEMANTIC", "mapped_axis": None}],
                "body_text": "Текст страницы конкурента про промокоды.",
            }]},
        ),
    })

    skeleton_stub = SBA.StubSkeletonBuilderClient(result=SBA.SkeletonBuildResult(rows=[
        SBA.SkeletonContentRow(heading="Как активировать промокод", fanout_axis_type="procedural", formula="F1"),
    ]))
    gap_result = SGA.SemanticGapAnalysisResult(
        rationale="test",
        structure=[SGA.StructureItem(level=2, title="x", is_gap=False)],
        subintent_inventory=[
            SGA.SubintentRow(
                subintent_id="как-активировать", phrasing="Как активировать промокод",
                is_core=True, target_magnitude="action",
            ),
            SGA.SubintentRow(
                subintent_id="нужен-ли-депозит", phrasing="Нужен ли депозит для промокода",
                is_core=True, target_magnitude="fact",
            ),
            SGA.SubintentRow(
                subintent_id="секретный-код", phrasing="Есть ли секретный промокод",
                is_core=False, target_magnitude="intent",
            ),
        ],
    )
    gap_stub = SGA.StubSemanticGapClient(result=gap_result)
    outline_stub = OBA.StubOutlineBuilderClient()

    artifact = block_b_pipeline.build_block_b_artifact(
        page_slug="/x/", block_a=block_a, skeleton_builder=skeleton_stub,
        outline_builder=outline_stub, semantic_gap_client=gap_stub,
    )

    sic = artifact.subintent_coverage
    assert sic is not None
    assert sic.core_total == 2
    assert sic.core_closed == 1  # "как активировать" закрыт Skeleton'ом, депозит — нет
    assert sic.uncovered_core_phrasings == ["Нужен ли депозит для промокода"]
    assert sic.peripheral_total == 1
    assert sic.peripheral_closed == 0
    assert not sic.is_ok  # ядро 50% < 100%


def test_subintent_coverage_none_when_no_semantic_gap_client():
    block_a = _minimal_block_a(page_type=A.PageType.NICHE, product_pivot=A.ProductPivot.NONE)
    skeleton_stub = SBA.StubSkeletonBuilderClient(result=SBA.SkeletonBuildResult(rows=[
        SBA.SkeletonContentRow(heading="x", fanout_axis_type="definitional", formula="F1"),
    ]))
    outline_stub = OBA.StubOutlineBuilderClient()

    artifact = block_b_pipeline.build_block_b_artifact(
        page_slug="/x/", block_a=block_a, skeleton_builder=skeleton_stub, outline_builder=outline_stub,
    )
    assert artifact.subintent_coverage is None


def test_gap_differentiators_skipped_when_no_semantic_gap_client():
    """semantic_gap_client=None (дефолт) — старое поведение, шаг просто не выполняется."""
    block_a = _minimal_block_a(page_type=A.PageType.NICHE, product_pivot=A.ProductPivot.NONE)
    skeleton_stub = SBA.StubSkeletonBuilderClient(result=SBA.SkeletonBuildResult(rows=[]))
    outline_stub = OBA.StubOutlineBuilderClient()

    block_b_pipeline.build_block_b_artifact(
        page_slug="/x/", block_a=block_a, skeleton_builder=skeleton_stub, outline_builder=outline_stub,
    )

    faq_candidates = outline_stub.last_kwargs["faq_candidate_questions"]
    assert not any(c.startswith("[ДИФФЕРЕНЦИАТОР") for c in faq_candidates)


# ---------------------------------------------------------------------------
# 2026-09-26: бюджет таблиц на странице (макс. 5 суммарно, по прямому запросу
# оператора), outline_builder выбирает table_headings разом по всему Skeleton.
# ---------------------------------------------------------------------------


def test_max_additional_tables_subtracts_forced_5_1f_sections():
    """is_ymyl+product_pivot -> появятся 2 обязательные table-секции (5.1f
    PRODUCT_COMPARISON/PROS_CONS) -> outline_builder получает бюджет 5-2=3."""
    block_a = _minimal_block_a(page_type=A.PageType.HUB, product_pivot=A.ProductPivot.PROMOKOD)
    skeleton_stub = SBA.StubSkeletonBuilderClient(result=SBA.SkeletonBuildResult(rows=[
        SBA.SkeletonContentRow(heading="Что такое x", fanout_axis_type="definitional", formula="F2"),
    ]))
    outline_stub = OBA.StubOutlineBuilderClient()

    block_b_pipeline.build_block_b_artifact(
        page_slug="/x/", block_a=block_a, skeleton_builder=skeleton_stub, outline_builder=outline_stub,
    )

    assert outline_stub.last_kwargs["max_additional_tables"] == 3


def test_max_additional_tables_full_budget_without_forced_sections():
    """product_pivot=NONE -> 5.1f-секции не добавляются -> весь бюджет 5 достаётся outline_builder."""
    block_a = _minimal_block_a(page_type=A.PageType.NICHE, product_pivot=A.ProductPivot.NONE)
    skeleton_stub = SBA.StubSkeletonBuilderClient(result=SBA.SkeletonBuildResult(rows=[
        SBA.SkeletonContentRow(heading="Что такое x", fanout_axis_type="definitional", formula="F2"),
    ]))
    outline_stub = OBA.StubOutlineBuilderClient()

    block_b_pipeline.build_block_b_artifact(
        page_slug="/x/", block_a=block_a, skeleton_builder=skeleton_stub, outline_builder=outline_stub,
    )

    assert outline_stub.last_kwargs["max_additional_tables"] == 5


def test_table_headings_from_outline_filtered_and_persisted_on_artifact():
    """outline_result.table_headings: невалидный заголовок отфильтрован, лишнее
    сверх лимита обрезано, валидное дошло до артефакта."""
    block_a = _minimal_block_a(page_type=A.PageType.NICHE, product_pivot=A.ProductPivot.NONE)
    skeleton_stub = SBA.StubSkeletonBuilderClient(result=SBA.SkeletonBuildResult(rows=[
        SBA.SkeletonContentRow(heading="Заголовок А", fanout_axis_type="definitional", formula="F2"),
        SBA.SkeletonContentRow(heading="Заголовок Б", fanout_axis_type="definitional", formula="F2"),
    ]))
    outline_stub = OBA.StubOutlineBuilderClient(result=OBA.OutlineResult(
        row_briefs=[], table_headings=["Заголовок А", "Несуществующий заголовок", "Заголовок Б"],
    ))

    artifact = block_b_pipeline.build_block_b_artifact(
        page_slug="/x/", block_a=block_a, skeleton_builder=skeleton_stub, outline_builder=outline_stub,
    )

    assert artifact.table_headings == ["Заголовок А", "Заголовок Б"]  # "Несуществующий" отфильтрован


def test_outline_user_content_states_table_budget():
    content = OBA._user_content(
        skeleton_headings=[{"heading": "H2", "gsc_axis_ref": None, "formula": None}],
        key_facts=[], faq_candidate_questions=[], max_additional_tables=3,
    )
    assert "от 0 до 3 заголовков" in content


def test_outline_user_content_zero_budget_asks_for_empty_list():
    content = OBA._user_content(
        skeleton_headings=[{"heading": "H2", "gsc_axis_ref": None, "formula": None}],
        key_facts=[], faq_candidate_questions=[], max_additional_tables=0,
    )
    assert "table_headings пустым списком" in content


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
