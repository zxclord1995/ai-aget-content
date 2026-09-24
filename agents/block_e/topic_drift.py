"""
topic_drift.py — код-валидатор AS8 Topic Drift Penalty (SPEC-перестройка
legalbet-text §6B/6C): доля content-блоков, ушедших в смежную нишу.

Проверка буквальная (case-insensitive substring термина из чёрного списка
niche_config.niche.excluded_topics в тексте пассажа) — не NER, не классификация
темы. Список термов заполняется один раз под нишу вручную (для беттинга —
казино/слоты/покер/лотереи/форекс/МФО, principles-bukmekery 2.4), без LLM на
каждый прогон.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from schemas import block_e as E


def compute_topic_drift(
    passages: "list", excluded_topics: list[str]
) -> "E.TopicDriftReport":
    """passages — список объектов с полями h2_ref/text (duck typing на
    schemas.block_c.Passage, как и style_antipatterns.py избегает импорта block_c)."""
    total_blocks = len(passages)
    terms = [t.strip().lower() for t in excluded_topics if t.strip()]
    if not terms or total_blocks == 0:
        return E.TopicDriftReport(total_blocks=total_blocks)

    drifted = [
        p.h2_ref for p in passages
        if any(term in p.text.lower() for term in terms)
    ]
    return E.TopicDriftReport(drifted_headings=drifted, total_blocks=total_blocks)
