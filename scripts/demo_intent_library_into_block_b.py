"""
demo_intent_library_into_block_b.py — показывает, что реально меняется в выходе
Block B (Skeleton) после подключения intent_library.

Не пересчитывает Block A с нуля (не тратит повторно классификатор) — берёт уже
существующий реальный чекпоинт scripts/_betboom_v5_checkpoints/block_a.json
(a1/a6/a13/a10 реальные), пересчитывает A.17 Intent Coverage поверх него РЕАЛЬНЫМИ
данными (заново парсит тот же GSC-экспорт для сырых gsc_rows, не агрегат осей),
и пропускает получившийся BlockAArtifact через агрегированный, теперь intent-aware
build_content_skeleton (agents/block_b/pipeline.py).

Клиенты — Anthropic (прямой API, ANTHROPIC_API_KEY), не headless `claude -p»:
в этой сессии headless-вызовы падают из-за непринятого trust dialog воркспейса,
Anthropic SDK этой проблемы не имеет. Реальный платный вызов, не заглушка.

Запуск: cd "AI agent content" && python3 scripts/demo_intent_library_into_block_b.py
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from agents.block_a import collector_gsc as collector_gsc_mod
from agents.block_b import outline_builder_agent as OBA
from agents.block_b import pipeline as block_b_pipeline
from agents.block_b import skeleton_builder_agent as SBA

from intent_library import coverage_matrix as intent_coverage_mod
from intent_library import store as intent_store_mod

from schemas import block_a as A

_CHECKPOINT_DIR = _ROOT / "scripts" / "_betboom_v5_checkpoints"
_GSC_EXPORT = _ROOT / "https___legalbet.ru_-Performance-on-Search-2026-07-27.xlsx"
PAGE_SLUG = "/bk/betboom/promokod/"


def main() -> None:
    block_a = A.BlockAArtifact.model_validate_json((_CHECKPOINT_DIR / "block_a.json").read_text(encoding="utf-8"))
    print(f"Загружен реальный чекпоинт: {_CHECKPOINT_DIR / 'block_a.json'}")
    print(f"a17 в чекпоинте уже был: {block_a.a17_intent_coverage.available} (пересчитываем заново ниже)\n")

    # --- Пересчёт A.17 реальными сырыми GSC-запросами (не агрегатом осей) ---
    gsc_rows = collector_gsc_mod.parse_gsc_export(_GSC_EXPORT)
    total_impr = collector_gsc_mod.total_impressions(gsc_rows)

    intents = intent_store_mod.load_intents("betting")
    csr_headings_by_competitor = {
        c["competitor_name"]: [h["heading_text"] for h in c["headings"]]
        for c in block_a.a6_csm.data["competitors"]
    }
    paa_questions = [
        q["question_normalized"] for q in block_a.a13_question_map.data["questions"]
        if q.get("source") == "PAA"
    ]
    bold_phrases = [f["parent_phrase"] for f in block_a.a10_bold_families.data["families"]]

    matrix = intent_coverage_mod.build_coverage_matrix(
        intents, gsc_rows=gsc_rows, total_impr=total_impr,
        csr_headings_by_competitor=csr_headings_by_competitor,
        paa_questions=paa_questions, bold_phrases=bold_phrases,
    )
    page_intent_set = intent_coverage_mod.page_intent_set(matrix)

    print("=== A.17 Page Intent Set (реальные данные проекта) ===")
    for intent_id, decision in page_intent_set.items():
        print(f"  {intent_id}: {decision}")
    print()

    block_a = block_a.model_copy(update={
        "a17_intent_coverage": A.FlexibleSection(
            available=True, source="gsc_ui_export+local_saved_pages+intent_library(betting)",
            schema_hint="BlockA17IntentCoverage",
            data={"matrix": [e.model_dump(mode="json") for e in matrix], "page_intent_set": page_intent_set},
        )
    })

    # --- Block B: реальный вызов, теперь intent-aware ---
    print("=== Block B: build_content_skeleton (OpenRouter, реальный вызов) ===", flush=True)
    skeleton_builder = SBA.OpenRouterSkeletonBuilderClient()
    outline_builder = OBA.OpenRouterOutlineBuilderClient()
    block_b, gate_b = block_b_pipeline.run_block_b(
        page_slug=PAGE_SLUG, block_a=block_a, skeleton_builder=skeleton_builder, outline_builder=outline_builder,
    )

    intent_formula_by_id = {e.intent_id: e.default_formula for e in matrix if e.decision != "SKIP"}

    print(f"\nBlock B gate: {gate_b.status.value} — {gate_b.reason}")
    print(f"Skeleton rows: {len(block_b.skeleton)}\n")
    for row in block_b.skeleton:
        tag = ""
        if row.gsc_axis_ref in intent_formula_by_id:
            expected = intent_formula_by_id[row.gsc_axis_ref]
            got = row.formula.value if row.formula else None
            tag = f"  <-- ИЗ PAGE INTENT SET (ожидали formula={expected}, получили {got})"
        print(f"  [{row.role.value}] {row.heading!r} axis={row.gsc_axis_ref!r} formula={getattr(row.formula, 'value', None)}{tag}")

    out_path = _CHECKPOINT_DIR / "block_b_with_intents.json"
    out_path.write_text(block_b.model_dump_json(indent=2), encoding="utf-8")
    print(f"\nСохранено: {out_path}")


if __name__ == "__main__":
    main()
