"""
Локальная проверка покрытия цитатных групп (правило 4.1f) на тексте v5 —
БЕЗ реального LLM-вызова: count_citation_occurrences/min_required_occurrences
чистый код, можно проверять сколько угодно раз бесплатно перед реальным прогоном.

Запуск: cd "AI agent content" && python3 scripts/check_citation_coverage_v5.py
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT))

from agents.block_c import counters as counters_mod

_CHECKPOINT_DIR = _ROOT / "scripts" / "_betboom_v5_checkpoints"


def main() -> None:
    block_a = json.loads((_CHECKPOINT_DIR / "block_a.json").read_text(encoding="utf-8"))
    rows = block_a["a3_citation_groups"]["data"]["top_bigrams"] + block_a["a3_citation_groups"]["data"]["top_trigrams"]

    raw_text = (_CHECKPOINT_DIR / "text_v5.md").read_text(encoding="utf-8")
    # Убираем markdown-разметку таблиц/списков по-простому — не критично для word-level счёта.
    full_text = re.sub(r"[#*|_`>-]", " ", raw_text)

    deficits = []
    for row in rows:
        phrase = row["phrase"]
        impr_sum = row["impr_sum"]
        min_req = counters_mod.min_required_occurrences(impr_sum)
        if min_req == 0:
            continue
        found = counters_mod.count_citation_occurrences(full_text, phrase)
        status = "OK" if found >= min_req else "DEFICIT"
        if status == "DEFICIT":
            deficits.append((phrase, found, min_req, impr_sum))

    deficits.sort(key=lambda x: -x[3])
    print(f"Всего фраз с min_required>0: {sum(1 for r in rows if counters_mod.min_required_occurrences(r['impr_sum']) > 0)}")
    print(f"Дефицитов: {len(deficits)}\n")
    for phrase, found, min_req, impr_sum in deficits:
        print(f"{phrase!r:25} found={found} need={min_req} deficit={min_req-found} impr={impr_sum}")


if __name__ == "__main__":
    main()
