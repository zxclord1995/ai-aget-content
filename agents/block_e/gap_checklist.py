"""
gap_checklist.py — код-валидатор E.6 (правило 1.5): каждое GAP-предложение A.11
(2 H2 + 1 факт, открытый анализ LLM без фиксированной таксономии) обязано быть
явно провалидировано человеком (status PENDING -> ACCEPTED/REJECTED) до публикации.

BLOCKING, пока status == PENDING (гейт E->publish не пропускает нерешённые
предложения — см. orchestrator/gates.py:gate_e_to_publish). Как только человек
принял решение (ACCEPTED/REJECTED), строка становится WARNING: для ACCEPTED
дополнительно проверяется буквальное вхождение heading в финальный Skeleton/FAQ
(LLM Block B могла законно переформулировать заголовок — это не блокирует, но
помогает заметить, если одобренное предложение потерялось по пути).
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from schemas import block_e as E


def build_gap_checklist(
    *, gap_map: dict, skeleton_headings: list[str], faq_questions: list[str]
) -> list["E.GapChecklistItem"]:
    coverage_targets = {h.lower() for h in skeleton_headings} | {q.lower() for q in faq_questions}

    items: list["E.GapChecklistItem"] = []
    item_no = 1

    for proposal in gap_map.get("h2_proposals") or []:
        if not isinstance(proposal, dict):
            continue
        status = proposal.get("status", "PENDING")
        heading = proposal.get("heading")
        if status == "PENDING":
            item_type, passed = E.ChecklistItemType.BLOCKING, False
        elif status == "REJECTED":
            item_type, passed = E.ChecklistItemType.WARNING, True
        else:  # ACCEPTED
            item_type = E.ChecklistItemType.WARNING
            passed = heading.lower() in coverage_targets if heading else None
        items.append(
            E.GapChecklistItem(
                item_no=item_no,
                description=f"H2-предложение: {heading or proposal.get('rationale', '?')}",
                item_type=item_type,
                passed=passed,
            )
        )
        item_no += 1

    fact = gap_map.get("fact_proposal")
    if isinstance(fact, dict):
        status = fact.get("status", "PENDING")
        item_type = E.ChecklistItemType.BLOCKING if status == "PENDING" else E.ChecklistItemType.WARNING
        items.append(
            E.GapChecklistItem(
                item_no=item_no,
                description=f"Факт-предложение: {fact.get('fact', '?')}",
                item_type=item_type,
                passed=status != "PENDING",
            )
        )

    return items
