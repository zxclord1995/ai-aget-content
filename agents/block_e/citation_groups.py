"""
citation_groups.py — код-валидатор E.1/4.1f: постгенеративная проверка цитатных
групп на ФИНАЛЬНОМ собранном тексте страницы (title+meta+lead+body+FAQ). Это не
дублирование проверки Block C (там — на уровне отдельного пассажа, с общим списком
на всю страницу как приближение), а независимая финальная сверка после Block D —
Block D не меняет текст, но гейт E->publish обязан считать сам, не наследовать
результат из block_c.json "по доверию" (ТЗ 2.5: гейт — код, не история чата).

Список фраз для проверки — A.3 (Block A), не пересчитывается здесь.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from agents.block_c import counters as block_c_counters

from schemas import block_e as E


def build_citation_groups_audit(full_text: str, citation_rows: list[dict]) -> "E.CitationGroupsAudit":
    rows = [
        E.CitationGroupAuditRow(
            phrase=row["phrase"],
            impr_sum=row.get("impr_sum", 0),
            min_required=block_c_counters.min_required_occurrences(row.get("impr_sum", 0)),
            found_count=block_c_counters.count_citation_occurrences(full_text, row["phrase"]),
        )
        for row in citation_rows
        if isinstance(row, dict) and row.get("phrase")
    ]
    return E.CitationGroupsAudit(rows=rows)
