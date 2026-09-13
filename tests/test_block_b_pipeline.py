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
        B.SkeletonSectionRole.DECISION_WHEN_NOT,
        B.SkeletonSectionRole.DECISION_SCENARIOS,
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
def test_gate_b_to_c_rejects_missing_keep_conversion_h2_on_real_data():
    """V4: без хотя бы одного KEEP_CONVERSION H2 (retention-контент) гейт не проходит."""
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
    assert gate_b.status == GateStatus.FAILED
    assert "KEEP_CONVERSION" in gate_b.reason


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
    # Полный Skeleton включает content + 5.1f + 5.1h + 5.1d, без дублей заголовков
    assert artifact_b.exact_duplicate_headings == []
    assert len(artifact_b.skeleton) == 5 + 3 + 2 + 4  # content + 5.1f + 5.1h + baseline(YMYL+гэмблинг)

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


def test_pipeline_passes_product_pivot_reserved_headings_when_pivot_set():
    block_a = _minimal_block_a(page_type=A.PageType.NICHE, product_pivot=A.ProductPivot.PROMOKOD)
    skeleton_stub = SBA.StubSkeletonBuilderClient(result=SBA.SkeletonBuildResult(rows=[]))

    block_b_pipeline.build_block_b_artifact(
        page_slug="/x/", block_a=block_a, skeleton_builder=skeleton_stub,
        outline_builder=OBA.StubOutlineBuilderClient(),
    )

    assert skeleton_stub.last_kwargs["target_h2_count"] == (5, 8)  # H2_COUNT_NORMS_BY_PAGE_TYPE["niche"]
    assert set(skeleton_stub.last_kwargs["reserved_headings"]) == set(SBA.PRODUCT_PIVOT_RESERVED_HEADINGS)


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
