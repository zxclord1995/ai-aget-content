"""
Block A для /shkola-bettinga/prilozhenie-liga-stavok-skachat-na-android-i-ios/
(Лига Ставок, RU/беттинг, мобильное приложение — конверсионная страница обзор+инструкция).

В отличие от прогона BetCity: здесь ЕСТЬ 8 сохранённых страниц конкурентов
(a6_csm строится реально), реальные частотности Wordstat (не placebo-вес 100) и
официальный домен ligastavok.ru среди источников (одна из страниц — help-center
ligastavok.ru). a5_pfs через штатный pfs_builder не строится (нет SERP bold-
выгрузки), но досевается из фактовой библиотеки в run_block_c/d
(fact_library.generator_feed) — см. те скрипты.

Запуск: cd "AI agent content" && python3 projects/bk_ligastavok_prilozhenie/run_block_a.py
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
_ROOT_INPUT = _ROOT / "input"

PAGE_SLUG = "/shkola-bettinga/prilozhenie-liga-stavok-skachat-na-android-i-ios/"
GSC_EXPORT = _INPUT_DIR / "queries_as_gsc_export.xlsx"
OFFICIAL_SOURCE_DOMAIN = "ligastavok.ru"

_COMPETITOR_PATTERNS = ["*Лига Ставок*", "*iga Stavok*", "sport.vbr.ru.html"]


def _competitor_paths() -> list[Path]:
    seen: dict[str, Path] = {}
    for pat in _COMPETITOR_PATTERNS:
        for p in _ROOT_INPUT.glob(pat):
            if p.is_file() and p.suffix.lower() in (".html", ".htm", ".mhtml", ".mht"):
                seen[p.name] = p
    return sorted(seen.values(), key=lambda p: p.name)


def _make_niche_config() -> "A.NicheConfig":
    return A.NicheConfig(
        entity_frame=A.EntityFrameConfig(
            main_entity="приложение лига ставок",
            entity_type="продукт",
            trigger="поиск способа скачать и установить мобильное приложение БК «Лига Ставок» на Android или iOS",
            context="YMYL-ниша беттинга: конверсионная страница-инструкция (обзор + скачивание + установка)",
        ),
        niche=A.NicheMeta(
            vertical="беттинг",
            is_ymyl=True,
            product_pivot=A.ProductPivot.NONE,
            use_bold_anchor_overlay=False,
            page_type=A.PageType.PILLAR,
        ),
        target=A.TargetConfig(target_query="скачать лига ставок", url_slug=PAGE_SLUG),
        inputs_available=A.InputsAvailable(
            gsc_export=True, serp_highlights=False, competitors_list=True, wordstat_export=True
        ),
    )


def main() -> None:
    competitors = _competitor_paths()
    print(f"=== Block A (Лига Ставок): Wordstat (реальные частоты) + {len(competitors)} страниц конкурентов ===", flush=True)
    for c in competitors:
        print(f"  - {c.name}")

    classifier = CA.HeadlessClassifierClient()
    block_a, gate_a = block_a_pipeline.run_block_a(
        page_slug=PAGE_SLUG,
        niche_config=_make_niche_config(),
        gsc_export_path=GSC_EXPORT,
        serp_export_path=None,
        competitor_page_paths=competitors,
        classifier=classifier,
        official_source_domain=OFFICIAL_SOURCE_DOMAIN,
    )

    print(f"\nBlock A gate: {gate_a.status.value} — {gate_a.reason}")
    for w in gate_a.warnings:
        print(f"  warn: {w}")

    if block_a.a1_gsc_axes.available:
        axes = block_a.a1_gsc_axes.data.get("axes", [])
        print(f"\nОсей: {len(axes)}")
        for a in axes:
            print(f"  - {a.get('axis_name')!r} impr={a.get('impr_pct')}% class={a.get('class_1_4h')} "
                  f"keywords={a.get('axis_keywords')}")

    for name, section in [
        ("a2_catalog", block_a.a2_catalog), ("a3_citation_groups", block_a.a3_citation_groups),
        ("a5_pfs", block_a.a5_pfs), ("a6_csm", block_a.a6_csm), ("a7_vertices", block_a.a7_vertices),
        ("a11_gap_map", block_a.a11_gap_map), ("a13_question_map", block_a.a13_question_map),
    ]:
        print(f"{name}.available = {section.available}")

    if block_a.a6_csm.available:
        comps = block_a.a6_csm.data.get("competitors", [])
        print(f"\na6_csm: {len(comps)} конкурентов, заголовков суммарно "
              f"{sum(len(c.get('headings', [])) for c in comps)}")

    out_path = _CHECKPOINT_DIR / "block_a.json"
    out_path.write_text(block_a.model_dump_json(indent=2), encoding="utf-8")
    print(f"\nСохранено: {out_path} (гейт: {gate_a.status.value})")


if __name__ == "__main__":
    main()
