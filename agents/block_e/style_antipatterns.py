"""
style_antipatterns.py — код-валидатор числовых порогов плотности (раздел
"Критические правила", п.6: >=6 entities/1000 слов [8 для cold start], >=5 чисел
с unit/1000, >=3 named entities/1000, >=2 H2/1000) + переиспользование уже
посчитанных в Block C проверок (technical_markers, page_level_antipattern).

Нет отдельного top-level поля в BlockEArtifact под "плотность/антипаттерны" —
результат этого модуля превращается в ChecklistItem-строки generic финального
чек-листа (aggregator.py), а не в новую типизированную секцию схемы: это ровно
та категория проверок, под которую docstring block_e.schema.py describes
ChecklistItem как открытую форму.

"distinct entities" здесь — НЕ NER по сырому тексту (которого у нас нет), а число
уникальных Subject+Object из финальных Block D триплетов: это честная, структурно
обоснованная прокси-метрика, а не эвристика по заглавным буквам (та уже
используется для "named entities" ниже и не годится для обоих сразу — иначе
метрики были бы тождественны).
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from agents.block_c import counters as block_c_counters

_NUMBER_RE = re.compile(r"\d[\d\s]*(?:[.,]\d+)?")
_WORD_RE = re.compile(r"[a-zа-яё0-9]+", re.IGNORECASE)


@dataclass(frozen=True)
class DensityMetrics:
    word_count: int
    distinct_entities_per_1000: float
    numbers_per_1000: float
    named_entities_per_1000: float
    h2_per_1000: float

    @property
    def entities_ok(self) -> bool:
        return self.distinct_entities_per_1000 >= 6.0

    @property
    def numbers_ok(self) -> bool:
        return self.numbers_per_1000 >= 5.0

    @property
    def named_ok(self) -> bool:
        return self.named_entities_per_1000 >= 3.0

    @property
    def h2_ok(self) -> bool:
        return self.h2_per_1000 >= 2.0


def _count_named_entities(text: str) -> int:
    """Заглавная буква не в начале предложения — тот же эвристика, что hallucination_audit.py."""
    count = 0
    for sentence in block_c_counters.split_sentences(text):
        words = sentence.split()
        count += sum(1 for w in words[1:] if w and w[0].isupper())
    return count


def compute_density_metrics(
    *, full_text: str, triplet_subjects_objects: list[str], h2_count: int
) -> DensityMetrics:
    word_count = block_c_counters.count_words(full_text)
    if word_count == 0:
        return DensityMetrics(0, 0.0, 0.0, 0.0, 0.0)

    scale = 1000.0 / word_count
    distinct_entities = len({s.strip().lower() for s in triplet_subjects_objects if s.strip()})
    numbers_count = len(_NUMBER_RE.findall(full_text))
    named_count = _count_named_entities(full_text)

    return DensityMetrics(
        word_count=word_count,
        distinct_entities_per_1000=round(distinct_entities * scale, 2),
        numbers_per_1000=round(numbers_count * scale, 2),
        named_entities_per_1000=round(named_count * scale, 2),
        h2_per_1000=round(h2_count * scale, 2),
    )
