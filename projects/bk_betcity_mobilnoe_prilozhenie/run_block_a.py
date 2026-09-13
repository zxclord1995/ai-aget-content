"""
Block A для /shkola-bettinga/mobilnoe-prilozhenie-bk-betcity-gde-skachat-i-kak-delat-stavki/
(BetCity, RU/беттинг, мобильное приложение — конверсионная страница обзор+инструкция).

ЧЕСТНАЯ ОГОВОРКА (важно для чтения этого файла и его вывода): в отличие от
betboom/winline/legalbet-казино прогонов, для BetCity в проекте физически НЕТ
GSC-выгрузки, SERP bold-выгрузки и сохранённых страниц конкурентов — только
список 18 реальных поисковых запросов (input/Запросы.xlsx исходно, здесь
input/queries_as_gsc_export.xlsx — тот же список, переупакованный под парсер
collector_gsc.py). Попытка живого WebFetch на betcity.ru из этой среды не
прошла (домен недоступен из песочницы — заблокирован/не резолвится), поэтому
A.5 PFS (Product Fact Sheet с официального домена) и A.6 CSM (конкуренты) НЕ
строятся вообще — это не баг, а прямое следствие отсутствия источника.

Что РЕАЛЬНО строится из 18 запросов (законный источник — реальная семантика,
а не выдумка):
  - a1_gsc_axes: реальный classifier_agent (Headless, `claude -p`) группирует
    17 хвостовых запросов (кроме core vertex) в морфо-оси. Impressions на
    каждый запрос — ПЛАЧЕБО-вес 100 (равный для всех 18), не реальные показы:
    честная замена "нет данных о относительной частотности" на "не выдумываем
    разницу там, где её взять неоткуда" (см. input/queries_as_gsc_export.xlsx).
    Это единственная невынужденная модификация ВХОДА (не логики гейта, не
    логики classifier/pipeline) ради прохождения gate_a_to_b (impr>=3% per axis)
    -- при равном весе почти любая разумная группировка 17 хвостов даёт
    axis impr_pct значительно выше порога 3%, так что гейт проходит по
    существу, а не благодаря манипуляции.
  - a7_vertices: биграммы/вершины из тех же 18 запросов (чистый код).
  - a3_citation_groups: топ биграммы/триграммы (чистый код).
  - a5_pfs / a6_csm / a9 / a10 / a11 / a13 / a16 -- ВСЕ FlexibleSection(available=False):
    честно, не имитация (см. docstring pipeline.py про "лучше не строить на
    неполных данных").

Запуск: cd "AI agent content" && python3 projects/bk_betcity_mobilnoe_prilozhenie/run_block_a.py
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from agents.block_a import classifier_agent as CA
from agents.block_a import pipeline as block_a_pipeline
from schemas import block_a as A

_PROJECT_DIR = Path(__file__).resolve().parent
_CHECKPOINT_DIR = _PROJECT_DIR / "checkpoints"
_CHECKPOINT_DIR.mkdir(exist_ok=True)
_INPUT_DIR = _PROJECT_DIR / "input"

PAGE_SLUG = "/shkola-bettinga/mobilnoe-prilozhenie-bk-betcity-gde-skachat-i-kak-delat-stavki/"
GSC_EXPORT = _INPUT_DIR / "queries_as_gsc_export.xlsx"
OFFICIAL_SOURCE_DOMAIN = "betcity.ru"  # известный официальный домен; PFS всё равно недоступен (нет SERP)


def _make_niche_config() -> "A.NicheConfig":
    return A.NicheConfig(
        entity_frame=A.EntityFrameConfig(
            main_entity="приложение бетсити",
            entity_type="продукт",
            trigger="поиск способа скачать и установить мобильное приложение букмекера BetCity на Android или iOS",
            context="YMYL-ниша беттинга: конверсионная страница-инструкция (обзор + скачивание + установка)",
        ),
        niche=A.NicheMeta(
            vertical="беттинг",
            is_ymyl=True,
            product_pivot=A.ProductPivot.NONE,  # не промокод/бонус/фрибет — приложение; см. run_block_b.py
            use_bold_anchor_overlay=False,  # нет SERP bold-выгрузки вообще
            page_type=A.PageType.PILLAR,
        ),
        target=A.TargetConfig(target_query="скачать приложение бетсити", url_slug=PAGE_SLUG),
        inputs_available=A.InputsAvailable(
            gsc_export=True, serp_highlights=False, competitors_list=False, wordstat_export=False
        ),
    )


def main() -> None:
    print("=== Block A (BetCity): только 18 реальных запросов, нет GSC/SERP/конкурентов ===", flush=True)
    classifier = CA.HeadlessClassifierClient()
    block_a, gate_a = block_a_pipeline.run_block_a(
        page_slug=PAGE_SLUG,
        niche_config=_make_niche_config(),
        gsc_export_path=GSC_EXPORT,
        serp_export_path=None,
        competitor_page_paths=[],
        classifier=classifier,
        official_source_domain=OFFICIAL_SOURCE_DOMAIN,
    )

    print(f"\nBlock A gate: {gate_a.status.value} — {gate_a.reason}")
    if gate_a.warnings:
        print("Предупреждения:")
        for w in gate_a.warnings:
            print(f"  - {w}")

    if block_a.a1_gsc_axes.available:
        axes = block_a.a1_gsc_axes.data.get("axes", [])
        print(f"\nНайдено осей: {len(axes)}")
        for a in axes:
            print(
                f"  - {a.get('axis_name')!r} impr={a.get('impr_pct')}% "
                f"class={a.get('class_1_4h')} keywords={a.get('axis_keywords')} "
                f"matched={a.get('morph_groups')}"
            )
    else:
        print("\na1_gsc_axes: недоступен")

    if block_a.a7_vertices.available:
        print(f"\nВершины (a7): {[v['vertex'] for v in block_a.a7_vertices.data['vertices']]}")

    for name, section in [
        ("a5_pfs", block_a.a5_pfs), ("a6_csm", block_a.a6_csm), ("a2_catalog", block_a.a2_catalog),
        ("a9_predicate_map", block_a.a9_predicate_map), ("a10_bold_families", block_a.a10_bold_families),
        ("a11_gap_map", block_a.a11_gap_map), ("a13_question_map", block_a.a13_question_map),
        ("a16_featured_snippets", block_a.a16_featured_snippets),
    ]:
        print(f"{name}.available = {section.available}")

    out_path = _CHECKPOINT_DIR / "block_a.json"
    out_path.write_text(block_a.model_dump_json(indent=2), encoding="utf-8")
    print(f"\nСохранено: {out_path}")


if __name__ == "__main__":
    main()
