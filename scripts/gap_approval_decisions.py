"""
Записывает человеческий апрув 7 GAP-находок semantic_gap_agent (v5, /bk/betboom/promokod/)
в чекпоинт: (а) сохраняет полное решение по каждому пункту в отдельный файл для
трассируемости, (б) переписывает block_a.a11_gap_map.h2_proposals — только теми
2 находками, которые реально уровня H2 и получили ACCEPTED (правило 3 остальных
ACCEPTED — H3 внутри существующих H2, механизм a11_gap_map работает только на
уровне H2, см. agents/block_b/pipeline.py:_accepted_gap_h2_from_block_a — эти
H3-темы передаются как обязательные под-темы в бриф соответствующих разделов
при написании текста, не через этот механизм).

Запуск: cd "AI agent content" && python3 scripts/gap_approval_decisions.py
"""

from __future__ import annotations

import json
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
_CHECKPOINT_DIR = _ROOT / "scripts" / "_betboom_v5_checkpoints"

DECISIONS = [
    {
        "title": "Как самостоятельно проверить, что промокод рабочий",
        "level": 3, "parent_h2": "Актуальный промокод БетБум на [месяц год]",
        "decision": "ACCEPTED_AS_SUBTOPIC",
        "note": "Не отдельный H2 — обязательная под-тема в бриф раздела про актуальные промокоды.",
    },
    {
        "title": "Промокоды для вернувшихся и давно неактивных игроков",
        "level": 3, "parent_h2": "Промокод БетБум для старых пользователей",
        "decision": "MERGED_INTO_EXISTING",
        "note": "Не отдельный раздел — содержание вливается в уже существующий (GSC-осевой) "
                "раздел «для старых пользователей», не выносится отдельным H3.",
    },
    {
        "title": "Сравнительная таблица: сегмент, доступный бонус, условия, точка активации",
        "level": 3, "parent_h2": "Промокод для новых и для действующих игроков: в чём разница",
        "decision": "REJECTED",
        "note": "Пользователь отклонил.",
    },
    {
        "title": "Промокоды стримеров и блогеров: как они устроены",
        "level": 3, "parent_h2": "Где взять промокод БетБум",
        "decision": "ACCEPTED_AS_SUBTOPIC",
        "note": "Не отдельный H2 — обязательная под-тема в бриф раздела «где взять промокод».",
    },
    {
        "title": "Фейковые и нерабочие промокоды: как не потерять бонус и данные",
        "level": 3, "parent_h2": "Где взять промокод БетБум",
        "decision": "ACCEPTED_AS_SUBTOPIC",
        "note": "Не отдельный H2 — обязательная под-тема в бриф раздела «где взять промокод».",
    },
    {
        "title": "Вывод выигрыша с фрибета и налоги",
        "level": 2, "parent_h2": None,
        "decision": "ACCEPTED_AS_H2",
        "note": "Настоящий новый H2 — идёт в a11_gap_map.h2_proposals со статусом ACCEPTED.",
    },
    {
        "title": "Легальность, 18+ и ответственная игра",
        "level": 2, "parent_h2": None,
        "decision": "ACCEPTED_AS_H2",
        "note": "Настоящий новый H2 — идёт в a11_gap_map.h2_proposals со статусом ACCEPTED.",
    },
]


def main() -> None:
    analysis = json.loads((_CHECKPOINT_DIR / "semantic_gap_analysis.json").read_text(encoding="utf-8"))
    gap_by_title = {item["title"]: item for item in analysis["structure"] if item["is_gap"]}

    (_CHECKPOINT_DIR / "gap_approval_decisions.json").write_text(
        json.dumps(DECISIONS, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    block_a_path = _CHECKPOINT_DIR / "block_a.json"
    block_a = json.loads(block_a_path.read_text(encoding="utf-8"))

    accepted_h2_proposals = []
    for d in DECISIONS:
        if d["decision"] != "ACCEPTED_AS_H2":
            continue
        gap = gap_by_title[d["title"]]
        accepted_h2_proposals.append({
            "heading": gap["title"],
            "rationale": gap["gap_reasoning"],
            "evidence": "semantic_gap_agent (v5, 2026-08-17), одобрено пользователем вручную",
            "status": "ACCEPTED",
        })

    old_fact_proposal = block_a["a11_gap_map"]["data"].get("fact_proposal")
    block_a["a11_gap_map"]["data"] = {
        "h2_proposals": accepted_h2_proposals,
        "fact_proposal": old_fact_proposal,
    }
    block_a["a11_gap_map"]["source"] = "semantic_gap_agent (заменяет classifier_agent.detect_gaps)"

    block_a_path.write_text(json.dumps(block_a, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"ACCEPTED_AS_H2 (уйдут в Block B skeleton): {len(accepted_h2_proposals)}")
    for p in accepted_h2_proposals:
        print(f"  - {p['heading']}")
    print(f"\nОбновлён: {block_a_path}")
    print(f"Записаны решения: {_CHECKPOINT_DIR / 'gap_approval_decisions.json'}")


if __name__ == "__main__":
    main()
