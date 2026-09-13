"""
Прогон "с нуля" v5 для /bk/betboom/promokod/, Block A ТОЛЬКО — реальные коллекторы
(GSC/SERP/конкуренты) + classifier_agent (headless), без переиспользования
чекпоинтов прошлых версий (v1-v4 / _betboom_fresh_checkpoints). Старая логика
detect_gaps (1.5, "ровно 2 H2 + 1 факт") здесь всё ещё вызывается пайплайном
(agents/block_a/pipeline.py её не убирает) — её результат в a11_gap_map
перезаписывается ПОСЛЕ, новой логикой semantic_gap_agent.py, отдельным скриптом
run_betboom_v5_semantic_gap.py.

Запуск: cd "AI agent content" && python3 scripts/run_betboom_v5_block_a.py
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from agents.block_a import classifier_agent as CA
from agents.block_a import pipeline as block_a_pipeline
from schemas import block_a as A

_CHECKPOINT_DIR = _ROOT / "scripts" / "_betboom_v5_checkpoints"
_CHECKPOINT_DIR.mkdir(exist_ok=True)

PAGE_SLUG = "/bk/betboom/promokod/"
GSC_EXPORT = _ROOT / "https___legalbet.ru_-Performance-on-Search-2026-07-27.xlsx"
SERP_EXPORT = _ROOT / "bbbold.xlsx"
OFFICIAL_SOURCE_DOMAIN = "betboom.ru"
COMPETITOR_PAGES = [
    _ROOT / "Промокод БетБум Июль 2026 — фрибет до 10000 ₽ при регистрации в БК BetBoom.mhtml",
    _ROOT / "Промокоды BetBoom на сегодня (Июль 2026)_ получить бонусы и фрибеты без депозита _ Выберу Спорт.mhtml",
    _ROOT / "Промокод Бет Бум на сегодня RBMAX - 5 фрибетов 10 000 ₽ для новых игроков.mhtml",
    _ROOT / "≡ Промокод БетБум на сегодня ИЮЛЬ 2026 – как получить, где вводить при регистрации.mhtml",
]


def _make_niche_config() -> "A.NicheConfig":
    return A.NicheConfig(
        entity_frame=A.EntityFrameConfig(
            main_entity="промокод бетбум", entity_type="продукт",
            trigger="поиск промокода перед регистрацией", context="YMYL-ниша беттинга",
        ),
        niche=A.NicheMeta(
            vertical="беттинг", is_ymyl=True, product_pivot=A.ProductPivot.PROMOKOD,
            use_bold_anchor_overlay=True,
            page_type=A.PageType.HUB,
        ),
        target=A.TargetConfig(target_query="промокод бетбум", url_slug=PAGE_SLUG),
        inputs_available=A.InputsAvailable(
            gsc_export=True, serp_highlights=True, competitors_list=True, wordstat_export=False
        ),
    )


def main() -> None:
    print("=== Block A v5: реальные collector_gsc/collector_serp/collector_competitors ===", flush=True)
    print("=== + classify_axes / classify_headings / detect_gaps (headless, с нуля) ===\n", flush=True)

    classifier = CA.HeadlessClassifierClient()
    block_a, gate_a = block_a_pipeline.run_block_a(
        page_slug=PAGE_SLUG, niche_config=_make_niche_config(),
        gsc_export_path=GSC_EXPORT, serp_export_path=SERP_EXPORT,
        competitor_page_paths=COMPETITOR_PAGES, classifier=classifier,
        official_source_domain=OFFICIAL_SOURCE_DOMAIN,
    )

    print(f"Block A gate: {gate_a.status.value} — {gate_a.reason}")
    if gate_a.warnings:
        print("Предупреждения:")
        for w in gate_a.warnings:
            print(f"  - {w}")

    if block_a.a1_gsc_axes.available:
        axes = block_a.a1_gsc_axes.data.get("axes", [])
        print(f"\nНайдено осей: {len(axes)}")
        for a in axes:
            print(f"  - {a.get('axis_name')!r} impr={a.get('impr_pct')}% class={a.get('class_1_4h')}")

    if block_a.a5_pfs.available:
        print("\nPFS (проверенные факты):")
        for r in block_a.a5_pfs.data.get("rows", []):
            print(f"  - {r.get('parameter')}: {r.get('value')}")

    if block_a.a11_gap_map.available:
        old_gaps = block_a.a11_gap_map.data.get("h2_proposals", [])
        print(f"\nСтарая логика GAP (detect_gaps, будет заменена): {len(old_gaps)} H2-предложений")
        for g in old_gaps:
            print(f"  - {g.get('heading')}")

    if block_a.a6_csm.available:
        print(f"\nКонкурентов загружено: {len(block_a.a6_csm.data.get('competitors', []))}")

    out_path = _CHECKPOINT_DIR / "block_a.json"
    out_path.write_text(block_a.model_dump_json(indent=2), encoding="utf-8")
    print(f"\nСохранено: {out_path}")

    if gate_a.status.value != "passed":
        raise RuntimeError(f"Block A gate не прошёл: {gate_a.reason}")


if __name__ == "__main__":
    main()
