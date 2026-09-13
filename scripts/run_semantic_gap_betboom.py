"""
Запускает новую логику GAP Detection (semantic_gap_agent.py) на реальном
чекпоинте block_a.json для /bk/betboom/promokod/. Живой headless-вызов,
эффект — открытый реверс-инжиниринг интента + рекомендуемая структура
страницы с явной пометкой is_gap (под-интенты, не раскрытые конкурентами).

Ничего не пишет в block_a.json автоматически — только печатает результат и
сохраняет raw-артефакт для ревью. Апрув конкретных is_gap-пунктов (какие
принять как ACCEPTED и передать в Block B) — отдельный шаг после того, как
человек посмотрел на вывод.

Запуск: cd "AI agent content" && python3 scripts/run_semantic_gap_betboom.py
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from agents.block_a import semantic_gap_agent as SGA
from schemas import block_a as A

_CHECKPOINT_DIR = _ROOT / "scripts" / "_betboom_fresh_checkpoints"
PAGE_SLUG = "/bk/betboom/promokod/"


def _faq_candidate_questions_from_block_a(block_a: "A.BlockAArtifact", limit: int = 20) -> list[str]:
    """Тот же источник/лимит/дедуп, что agents/block_b/pipeline.py — см. её докстринг."""
    seen_norm: set[str] = set()
    result: list[str] = []

    if block_a.a4_paa_map.available and isinstance(block_a.a4_paa_map.data, dict):
        for q in block_a.a4_paa_map.data.get("questions", []) or []:
            if isinstance(q, dict) and q.get("question"):
                text = q["question"]
                key = text.strip().rstrip("?").lower()
                if key not in seen_norm:
                    seen_norm.add(key)
                    result.append(text)

    if len(result) < limit and block_a.a13_question_map.available and isinstance(block_a.a13_question_map.data, dict):
        raw_questions = block_a.a13_question_map.data.get("questions", []) or []
        raw_questions = sorted(raw_questions, key=lambda q: q.get("impr_gsc", 0) if isinstance(q, dict) else 0, reverse=True)
        for q in raw_questions:
            if len(result) >= limit:
                break
            if not isinstance(q, dict) or not q.get("question_normalized"):
                continue
            text = q["question_normalized"]
            key = text.strip().rstrip("?").lower()
            if key not in seen_norm:
                seen_norm.add(key)
                result.append(text)

    return result[:limit]


def main() -> None:
    block_a = A.BlockAArtifact.model_validate_json((_CHECKPOINT_DIR / "block_a.json").read_text(encoding="utf-8"))

    gsc_axes = []
    if block_a.a1_gsc_axes.available and isinstance(block_a.a1_gsc_axes.data, dict):
        gsc_axes = block_a.a1_gsc_axes.data.get("axes", [])

    competitors = []
    if block_a.a6_csm.available and isinstance(block_a.a6_csm.data, dict):
        competitors = block_a.a6_csm.data.get("competitors", [])

    paa_questions = _faq_candidate_questions_from_block_a(block_a)

    niche = block_a.niche_config.niche
    entity_frame = block_a.niche_config.entity_frame
    niche_context = (
        f"Главная сущность: {entity_frame.main_entity!r} ({entity_frame.entity_type}). "
        f"Триггер запроса: {entity_frame.trigger!r}. Вертикаль: {niche.vertical}. "
        f"YMYL: {niche.is_ymyl}. Тип страницы: {niche.page_type.value}. "
        f"Product pivot: {niche.product_pivot.value}."
    )

    print("=== semantic_gap_agent: реальный headless-вызов ===", flush=True)
    print(f"Конкурентов на входе: {len(competitors)}, GSC-осей: {len(gsc_axes)}, PAA-вопросов: {len(paa_questions)}\n")

    client = SGA.HeadlessSemanticGapClient()
    rules = SGA.load_rules_slice()
    result = client.analyze(
        target_query=block_a.niche_config.target.target_query,
        page_slug=PAGE_SLUG,
        niche_context=niche_context,
        gsc_axes=gsc_axes,
        paa_questions=paa_questions,
        competitors=competitors,
        rules=rules,
    )

    out_path = _CHECKPOINT_DIR / "semantic_gap_analysis.json"
    out_path.write_text(result.model_dump_json(indent=2), encoding="utf-8")

    print("=== RATIONALE ===\n")
    print(result.rationale)
    print("\n=== STRUCTURE ===\n")
    for item in result.structure:
        marker = "  [GAP]" if item.is_gap else ""
        print(f"{'  ' * (item.level - 1)}H{item.level} {item.title}{marker}")
        if item.is_gap:
            print(f"{'  ' * (item.level - 1)}       └─ {item.gap_reasoning}")

    n_gaps = sum(1 for i in result.structure if i.is_gap)
    print(f"\nВсего пунктов структуры: {len(result.structure)}, из них GAP: {n_gaps}")
    print(f"Сохранено: {out_path}")


if __name__ == "__main__":
    main()
