"""
run_intent_coverage_betboom_v5.py — пробный прогон Stage 1 библиотеки интентов
(intent_library/coverage_matrix.py) на РЕАЛЬНЫХ данных уже существующего
прогона projects/bk_betboom_promokod_v5/block_a.json — не синтетика, реальные
GSC-оси/CSR-заголовки конкурентов/bold-фразы этого проекта.

Честная оговорка: gsc_rows здесь строится из УЖЕ АГРЕГИРОВАННЫХ осей A.1
(axis_name как текст запроса, impr_sum как impressions), а не из сырых per-
query строк GSC (они не сохраняются в артефакте, только агрегат) — сигнал
gsc_impr_pct поэтому грубее, чем был бы на сырых запросах, но реален, не выдуман.
paa_questions оставлен пустым честно: a13_question_map в этом прогоне не имеет
источника PAA (проект собран до PAA-правки) — не подставляем чужие данные.

Запуск: cd "AI agent content" && python3 scripts/run_intent_coverage_betboom_v5.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from agents.block_a.collector_gsc import GscQueryRow
from intent_library import coverage_matrix as CM
from intent_library import store as ST

_BLOCK_A_PATH = _ROOT / "projects" / "bk_betboom_promokod_v5" / "block_a.json"


def main() -> None:
    block_a = json.loads(_BLOCK_A_PATH.read_text(encoding="utf-8"))

    a1 = block_a["a1_gsc_axes"]["data"]
    gsc_rows = [GscQueryRow(query=a["axis_name"], impressions=a["impr_sum"]) for a in a1["axes"]]
    total_impr = a1["total_impr"]

    a6 = block_a["a6_csm"]["data"]
    csr_headings_by_competitor = {
        c["competitor_name"]: [h["heading_text"] for h in c["headings"]]
        for c in a6["competitors"]
    }

    a10 = block_a["a10_bold_families"]["data"] if block_a["a10_bold_families"]["available"] else {"families": []}
    bold_phrases = [f["parent_phrase"] for f in a10["families"]]

    paa_questions: list[str] = []  # честно пусто — нет PAA-источника в этом прогоне

    intents = ST.load_intents("betting")
    print(f"Интентов в каталоге: {len(intents)} ({[i.intent_id for i in intents]})")
    print(f"GSC-осей (как proxy-запросов): {len(gsc_rows)}, total_impr={total_impr}")
    print(f"CSR-конкурентов: {len(csr_headings_by_competitor)}")
    print(f"Bold-фраз: {len(bold_phrases)}")
    print(f"PAA-вопросов: {len(paa_questions)} (честно пусто — не собирались в этом прогоне)\n")

    matrix = CM.build_coverage_matrix(
        intents,
        gsc_rows=gsc_rows, total_impr=total_impr,
        csr_headings_by_competitor=csr_headings_by_competitor,
        paa_questions=paa_questions, bold_phrases=bold_phrases,
    )

    for entry in matrix:
        print(f"=== {entry.intent_id} -> decision={entry.decision} ===")
        print(f"  signals: {entry.signals}")
        if entry.matched_gsc_queries:
            print(f"  matched_gsc_queries: {entry.matched_gsc_queries}")
        if entry.matched_csr_headings:
            print(f"  matched_csr_headings: {entry.matched_csr_headings}")
        if entry.matched_bold_phrases:
            print(f"  matched_bold_phrases: {entry.matched_bold_phrases}")

    pis = CM.page_intent_set(matrix)
    print(f"\nPage Intent Set: {pis if pis else '(пусто — ни один intent_id не прошёл trigger_rules)'}")


if __name__ == "__main__":
    main()
