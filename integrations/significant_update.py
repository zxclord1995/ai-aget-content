"""
significant_update.py — код-логика правила 4.4 (Significant update triggers
pageEmbedding recompute) для journal/versioning (Этап 8 ТЗ). Полностью countable
(ТЗ 2.5) — сравнение двух ревизий block_c.json, не вопрос к модели.

Буквальные критерии из 4.4 ("Что считается significant update" / "Что НЕ
считается significant"):
  significant:  title/H1 изменён; H2/H3-блоки добавлены/удалены; >=30% числовых
                данных обновлено; >=15% объёма текста содержательно изменено.
  НЕ significant: дата без правок текста; косметическая замена формата числа
                ("5%"->"5,0%"); переписывание абзаца без изменения фактов;
                замена синонимов без новых entity.

Дистанция "содержательно" не формализована в источнике буквально для 15%-порога —
здесь используется word-level diff (доля слов, изменившихся между ревизиями) как
приближение; "замена синонимов" отдельно не отличается от "содержательной правки"
на уровне слов — это калибруемое упрощение, задокументированное, не скрытое.
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from schemas import block_c as C

_WORD_RE = re.compile(r"[a-zа-яё]+", re.IGNORECASE)
_NUMBER_RE = re.compile(r"\d[\d\s]*(?:[.,]\d+)?")

REVISION_THRESHOLD_DAYS = 90


def is_revision_due(last_significant_update: date, today: date, threshold_days: int = REVISION_THRESHOLD_DAYS) -> bool:
    """Правило 4.4: "раз в 90 дней — significant update главных страниц"."""
    return (today - last_significant_update).days >= threshold_days


def _full_text(artifact: "C.BlockCArtifact") -> str:
    return "\n".join(
        [artifact.title, artifact.h1, artifact.meta_description, artifact.lead.text]
        + [p.text for p in artifact.passages]
        + [q.answer for q in artifact.faq.questions]
        + [b.text for b in artifact.baseline_sections]
    )


def _words(text: str) -> list[str]:
    return [w.lower() for w in _WORD_RE.findall(text)]


def _numbers(text: str) -> set[str]:
    return {n.strip() for n in _NUMBER_RE.findall(text)}


def _text_change_pct(old_text: str, new_text: str) -> float:
    old_words, new_words = _words(old_text), _words(new_text)
    if not old_words:
        return 100.0 if new_words else 0.0
    old_set, new_set = set(old_words), set(new_words)
    changed = len(old_set.symmetric_difference(new_set))
    return round(100 * changed / len(old_set), 2)


def _numeric_change_pct(old_text: str, new_text: str) -> float:
    old_numbers, new_numbers = _numbers(old_text), _numbers(new_text)
    if not old_numbers:
        return 100.0 if new_numbers else 0.0
    changed = len(old_numbers.symmetric_difference(new_numbers))
    return round(100 * changed / len(old_numbers), 2)


@dataclass(frozen=True)
class SignificanceResult:
    is_significant: bool
    reasons: list[str] = field(default_factory=list)
    text_change_pct: float = 0.0
    numeric_change_pct: float = 0.0


def classify_update_significance(
    old: "C.BlockCArtifact", new: "C.BlockCArtifact"
) -> SignificanceResult:
    reasons: list[str] = []

    if old.title != new.title:
        reasons.append("Title изменён")
    if old.h1 != new.h1:
        reasons.append("H1 изменён")

    old_headings = {p.h2_ref for p in old.passages}
    new_headings = {p.h2_ref for p in new.passages}
    added, removed = new_headings - old_headings, old_headings - new_headings
    if added or removed:
        reasons.append(f"H2-блоки изменены: +{sorted(added)} -{sorted(removed)}")

    text_pct = _text_change_pct(_full_text(old), _full_text(new))
    if text_pct >= 15.0:
        reasons.append(f">=15% объёма текста изменено ({text_pct}%)")

    numeric_pct = _numeric_change_pct(_full_text(old), _full_text(new))
    if numeric_pct >= 30.0:
        reasons.append(f">=30% числовых данных обновлено ({numeric_pct}%)")

    return SignificanceResult(
        is_significant=bool(reasons), reasons=reasons, text_change_pct=text_pct, numeric_change_pct=numeric_pct,
    )
